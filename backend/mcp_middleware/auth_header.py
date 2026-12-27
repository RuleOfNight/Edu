"""Verify the signed identity and bind immutable per-request grants."""
from __future__ import annotations

import hashlib
import json
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Iterator

from cachetools import TTLCache
from pydantic import BaseModel, ConfigDict, Field, PositiveInt
from typing import Literal

from backend import rls
from backend.analytics_engine import ClickHouseAllInEngine, engine as default_engine
from backend.config import DEFAULT_ACTIVE_TERM_ID, SCHOOL_YEAR_LABEL, verify_app_jwt
from backend.mcp_middleware.registry import VIRTUAL_TABLE_TO_DOMAINS, VIRTUAL_TABLES

_ORG_CACHE: TTLCache = TTLCache(maxsize=512, ttl=30)

_REQUEST_SCOPE_CTX: ContextVar["ImmutableExecutionScope | None"] = ContextVar(
    "mcp_immutable_execution_scope",
    default=None,
)


def invalidate_scope_cache() -> None:
    _ORG_CACHE.clear()


class MiddlewareError(Exception):
    def __init__(
        self,
        message: str,
        stage: str,
        http_status: int = 403,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.stage = stage
        self.http_status = http_status
        self.details = details or {}


@dataclass(frozen=True, slots=True)
class ScopeGrant:
    identity_key: str
    school_id: int
    school_name: str
    user_id: int
    domain: str
    grant_level: str          # GROUP | SCHOOL | EDU_LEVEL | PROGRAM | GRADE | CLASS | MOVING
    edu_level_code: str
    program_id: int
    program_name: str
    grade_level_num: int
    classroom_id: int
    classroom_name: str
    moving_group_id: str
    moving_group_name: str
    subject_id: int
    subject_name: str



class Permission(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    school_id: PositiveInt = Field(le=2**32-1)
    user_id: PositiveInt
    school_name: str = ""
    domains: list[str] = Field(min_length=1)
    grant_level: Literal["GROUP", "SCHOOL", "EDU_LEVEL", "PROGRAM", "GRADE", "CLASS", "MOVING"]
    edu_level_code: str = ""
    program_id: int = Field(default=0, ge=0, lt=2**32)
    program_name: str = ""
    grade_level_num: int = Field(default=-99, ge=-32768, le=32767)
    classroom_id: int = Field(default=0, ge=0, lt=2**32)
    classroom_name: str = ""
    moving_group_id: str = ""
    moving_group_name: str = ""
    subject_id: int = Field(default=0, ge=0, lt=2**32)
    subject_name: str = ""


class DemoPermissionSeed(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    year: PositiveInt
    permissions: list[Permission]

    def expand(self, year, pairs) -> tuple[ScopeGrant, ...]:
        if self.year != year:
            raise ValueError("Wrong seed year")
        grants = []
        known = {d for ds in VIRTUAL_TABLE_TO_DOMAINS.values() for d in ds} - {"__any__"}
        for g in self.permissions:
            if (g.school_id, g.user_id) not in pairs:
                continue
            required = {"PROGRAM": g.program_id, "CLASS": g.classroom_id,
                        "EDU_LEVEL": g.edu_level_code, "GRADE": g.grade_level_num != -99,
                        "MOVING": g.moving_group_id}
            if not required.get(g.grant_level, True):
                raise ValueError("Missing restriction")
            for domain in g.domains:
                if domain not in known:
                    raise ValueError("Unknown domain")
                grants.append(ScopeGrant(identity_key=f"{g.school_id}:{g.user_id}", domain=domain,
                                         **g.model_dump(exclude={"domains"})))
        return tuple(grants)


@dataclass(frozen=True, slots=True)
class ImmutableExecutionScope:
    user_id: int
    username: str
    sso_subject: str
    full_name: str
    role_code: str
    primary_school_id: int
    school_year_id: int
    default_term_id: int
    can_debug_inspector: bool
    identity_pairs: tuple[tuple[int, int], ...]    # ((school_id, local_user_id), ...)
    uid_keys: tuple[str, ...]                      # ("101:9101", "102:9201", ...)
    active_school_ids: tuple[int, ...]             # (101, 102, 103)
    jwt_header: dict[str, Any]
    jwt_claims: dict[str, Any]
    grants: tuple[ScopeGrant, ...]
    org_tree_summary: tuple[dict[str, Any], ...]
    scope_fingerprint: str
    scope_cache_hit: bool
    load_duration_ms: float

    @property
    def db_user(self) -> str:
        return rls.principal(self.sso_subject, self.school_year_id, self.identity_pairs)

    @property
    def school_id(self) -> int:
        return self.primary_school_id

    @property
    def scope_hash(self) -> str:
        return self.scope_fingerprint

    def allowed_school_ids_for_vtable(self, vtable_name: str) -> list[int]:
        req_domains = VIRTUAL_TABLE_TO_DOMAINS.get(vtable_name, [])
        if not req_domains:
            return []
        if "__any__" in req_domains:
            return sorted({g.school_id for g in self.grants})
        dom_set = set(req_domains)
        return sorted({g.school_id for g in self.grants if g.domain in dom_set})

    def describe_vtable_scope(self, vtable_name: str) -> str:
        req_domains = VIRTUAL_TABLE_TO_DOMAINS.get(vtable_name, [])
        if "__any__" in req_domains:
            matched = list(self.grants)
        else:
            matched = [g for g in self.grants if g.domain in set(req_domains)]
        if not matched:
            return "Không có quyền"

        parts: list[str] = []
        seen: set[str] = set()
        for g in matched:
            if g.grant_level in ("GROUP", "SCHOOL"):
                lbl = f"Toàn cơ sở {g.school_id} ({g.school_name})"
            elif g.grant_level == "EDU_LEVEL":
                lbl = f"CS {g.school_id} · Cấp {g.edu_level_code}"
            elif g.grant_level == "PROGRAM":
                lbl = f"CS {g.school_id} · {g.program_name}"
            elif g.grant_level == "GRADE":
                lbl = f"CS {g.school_id} · Khối {g.grade_level_num}"
            elif g.grant_level == "MOVING":
                lbl = f"Moving '{g.moving_group_name}'" + (f" ({g.subject_name})" if g.subject_name else "")
            else:
                lbl = f"Lớp {g.classroom_name}" + (f" ({g.subject_name})" if g.subject_id > 0 else " (Tất cả môn)")
            if lbl not in seen:
                seen.add(lbl)
                parts.append(lbl)
        return " | ".join(parts)

    def to_public_scope_payload(self, data_version_at: str | None = None) -> dict[str, Any]:
        """
        Compact Hierarchical Scope Tree returned by `get_my_scope()`.
        Even for a 3-campus Group Director, stays compact (~45-65 tokens) with ZERO thousand-ID class dumps!
        """
        campuses: dict[int, dict[str, Any]] = {}
        for row in self.org_tree_summary:
            sid = int(row["school_id"])
            c_entry = campuses.setdefault(
                sid,
                {
                    "school_id": sid,
                    "school_name": row["school_name"],
                    "edu_levels": set(),
                    "grades": set(),
                    "total_classrooms": 0,
                },
            )
            c_entry["edu_levels"].add(row["edu_level_code"])
            c_entry["grades"].add(int(row["grade_level_num"]))
            c_entry["total_classrooms"] += int(row["classroom_count"])

        campus_summaries = [
            {
                "school_id": sid,
                "school_name": info["school_name"],
                "edu_levels": sorted(info["edu_levels"]),
                "grades": sorted(info["grades"]),
                "total_classrooms": info["total_classrooms"],
            }
            for sid, info in sorted(campuses.items())
        ]

        vtables_summary: dict[str, Any] = {}
        for vt_name in VIRTUAL_TABLES:
            sids = self.allowed_school_ids_for_vtable(vt_name)
            if not sids:
                continue
            vtables_summary[vt_name] = {
                "allowed": len(sids) > 0,
                "school_ids": sids,
                "effective_scope": self.describe_vtable_scope(vt_name),
            }

        homeroom_classes = sorted({
            f"{g.classroom_name} (CS {g.school_id})"
            for g in self.grants
            if g.domain in ("nhanxet_tuan", "nhanxet_gvcn_th", "nhanxet_gvcn_thcs_thpt")
            and g.grant_level == "CLASS"
            and g.classroom_name
        })
        atomic_teaching_pairs = [
            {
                "school_id": g.school_id,
                "grant_type": g.grant_level,
                "target": g.moving_group_name if g.grant_level == "MOVING" else g.classroom_name,
                "target_id": g.moving_group_id if g.grant_level == "MOVING" else g.classroom_id,
                "subject_id": g.subject_id,
                "subject_name": g.subject_name or "Tất cả môn",
            }
            for g in self.grants
            if g.domain in ("diem_mon_th", "diem_mon_thcs_thpt")
            and g.grant_level in ("CLASS", "MOVING")
        ]

        return {
            "sso_subject": self.sso_subject,
            "username": self.username,
            "full_name": self.full_name,
            "role_code": self.role_code,
            "federated_identities": [
                {"school_id": s, "local_account_id": u} for s, u in self.identity_pairs
            ],
            "school_year_id": self.school_year_id,
            "school_year_label": SCHOOL_YEAR_LABEL,
            "default_academic_term_id": self.default_term_id,
            "grant_levels": sorted({g.grant_level for g in self.grants}),
            "campus_hierarchy_summary": campus_summaries,
            "homeroom_classes": homeroom_classes,
            "atomic_teaching_assignments": atomic_teaching_pairs,
            "virtual_tables": vtables_summary,
            "scope_fingerprint": self.scope_fingerprint,
            "db_auth_principal": "signed JWT",
            "data_version_at": data_version_at,
        }

    def to_trace_dict(self) -> dict[str, Any]:
        return {
            "user_id": self.user_id,
            "username": self.username,
            "sso_subject": self.sso_subject,
            "full_name": self.full_name,
            "role_code": self.role_code,
            "identity_pairs": [{"school_id": s, "account_id": u} for s, u in self.identity_pairs],
            "uid_keys": list(self.uid_keys),
            "active_school_ids": list(self.active_school_ids),
            "school_year_id": self.school_year_id,
            "can_debug_inspector": self.can_debug_inspector,
            "jwt_header": self.jwt_header,
            "jwt_claims": self.jwt_claims,
            "db_principal_used": "mcp_auth_reader / ai_core.permission",
            "scope_fingerprint": self.scope_fingerprint,
            "scope_cache_hit": False,
            "org_cache_hit": self.scope_cache_hit,
            "permission_source": "ai_core.permission",
            "query_principal": self.db_user,
            "load_duration_ms": self.load_duration_ms,
            "grant_count": len(self.grants),
            "coarsest_grant_levels": sorted({g.grant_level for g in self.grants}),
            "permission_rows": [
                {
                    "identity_key": g.identity_key,
                    "school_id": g.school_id,
                    "domain": g.domain,
                    "grant_level": g.grant_level,
                    "edu_level_code": g.edu_level_code,
                    "program_name": g.program_name,
                    "classroom_name": g.classroom_name,
                    "moving_group_name": g.moving_group_name,
                    "subject_name": g.subject_name or "*",
                }
                for g in self.grants
            ],
            "vtable_effective_scopes": {
                vt: self.describe_vtable_scope(vt) for vt in VIRTUAL_TABLES
            },
        }


def get_current_scope() -> ImmutableExecutionScope:
    """Retrieve the request-bound ImmutableExecutionScope from ContextVar (Fail-Closed if unbound)."""
    scope = _REQUEST_SCOPE_CTX.get()
    if scope is None or not scope.grants:
        raise MiddlewareError(
            "FAIL-CLOSED: Request chưa gắn ExecutionScope hợp lệ trong ContextVar.",
            stage="STEP_1_AUTH_SCOPE",
            http_status=403,
        )
    return scope


@contextmanager
def bind_execution_scope(scope: ImmutableExecutionScope) -> Iterator[ImmutableExecutionScope]:
    """Bind `ImmutableExecutionScope` to the current async task's ContextVar and reset cleanly on exit."""
    token = _REQUEST_SCOPE_CTX.set(scope)
    try:
        yield scope
    finally:
        _REQUEST_SCOPE_CTX.reset(token)


def authenticate_and_load_scope(
    authorization_header: str | None,
    strict_tenant_header: str | None,
    target_engine: ClickHouseAllInEngine | None = None,
) -> ImmutableExecutionScope:
    t0 = time.perf_counter()
    eng = target_engine or default_engine

    if not authorization_header or not authorization_header.lower().startswith("bearer "):
        raise MiddlewareError(
            "Thiếu hoặc sai định dạng Header `Authorization: Bearer <JWT>`.",
            stage="STEP_1_AUTH_SCOPE",
            http_status=401,
        )
    raw_jwt = authorization_header.split(" ", 1)[1].strip()

    try:
        jwt_header, jwt_claims = verify_app_jwt(raw_jwt, strict_tenant_header)
    except ValueError as exc:
        raise MiddlewareError(str(exc), stage="STEP_1_AUTH_SCOPE", http_status=401) from exc

    uid = int(jwt_claims["uid"])
    primary_school_id = int(jwt_claims["school_id"])
    school_year_id = int(jwt_claims["school_year_id"])
    sso_subject = str(jwt_claims.get("sub", ""))
    username = str(jwt_claims.get("username", f"uid_{uid}"))
    full_name = str(jwt_claims.get("full_name", username))
    role_code = str(jwt_claims.get("role_code", "UNKNOWN"))
    can_debug = bool(jwt_claims.get("can_debug_inspector", False))

    requested_schools = set(jwt_claims.get("_verified_requested_schools") or [primary_school_id])
    raw_memberships = jwt_claims.get("memberships") or [
        {"school_id": primary_school_id, "account_id": uid}
    ]

    active_pairs = tuple(sorted(
        (m["school_id"], m["account_id"]) for m in raw_memberships
        if m["school_id"] in requested_schools
    ))

    uid_keys = tuple(f"{s}:{u}" for s, u in active_pairs)
    jwt_claims.pop("access", None)  # Legacy tickets cannot grant access.
    if not sso_subject or not jwt_claims.get("is_active", True):
        raise MiddlewareError("Tài khoản không hoạt động.", stage="STEP_1_AUTH_SCOPE")
    try:
        rows = eng.fetch_permissions(sso_subject, school_year_id, uid_keys)
        grants = tuple(ScopeGrant(identity_key=f"{row['school_id']}:{row['user_id']}", **row)
                       for row in rows if (row["school_id"], row["user_id"]) in active_pairs)
    except Exception as exc:
        raise MiddlewareError("Không đọc được quyền ClickHouse.", stage="STEP_1_AUTH_SCOPE", http_status=503) from exc
    if not grants:
        raise MiddlewareError(f"Tài khoản {username} không có quyền trong phạm vi yêu cầu.",
                              stage="STEP_1_AUTH_SCOPE", http_status=403)
    cache_key = (tuple(sorted({g.school_id for g in grants})), school_year_id, sso_subject, uid_keys)
    org_rows = _ORG_CACHE.get(cache_key)
    scope_cache_hit = org_rows is not None
    if org_rows is None:
        org_rows = eng.fetch_auth_org_summary(list(cache_key[0]), school_year_id)
        _ORG_CACHE[cache_key] = org_rows
    load_ms = round((time.perf_counter() - t0) * 1000, 2)

    active_sids = tuple(sorted({g.school_id for g in grants}))
    fp_payload = sso_subject + json.dumps(
        [
            [g.identity_key, g.domain, g.grant_level, g.edu_level_code, g.program_id,
             g.grade_level_num, g.classroom_id, g.moving_group_id, g.subject_id, school_year_id]
            for g in grants
        ],
        separators=(",", ":"),
    )
    scope_fp = hashlib.sha256(fp_payload.encode("utf-8")).hexdigest()[:20]

    return ImmutableExecutionScope(
        user_id=uid,
        username=username,
        sso_subject=sso_subject,
        full_name=full_name,
        role_code=role_code,
        primary_school_id=primary_school_id,
        school_year_id=school_year_id,
        default_term_id=DEFAULT_ACTIVE_TERM_ID,
        can_debug_inspector=can_debug,
        identity_pairs=active_pairs,
        uid_keys=uid_keys,
        active_school_ids=active_sids,
        jwt_header=jwt_header,
        jwt_claims=jwt_claims,
        grants=grants,
        org_tree_summary=tuple(org_rows),
        scope_fingerprint=scope_fp,
        scope_cache_hit=scope_cache_hit,
        load_duration_ms=load_ms,
    )
