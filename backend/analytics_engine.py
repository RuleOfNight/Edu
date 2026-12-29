"""ClickHouse owner for setup, ETL and diagnostics, auth reader and per-scope RLS clients."""
from __future__ import annotations

import hashlib
import threading
import time
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import clickhouse_connect

from backend import rls
from backend.school_permissions import SchoolPermissions
from backend.config import (
    BASE_DIR,
    CLICKHOUSE_AUTH_READER_PASSWORD,
    CLICKHOUSE_AUTH_READER_USER,
    CLICKHOUSE_HOST,
    CLICKHOUSE_OWNER_PASSWORD,
    CLICKHOUSE_OWNER_USER,
    CLICKHOUSE_PORT,
    CLICKHOUSE_QUERY_RUNNER_PASSWORD,
    CLICKHOUSE_QUERY_RUNNER_USER,
)


class AccessDeniedError(PermissionError):
    """Raised when ClickHouse rejects unauthorized schema/view access (Code 497 ACCESS_DENIED)."""


AI_CORE_TABLES = [
    "permission",
    "dim_org_entities",
    "dim_students",
    "fact_academic_scores",
    "fact_program_rubrics",
    "score_entry_progress",
    "weekly_notes",
    "homeroom_reviews",
    "agg_hierarchy_rollup",
    "agg_hierarchy_rollup_rt",
    "rag_parent_sections",
    "rag_child_chunks",
    "audit_logs",
]

AI_MCP_ANALYTICAL_VIEWS = [
    "v_subject_scores",
    "v_student_all_subjects",
    "v_program_rubrics",
    "v_score_progress",
    "v_weekly_remarks",
    "v_homeroom_eval",
    "v_hierarchy_rollup",
    "v_org_hierarchy",
]

AI_MCP_SYSTEM_VIEWS = [
    "v_auth_permission",
    "v_auth_org_summary",
    "v_fast_entity_lookup",
    "v_fast_catalog_lookup",
    "v_search_catalog_simd",
    "v_search_students_simd",
    "v_rag_hybrid_search",
]

AI_MCP_VIEWS = AI_MCP_ANALYTICAL_VIEWS + ["v_rag_hybrid_search", "v_fast_entity_lookup", "v_fast_catalog_lookup", "v_search_students_simd", "v_search_catalog_simd"]

INIT_SQL_PATH = BASE_DIR / "clickhouse" / "init_clickhouse.sql"


def _serialize_val(v: Any) -> Any:
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return round(float(v), 5)
    if isinstance(v, float):
        return round(v, 5)
    if isinstance(v, (list, tuple)):
        return [_serialize_val(x) for x in v]
    return v


def _render_init_sql() -> str:
    if not CLICKHOUSE_OWNER_PASSWORD.strip():
        raise RuntimeError("Set CLICKHOUSE_OWNER_PASSWORD before initializing ClickHouse.")
    sql = INIT_SQL_PATH.read_text(encoding="utf-8")
    for role, password in (
        ("AUTH_READER", CLICKHOUSE_AUTH_READER_PASSWORD),
        ("QUERY_RUNNER", CLICKHOUSE_QUERY_RUNNER_PASSWORD),
    ):
        if not password.strip():
            raise RuntimeError(f"Set CLICKHOUSE_{role}_PASSWORD before initializing ClickHouse.")
        marker = f"__MCP_{role}_SHA256__"
        if sql.count(marker) != 1:
            raise RuntimeError(f"Expected one {marker} in the ClickHouse initialization script.")
        sql = sql.replace(marker, hashlib.sha256(password.encode("utf-8")).hexdigest())
    return sql


def _split_sql_statements(sql_text: str) -> list[str]:
    stmts: list[str] = []
    cur_lines: list[str] = []
    for line in sql_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("--"):
            continue
        cur_lines.append(line)
        if stripped.endswith(";"):
            stmt = "\n".join(cur_lines).strip().rstrip(";").strip()
            if stmt:
                stmts.append(stmt)
            cur_lines = []
    tail = "\n".join(cur_lines).strip().rstrip(";").strip()
    if tail:
        stmts.append(tail)
    return stmts


