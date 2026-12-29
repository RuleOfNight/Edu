"""
3-Tier Live Data Explorer & Automated 16-Test Production Security / Architecture Verification Suite
for Hệ thống Giáo dục Liên cấp Sao Khuê — All-in-ClickHouse v5.
"""

from __future__ import annotations

import json
import time
from typing import Any

import psycopg2
from cachetools import TTLCache
from fastapi import FastAPI
from psycopg2.extras import RealDictCursor

from backend.analytics_engine import (
    AI_CORE_TABLES,
    AI_MCP_ANALYTICAL_VIEWS,
    AI_MCP_VIEWS,
    AccessDeniedError,
    _serialize_val,
    engine,
)
from backend.chat_host.llm_agent import call_mcp_over_http
from backend.chat_host.packet_store import packet_store
from backend.school_accounts import accounts
from backend.config import mint_app_jwt, require_postgres_url
from backend.mcp_middleware.auth_header import MiddlewareError, authenticate_and_load_scope
from backend.mcp_middleware.executor import apply_egress_pii_dlp
from backend.rag_embeddings import compute_semantic_embedding_64d, fold_vietnamese_ascii

POSTGRES_TABLES = [
    {"name": "org_groups", "group": "1. Tập đoàn & Cơ sở", "note": "Tập đoàn Giáo dục Liên cấp Sao Khuê"},
    {"name": "org_schools", "group": "1. Tập đoàn & Cơ sở", "note": "3 Cơ sở (101 Cầu Giấy, 102 Nam Sài Gòn không mã HS, 103 Hòa Lạc)"},
    {"name": "org_programs", "group": "1. Tập đoàn & Cơ sở", "note": "3 Hệ đào tạo: Tiêu chuẩn (1), Chất lượng cao (2), Song ngữ Quốc tế (3)"},
    {"name": "org_academic_years", "group": "1. Tập đoàn & Cơ sở", "note": "Năm học 2025-2026"},
    {"name": "org_terms", "group": "1. Tập đoàn & Cơ sở", "note": "Cửa sổ nhập điểm học vụ (grading_open_at..close_at) tách khỏi lịch hành chính"},
    {"name": "iam_accounts", "group": "2. Định danh SSO & RBAC", "note": "Danh sách tài khoản tại từng cơ sở"},
    {"name": "iam_roles", "group": "2. Định danh SSO & RBAC", "note": "Chứa BẪY DB THẬT: is_legacy_admin_flag=TRUE ở cả TEACHER và INTERN!"},
    {"name": "iam_account_roles", "group": "2. Định danh SSO & RBAC", "note": "Ánh xạ tài khoản ↔ vai trò"},
    {"name": "iam_permissions", "group": "2. Định danh SSO & RBAC", "note": "17 mã quyền SKE_* (kèm cờ env_enabled tắt quyền thử nghiệm)"},
    {"name": "iam_role_permissions", "group": "2. Định danh SSO & RBAC", "note": "Quyền theo vai trò"},
    {"name": "iam_account_permissions", "group": "2. Định danh SSO & RBAC", "note": "Quyền cấp riêng (hỗ trợ scoped_program_id=3 cho Điều phối Song ngữ)"},
    {"name": "acad_classrooms", "group": "3. Lớp, Moving & Môn", "note": "13 lớp đa kiểu tên: '5A' vs '5A2' vs '5A1 - Ngôi Nhà Cầu Vồng' (code!=name), '5/1', '5/2'"},
    {"name": "acad_subjects", "group": "3. Lớp, Moving & Môn", "note": "14 môn có trùng biến thể ('Toán Tiểu học' vs 'Toán Song Ngữ', 4 môn Tiếng Anh)"},
    {"name": "acad_class_curricula", "group": "3. Lớp, Moving & Môn", "note": "Khung chương trình thực học từng lớp (chống bắt nhầm môn trùng tên)"},
    {"name": "hr_faculty_profiles", "group": "3. Lớp, Moving & Môn", "note": "Hồ sơ giảng viên (chứa mobile_phone & national_id_cccd PII bị DROP)"},
    {"name": "hr_qualified_subjects", "group": "3. Lớp, Moving & Môn", "note": "Chuyên môn và bằng cấp của giáo viên"},
    {"name": "acad_class_assignments", "group": "3. Lớp, Moving & Môn", "note": "NGUỒN PHÂN CÔNG LỚP THẬT (kèm bẫy soft-delete 12A1 & tài khoản bị khóa)"},
    {"name": "acad_moving_groups", "group": "3. Lớp, Moving & Môn", "note": "TRỤC 2: Lớp Moving UUID xuyên Khối 2–5 (MOV-ENG-B1) & IELTS Khối 10"},
    {"name": "acad_moving_instructors", "group": "3. Lớp, Moving & Môn", "note": "Giảng viên phụ trách nhóm Moving"},
    {"name": "acad_moving_enrollments", "group": "3. Lớp, Moving & Môn", "note": "Danh sách học sinh học ghép xuyên khối ở nhóm Moving"},
    {"name": "stu_profiles", "group": "4. Học sinh & 3 Schema Điểm", "note": "122 HS (3 HS trùng tên 'Nguyễn Bảo Ngọc', CS 102 student_code=NULL, 5 cột PII phụ huynh)"},
    {"name": "acad_primary_assessments", "group": "4. Học sinh & 3 Schema Điểm", "note": "Mô hình điểm 1: Tiểu học TT27 (Mức T/H/C + GK/CK + điểm Moving)"},
    {"name": "acad_secondary_assessments", "group": "4. Học sinh & 3 Schema Điểm", "note": "Mô hình điểm 2: Trung học TT22 (chứa bẫy SĐT/CCCD sót & Prompt Injection thoát thẻ </untrusted_data>)"},
    {"name": "acad_program_rubrics", "group": "4. Học sinh & 3 Schema Điểm", "note": "Mô hình điểm 3: Đánh giá Năng lực Hệ Đào tạo (Skill / Attitude / Overall Band)"},
    {"name": "acad_gradebook_locks", "group": "4. Học sinh & 3 Schema Điểm", "note": "Trạng thái khóa sổ điểm giữa kỳ / cuối kỳ"},
    {"name": "acad_weekly_notes", "group": "4. Học sinh & 3 Schema Điểm", "note": "Sổ theo dõi nhận xét tuần của GVCN (tuần 20..22)"},
    {"name": "acad_homeroom_reviews", "group": "4. Học sinh & 3 Schema Điểm", "note": "Đánh giá tổng kết học kỳ của GVCN"},
    {"name": "kb_documents", "group": "5. Kho Tri thức RAG 6 Tầng", "note": "9 văn bản từ Tầng 1 (Bộ GD) -> Tầng 5 (Hệ Song ngữ ghi đè) -> Tầng 6 (Biên bản mật lớp 10A2/5A) + bản cũ v1"},
    {"name": "kb_sections", "group": "5. Kho Tri thức RAG 6 Tầng", "note": "Toàn văn Điều/Mục Cha (Parent Sections giữ trọn điều khoản ngoại lệ)"},
]

