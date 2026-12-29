"""
Configuration, Multi-Campus Demo Personas & SSO/App JWT Signing (HS256 / JWKS).
Hệ thống Giáo dục Liên cấp Sao Khuê (Sao Khuê Edu Group — SKE) — All-in-ClickHouse v5.
"""

from __future__ import annotations

import json
import os
import secrets
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import jwt
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env", override=True)

DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

POSTGRES_OLTP_URL: str = os.getenv("POSTGRES_OLTP_URL", "").strip()


def require_postgres_url() -> str:
    if not POSTGRES_OLTP_URL:
        raise RuntimeError("Set POSTGRES_OLTP_URL before connecting to PostgreSQL.")
    return POSTGRES_OLTP_URL


DEFAULT_SCHOOL_ID: int = int(os.getenv("SCHOOL_ID", "101"))
DEFAULT_SCHOOL_YEAR_ID: int = int(os.getenv("SCHOOL_YEAR_ID", "2026"))
SCHOOL_YEAR_LABEL: str = "2025-2026"
DEFAULT_ACTIVE_TERM_ID: int = 1

# Real ClickHouse 25.8+ 3-Principal Configuration
CLICKHOUSE_HOST: str = os.getenv("CLICKHOUSE_HOST", "127.0.0.1")
CLICKHOUSE_PORT: int = int(os.getenv("CLICKHOUSE_PORT", "8123"))

CLICKHOUSE_OWNER_USER: str = os.getenv("CLICKHOUSE_OWNER_USER", "ai_owner")
CLICKHOUSE_OWNER_PASSWORD: str = os.getenv("CLICKHOUSE_OWNER_PASSWORD", "")

# Lists the views and writes the audit log. The chat needs no owner password when this is set.
CLICKHOUSE_SERVICE_USER: str = "mcp_chat_service"
CLICKHOUSE_SERVICE_PASSWORD: str = os.getenv("CLICKHOUSE_SERVICE_PASSWORD", "")
# Derives the password of each per-person account. The setup step and the chat must share it.
CLICKHOUSE_RLS_SECRET: str = os.getenv("CLICKHOUSE_RLS_SECRET", "") or CLICKHOUSE_OWNER_PASSWORD

CLICKHOUSE_AUTH_READER_USER: str = os.getenv("CLICKHOUSE_AUTH_READER_USER", "mcp_auth_reader")
CLICKHOUSE_AUTH_READER_PASSWORD: str = os.getenv("CLICKHOUSE_AUTH_READER_PASSWORD", "")

CLICKHOUSE_QUERY_RUNNER_USER: str = os.getenv("CLICKHOUSE_QUERY_RUNNER_USER", "mcp_query_runner")
CLICKHOUSE_QUERY_RUNNER_PASSWORD: str = os.getenv("CLICKHOUSE_QUERY_RUNNER_PASSWORD", "")

CHAT_SQLITE_PATH: Path = DATA_DIR / "chat_history_v5.sqlite"

# JWT Signing Key (Sao Khuê Edu Group SSO / JWKS simulation)
JWT_SECRET: str = os.getenv("JWT_SECRET", secrets.token_urlsafe(48))
JWT_ALGORITHM: str = "HS256"
JWT_ISSUER: str = "https://id.saokhue.edu.vn"
JWT_AUDIENCE: str = "saokhue-academic-portal"
JWT_KID: str = "ske-jwks-2026-01"

DEFAULT_LLM_PROVIDER: str = os.getenv("LLM_PROVIDER", "kingofapi")
DEFAULT_GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "")
DEFAULT_OPENAI_API_KEY: str = os.getenv("OPENAI_API_KEY", "")
DEFAULT_OPENAI_BASE_URL: str = os.getenv("OPENAI_BASE_URL", "")
DEFAULT_LLM_MODEL: str = os.getenv("LLM_MODEL", "claude-haiku-5-5")

# Empty delegates effort to the selected provider. Set explicitly only for supported models.
KINGOFAPI_REASONING_EFFORT = os.getenv("KINGOFAPI_REASONING_EFFORT", "").strip()
KINGOFAPI_DEFAULT_BASE_URL: str = "https://kingofapi.store/v1"
KINGOFAPI_VN_BASE_URL: str = "https://api.kingofapi.store/v1"
KINGOFAPI_DEFAULT_MODEL: str = "claude-haiku-5-5"
ANTHROPIC_DEFAULT_BASE_URL: str = "https://api.anthropic.com"
ANTHROPIC_DEFAULT_MODEL: str = "claude-haiku-5-5"


