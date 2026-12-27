"""
Middleware Step 3 — Coarsest-Ancestor & Atomic Scope Intersector + ClickHouse 25.8 View Rewriter:
  1. Verifies caller holds valid grants in `ImmutableExecutionScope` for EVERY virtual table in the AST.
  2. Intersects authorized `school_ids` across multi-table JOINs (and extracts explicit `school_id` filters
     for Partition Pruning, while keeping 0% thousand-ID `p_class_ids` expansion!).
  3. Logs Cross-Domain Class/Pair Scope Intersection diagnostics (e.g. GVCN `{2G, 5A}` ∩ Overall `{2B, 2G, 5A}` = `{2G, 5A}`).
  4. Extracts per-SELECT `term_id` predicates so `HK1` CTE gets `p_term_ids=[1]` and `HK2` CTE gets `[2]`
     for 100% Partition Pruning inside ClickHouse `SQL SECURITY DEFINER` Views!
  5. Rewrites every non-CTE `exp.Table` into `ai_mcp.v_*(p_school_ids=..., p_year_id=..., p_term_ids=...)`.
"""

from __future__ import annotations

import copy
import time
from dataclasses import dataclass, field
from typing import Any

from sqlglot import exp

from backend.mcp_middleware.ast_firewall import FirewallResult
from backend.mcp_middleware.auth_header import ImmutableExecutionScope, MiddlewareError
from backend.mcp_middleware.registry import (
    TERM_SCOPED_VIEWS,
    VIRTUAL_TABLES,
    VIRTUAL_TABLE_TO_DOMAINS,
    VIRTUAL_TABLE_TO_VIEW,
)


@dataclass
class RewriteResult:
    compiled_sql_clickhouse: str
    bound_params: dict[str, Any]
    scope_notice: str
    scope_intersection_log: dict[str, Any]
    unauthorized_classes_requested: list[str] = field(default_factory=list)
    acl_filtered_predicates: list[str] = field(default_factory=list)
    rewrite_entries: list[dict[str, Any]] = field(default_factory=list)
    join_probes: list[str] = field(default_factory=list)
    duration_ms: float = 0.0

    @property
    def compiled_sql_duckdb(self) -> str:
        return self.compiled_sql_clickhouse

    def to_trace_dict(self, include_internal_sql: bool = True) -> dict[str, Any]:
        if not include_internal_sql:
            return {
                "compiled_sql_clickhouse": "[HIDDEN_IN_PROD_WITHOUT_AI_DEBUG_INSPECTOR]",
                "bound_params": {"redacted": True},
                "scope_notice": self.scope_notice,
                "acl_filtered_predicates": self.acl_filtered_predicates,
                "duration_ms": self.duration_ms,
            }
        return {
            "compiled_sql_clickhouse": self.compiled_sql_clickhouse,
            "bound_params": self.bound_params,
            "scope_notice": self.scope_notice,
            "scope_intersection_log": self.scope_intersection_log,
            "unauthorized_classes_requested": self.unauthorized_classes_requested,
            "acl_filtered_predicates": self.acl_filtered_predicates,
            "rewrite_entries": self.rewrite_entries,
            "duration_ms": self.duration_ms,
        }


def _extract_int_column_values(where_node: exp.Expression | None, col_name: str, valid_set: set[int] | None = None) -> list[int]:
    if where_node is None:
        return []
    found: set[int] = set()
    for eq in where_node.find_all(exp.EQ):
        left, right = eq.this, eq.expression
        if isinstance(left, exp.Column) and left.name.lower() == col_name and isinstance(right, exp.Literal) and right.is_int:
            val = int(right.this)
            if valid_set is None or val in valid_set:
                found.add(val)
        elif isinstance(right, exp.Column) and right.name.lower() == col_name and isinstance(left, exp.Literal) and left.is_int:
            val = int(left.this)
            if valid_set is None or val in valid_set:
                found.add(val)
    for in_expr in where_node.find_all(exp.In):
        if isinstance(in_expr.this, exp.Column) and in_expr.this.name.lower() == col_name:
            for item in in_expr.expressions:
                if isinstance(item, exp.Literal) and item.is_int:
                    val = int(item.this)
                    if valid_set is None or val in valid_set:
                        found.add(val)
    return sorted(found)