class ClickHouseAllInEngine:
    """Thread-safe Real ClickHouse 25.8+ 3-Principal Engine."""

    def __init__(self) -> None:
        self._tls = threading.local()
        self._init_lock = threading.Lock()
        self._initialized = False
        self._principals: set[str] = set()
        self._permissions = SchoolPermissions()
        self.server_version: str = ""
        self.last_sync_at: str | None = None
        self.last_sync_summary: dict[str, Any] | None = None

    def _get_client(self, role: str):
        cache: dict[str, Any] = getattr(self._tls, "clients", None)
        if cache is None:
            cache = {}
            self._tls.clients = cache
        if role in cache:
            return cache[role]

        if role == "owner":
            user, pw = CLICKHOUSE_OWNER_USER, CLICKHOUSE_OWNER_PASSWORD
        elif role == "auth_reader":
            user, pw = CLICKHOUSE_AUTH_READER_USER, CLICKHOUSE_AUTH_READER_PASSWORD
        elif role == "query_runner":
            user, pw = CLICKHOUSE_QUERY_RUNNER_USER, CLICKHOUSE_QUERY_RUNNER_PASSWORD
        elif role.startswith("mcp_q_"):
            user, pw = role, rls.password(role)
        else:
            raise ValueError(f"Unknown ClickHouse principal role: {role}")

        client = clickhouse_connect.get_client(
            host=CLICKHOUSE_HOST,
            port=CLICKHOUSE_PORT,
            username=user,
            password=pw,
            autogenerate_session_id=False,
            connect_timeout=5,
            send_receive_timeout=15,
        )
        cache[role] = client
        return client

    def ensure_initialized(self) -> None:
        if self._initialized:
            return
        with self._init_lock:
            if self._initialized:
                return
            ddl_text = _render_init_sql()
            owner = self._get_client("owner")
            self.server_version = str(owner.command("SELECT version()")).strip()
            for stmt in _split_sql_statements(ddl_text):
                owner.command(stmt)
            rls.provision(owner, 'mcp_q_metadata')
            from backend.mcp_middleware.registry import refresh_live_schema_from_clickhouse
            refresh_live_schema_from_clickhouse(self)
            self._initialized = True

    def get_engine_info(self) -> dict[str, Any]:
        self.ensure_initialized()
        return {
            "engine_mode": f"ClickHouse {self.server_version} (Real Docker All-in-ClickHouse v5)",
            "clickhouse_version": self.server_version,
            "host": f"{CLICKHOUSE_HOST}:{CLICKHOUSE_PORT}",
            "principals": {
                "etl_owner": CLICKHOUSE_OWNER_USER,
                "auth_scope_reader": f"{CLICKHOUSE_AUTH_READER_USER} (readonly=1, v_auth_* + IAM projection)",
                "mcp_query_runner": "mcp_q_* (mcp_query_views, readonly=1, 5s, 256MB)",
            },
            "last_sync_at": self.last_sync_at,
        }

    def is_populated(self) -> bool:
        self.ensure_initialized()
        owner = self._get_client("owner")
        cnt = int(owner.command("SELECT count() FROM ai_core.fact_academic_scores"))
        return cnt > 0

    def _run_select(self, role: str, sql: str, parameters: dict[str, Any] | None = None) -> dict[str, Any]:
        self.ensure_initialized()
        client = self._get_client(role)
        t0 = time.perf_counter()
        try:
            res = client.query(sql, parameters=parameters or {})
        except Exception as exc:
            msg = str(exc)
            if "ACCESS_DENIED" in msg or "Not enough privileges" in msg or "code: 497" in msg.lower():
                raise AccessDeniedError(msg) from exc
            raise
        cols = list(res.column_names)
        rows = [
            {cols[i]: _serialize_val(row[i]) for i in range(len(cols))}
            for row in res.result_rows
        ]
        return {
            "columns": cols,
            "rows": rows,
            "row_count": len(rows),
            "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "db_user": {"owner": CLICKHOUSE_OWNER_USER, "auth_reader": CLICKHOUSE_AUTH_READER_USER, "query_runner": CLICKHOUSE_QUERY_RUNNER_USER}.get(role, role),
            "engine_mode": f"ClickHouse {self.server_version}",
        }

    # ------------------------------------------------------------------
    # Principal 1: `mcp_auth_reader` (ONLY used by `auth_header.py`!)
    # ------------------------------------------------------------------
    def authorization_version(self, *, force=False):
        self.ensure_initialized()
        return self._permissions.refresh(self, force=force)

    def fetch_school_accounts(self):
        # The verified IAM snapshot also produced the grants for this exact revision.
        return self._permissions.account_rows()

    def ensure_principal(self, user):
        with self._init_lock:
            if user not in self._principals:
                rls.provision(self._get_client('owner'), user)
                self._principals.add(user)
        # A cached answer must not survive removal of the user or its view-only role.
        valid = self._get_client(user).query("""
            SELECT currentUser() = {user:String} AND enabledRoles() = ['mcp_query_views']
        """, parameters={'user': user}).result_rows
        if not valid or not valid[0][0]:
            raise AccessDeniedError('Invalid ClickHouse principal')

    def fetch_permissions(self, subject, year, keys):
        return self._run_select("auth_reader", """
            SELECT * EXCEPT(sso_subject, school_year_id, is_active)
            FROM ai_mcp.v_auth_permission(p_subject={sub:String},p_year_id={year:UInt32},p_keys={keys:Array(String)})
            ORDER BY ALL
        """, {"sub":subject, "year":year, "keys":list(keys)})["rows"]

    def fetch_auth_org_summary(self, school_ids: list[int], scope) -> list[dict[str, Any]]:
        # get_my_scope must count the same classes as the scoped headcount tool.
        if not school_ids:
            return []
        return self.execute_as_query_runner("""
            SELECT school_id, school_name, edu_level_code, grade_level_num, count() AS classroom_count
            FROM ai_mcp.v_org_hierarchy(p_school_ids={schools:Array(UInt32)},
                p_auth_year_id={year:UInt32}, p_year_ids={years:Array(UInt32)})
            GROUP BY ALL ORDER BY ALL
        """, {"schools": school_ids, "year": scope.school_year_id, "years": [scope.school_year_id]},
            scope=scope)["rows"]

    # ------------------------------------------------------------------
    # Per-scope principals have SELECT on the approved views only.
    # ------------------------------------------------------------------
    def execute_as_query_runner(self, sql, parameters=None, *, scope):
        return self._run_select(scope.db_user, sql, parameters)

    def test_raw_access_as(self, role: str, sql: str) -> dict[str, Any]:
        """Used by the Automated Security Suite to prove real ClickHouse Kernel Code 497 ACCESS_DENIED."""
        return self._run_select(role, sql)

    # ------------------------------------------------------------------
    # Principal 3: `ai_owner` (ETL Atomic Swap, Audit Writer & Explorer)
    # ------------------------------------------------------------------
    def atomic_swap_tables(self, table_rows_map: dict[str, tuple[list[str], list[list[Any]]]]) -> list[str]:
        """
        Zero-downtime atomic table replacement on real ClickHouse 25.8 using `EXCHANGE TABLES`!
        Never runs `TRUNCATE + INSERT` on live tables (prevents 1-second blank permission window).
        """
        self.ensure_initialized()
        owner = self._get_client("owner")
        swap_steps: list[str] = []

        for tbl_name, (col_names, matrix) in table_rows_map.items():
            tmp_name = f"{tbl_name}_staging_tmp"
            owner.command(f"DROP TABLE IF EXISTS ai_core.{tmp_name}")
            owner.command(f"CREATE TABLE ai_core.{tmp_name} AS ai_core.{tbl_name}")
            if matrix:
                owner.insert(f"ai_core.{tmp_name}", matrix, column_names=col_names)
            owner.command(f"EXCHANGE TABLES ai_core.{tbl_name} AND ai_core.{tmp_name}")
            owner.command(f"DROP TABLE IF EXISTS ai_core.{tmp_name}")
            swap_steps.append(
                f"EXCHANGE TABLES ai_core.{tbl_name} AND ai_core.{tmp_name} ({len(matrix)} rows, 0ms blank window)"
            )
        return swap_steps

    def log_audit(self, entry: dict[str, Any]) -> None:
        self.ensure_initialized()
        owner = self._get_client("owner")
        cols = [
            "audit_id", "created_at", "school_ids", "school_year_id", "sso_subject",
            "username", "role_code", "db_principal", "tool_name", "status",
            "blocked_stage", "raw_sql", "compiled_sql", "duration_ms", "row_count",
            "cache_hit", "dlp_redactions", "scope_notice", "error_message",
        ]
        created = entry.get("created_at")
        if isinstance(created, str):
            created_dt = datetime.fromisoformat(created).replace(tzinfo=None)
        elif isinstance(created, datetime):
            created_dt = created.replace(tzinfo=None)
        else:
            created_dt = datetime.utcnow()

        row = [
            str(entry.get("audit_id", "")),
            created_dt,
            [int(x) for x in entry.get("school_ids", [])],
            int(entry.get("school_year_id", 2026)),
            str(entry.get("sso_subject", "")),
            str(entry.get("username", "anonymous")),
            str(entry.get("role_code", "UNKNOWN")),
            str(entry.get("db_principal", CLICKHOUSE_QUERY_RUNNER_USER)),
            str(entry.get("tool_name", "")),
            str(entry.get("status", "")),
            str(entry.get("blocked_stage", "")),
            str(entry.get("raw_sql", "")),
            str(entry.get("compiled_sql", "")),
            float(entry.get("duration_ms", 0.0)),
            int(entry.get("row_count", 0)),
            1 if entry.get("cache_hit") else 0,
            int(entry.get("dlp_redactions", 0)),
            str(entry.get("scope_notice", "")),
            str(entry.get("error_message", "")),
        ]
        owner.insert("ai_core.audit_logs", [row], column_names=cols)

    def inspect_ai_core_table(self, table_name: str, limit: int = 80, offset: int = 0) -> dict[str, Any]:
        if table_name not in AI_CORE_TABLES:
            raise ValueError(f"Unknown ai_core table: {table_name}")
        self.ensure_initialized()
        owner = self._get_client("owner")
        total = int(owner.command(f"SELECT count() FROM ai_core.{table_name}"))
        order_clause = "ORDER BY created_at DESC" if table_name == "audit_logs" else ""
        projection = '* EXCEPT(sso_subject)' if table_name in ('permission', 'audit_logs') else '*'
        res = self._run_select(
            "owner",
            f"SELECT {projection} FROM ai_core.{table_name} {order_clause} LIMIT {int(limit)} OFFSET {int(offset)}",
        )
        return {
            "tier": "CLICKHOUSE_AI_CORE",
            "schema": "ai_core",
            "table": table_name,
            "total_rows": total,
            "columns": res["columns"],
            "rows": res["rows"],
            "duration_ms": res["duration_ms"],
        }

    def list_ai_core_counts(self) -> list[dict[str, Any]]:
        self.ensure_initialized()
        owner = self._get_client("owner")
        notes = {
            "permission": "Quyền theo tài khoản, năm, cơ sở, lớp, môn và nhóm Moving",
            "dim_org_entities": "Danh mục Trường/Lớp/Moving/Môn (kèm active_class_ids) cho C++ SIMD Search",
            "dim_students": "Danh mục Học sinh đa cơ sở (0% PII, kèm nhãn gỡ trùng student_display_tag)",
            "fact_academic_scores": "Bảng điểm 2 Trục TT27+TT22 (có cột bẫy leaked_guardian_phone_trap bị View chặn!)",
            "fact_program_rubrics": "Mô hình điểm 3: Đánh giá năng lực Hệ Đào tạo (Chuẩn / CLC / Song ngữ)",
            "score_entry_progress": "Tiến độ nhập điểm & trạng thái khóa sổ (Cơ chế C)",
            "weekly_notes": "Sổ nhận xét hàng tuần của GVCN",
            "homeroom_reviews": "Đánh giá tổng kết kỳ của GVCN",
            "agg_hierarchy_rollup": "Bảng Roll-up đa trường & đa năm (cả Moving + cnt_term_ge_8/lt_5)",
            "agg_hierarchy_rollup_rt": "Bảng SummingMergeTree Real-Time MV tự động cộng dồn từ fact_academic_scores",
            "rag_parent_sections": "Kho RAG Văn bản Cha (Toàn văn Điều/Mục/Biên bản 6 tầng phân cấp)",
            "rag_child_chunks": "Kho RAG Mảnh Con + Breadcrumb + Chỉ mục HNSW Vector 64D trên ClickHouse 25.8",
            "audit_logs": "Nhật ký kiểm toán truy vấn thời gian thực (OK / CACHE_HIT / BLOCKED)",
        }
        out = []
        for t in AI_CORE_TABLES:
            cnt = int(owner.command(f"SELECT count() FROM ai_core.{t}"))
            out.append({"name": t, "row_count": cnt, "note": notes.get(t, "")})
        return out


engine = ClickHouseAllInEngine()