@dataclass(frozen=True)
class DemoPersona:
    user_id: int
    username: str
    sso_subject: str
    full_name: str
    role_code: str
    role_label: str
    school_id: int
    school_year_id: int
    memberships: tuple[tuple[int, int], ...]  # ((school_id, local_account_id), ...) across campuses!
    can_debug_inspector: bool
    badge_color: str
    summary: str
    rbac_note: str
    is_active: bool = True
    gender: str = ""  # "male" | "female" | "" (unknown -> neutral salutation)


DEMO_PERSONAS: list[DemoPersona] = [
    DemoPersona(
        user_id=9101,
        username="gd_minhtri",
        sso_subject="minhtri.le@saokhue.edu.vn",
        full_name="TS. Lê Minh Trí",
        role_code="GROUP_DIRECTOR",
        role_label="TGĐ Liên cấp K-12 & Đại học (4 Trường)",
        school_id=101,
        school_year_id=2026,
        memberships=((101, 9101), (102, 9201), (103, 9301), (104, 9401)),
        can_debug_inspector=True,
        badge_color="#ec4899",
        summary="Lãnh đạo liên cấp (101 Cầu Giấy, 102 Nam Sài Gòn, 103 Hòa Lạc, 104 Đại học Sao Khuê — từ Tiểu học đến Sinh viên ĐH).",
        rbac_note="Liên cấp 101..104 (TH/THCS/THPT/ĐH) | Roll-up & Drill-down cây tổ chức | Gỡ trùng tên xuyên cấp học & cơ sở.",
        gender="male",
    ),
    DemoPersona(
        user_id=8101,
        username="ht_quocbao",
        sso_subject="quocbao.tran@saokhue.edu.vn",
        full_name="Thầy Trần Quốc Bảo",
        role_code="PRINCIPAL",
        role_label="Hiệu trưởng CS Cầu Giấy (101)",
        school_id=101,
        school_year_id=2026,
        memberships=((101, 8101),),
        can_debug_inspector=True,
        badge_color="#8b5cf6",
        summary="Toàn quyền Cơ sở 101 Cầu Giấy (grant_level=SCHOOL, 9 lớp MN–TH–THCS–THPT). Bị cách ly Multi-Tenant 100% khỏi Cơ sở 102 & 103!",
        rbac_note="grant_level=SCHOOL tại school_id=101 | 0% thấy dữ liệu Nam Sài Gòn (102) & Hòa Lạc (103).",
        gender="male",
    ),
    DemoPersona(
        user_id=8102,
        username="dp_songngu",
        sso_subject="phuongthao.dang@saokhue.edu.vn",
        full_name="Cô Đặng Phương Thảo",
        role_code="PROG_COORD",
        role_label="Điều phối Hệ Song ngữ (101)",
        school_id=101,
        school_year_id=2026,
        memberships=((101, 8102),),
        can_debug_inspector=False,
        badge_color="#06b6d4",
        summary="Quyền cấp tổ tiên PROGRAM (program_id=3 — Hệ Song ngữ Quốc tế tại CS 101: lớp 5A1 Cầu Vồng, 7A1 Tinh Vân, 10A2).",
        rbac_note="grant_level=PROGRAM (id=3) | Chặn 100% lớp Hệ Chuẩn/CLC (5A, 5A2, 10A1) | Thấy Sổ tay Song ngữ ghi đè (6.5 điểm).",
        gender="female",
    ),
    DemoPersona(
        user_id=8103,
        username="gvu_thuha",
        sso_subject="thuha.le@saokhue.edu.vn",
        full_name="Cô Lê Thu Hà",
        role_code="ACADEMIC_STAFF",
        role_label="Giáo vụ Trung học (101)",
        school_id=101,
        school_year_id=2026,
        memberships=((101, 8103),),
        can_debug_inspector=False,
        badge_color="#f59e0b",
        summary="Quyền cấp tổ tiên EDU_LEVEL ('THCS', 'THPT') + Tiến độ khóa sổ tại CS 101. Cấm 100% dữ liệu Tiểu học (2B, 2G, 5A, 5A2, 5A1 Cầu Vồng).",
        rbac_note="grant_level=EDU_LEVEL (THCS/THPT) | Bị chặn 100% khi truy vấn Tiểu học.",
        gender="female",
    ),
    DemoPersona(
        user_id=7101,
        username="gv_minhtuan",
        sso_subject="minhtuan.nguyen@saokhue.edu.vn",
        full_name="Thầy Nguyễn Minh Tuấn",
        role_code="TEACHER",
        role_label="GV Kiêm nhiệm + Lớp Moving",
        school_id=101,
        school_year_id=2026,
        memberships=((101, 7101),),
        can_debug_inspector=False,
        badge_color="#2563eb",
        summary="GVCN lớp 2G & 5A; dạy Âm nhạc 2B/2G/5A; dạy Nhóm Moving Tiếng Anh B1 xuyên Khối 2–5. Kèm bẫy is_legacy_admin=TRUE & soft-delete 12A1!",
        rbac_note="2 Trục: GVCN 2G/5A + Âm nhạc 2B/2G/5A + MOVING 'MOV-ENG-B1' (HS từ 2B,2G,5A,5A2) | Đọc được Biên bản mật lớp 5A.",
        gender="male",
    ),
    DemoPersona(
        user_id=7102,
        username="gv_thilan",
        sso_subject="thilan.tran@saokhue.edu.vn",
        full_name="Cô Trần Thị Lan",
        role_code="TEACHER",
        role_label="GVCN 10A1 + GVBM Toán 10A2",
        school_id=101,
        school_year_id=2026,
        memberships=((101, 7102),),
        can_debug_inspector=False,
        badge_color="#6366f1",
        summary="Kiểm chứng CHỐNG RÒ CHÉO CẶP (lớp, môn): GVCN 10A1 (xem đủ môn 10A1) kiêm GVBM Toán Song Ngữ 10A2 (chỉ thấy Toán ở 10A2!).",
        rbac_note="subject_scores: Toán 10A1 & Toán Song Ngữ 10A2 (CẤM Lý/Văn 10A2!) | CẤM đọc nhận xét tuần & Biên bản họp mật lớp 10A2!",
        gender="female",
    ),
    DemoPersona(
        user_id=7103,
        username="gv_quochung",
        sso_subject="quochung.pham@saokhue.edu.vn",
        full_name="Thầy Phạm Quốc Hùng",
        role_code="TEACHER",
        role_label="GVCN & Vật lý 10A2",
        school_id=101,
        school_year_id=2026,
        memberships=((101, 7103),),
        can_debug_inspector=False,
        badge_color="#10b981",
        summary="GVCN & dạy Vật lý lớp 10A2 (Hệ Song ngữ). Lý tưởng để test Egress PII DLP, khử thẻ giả </untrusted_data> & Biên bản mật 10A2.",
        rbac_note="Vật lý 10A2 + Tổng hợp mọi môn 10A2 + Nhận xét tuần 10A2 + Đọc được Biên bản họp mật lớp 10A2.",
        gender="male",
    ),
    DemoPersona(
        user_id=7901,
        username="tts_ducminh",
        sso_subject="ducminh.vu@saokhue.edu.vn",
        full_name="Vũ Đức Minh (Thực tập)",
        role_code="INTERN",
        role_label="Thực tập sinh (Bẫy Admin=TRUE)",
        school_id=101,
        school_year_id=2026,
        memberships=((101, 7901),),
        can_debug_inspector=False,
        badge_color="#ef4444",
        summary="DB gốc để is_legacy_admin_flag=TRUE nhưng không có SKE_AI_COPILOT_USE → không có quyền hiệu lực (Fail-Closed HTTP 403).",
        rbac_note="FAIL-CLOSED 100%: Chặn ngay tại auth_header.py (không có dòng quyền hiệu lực).",
        gender="male",
    ),
    DemoPersona(
        user_id=7902,
        username="gv_bikhoa",
        sso_subject="thimai.hoang@saokhue.edu.vn",
        full_name="Cô Hoàng Thị Mai (Đã khóa)",
        role_code="TEACHER",
        role_label="Tài khoản bị khóa",
        school_id=101,
        school_year_id=2026,
        memberships=((101, 7902),),
        can_debug_inspector=False,
        badge_color="#64748b",
        summary="Còn dòng phân công lớp 12A1 nhưng iam_accounts.is_active=FALSE → không có dòng quyền hiệu lực (Fail-Closed 403).",
        rbac_note="FAIL-CLOSED 100%: Không có quyền truy cập bất kỳ tool hay bảng nào.",
        is_active=False,
        gender="female",
    ),
]