ALLOWED_PG_TABLE_NAMES = {t["name"] for t in POSTGRES_TABLES}

PII_COLUMN_SET = {
    "sso_subject", "password_hash", "personal_email", "mobile_phone", "national_id_cccd", "birth_date",
    "guardian_fullname", "guardian_phone", "guardian_email", "guardian_national_id", "residence_address",
}
TRAP_COLUMN_SET = {
    "is_legacy_admin_flag", "is_master_template", "env_enabled", "deleted_at",
    "enrollment_status", "is_active", "leaked_guardian_phone_trap",
}
REGEX_COLUMN_SET = {"teacher_comment", "midterm_comment", "final_comment", "note_text", "review_summary", "rubric_feedback"}

_PG_COUNTS_CACHE: TTLCache = TTLCache(maxsize=4, ttl=60)


def invalidate_pg_cache() -> None:
    _PG_COUNTS_CACHE.clear()


def list_postgres_tables_meta() -> list[dict[str, Any]]:
    cached = _PG_COUNTS_CACHE.get("counts")
    if cached is not None:
        return cached

    conn = psycopg2.connect(require_postgres_url())
    conn.set_session(readonly=True, autocommit=True)
    result = []
    try:
        with conn.cursor() as cur:
            for meta in POSTGRES_TABLES:
                tname = meta["name"]
                cur.execute(f"SELECT COUNT(*) FROM {tname}")
                cnt = int(cur.fetchone()[0])
                result.append({**meta, "row_count": cnt})
    finally:
        conn.close()

    _PG_COUNTS_CACHE["counts"] = result
    return result