def _extract_str_column_values(ast_node: exp.Expression | None, col_name: str) -> set[str]:
    if ast_node is None:
        return set()
    vals: set[str] = set()
    for eq in ast_node.find_all(exp.EQ):
        left, right = eq.this, eq.expression
        if isinstance(left, exp.Column) and left.name.lower() == col_name and isinstance(right, exp.Literal):
            vals.add(str(right.this).strip())
        elif isinstance(right, exp.Column) and right.name.lower() == col_name and isinstance(left, exp.Literal):
            vals.add(str(left.this).strip())
    for in_expr in ast_node.find_all(exp.In):
        if isinstance(in_expr.this, exp.Column) and in_expr.this.name.lower() == col_name:
            for item in in_expr.expressions:
                if isinstance(item, exp.Literal):
                    vals.add(str(item.this).strip())
    return vals


def _grade_to_edu_level(gnum: int) -> str:
    if -2 <= gnum <= 0:
        return "MN"
    if 1 <= gnum <= 5:
        return "TH"
    if 6 <= gnum <= 9:
        return "THCS"
    if 10 <= gnum <= 12:
        return "THPT"
    if 13 <= gnum <= 18:
        return "DH"
    if 19 <= gnum <= 24:
        return "SDH"
    return ""


def _compute_acl_filtered_predicates(ast, virtual_tables_used, scope, intersected_schools):
    """Diagnose each UNION arm independently. Enforcement stays in the scoped views."""
    if not isinstance(ast, exp.Union):
        return _branch_acl(ast, virtual_tables_used, scope, intersected_schools)

    notes, excluded = [], set()
    for arm in (ast.this, ast.expression):
        branch = arm.unnest()
        tables = {t.name.lower() for t in branch.find_all(exp.Table)}
        used = [name for name in virtual_tables_used if name in tables]
        branch_notes, classes = _compute_acl_filtered_predicates(
            branch, used, scope, intersected_schools,
        )
        notes.extend(branch_notes)
        excluded.update(classes)
    return list(dict.fromkeys(notes)), sorted(excluded)


