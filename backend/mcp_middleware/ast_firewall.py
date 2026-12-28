"""
Middleware Step 2 — SQL Transpiler, Zero-Trust AST Firewall & Semantic Registry Column Whitelist (`sqlglot`):
  1. Parses incoming LLM SQL into an Abstract Syntax Tree (AST).
  2. Rejects multi-statements (;), DDL/DML, SETTINGS, FORMAT, INTO OUTFILE, SELECT *, CROSS JOIN.
  3. Blocks dangerous network/file/system functions (`url()`, `remote()`, `postgresql()`, `file()`, `s3()`, `sleep()`),
     then refuses every function missing from `sql_functions.py`. Keeps `student_name` whole (`name_rules.py`).
  4. Enforces strict 7-Virtual-Table Allowlist from `semantic_registry.yaml` (0% access to `ai_core.*`, `ai_mcp.*`).
  5. Enforces strict Column Whitelist & Forbidden Hidden Column Trap (`leaked_guardian_phone_trap`, `guardian_phone`, etc.).
  6. Clamps or injects `LIMIT <= 200`.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any

import sqlglot
from sqlglot import exp

from backend.mcp_middleware.auth_header import MiddlewareError
from backend.mcp_middleware.definitions import expand
from backend.mcp_middleware.name_rules import check_names
from backend.mcp_middleware.registry import (
    ALLOWED_COLUMNS_BY_VTABLE,
    FORBIDDEN_HIDDEN_COLUMNS,
    VIRTUAL_TABLE_TO_VIEW,
    VIRTUAL_TABLES,
)

from backend.mcp_middleware.sql_functions import refused_function

ALLOWED_VIRTUAL_TABLES: set[str] = VIRTUAL_TABLE_TO_VIEW.keys()
MAX_LIMIT_ROWS = 200

BLOCKED_FUNCTIONS: set[str] = {
    "url", "remote", "remotesecure", "postgresql", "mysql", "odbc", "jdbc",
    "file", "s3", "s3cluster", "hdfs", "gcs", "azureblobstorage", "cluster",
    "clusterallreplicas", "input", "format", "dictionary", "dictget",
    "dictgetordefault", "sleep", "sleepeachrow", "throwif", "read_csv",
    "read_csv_auto", "read_parquet", "read_json", "read_json_auto", "glob",
    "http_get", "postgres_scan", "sqlite_scan", "current_setting", "pg_sleep",
    "load_extension", "getsetting",
}

FORBIDDEN_CLAUSE_RE = re.compile(
    r"\b(INTO\s+OUTFILE|SETTINGS\s+[A-Za-z0-9_]+\s*=|FORMAT\s+(JSON|CSV|TSV|TabSeparated|Pretty|Native|Parquet))\b",
    re.IGNORECASE,
)

_FORBIDDEN_NODE_NAMES = (
    "Insert", "Update", "Delete", "Drop", "Create", "Alter", "Command",
    "Grant", "Revoke", "TruncateTable", "Set", "Use", "Show", "Describe",
    "Explain", "Copy", "LoadData", "Pragma", "Attach", "Detach", "Commit", "Rollback",
)
FORBIDDEN_STATEMENT_TYPES = tuple(
    getattr(exp, _n) for _n in _FORBIDDEN_NODE_NAMES if hasattr(exp, _n)
)


@dataclass
class FirewallResult:
    raw_sql: str
    ast: exp.Expression
    transpiled_clickhouse_sql: str
    cte_names: list[str]
    virtual_tables_used: list[str]
    limit_applied: int
    limit_clamped: bool
    definitions_used: list[str] = field(default_factory=list)
    checks_passed: list[dict[str, str]] = field(default_factory=list)
    ast_node_types: list[str] = field(default_factory=list)
    duration_ms: float = 0.0

    def to_trace_dict(self) -> dict[str, Any]:
        return {
            "raw_sql": self.raw_sql,
            "transpiled_clickhouse_sql": self.transpiled_clickhouse_sql,
            "cte_names": self.cte_names,
            "virtual_tables_used": self.virtual_tables_used,
            "limit_applied": self.limit_applied,
            "limit_clamped": self.limit_clamped,
            "definitions_used": self.definitions_used,
            "checks_passed": self.checks_passed,
            "ast_node_types": self.ast_node_types[:30],
            "duration_ms": self.duration_ms,
        }


def _strip_single_quoted_strings(sql: str) -> str:
    return re.sub(r"'(?:''|[^'])*'", "''", sql)


_TERM_HK1_RE = re.compile(r"^%?(\s*hk\s*1|\s*hoc\s*ky\s*1|\s*học\s*kỳ\s*1|\s*kỳ\s*1|\s*1\s*)%?$", re.IGNORECASE)
_TERM_HK2_RE = re.compile(r"^%?(\s*hk\s*2|\s*hoc\s*ky\s*2|\s*học\s*kỳ\s*2|\s*kỳ\s*2|\s*2\s*)%?$", re.IGNORECASE)


def _normalize_clickhouse_dialect_quirks(ast: exp.Expression) -> list[str]:
    """
    Proactively normalizes common LLM SQL dialect mistakes BEFORE ClickHouse execution:
      1. Coerces string predicates on `term_id` (`term_id = 'HK1'`, `term_id ILIKE '%HK1%'`) -> `term_id = 1` (`UInt8`).
      2. Renames aggregate output aliases that shadow a base column referenced inside another aggregate in the same SELECT
         (prevents ClickHouse `Code: 184 ILLEGAL_AGGREGATION`, e.g. `sum(sum_ck)/nullIf(sum(cnt_ck),0) AS avg_ck, sum(cnt_ck) AS cnt_ck`).
    """
    fixes: list[str] = []

    # 1. Coerce string predicates on `term_id` (`UInt8`: 1 or 2)
    for pred in list(ast.find_all((exp.EQ, exp.Like, exp.ILike))):
        left, right = pred.this, pred.expression
        col_node = left if isinstance(left, exp.Column) else (right if isinstance(right, exp.Column) and isinstance(pred, exp.EQ) else None)
        lit_node = right if col_node is left else (left if col_node is right else None)
        if col_node is not None and (col_node.name or "").lower() == "term_id" and isinstance(lit_node, exp.Literal) and lit_node.is_string:
            sval = str(lit_node.this).strip()
            mapped: int | None = None
            if _TERM_HK1_RE.match(sval):
                mapped = 1
            elif _TERM_HK2_RE.match(sval):
                mapped = 2
            if mapped is not None:
                pred.replace(exp.EQ(this=col_node.copy(), expression=exp.Literal.number(mapped)))
                fixes.append(f"term_id:'{sval}'->{mapped}")

    # 2. Prevent ClickHouse alias-shadowing inside multi-aggregate SELECT lists (Code 184)
    for sel in ast.find_all(exp.Select):
        agg_aliases: list[exp.Alias] = [
            p for p in sel.expressions
            if isinstance(p, exp.Alias) and p.alias and any(isinstance(n, exp.AggFunc) for n in p.this.walk())
        ]
        if len(agg_aliases) < 2:
            continue
        for cand in agg_aliases:
            al_lower = cand.alias.lower()
            # Check if another projection in the SAME SELECT contains an AggFunc referencing a base column named `al_lower`
            shadowed = False
            for other in sel.expressions:
                if other is cand:
                    continue
                for agg_fn in other.find_all(exp.AggFunc):
                    for inner_col in agg_fn.find_all(exp.Column):
                        if not inner_col.table and (inner_col.name or "").lower() == al_lower:
                            shadowed = True
                            break
                    if shadowed:
                        break
                if shadowed:
                    break
            if shadowed:
                safe_alias = f"total_{cand.alias}"
                cand.set("alias", exp.Identifier(this=safe_alias))
                fixes.append(f"alias_shadow:{al_lower}->{safe_alias}")

    return fixes


def parse_and_validate_sql(raw_sql: str, *, allowed_tables: list[str] | None = None) -> FirewallResult:
    t0 = time.perf_counter()
    checks: list[dict[str, str]] = []

    if not raw_sql or not raw_sql.strip():
        raise MiddlewareError(
            "Câu SQL rỗng — không có lệnh để kiểm duyệt.",
            stage="STEP_2_AST_FIREWALL",
            http_status=400,
        )

    cleaned_sql = raw_sql.strip().rstrip(";").strip()
    unquoted = _strip_single_quoted_strings(cleaned_sql)

    # Check 1: Block SETTINGS / FORMAT / INTO OUTFILE
    clause_match = FORBIDDEN_CLAUSE_RE.search(unquoted)
    if clause_match:
        raise MiddlewareError(
            f"AST FIREWALL CHẶN: Mệnh đề bị cấm `{clause_match.group(0)}` (cấm SETTINGS / FORMAT / INTO OUTFILE).",
            stage="STEP_2_AST_FIREWALL",
            http_status=400,
            details={"rule": "FORBIDDEN_CLAUSE", "matched": clause_match.group(0)},
        )
    checks.append({"rule": "NO_SETTINGS_FORMAT_OUTFILE", "status": "PASS", "detail": "0 mệnh đề SETTINGS / FORMAT / INTO OUTFILE"})

    # Parse AST
    statements: list[exp.Expression | None] = []
    parse_dialect = "clickhouse"
    try:
        statements = [s for s in sqlglot.parse(cleaned_sql, read="clickhouse") if s is not None]
    except Exception:
        try:
            statements = [s for s in sqlglot.parse(cleaned_sql, read="postgres") if s is not None]
            parse_dialect = "postgres"
        except Exception as exc:
            raise MiddlewareError(
                f"AST FIREWALL CHẶN: Lỗi cú pháp SQL ({exc}).",
                stage="STEP_2_AST_FIREWALL",
                http_status=400,
                details={"rule": "PARSE_ERROR", "error": str(exc)},
            ) from exc

    # Check 2: Single statement
    if len(statements) != 1:
        raise MiddlewareError(
            f"AST FIREWALL CHẶN: Phát hiện {len(statements)} câu lệnh (cấm Multi-statement `;`).",
            stage="STEP_2_AST_FIREWALL",
            http_status=400,
            details={"rule": "SINGLE_STATEMENT_ONLY", "statement_count": len(statements)},
        )
    ast = statements[0]
    assert ast is not None
    checks.append({"rule": "SINGLE_STATEMENT", "status": "PASS", "detail": f"1 câu lệnh duy nhất ({parse_dialect})"})

    # Check 3: Read-only SELECT/UNION AST
    if not isinstance(ast, (exp.Select, exp.Union)):
        raise MiddlewareError(
            f"AST FIREWALL CHẶN: Chỉ cho phép SELECT / WITH (phát hiện `{type(ast).__name__}`).",
            stage="STEP_2_AST_FIREWALL",
            http_status=400,
            details={"rule": "SELECT_ONLY", "root_node": type(ast).__name__},
        )
    for node in ast.walk():
        if isinstance(node, FORBIDDEN_STATEMENT_TYPES):
            raise MiddlewareError(
                f"AST FIREWALL CHẶN: Nút AST ghi/quản trị bị cấm `{type(node).__name__}`.",
                stage="STEP_2_AST_FIREWALL",
                http_status=400,
                details={"rule": "NO_DDL_DML", "node": type(node).__name__},
            )
    checks.append({"rule": "READ_ONLY_SELECT_AST", "status": "PASS", "detail": "0 nút DDL/DML/Admin"})

    # Shared formulas go in before the remaining checks, so those cover them too.
    definitions_used = expand(ast)

    # Check 4: SELECT SETTINGS / INTO / FORMAT
    for sel in ast.find_all(exp.Select):
        if sel.args.get("settings") or sel.args.get("into") or sel.args.get("format"):
            raise MiddlewareError(
                "AST FIREWALL CHẶN: Cấm SETTINGS / INTO / FORMAT trên SELECT.",
                stage="STEP_2_AST_FIREWALL",
                http_status=400,
            )

    # Check 5: Block SELECT * on Virtual Tables (allow SELECT * ONLY when reading exclusively from already-whitelisted CTEs / derived subqueries)
    cte_names_early: set[str] = {cte.alias.lower() for cte in ast.find_all(exp.CTE) if cte.alias}

    def _direct_tables_of_select(sel_node: exp.Select) -> list[exp.Table]:
        direct: list[exp.Table] = []
        from_clause = sel_node.args.get("from_") or sel_node.args.get("from")
        sources = []
        if from_clause is not None and getattr(from_clause, "this", None) is not None:
            sources.append(from_clause.this)
        for j in (sel_node.args.get("joins") or []):
            if getattr(j, "this", None) is not None:
                sources.append(j.this)
        for src in sources:
            if isinstance(src, exp.Table):
                direct.append(src)
        return direct

    for sel in ast.find_all(exp.Select):
        has_star = any(
            isinstance(proj, exp.Star) or (isinstance(proj, exp.Column) and isinstance(proj.this, exp.Star))
            for proj in sel.expressions
        )
        if has_star:
            direct_tbls = _direct_tables_of_select(sel)
            # Only safe if 0 direct base virtual tables are referenced (every direct table is a validated CTE, or source is a validated Subquery)
            has_base_vtable = any((t.name or "").lower() not in cte_names_early or t.db or t.catalog for t in direct_tbls)
            has_any_source = bool(direct_tbls or sel.args.get("from_") or sel.args.get("from"))
            if has_base_vtable or not has_any_source:
                raise MiddlewareError(
                    "AST FIREWALL CHẶN: Cấm `SELECT *` trên Bảng ảo — bắt buộc chỉ định rõ cột hợp lệ theo `semantic_registry.yaml`.",
                    stage="STEP_2_AST_FIREWALL",
                    http_status=400,
                    details={"rule": "NO_SELECT_STAR", "recovery_hint": "Name each needed column, including in CTEs and nested SELECTs. Remove alias.* and avoid unnecessary joins."},
                )
    checks.append({"rule": "NO_SELECT_STAR", "status": "PASS", "detail": "0 SELECT * trên Bảng ảo"})

    # Check 6: Block CROSS JOIN
    for join in ast.find_all(exp.Join):
        kind = (join.args.get("kind") or "").upper()
        method = (join.args.get("method") or "").upper()
        has_on_or_using = bool(join.args.get("on") or join.args.get("using"))
        if kind == "CROSS" or method == "CROSS" or (not has_on_or_using and kind != "NATURAL"):
            raise MiddlewareError(
                "AST FIREWALL CHẶN: Cấm `CROSS JOIN` hoặc JOIN thiếu điều kiện ON/USING.",
                stage="STEP_2_AST_FIREWALL",
                http_status=400,
                details={"rule": "NO_CROSS_JOIN"},
            )
    checks.append({"rule": "NO_CROSS_JOIN", "status": "PASS", "detail": "0 CROSS JOIN"})

    # Check 7: Function allowlist
    for fn in ast.find_all(exp.Func):
        fname = (fn.sql_name() if hasattr(fn, "sql_name") else fn.name or "").lower()
        if isinstance(fn, exp.Anonymous):
            fname = (fn.name or "").lower()
        if fname in BLOCKED_FUNCTIONS or fname.startswith("pragma_") or fname.startswith("duckdb_"):
            raise MiddlewareError(
                f"AST FIREWALL CHẶN: Hàm nguy hiểm bị cấm `{fname}()`!",
                stage="STEP_2_AST_FIREWALL",
                http_status=400,
                details={"rule": "BLOCKED_FUNCTION", "function": fname},
            )
    unknown = refused_function(ast)
    if unknown:
        raise MiddlewareError(
            f"AST FIREWALL CHẶN: Hàm `{unknown}()` không có trong danh sách được dùng.",
            stage="STEP_2_AST_FIREWALL",
            http_status=400,
            details={
                "rule": "FUNCTION_ALLOWLIST",
                "function": unknown,
                "recovery_hint": "Use common aggregate, rounding, conditional, text, date, array or window functions.",
            },
        )
    checks.append({"rule": "FUNCTION_ALLOWLIST", "status": "PASS", "detail": "Mọi hàm đều thuộc danh sách được dùng"})

    # Check 8: Virtual Table Allowlist (blocks ai_core.*, ai_mcp.*, system.*)
    cte_names: set[str] = set()
    for cte in ast.find_all(exp.CTE):
        if cte.alias:
            cte_names.add(cte.alias.lower())

    visible = ALLOWED_VIRTUAL_TABLES if allowed_tables is None else set(ALLOWED_VIRTUAL_TABLES).intersection(allowed_tables)
    virtual_tables_used: list[str] = []
    alias_to_vtable: dict[str, str] = {}

    for tbl in ast.find_all(exp.Table):
        tbl_name = (tbl.name or "").lower()
        db_name = (tbl.db or "").lower()
        catalog_name = (tbl.catalog or "").lower()

        if db_name or catalog_name:
            full_ref = ".".join(p for p in [catalog_name, db_name, tbl_name] if p)
            raise MiddlewareError(
                f"AST FIREWALL CHẶN: Cấm truy cập trực tiếp schema/bảng vật lý `{full_ref}`! "
                f"Chỉ được truy vấn {len(visible)} Bảng ảo trong `semantic_registry.yaml`: {', '.join(sorted(visible))}.",
                stage="STEP_2_AST_FIREWALL",
                http_status=403,
                details={"rule": "VIRTUAL_TABLE_ALLOWLIST", "rejected_table": full_ref},
            )

        if tbl_name in cte_names:
            continue

        if tbl_name not in ALLOWED_VIRTUAL_TABLES:
            raise MiddlewareError(
                f"AST FIREWALL CHẶN: Bảng `{tbl_name}` không tồn tại trong `semantic_registry.yaml`. "
                f"{len(visible)} Bảng ảo hợp lệ: {', '.join(sorted(visible))}.",
                stage="STEP_2_AST_FIREWALL",
                http_status=400,
                details={"rule": "VIRTUAL_TABLE_ALLOWLIST", "rejected_table": tbl_name},
            )
        if tbl_name not in visible:
            raise MiddlewareError(
                f"Không có quyền đọc bảng `{tbl_name}`. Bảng được phép: {', '.join(sorted(visible))}.",
                stage="STEP_3_SCOPE_REWRITE", http_status=403,
                details={"denied_virtual_table": tbl_name, "allowed_virtual_tables": sorted(visible)},
            )
        if tbl_name not in virtual_tables_used:
            virtual_tables_used.append(tbl_name)
        alias_to_vtable[tbl_name] = tbl_name
        if tbl.alias:
            alias_to_vtable[tbl.alias.lower()] = tbl_name

    if not virtual_tables_used:
        raise MiddlewareError(
            f"AST FIREWALL CHẶN: Phải truy vấn ít nhất 1 trong {len(visible)} bảng ảo được cấp quyền.",
            stage="STEP_2_AST_FIREWALL",
            http_status=400,
        )
    checks.append({
        "rule": "VIRTUAL_TABLE_ALLOWLIST",
        "status": "PASS",
        "detail": f"Bảng ảo hợp lệ: {', '.join(virtual_tables_used)}",
    })

    # Check 9: Semantic Registry Column Whitelist & Forbidden Hidden PII Trap Guard!
    defined_aliases: set[str] = set()
    for alias_node in ast.find_all(exp.Alias):
        if alias_node.alias:
            defined_aliases.add(alias_node.alias.lower())

    union_allowed_for_query: set[str] = set()
    for vt in virtual_tables_used:
        union_allowed_for_query.update(ALLOWED_COLUMNS_BY_VTABLE[vt])

    lambda_params: set[str] = set()
    for lam in ast.find_all(exp.Lambda):
        for expr in lam.expressions:
            lambda_params.add(expr.name.lower())
        if lam.this and isinstance(lam.this, exp.Identifier):
            lambda_params.add(lam.this.name.lower())

    subquery_aliases: set[str] = {sq.alias.lower() for sq in ast.find_all(exp.Subquery) if sq.alias}
    derived_scope_names = cte_names | subquery_aliases

    for col in ast.find_all(exp.Column):
        cname = (col.name or "").lower()
        tqual = (col.table or "").lower()
        if not cname or cname == "*" or isinstance(col.this, exp.Star) or cname in lambda_params:
            continue
        if cname in FORBIDDEN_HIDDEN_COLUMNS:
            raise MiddlewareError(
                f"AST COLUMN FIREWALL CHẶN: Cột nhạy cảm / PII ẩn `{cname}` bị khóa cứng bởi `semantic_registry.yaml` "
                f"(kể cả nếu cột đó còn sót ở tầng DB vật lý `ai_core`, AI cũng bị cấm đọc 100%)!",
                stage="STEP_2_AST_COLUMN_WHITELIST",
                http_status=403,
                details={"rule": "FORBIDDEN_PII_COLUMN", "column": cname},
            )
        if tqual and tqual in alias_to_vtable:
            target_vt = alias_to_vtable[tqual]
            if cname not in ALLOWED_COLUMNS_BY_VTABLE[target_vt]:
                valid_cols = ", ".join(VIRTUAL_TABLES[target_vt]["columns"].keys())
                raise MiddlewareError(
                    f"SAI TÊN CỘT SCHEMA: Cột `{tqual}.{cname}` không tồn tại trên bảng ảo `{target_vt}`. "
                    f"Các cột hợp lệ của `{target_vt}` là: ({valid_cols}). Hãy sửa lại câu SQL!",
                    stage="STEP_2_AST_COLUMN_WHITELIST",
                    http_status=400,
                    details={"rule": "COLUMN_WHITELIST", "table": target_vt, "invalid_column": cname},
                )
        elif tqual and tqual in derived_scope_names:
            if cname not in defined_aliases and cname not in union_allowed_for_query:
                valid_cols = ", ".join(sorted(union_allowed_for_query))
                raise MiddlewareError(
                    f"SAI TÊN CỘT CTE/SUBQUERY: Cột `{tqual}.{cname}` không khớp cột hợp lệ hoặc alias đã định nghĩa. "
                    f"Cột hợp lệ: ({valid_cols}).",
                    stage="STEP_2_AST_COLUMN_WHITELIST",
                    http_status=400,
                    details={"rule": "COLUMN_WHITELIST_CTE", "invalid_column": f"{tqual}.{cname}"},
                )
        elif not tqual and cname not in defined_aliases:
            if cname not in union_allowed_for_query:
                valid_cols = ", ".join(sorted(union_allowed_for_query))
                raise MiddlewareError(
                    f"SAI TÊN CỘT SCHEMA: Cột `{cname}` không tồn tại trong `semantic_registry.yaml` cho {', '.join(virtual_tables_used)}. "
                    f"Cột hợp lệ: ({valid_cols}).",
                    stage="STEP_2_AST_COLUMN_WHITELIST",
                    http_status=400,
                    details={"rule": "COLUMN_WHITELIST", "invalid_column": cname},
                )

    check_names(ast)
    checks.append({"rule": "STUDENT_NAME_STAYS_WHOLE", "status": "PASS", "detail": "Tên học sinh giữ nguyên cột"})

    dialect_fixes = _normalize_clickhouse_dialect_quirks(ast)
    if dialect_fixes:
        checks.append({
            "rule": "CLICKHOUSE_DIALECT_AUTO_NORMALIZER",
            "status": "PASS",
            "detail": f"Tự động chuẩn hóa kiểu/alias ClickHouse: {', '.join(dialect_fixes)}",
        })

    checks.append({
        "rule": "SEMANTIC_REGISTRY_COLUMN_WHITELIST",
        "status": "PASS",
        "detail": "100% cột khớp `semantic_registry.yaml` (0% cột PII ẩn)",
    })

    # Check 10: Clamp LIMIT <= 200
    limit_clamped = False
    limit_applied = MAX_LIMIT_ROWS
    limit_expr = ast.args.get("limit")
    if limit_expr is None:
        ast.set("limit", exp.Limit(expression=exp.Literal.number(MAX_LIMIT_ROWS)))
    else:
        lit = limit_expr.expression
        if isinstance(lit, exp.Literal) and lit.is_int:
            val = int(lit.this)
            if val > MAX_LIMIT_ROWS or val <= 0:
                ast.set("limit", exp.Limit(expression=exp.Literal.number(MAX_LIMIT_ROWS)))
                limit_clamped = True
            else:
                limit_applied = val
        else:
            ast.set("limit", exp.Limit(expression=exp.Literal.number(MAX_LIMIT_ROWS)))
            limit_clamped = True

    checks.append({
        "rule": "MAX_LIMIT_200",
        "status": "PASS",
        "detail": f"LIMIT {limit_applied}" + (" (đã ép từ ngưỡng >200)" if limit_clamped else " (<= 200 dòng)"),
    })

    transpiled_ch_sql = ast.sql(dialect="clickhouse", pretty=True)
    node_types = sorted({type(n).__name__ for n in ast.walk()})
    duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    return FirewallResult(
        raw_sql=raw_sql,
        ast=ast,
        transpiled_clickhouse_sql=transpiled_ch_sql,
        cte_names=sorted(cte_names),
        virtual_tables_used=virtual_tables_used,
        limit_applied=limit_applied,
        limit_clamped=limit_clamped,
        definitions_used=definitions_used,
        checks_passed=checks,
        ast_node_types=node_types,
        duration_ms=duration_ms,
    )