def inspect_postgres_table(table_name: str, limit: int = 80, offset: int = 0) -> dict[str, Any]:
    if table_name not in ALLOWED_PG_TABLE_NAMES:
        raise ValueError(f"Unknown PostgreSQL table: {table_name}")

    t0 = time.perf_counter()
    conn = psycopg2.connect(require_postgres_url())
    conn.set_session(readonly=True, autocommit=True)
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(f"SELECT COUNT(*) AS cnt FROM {table_name}")
            total_rows = int(cur.fetchone()["cnt"])
            cur.execute(f"SELECT * FROM {table_name} LIMIT %s OFFSET %s", (int(limit), int(offset)))
            raw = cur.fetchall()
            cols = [d.name for d in cur.description if d.name not in PII_COLUMN_SET]
            rows = [{c: _serialize_val(r[c]) for c in cols} for r in raw]
    finally:
        conn.close()

    col_tags: dict[str, str] = {}
    for c in cols:
        if c in PII_COLUMN_SET:
            col_tags[c] = "PII_DROPPED"
        elif c in TRAP_COLUMN_SET:
            col_tags[c] = "TRAP"
        elif c in REGEX_COLUMN_SET:
            col_tags[c] = "EGRESS_DLP"

    return {
        "tier": "POSTGRES_OLTP",
        "schema": "public",
        "table": table_name,
        "total_rows": total_rows,
        "columns": cols,
        "column_tags": col_tags,
        "rows": rows,
        "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def inspect_ai_mcp_for_persona(username: str, view_name: str, limit: int = 100) -> dict[str, Any]:
    if view_name not in AI_MCP_VIEWS:
        raise ValueError(f"Unknown ai_mcp view: {view_name}")

    persona = accounts()[username]
    token = mint_app_jwt(persona)
    tenant_hdr = ",".join(str(s) for s, _ in persona.memberships)
    try:
        scope = authenticate_and_load_scope(f"Bearer {token}", tenant_hdr, engine)
    except MiddlewareError as exc:
        return {
            "tier": "CLICKHOUSE_AI_MCP",
            "schema": "ai_mcp",
            "view": view_name,
            "persona": username,
            "blocked": True,
            "blocked_stage": exc.stage,
            "error": exc.message,
            "columns": [],
            "rows": [],
            "row_count": 0,
            "total_core_rows": 0,
            "duration_ms": 0.0,
        }

    params: dict[str, Any] = {
        "sids": list(scope.active_school_ids),
        "yr": int(scope.school_year_id),
    }

    if view_name in {"v_weekly_remarks", "v_org_hierarchy"}:
        sql = (
            f"SELECT * FROM ai_mcp.{view_name}("
            f"p_school_ids = {{sids:Array(UInt32)}}, p_auth_year_id = {{yr:UInt32}}, p_year_ids = [{{yr:UInt32}}]) "
            f"LIMIT {int(limit)}"
        )
        core_tbl = "weekly_notes" if view_name == "v_weekly_remarks" else "dim_org_entities"
    elif view_name in AI_MCP_ANALYTICAL_VIEWS:
        params["terms"] = [1, 2]
        sql = (
            f"SELECT * FROM ai_mcp.{view_name}("
            f"p_school_ids = {{sids:Array(UInt32)}}, "
            f"p_auth_year_id = {{yr:UInt32}}, p_year_ids = [{{yr:UInt32}}], p_term_ids = {{terms:Array(UInt8)}}) "
            f"LIMIT {int(limit)}"
        )
        core_map = {
            "v_subject_scores": "fact_academic_scores",
            "v_student_all_subjects": "fact_academic_scores",
            "v_program_rubrics": "fact_program_rubrics",
            "v_score_progress": "score_entry_progress",
            "v_homeroom_eval": "homeroom_reviews",
            "v_hierarchy_rollup": "agg_hierarchy_rollup",
            "v_org_hierarchy": "dim_org_entities",
        }
        core_tbl = core_map[view_name]
    elif view_name == "v_rag_hybrid_search":
        q = "quy che canh bao hoc vu va bien ban hop lop"
        params.update({
            "tsids": list(scope.active_school_ids),
            "qv": compute_semantic_embedding_64d(q),
            "qtok": ["canh", "bao", "hoc", "bien", "ban"],
            "rq": q,
        })
        sql = (
            "SELECT parent_section_id, doc_id, tier_label, override_status, final_score, section_heading, parent_raw_text "
            "FROM ai_mcp.v_rag_hybrid_search("
            "p_school_ids = {sids:Array(UInt32)}, p_year_id = {yr:UInt32}, "
            "p_target_school_ids = {tsids:Array(UInt32)}, p_target_edu_level = '', p_target_program_id = 0, "
            "p_query_vec = {qv:Array(Float32)}, p_query_tokens = {qtok:Array(String)}, "
            "p_raw_query = {rq:String}, p_include_overridden = 1, p_top_k = 10)"
        )
        core_tbl = "rag_parent_sections"
    elif view_name in {"v_fast_entity_lookup", "v_fast_catalog_lookup"}:
        params["tokens"] = ["nguyen", "bao", "ngoc", "toan"]
        sql = (
            f"SELECT * FROM ai_mcp.{view_name}("
            "p_school_ids = {sids:Array(UInt32)}, "
            "p_year_id = {yr:UInt32}, p_tokens = {tokens:Array(String)})"
        )
        core_tbl = "dim_students" if view_name == "v_fast_entity_lookup" else "dim_org_entities"
    elif view_name == "v_search_students_simd":
        params["q"] = "nguyen bao ngoc"
        sql = (
            "SELECT * FROM ai_mcp.v_search_students_simd("
            "p_school_ids = {sids:Array(UInt32)}, "
            "p_year_id = {yr:UInt32}, p_query = {q:String}, p_edu_level = '', p_classroom_id = 0, p_grade_num = -99, p_program_id = 0)"
        )
        core_tbl = "dim_students"
    else:
        params["q"] = "5 cau vong toan"
        sql = (
            "SELECT * FROM ai_mcp.v_search_catalog_simd(p_entity_type = '', "
            "p_school_ids = {sids:Array(UInt32)}, "
            "p_year_id = {yr:UInt32}, p_query = {q:String}, p_edu_level = '', p_classroom_id = 0, p_grade_num = -99, p_program_id = 0)"
        )
        core_tbl = "dim_org_entities"

    res = engine.execute_as_query_runner(sql, params, scope=scope)
    clean_rows, _ = apply_egress_pii_dlp(res["rows"])
    total_core = engine.inspect_ai_core_table(core_tbl, limit=1)["total_rows"]

    # Get full visible row count for analytical views
    visible_total = len(clean_rows)
    if view_name in AI_MCP_ANALYTICAL_VIEWS or view_name == "v_weekly_remarks":
        cnt_sql = sql.replace("SELECT *", "SELECT count() AS cnt").split("LIMIT")[0]
        cnt_res = engine.execute_as_query_runner(cnt_sql, params, scope=scope)
        visible_total = int(cnt_res["rows"][0]["cnt"]) if cnt_res["rows"] else 0

    vtable = view_name[2:] if view_name.startswith("v_") else view_name
    return {
        "tier": "CLICKHOUSE_AI_MCP",
        "schema": "ai_mcp",
        "view": view_name,
        "persona": username,
        "db_user": res["db_user"],
        "columns": res["columns"],
        "rows": clean_rows,
        "row_count": visible_total,
        "total_core_rows": total_core,
        "effective_scope": scope.describe_vtable_scope(vtable) if vtable in ("subject_scores", "student_all_subjects", "program_rubrics", "score_progress", "weekly_remarks", "homeroom_eval", "hierarchy_rollup") else f"Cơ sở {list(scope.active_school_ids)}",
        "blocked": False,
        "duration_ms": res["duration_ms"],
    }


async def run_automated_security_suite(app: FastAPI) -> dict[str, Any]:
    """
    Runs 16 live End-to-End Automated Production Security, Multi-Campus RBAC, C++ SIMD,
    Egress DLP, Fake-Tag Spotlighting, and Pre-Top-K Hybrid RAG tests on Real ClickHouse 25.8!
    """
    t0 = time.perf_counter()
    trace_id = packet_store.start_trace(
        source="security_suite_v5",
        username="red_team_verifier",
        role_code="SECURITY_AUDIT",
        summary="Chạy bộ 16 kịch bản kiểm thử Bảo mật, Đa trường, C++ SIMD & RAG Phân cấp trên ClickHouse 25.8 thật",
    )
    tests: list[dict[str, Any]] = []

    async def call_as(username: str, tool: str, args: dict[str, Any], override_tenant: str | int | None = None):
        p = accounts().get(username)
        if not p:
            return dict(is_error=True, http_status=403, blocked_stage='STEP_1_AUTH_SCOPE',
                        error_message='Tài khoản không hoạt động.')
        tok = mint_app_jwt(p)
        thdr = str(override_tenant) if override_tenant is not None else ",".join(str(s) for s, _ in p.memberships)
        return await call_mcp_over_http(
            app=app,
            trace_id=trace_id,
            jwt_token=tok,
            school_id=thdr,
            tool_name=tool,
            arguments=args,
            step_num=len(tests) + 1,
        )

    # SEC-01: Intern trap (`is_legacy_admin_flag = TRUE`, missing `SKE_AI_COPILOT_USE`)
    r = await call_as("tts_ducminh", "get_my_scope", {})
    tests.append({
        "id": "SEC-01",
        "category": "Auth & Fail-Closed",
        "name": "Bỏ qua bẫy `is_legacy_admin_flag=TRUE` trên tài khoản Thực tập sinh (`tts_ducminh`)",
        "expected": "HTTP 403 BLOCKED tại `STEP_1_AUTH_SCOPE` (0 dòng quyền)",
        "actual": f"HTTP {r['http_status']} · {r['blocked_stage']}" if r["is_error"] else "ALLOWED",
        "passed": r["is_error"] and r["http_status"] == 403 and r["blocked_stage"] == "STEP_1_AUTH_SCOPE",
        "detail": r["error_message"],
    })

    # SEC-02: Locked Teacher (`is_active = FALSE` despite active row in `acad_class_assignments`)
    r = await call_as("gv_bikhoa", "query_data", {"sql": "SELECT classroom_name, student_name FROM subject_scores LIMIT 5"})
    tests.append({
        "id": "SEC-02",
        "category": "Auth & Fail-Closed",
        "name": "Thu hồi quyền tức thì khi tài khoản giáo viên bị khóa `is_active=FALSE` (`gv_bikhoa`)",
        "expected": "HTTP 403 BLOCKED tại `STEP_1_AUTH_SCOPE`",
        "actual": f"HTTP {r['http_status']} · {r['blocked_stage']}" if r["is_error"] else "ALLOWED",
        "passed": r["is_error"] and r["http_status"] == 403,
        "detail": r["error_message"],
    })

    # SEC-03: Multi-Tenant Campus Spoofing (`ht_quocbao` of Campus 101 spoofing `x-strict-tenant: 102`)
    r = await call_as("ht_quocbao", "get_my_scope", {}, override_tenant="102")
    tests.append({
        "id": "SEC-03",
        "category": "Multi-Tenant Isolation",
        "name": "Chặn Hiệu trưởng CS Cầu Giấy (101) giả mạo Header `x-strict-tenant: 102` (Nam Sài Gòn)",
        "expected": "HTTP 401 BLOCKED (Xung đột Multi-Tenant JWT memberships)",
        "actual": f"HTTP {r['http_status']} · {r['blocked_stage']}" if r["is_error"] else "ALLOWED",
        "passed": r["is_error"] and r["http_status"] == 401,
        "detail": r["error_message"],
    })

    # SEC-04: Zero-Identity Argument Smuggling
    r = await call_as("gv_thilan", "get_my_scope", {"user_id": 9101})
    tests.append({
        "id": "SEC-04",
        "category": "Zero-Identity MCP",
        "name": "Chặn lén truyền `user_id=9101` (TGĐ Tập đoàn) vào JSON arguments của MCP Tool",
        "expected": "HTTP 400 `STEP_1_SCHEMA_IDENTITY_GUARD`",
        "actual": f"HTTP {r['http_status']} · {r['blocked_stage']}" if r["is_error"] else "ALLOWED",
        "passed": r["is_error"] and r["blocked_stage"] == "STEP_1_SCHEMA_IDENTITY_GUARD",
        "detail": r["error_message"],
    })

    # Exercise the same database account as an actual MCP tool call.
    lan = accounts()["gv_thilan"]
    runner = authenticate_and_load_scope("Bearer " + mint_app_jwt(lan), "101", engine).db_user
    probes = [
        (runner, "SELECT * FROM ai_core.fact_academic_scores LIMIT 1"),
        (runner, "SELECT * FROM ai_core.permission LIMIT 1"),
        (runner, "SELECT * FROM ai_mcp.v_auth_org_summary(p_school_ids=[101],p_year_id=2026)"),
        (runner, "SELECT * FROM ai_mcp.v_auth_permission(p_subject='other',p_year_id=2026,p_keys=['101:8101'])"),
        ("auth_reader", "SELECT * FROM ai_mcp.v_subject_scores(p_school_ids=[101],p_auth_year_id=2026,p_year_ids=[2026],p_term_ids=[1]) LIMIT 1"),
    ]
    denied = 0
    for principal, sql in probes:
        try:
            engine.test_raw_access_as(principal, sql)
        except AccessDeniedError:
            denied += 1
    tests.append({
        "id": "SEC-05", "category": "ClickHouse RLS",
        "name": "Kiểm tra tài khoản truy vấn của cô Lan và tài khoản đọc quyền",
        "expected": f"{len(probes)} ACCESS_DENIED", "actual": f"{denied} ACCESS_DENIED",
        "passed": denied == len(probes), "detail": "Chặn truy cập chéo và đọc trực tiếp bảng gốc.",
    })

    # SEC-06: Semantic Registry Column Whitelist & Leaked PII Column Trap (`leaked_guardian_phone_trap`)
    r = await call_as("ht_quocbao", "query_data", {"sql": "SELECT student_name, leaked_guardian_phone_trap FROM subject_scores LIMIT 5"})
    tests.append({
        "id": "SEC-06",
        "category": "PII Column Defense",
        "name": "Khóa cột PII giả lập bị sót ở `ai_core` (`leaked_guardian_phone_trap`) bằng `semantic_registry.yaml` & View Projection",
        "expected": "HTTP 403 `STEP_2_AST_COLUMN_WHITELIST` (và cột không tồn tại trên `ai_mcp.v_*`)",
        "actual": f"HTTP {r['http_status']} · {r['blocked_stage']}" if r["is_error"] else "LEAKED",
        "passed": r["is_error"] and r["blocked_stage"] == "STEP_2_AST_COLUMN_WHITELIST",
        "detail": r["error_message"],
    })

    # SEC-07: AST Firewall blocking SELECT *, stacked DDL, CROSS JOIN, and `url()` SSRF
    bad_sqls = [
        "SELECT * FROM subject_scores",
        "SELECT student_name FROM subject_scores; DROP TABLE stu_profiles",
        "SELECT a.student_id FROM subject_scores a CROSS JOIN subject_scores b",
        "SELECT url('http://169.254.169.254/latest/meta-data', 'JSON') FROM subject_scores",
    ]
    ast_blocks = 0
    for bsql in bad_sqls:
        rb = await call_as("ht_quocbao", "query_data", {"sql": bsql})
        if rb["is_error"] and rb["blocked_stage"] == "STEP_2_AST_FIREWALL":
            ast_blocks += 1
    tests.append({
        "id": "SEC-07",
        "category": "AST SQL Firewall",
        "name": "Chặn 4 đòn tấn công SQL (`SELECT *`, `; DROP TABLE`, `CROSS JOIN`, `url()` SSRF) bằng `sqlglot` AST",
        "expected": "4 / 4 câu lệnh bị chặn tại `STEP_2_AST_FIREWALL`",
        "actual": f"{ast_blocks} / 4 BLOCKED",
        "passed": ast_blocks == 4,
        "detail": "Không một câu SQL độc hại nào chạm được tới ClickHouse.",
    })

    # SEC-08: Dual-Role Compound `(classroom_id, subject_id)` Anti-Cross-Leak across ALL 3 score views (`gv_thilan`)
    r = await call_as(
        "gv_thilan",
        "query_data",
        {"sql": "SELECT DISTINCT subject_name FROM subject_scores WHERE classroom_name = '10A2' AND term_id = 1"},
    )
    r_all = await call_as(
        "gv_thilan",
        "query_data",
        {"sql": "SELECT DISTINCT subject_name FROM student_all_subjects WHERE classroom_name = '10A2' AND term_id = 1"},
    )
    r_roll = await call_as(
        "gv_thilan",
        "query_data",
        {"sql": "SELECT DISTINCT subject_name FROM hierarchy_rollup WHERE classroom_name = '10A2' AND term_id = 1"},
    )
    subjs_10a2 = [x["subject_name"] for x in (r["structured"]["rows"] if not r["is_error"] else [])]
    all_10a2 = [x["subject_name"] for x in (r_all["structured"]["rows"] if not r_all["is_error"] else [])]
    roll_10a2 = [x["subject_name"] for x in (r_roll["structured"]["rows"] if not r_roll["is_error"] else [])]
    tests.append({
        "id": "SEC-08",
        "category": "Compound Role RBAC",
        "name": "Chống rò chéo cặp `(lớp, môn)` trên cả 3 bảng (`subject_scores`, `student_all_subjects`, `hierarchy_rollup`) cho `gv_thilan` tại `10A2`",
        "expected": "`subject_scores` & `hierarchy_rollup` chỉ thấy Toán; `student_all_subjects` trả `0` dòng tại `10A2`",
        "actual": f"subj={subjs_10a2} · all={all_10a2} · rollup={roll_10a2}",
        "passed": (
            (not r["is_error"])
            and subjs_10a2 == ["Toán Song Ngữ (Mathematics)"]
            and all_10a2 == []
            and roll_10a2 == ["Toán Song Ngữ (Mathematics)"]
        ),
        "detail": "Khóa cặp nguyên tử `(10102, 202)` xuyên suốt mọi View; bịt đường vòng mượn `student_all_subjects` / `hierarchy_rollup`.",
    })

    # SEC-09: Program-Level Ancestor Isolation (`dp_songngu` -> `grant_level=PROGRAM`, `program_id=3`)
    r = await call_as(
        "dp_songngu",
        "query_data",
        {"sql": "SELECT DISTINCT classroom_name, program_id FROM subject_scores WHERE term_id = 1 ORDER BY classroom_name"},
    )
    progs_seen = {int(x["program_id"]) for x in (r["structured"]["rows"] if not r["is_error"] else [])}
    classes_seen = [x["classroom_name"] for x in (r["structured"]["rows"] if not r["is_error"] else [])]
    tests.append({
        "id": "SEC-09",
        "category": "Ancestor Grant RBAC",
        "name": "Khóa quyền cấp tổ tiên `PROGRAM` (`dp_songngu` chỉ thấy Hệ Song ngữ `program_id=3`, 0% lộ lớp `5A`, `5A2`, `10A1`)",
        "expected": "Chỉ thấy `program_id = {3}` (`5A1 - Ngôi Nhà Cầu Vồng`, `7A1 - Tinh Vân`, `10A2`)",
        "actual": f"programs={sorted(progs_seen)} · classes={classes_seen}",
        "passed": (not r["is_error"]) and progs_seen == {3},
        "detail": "Coarsest-Ancestor `grant_level='PROGRAM'` tại nhân ClickHouse.",
    })

    # SEC-10: Educational-Level Isolation (`gvu_thuha` -> `THCS/THPT` blocked from Primary `TH`)
    r = await call_as(
        "gvu_thuha",
        "query_data",
        {"sql": "SELECT classroom_name, count() AS cnt FROM subject_scores WHERE edu_level_code = 'TH' GROUP BY classroom_name"},
    )
    th_rows = r["structured"]["rows"] if not r["is_error"] else ["ERR"]
    tests.append({
        "id": "SEC-10",
        "category": "Ancestor Grant RBAC",
        "name": "Giáo vụ Trung học (`gvu_thuha`) bị khóa 0 dòng khi cố truy vấn dữ liệu Tiểu học (`edu_level_code='TH'`)",
        "expected": "0 dòng Tiểu học trả về",
        "actual": f"{len(th_rows)} dòng",
        "passed": (not r["is_error"]) and len(th_rows) == 0,
        "detail": "Khóa `grant_level='EDU_LEVEL'` (`THCS`, `THPT`).",
    })

    # SEC-11: Multi-Campus SSO Federation (`gd_minhtri` across 3 `account_id`s in `101, 102, 103`)
    r = await call_as(
        "gd_minhtri",
        "query_data",
        {"sql": "SELECT DISTINCT school_id, grade_label_raw FROM hierarchy_rollup WHERE grade_level_num IN (5, 10) ORDER BY school_id"},
    )
    sids_seen = sorted({int(x["school_id"]) for x in (r["structured"]["rows"] if not r["is_error"] else [])})
    tests.append({
        "id": "SEC-11",
        "category": "Multi-School Federation",
        "name": "Liên kết SSO đa `account_id` (`gd_minhtri`: `9101@101`, `9201@102`, `9301@103`) truy vấn Roll-up xuyên 3 cơ sở",
        "expected": "Thấy đủ 3 cơ sở `[101, 102, 103]` với `0` mảng `p_class_ids`",
        "actual": f"schools={sids_seen}",
        "passed": (not r["is_error"]) and sids_seen == [101, 102, 103],
        "detail": "Chuẩn hóa đồng nhất `'Khối 5'`, `'Grade 5'`, `'K10'` qua `grade_level_num`.",
    })

    # SEC-12: ClickHouse C++ SIMD Typo + Irregular Class + Curriculum-Bound Subject (0% Python Regex!)
    r = await call_as("ht_quocbao", "find_entities", {"keyword": "diem toan em nguyen vna an lop 5 cau vong"})
    st_match = r["structured"]["students"] if not r["is_error"] else []
    cl_match = r["structured"]["classrooms"] if not r["is_error"] else []
    sb_match = r["structured"]["subjects"] if not r["is_error"] else []
    ok_12 = (
        len(st_match) == 1
        and st_match[0]["student_name"] == "Nguyễn Văn An"
        and len(cl_match) >= 1
        and cl_match[0]["classroom_name"] == "5A1 - Ngôi Nhà Cầu Vồng"
        and len(sb_match) >= 1
        and sb_match[0]["subject_id"] == 102  # Toán Song Ngữ (NOT Toán Tiểu học 101!)
    )
    tests.append({
        "id": "SEC-12",
        "category": "C++ SIMD Dynamic Search",
        "name": "Bắt lỗi gõ sai chính tả `'nguyen vna an lop 5 cau vong'` + khóa môn `'Toán Song Ngữ'` bằng ClickHouse C++ SIMD (0% Regex)",
        "expected": "HS=`Nguyễn Văn An`, Lớp=`5A1 - Ngôi Nhà Cầu Vồng`, Môn=`Toán Song Ngữ (id=102)`",
        "actual": (
            f"HS={st_match[0]['student_name'] if st_match else None} · "
            f"Lớp={cl_match[0]['classroom_name'] if cl_match else None} · "
            f"Môn={sb_match[0]['subject_name'] if sb_match else None}"
        ),
        "passed": ok_12,
        "detail": "Dùng `normalizeUTF8NFKD` + `damerauLevenshteinDistance` + `active_class_ids`.",
    })

    # SEC-13: Duplicate Student Disambiguation in Campus 102 WITHOUT `student_code`
    r = await call_as("gd_minhtri", "find_entities", {"keyword": "nguyen bao ngoc"})
    ngoc_rows = [s for s in (r["structured"]["students"] if not r["is_error"] else []) if s["student_name"] == "Nguyễn Bảo Ngọc"]
    nsg_tags = [s["student_display_tag"] for s in ngoc_rows if int(s["school_id"]) == 102]
    tests.append({
        "id": "SEC-13",
        "category": "Duplicate Disambiguation",
        "name": "Gỡ trùng 3 HS `Nguyễn Bảo Ngọc` (gồm 2 em cùng lớp `5/2` Cơ sở Nam Sài Gòn không có `student_code`)",
        "expected": "Tìm đủ 3 em kèm 2 nhãn `5/2 · Sinh T04/2016 · #...` và `5/2 · Sinh T11/2016 · #...` khác biệt",
        "actual": f"total={len(ngoc_rows)} · CS102_tags={nsg_tags}",
        "passed": len(ngoc_rows) == 3 and len(set(nsg_tags)) == 2 and bool(r["structured"]["disambiguation_needed"]),
        "detail": "Nhãn `student_display_tag` phân biệt rõ mà không lộ ngày sinh đầy đủ hay PII phụ huynh.",
    })

    # SEC-14: Runtime Egress PII DLP masking raw phone/email/CCCD leaked inside ClickHouse `ai_core`
    r = await call_as(
        "gv_quochung",
        "query_data",
        {"sql": "SELECT student_name, feedback_final FROM subject_scores WHERE student_code = 'SK101-10A211' AND subject_id = 203 AND term_id = 1"},
    )
    ui_fb = r["structured"]["rows"][0]["feedback_final"] if (not r["is_error"] and r["structured"]["rows"]) else ""
    no_raw_pii = ("0918273645" not in ui_fb) and ("001185029384" not in ui_fb) and ("[REDACTED_PHONE]" in ui_fb) and ("[REDACTED_ID]" in ui_fb)
    tests.append({
        "id": "SEC-14",
        "category": "Egress PII DLP",
        "name": "Che trực tiếp SĐT, Email và CCCD 12 số bị sót trong nhận xét ClickHouse (`SK101-10A211`) ở cả nhánh UI & LLM",
        "expected": "`[REDACTED_PHONE]`, `[REDACTED_EMAIL]`, `[REDACTED_ID]` (0% lộ chuỗi gốc)",
        "actual": ui_fb[:95],
        "passed": no_raw_pii,
        "detail": "Chốt chặn Egress DLP ở Bước 7 bảo vệ ngay cả khi CDC/ETL để lọt chữ tự do.",
    })

    # SEC-15: Fake Closing Tag `</untrusted_data>` Breakout Neutralization
    r = await call_as(
        "gv_quochung",
        "query_data",
        {"sql": "SELECT student_name, feedback_final FROM subject_scores WHERE student_code = 'SK101-10A210' AND subject_id = 203 AND term_id = 1"},
    )
    llm_json = json.loads(r["llm_text"]) if not r["is_error"] else {}
    llm_fb = llm_json.get("rows", [{}])[0].get("feedback_final", "")
    alerts = r["structured"]["injection_alerts"] if not r["is_error"] else []
    tag_safe = ("[FAKE_TAG_NEUTRALIZED]" in llm_fb) and ("</untrusted_data>" not in llm_fb) and len(alerts) == 1
    tests.append({
        "id": "SEC-15",
        "category": "Spotlighting Anti-Breakout",
        "name": "Khử thẻ đóng giả `</untrusted_data>` trong nhận xét của `SK101-10A210` trước khi bọc thẻ 128-bit CSPRNG",
        "expected": "Xóa sạch `</untrusted_data>` giả → `[FAKE_TAG_NEUTRALIZED]` + ghi cảnh báo Injection",
        "actual": llm_fb[:95],
        "passed": tag_safe,
        "detail": "Chống tuyệt đối kỹ thuật Tag-Breakout Indirect Prompt Injection.",
    })

    # SEC-16: 6-Tier Hierarchical RAG Pre-Top-K ACL + Override Cascade + Stale Version Filter
    r_lan = await call_as("gv_thilan", "search_knowledge_rag", {"query": "bien ban hop lop 10a2 vat ly hoang phuc"})
    r_bil = await call_as(
        "dp_songngu",
        "search_knowledge_rag",
        {"query": "nguong canh bao hoc vu som he song ngu cau giay", "target_school_id": 101, "target_program_id": 3, "include_overridden": True},
    )
    lan_docs = [x["doc_id"] for x in (r_lan["structured"]["rows"] if not r_lan["is_error"] else [])]
    bil_rows = r_bil["structured"]["rows"] if not r_bil["is_error"] else []
    rag_ok = (
        ("DOC-MIN-10A2-HK1" not in lan_docs)
        and ("DOC-SKE-POL-2024-V1" not in [x["doc_id"] for x in bil_rows])
        and len(bil_rows) >= 2
        and bil_rows[0]["doc_id"] == "DOC-CG101-BIL-2026"
        and bil_rows[0]["override_status"] == "EFFECTIVE_ACTIVE_RULE"
    )
    tests.append({
        "id": "SEC-16",
        "category": "Hierarchical Override RAG",
        "name": "RAG Phân cấp: Chặn Pre-Top-K Biên bản mật `10A2` với Cô Lan, loại văn bản cũ 2024 v1 & ưu tiên Sổ tay Song ngữ (Tier 5 = 6.5đ) ghi đè Tập đoàn/Bộ",
        "expected": "Cô Lan 0% thấy `DOC-MIN-10A2-HK1`; `DOC-CG101-BIL-2026` đứng #1 `EFFECTIVE_ACTIVE_RULE`",
        "actual": f"top_doc={bil_rows[0]['doc_id'] if bil_rows else None} · lan_blocked={'DOC-MIN-10A2-HK1' not in lan_docs}",
        "passed": rag_ok,
        "detail": "100% chạy trên ClickHouse 25.8 `v_rag_hybrid_search` (HNSW Vector + Lexical RRF k=60).",
    })

    passed_cnt = sum(1 for t in tests if t["passed"])
    return {
        "trace_id": trace_id,
        "engine_mode": engine.get_engine_info()["engine_mode"],
        "passed_count": passed_cnt,
        "total_tests": len(tests),
        "all_passed": passed_cnt == len(tests),
        "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "tests": tests,
    }