def _branch_acl(
    ast: exp.Expression,
    virtual_tables_used: list[str],
    scope: ImmutableExecutionScope,
    intersected_schools: list[int],
) -> tuple[list[str], list[str]]:
    """
    v6.0 Zero-Leak Scope Shadow Metadata:
    Deterministically compares explicit SQL predicates against `ImmutableExecutionScope` in RAM (0 DB queries)
    so LLM & UI distinguish '0 rows in DB inside scope' vs '0 rows due to ACL scope exclusion'.
    """
    acl_notes: list[str] = []
    unauthorized_classes: set[str] = set()

    virtual_tables_used = [vt for vt in virtual_tables_used if VIRTUAL_TABLES[vt]["context"] == "school"]
    if not virtual_tables_used:
        return acl_notes, []
    req_schools = _extract_int_column_values(ast, "school_id", None)
    denied_schools = [s for s in req_schools if s not in intersected_schools]
    if denied_schools:
        acl_notes.append(
            f"school_id={denied_schools} bị lọc bởi ACL (chỉ có quyền cơ sở {intersected_schools})"
        )

    req_levels = {x.upper() for x in _extract_str_column_values(ast, "edu_level_code")}
    req_grades = _extract_int_column_values(ast, "grade_level_num", None)
    req_progs = _extract_int_column_values(ast, "program_id", None)
    req_cids = _extract_int_column_values(ast, "classroom_id", None)
    req_cnames = _extract_str_column_values(ast, "classroom_name")
    req_sub_ids = _extract_int_column_values(ast, "subject_id", None)
    req_sub_names = _extract_str_column_values(ast, "subject_name")

    for vt in virtual_tables_used:
        doms = set(VIRTUAL_TABLE_TO_DOMAINS.get(vt, []))
        vt_grants = list(scope.grants) if "__any__" in doms else [g for g in scope.grants if g.domain in doms]
        if not vt_grants:
            continue
        if any(g.grant_level in ("GROUP", "SCHOOL") for g in vt_grants):
            continue

        # 1. EDU_LEVEL-only grants (e.g. Academic Staff `gvu_thuha`: THCS + THPT only)
        if all(g.grant_level == "EDU_LEVEL" for g in vt_grants):
            allowed_lvls = sorted({g.edu_level_code for g in vt_grants if g.edu_level_code})
            denied_lvls = sorted(lvl for lvl in req_levels if lvl and lvl not in allowed_lvls)
            if denied_lvls:
                acl_notes.append(
                    f"{vt}: edu_level_code={denied_lvls} ngoài phạm vi cấp học được cấp ({allowed_lvls})"
                )
            denied_grades = [gn for gn in req_grades if _grade_to_edu_level(gn) and _grade_to_edu_level(gn) not in allowed_lvls]
            if denied_grades:
                acl_notes.append(
                    f"{vt}: grade_level_num={denied_grades} thuộc cấp ngoài phân quyền (chỉ được xem cấp {allowed_lvls})"
                )

        # 2. PROGRAM-only grants (e.g. Bilingual Coordinator `dp_songngu`: program_id=3 only)
        if all(g.grant_level == "PROGRAM" for g in vt_grants):
            allowed_progs = sorted({g.program_id for g in vt_grants if g.program_id > 0})
            denied_progs = [p for p in req_progs if p not in allowed_progs]
            if denied_progs:
                acl_notes.append(
                    f"{vt}: program_id={denied_progs} ngoài hệ đào tạo được phân quyền ({allowed_progs})"
                )

        # 3. Atomic CLASS / MOVING grants (per-virtual-table homeroom & compound (class, subject) check!)
        if all(g.grant_level in ("CLASS", "MOVING") for g in vt_grants):
            allowed_cnames = {g.classroom_name for g in vt_grants if g.classroom_name}
            allowed_cids = {g.classroom_id for g in vt_grants if g.classroom_id > 0}
            for cname in sorted(req_cnames):
                if cname not in allowed_cnames:
                    unauthorized_classes.add(cname)
                    acl_notes.append(
                        f"{vt}: classroom_name='{cname}' ngoài quyền trên bảng `{vt}` (phạm vi hợp lệ: {sorted(allowed_cnames)})"
                    )
                elif req_sub_ids or req_sub_names:
                    c_grants = [g for g in vt_grants if g.classroom_name == cname]
                    has_all_subj = any(g.subject_id == 0 or g.domain == "diem_hs_kqht" for g in c_grants)
                    if not has_all_subj:
                        c_sub_ids = {g.subject_id for g in c_grants if g.subject_id > 0}
                        c_sub_names = {g.subject_name.lower() for g in c_grants if g.subject_name}
                        bad_sids = [sid for sid in req_sub_ids if sid not in c_sub_ids]
                        bad_snames = [
                            sn for sn in sorted(req_sub_names)
                            if not any(sn.lower() in aname or aname in sn.lower() for aname in c_sub_names)
                        ]
                        if bad_sids or bad_snames:
                            allowed_sub_lbls = sorted({g.subject_name for g in c_grants if g.subject_name})
                            acl_notes.append(
                                f"{vt}: lớp '{cname}' + môn {bad_snames or bad_sids} bị lọc bởi ACL (ở lớp '{cname}' chỉ phụ trách {allowed_sub_lbls})"
                            )
            for cid in req_cids:
                if cid not in allowed_cids:
                    acl_notes.append(
                        f"{vt}: classroom_id={cid} ngoài quyền trên bảng `{vt}` (classroom_id hợp lệ: {sorted(allowed_cids)})"
                    )
                elif req_sub_ids or req_sub_names:
                    c_grants = [g for g in vt_grants if g.classroom_id == cid]
                    has_all_subj = any(g.subject_id == 0 or g.domain == "diem_hs_kqht" for g in c_grants)
                    if not has_all_subj:
                        c_sub_ids = {g.subject_id for g in c_grants if g.subject_id > 0}
                        c_sub_names = {g.subject_name.lower() for g in c_grants if g.subject_name}
                        bad_sids = [sid for sid in req_sub_ids if sid not in c_sub_ids]
                        bad_snames = [
                            sn for sn in sorted(req_sub_names)
                            if not any(sn.lower() in aname or aname in sn.lower() for aname in c_sub_names)
                        ]
                        if bad_sids or bad_snames:
                            allowed_sub_lbls = sorted({f"{g.subject_id}:{g.subject_name}" for g in c_grants if g.subject_id > 0})
                            acl_notes.append(
                                f"{vt}: classroom_id={cid} + môn {bad_snames or bad_sids} bị lọc bởi ACL (ở lớp này chỉ phụ trách {allowed_sub_lbls})"
                            )

    return list(dict.fromkeys(acl_notes)), sorted(unauthorized_classes)