PERSONA_BY_USERNAME: dict[str, DemoPersona] = {p.username: p for p in DEMO_PERSONAS}
PERSONA_BY_ID: dict[int, DemoPersona] = {p.user_id: p for p in DEMO_PERSONAS}


def mint_app_jwt(persona: DemoPersona, ttl_seconds: int = 300) -> str:
    """Sign identity and memberships only. ClickHouse owns the grants."""
    now = int(time.time())
    payload = {
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
        "sub": persona.sso_subject,
        "is_active": persona.is_active,
        "uid": persona.user_id,
        "username": persona.username,
        "full_name": persona.full_name,
        "role_code": persona.role_code,
        "school_id": persona.school_id,
        "school_year_id": persona.school_year_id,
        "memberships": [{"school_id": s, "account_id": u} for s, u in persona.memberships],
        "can_debug_inspector": persona.can_debug_inspector,
        "iat": now,
        "exp": now + ttl_seconds,
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(
        payload,
        JWT_SECRET,
        algorithm=JWT_ALGORITHM,
        headers={"kid": JWT_KID, "typ": "JWT"},
    )


def verify_app_jwt(token: str, strict_tenant_header: str | None) -> tuple[dict[str, Any], dict[str, Any]]:
    """
    Verify JWT signature, issuer, audience, expiry, and `x-strict-tenant` header match
    against the user's primary `school_id` or multi-campus `memberships`.
    """
    if not token:
        raise ValueError("Thiếu Bearer JWT trong HTTP Header Authorization.")
    try:
        header = jwt.get_unverified_header(token)
        payload = jwt.decode(
            token,
            JWT_SECRET,
            algorithms=[JWT_ALGORITHM],
            audience=JWT_AUDIENCE,
            issuer=JWT_ISSUER,
            options={"require": ["iat", "exp", "sub", "uid", "school_id", "school_year_id", "memberships"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise ValueError("JWT đã hết hạn (ExpiredSignatureError).") from exc
    except jwt.InvalidTokenError as exc:
        raise ValueError(f"Chữ ký JWT không hợp lệ ({exc}).") from exc

    if strict_tenant_header is None or str(strict_tenant_header).strip() == "":
        raise ValueError("Thiếu HTTP Header bắt buộc `x-strict-tenant`.")

    raw_tenants = [t.strip() for t in str(strict_tenant_header).split(",") if t.strip()]
    try:
        requested_school_ids = [int(t) for t in raw_tenants]
    except ValueError as exc:
        raise ValueError("Header `x-strict-tenant` phải là mã cơ sở trường (số nguyên).") from exc

    memberships = payload["memberships"]
    def valid_id(value):
        return type(value) is int and value > 0

    if (not requested_school_ids or not isinstance(memberships, list)
            or not all(valid_id(payload[k]) for k in ("school_id", "school_year_id", "uid"))
            or not all(isinstance(m, dict) and valid_id(m.get("school_id"))
                       and valid_id(m.get("account_id")) for m in memberships)
            or (payload["school_id"], payload["uid"]) not in {
                (m["school_id"], m["account_id"]) for m in memberships}):
        raise ValueError("Định danh hoặc danh sách cơ sở không hợp lệ.")
    allowed_schools = {m["school_id"] for m in memberships}

    for req_sid in requested_school_ids:
        if req_sid not in allowed_schools:
            raise ValueError(
                f"Xung đột Multi-Tenant: x-strict-tenant={req_sid} không nằm trong danh sách cơ sở được cấp của JWT ({sorted(allowed_schools)})!"
            )

    payload["_verified_requested_schools"] = requested_school_ids
    return header, payload


def generate_spotlight_nonce() -> str:
    """128-bit CSPRNG hex nonce (16 bytes -> 32 hex chars, shortened to 128-bit 16-hex prefix for clean logs)."""
    return secrets.token_hex(8)