def _extract_target_years(
    where_node: exp.Expression | None,
    fallback_ast: exp.Expression | None,
    default_year: int,
) -> list[int]:
    """
    Multi-year partition pruning (`p_year_ids: Array(UInt32)`):
    Extracts explicit `school_year_id` (EQ / IN / BETWEEN) or `school_year_label` ('2024-2025' -> 2025)
    predicates from the enclosing SELECT (falling back to the outer AST for CTEs).
    Defaults to `[default_year]` (current school year 2026) when unspecified!
    """
    import re

    def _scan(node: exp.Expression | None) -> list[int]:
        if node is None:
            return []
        yrs: set[int] = set(_extract_int_column_values(node, "school_year_id", set(range(2020, 2036))))
        for btw in node.find_all(exp.Between):
            if isinstance(btw.this, exp.Column) and btw.this.name.lower() == "school_year_id":
                lo, hi = btw.args.get("low"), btw.args.get("high")
                if isinstance(lo, exp.Literal) and lo.is_int and isinstance(hi, exp.Literal) and hi.is_int:
                    for y in range(max(2020, int(lo.this)), min(2036, int(hi.this) + 1)):
                        yrs.add(y)
        for lbl in _extract_str_column_values(node, "school_year_label"):
            m = re.search(r"20\d{2}\s*[-–/]\s*(20\d{2})", lbl)
            if m:
                yrs.add(int(m.group(1)))
            else:
                m2 = re.search(r"(20\d{2})", lbl)
                if m2:
                    yrs.add(int(m2.group(1)))
        for like_expr in node.find_all((exp.Like, exp.ILike)):
            if isinstance(like_expr.this, exp.Column) and like_expr.this.name.lower() == "school_year_label" and isinstance(like_expr.expression, exp.Literal):
                m = re.search(r"20\d{2}\s*[-–/]\s*(20\d{2})", str(like_expr.expression.this))
                if m:
                    yrs.add(int(m.group(1)))
        return sorted(yrs)

    local_years = _scan(where_node)
    if local_years:
        return local_years
    global_years = _scan(fallback_ast)
    if global_years:
        return global_years
    return [int(default_year)]


def _enclosing_select(node: exp.Expression) -> exp.Select | None:
    cur = node.parent
    while cur is not None:
        if isinstance(cur, exp.Select):
            return cur
        cur = cur.parent
    return None


def intersect_and_rewrite_ast(
    fw: FirewallResult,
    scope: ImmutableExecutionScope,
) -> RewriteResult:
    """Step 3: Verify Domain/Table Grants, Compute Scope Intersection Diagnostics & Rewrite AST to ClickHouse Views."""
    t0 = time.perf_counter()

    per_vtable_schools: dict[str, set[int]] = {}
    per_vtable_desc: dict[str, str] = {}

    for vt in fw.virtual_tables_used:
        sids = set(scope.allowed_school_ids_for_vtable(vt))
        if not sids:
            avail_domains = sorted({g.domain for g in scope.grants})
            allowed_vtables = [t for t in VIRTUAL_TABLES if scope.allowed_school_ids_for_vtable(t)]
            raise MiddlewareError(
                f"BƯỚC 3 CHẶN VƯỢT QUYỀN DOMAIN: Tài khoản `{scope.username}` ({scope.role_code}) "
                f"KHÔNG có quyền truy cập bảng ảo `{vt}`! "
                f"Các bảng ảo được phép đọc: {', '.join(allowed_vtables)}.",
                stage="STEP_3_SCOPE_REWRITE",
                http_status=403,
                details={
                    "denied_virtual_table": vt,
                    "user_domains": avail_domains,
                    "allowed_virtual_tables": allowed_vtables,
                    "recovery_hint": (
                        "Hãy chuyển sang truy vấn bảng hợp lệ trong `allowed_virtual_tables` "
                        "(có thể tự GROUP BY / countIf từ bảng chi tiết nếu không có bảng tổng hợp sẵn)."
                    ),
                },
            )
        per_vtable_schools[vt] = sids
        per_vtable_desc[vt] = scope.describe_vtable_scope(vt)

    intersected_schools = sorted(set.intersection(*(per_vtable_schools[vt] for vt in fw.virtual_tables_used)))
    if not intersected_schools:
        raise MiddlewareError(
            "BƯỚC 3 CHẶN GIAO QUYỀN RỖNG: Các bảng ảo trong câu JOIN không có chung cơ sở trường hợp lệ.",
            stage="STEP_3_SCOPE_REWRITE",
            http_status=403,
        )

    # Diagnostic notice for dual-role CLASS teachers joining across broader & narrower tables
    scope_notice_parts: list[str] = []
    if len(fw.virtual_tables_used) >= 2 and fw.ast.find(exp.Join):
        unique_descs = list(dict.fromkeys(per_vtable_desc[vt] for vt in fw.virtual_tables_used))
        if len(unique_descs) >= 2:
            joined_desc = " ∩ ".join(f"{vt}[{per_vtable_desc[vt]}]" for vt in fw.virtual_tables_used)
            scope_notice_parts.append(f"Giao quyền liên bảng tự động tại nhân ClickHouse: {joined_desc}")

    # v6.0 Zero-Leak Scope Shadow Metadata (`acl_filtered_predicates`):
    acl_filtered_predicates, unauthorized_requested = _compute_acl_filtered_predicates(
        fw.ast,
        fw.virtual_tables_used,
        scope,
        intersected_schools,
    )
    if acl_filtered_predicates:
        scope_notice_parts.append(
            "ACL Shadow Metadata (đã khóa bởi ClickHouse SQL SECURITY DEFINER View): "
            + "; ".join(acl_filtered_predicates)
        )

    scope_notice = " | ".join(scope_notice_parts)

    # Clone AST & Rewrite EVERY non-CTE Virtual Table into `ai_mcp.v_*(...)`
    ch_ast = copy.deepcopy(fw.ast)
    cte_set = set(fw.cte_names)

    bound_params: dict[str, Any] = {}
    rewrite_entries: list[dict[str, Any]] = []
    ch_tables = [t for t in ch_ast.find_all(exp.Table) if (t.name or "").lower() not in cte_set]

    for idx, ch_tbl in enumerate(ch_tables):
        vname = (ch_tbl.name or "").lower()
        view_name = VIRTUAL_TABLE_TO_VIEW[vname]
        parent_select = _enclosing_select(ch_tbl)
        where_node = parent_select.args.get("where") if parent_select is not None else None

        if VIRTUAL_TABLES[vname]["context"] == "school":
            bound_params["ctx_year"] = int(scope.school_year_id)
            # Partition pruning on term_id, school_id & multi-year school_year_id inside the View!
            explicit_terms = _extract_int_column_values(where_node, "term_id", {1, 2})
            term_ids = explicit_terms if explicit_terms else [1, 2]

            explicit_schools = _extract_int_column_values(where_node, "school_id", set(intersected_schools))
            table_schools = explicit_schools if explicit_schools else intersected_schools

            table_years = _extract_target_years(where_node, fw.ast, int(scope.school_year_id))

            s_param = f"t{idx}_schools"
            y_param = f"t{idx}_years"
            bound_params[s_param] = [int(s) for s in table_schools]
            bound_params[y_param] = [int(y) for y in table_years]

            ch_args: list[exp.Expression] = [
                exp.EQ(this=exp.Var(this="p_school_ids"), expression=exp.Var(this=f"{{{s_param}:Array(UInt32)}}")),
                exp.EQ(this=exp.Var(this="p_auth_year_id"), expression=exp.Var(this="{ctx_year:UInt32}")),
                exp.EQ(this=exp.Var(this="p_year_ids"), expression=exp.Var(this=f"{{{y_param}:Array(UInt32)}}")),
            ]

            if view_name in TERM_SCOPED_VIEWS:
                t_param = f"t{idx}_terms"
                bound_params[t_param] = [int(t) for t in term_ids]
                ch_args.append(
                    exp.EQ(this=exp.Var(this="p_term_ids"), expression=exp.Var(this=f"{{{t_param}:Array(UInt8)}}"))
                )

            injected = {
                "injected_school_ids": table_schools,
                "injected_year_ids": table_years,
                "injected_term_ids": term_ids if view_name in TERM_SCOPED_VIEWS else None,
            }
        else:
            # Tenant views must enforce the same ClickHouse RLS and tenant intersection.
            # Only trusted view parameters are emitted, never a direct table reference.
            tenant_param = f"t{idx}_tenants"
            bound_params[tenant_param] = intersected_schools
            ch_args = [
                exp.EQ(this=exp.Var(this="p_tenant_ids"), expression=exp.Var(this=f"{{{tenant_param}:Array(UInt32)}}")),
            ]
            injected = {"injected_tenant_ids": intersected_schools}

        ch_alias = ch_tbl.args.get("alias")
        ch_replacement = exp.Table(
            this=exp.Anonymous(this=view_name, expressions=ch_args),
            db=exp.Identifier(this="ai_mcp"),
            alias=ch_alias,
        )
        ch_tbl.replace(ch_replacement)

        rewrite_entries.append({
            "slot": f"t{idx}",
            "virtual_table": vname,
            "target_view": f"ai_mcp.{view_name}",
            "alias": ch_alias.name if ch_alias else None,
            "injected_uid_keys": list(scope.uid_keys),
            **injected,
            "grant_pushdown": per_vtable_desc[vname],
            "required_domains": VIRTUAL_TABLE_TO_DOMAINS.get(vname, []),
        })

    from .join_checks import join_checks
    compiled_sql_clickhouse = ch_ast.sql(dialect="clickhouse", pretty=True)
    duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    scope_intersection_log = {
        "tables_checked": fw.virtual_tables_used,
        "per_table_effective_scopes": per_vtable_desc,
        "authorized_school_ids": intersected_schools,
        "coarsest_grant_levels": sorted({g.grant_level for g in scope.grants}),
        "zero_class_id_array_expansion": True,
        "unauthorized_classes_requested": unauthorized_requested,
        "acl_filtered_predicates": acl_filtered_predicates,
    }

    return RewriteResult(
        compiled_sql_clickhouse=compiled_sql_clickhouse,
        bound_params=bound_params,
        scope_notice=scope_notice,
        scope_intersection_log=scope_intersection_log,
        unauthorized_classes_requested=unauthorized_requested,
        acl_filtered_predicates=acl_filtered_predicates,
        rewrite_entries=rewrite_entries,
        join_probes=list(join_checks(ch_ast)), 
        duration_ms=duration_ms,
    )
