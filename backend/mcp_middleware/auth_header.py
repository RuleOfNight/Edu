"""Verify the signed identity and bind immutable per-request grants."""
from __future__ import annotations

import hashlib
import time
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import Any, Iterator
from types import MappingProxyType

from cachetools import TTLCache

from backend import rls
from backend.analytics_engine import ClickHouseAllInEngine, engine as default_engine
from backend.config import DEFAULT_ACTIVE_TERM_ID, verify_app_jwt, mint_app_jwt
from backend.school_accounts import accounts, invalidate_accounts
from backend.mcp_middleware.registry import VIRTUAL_TABLE_TO_DOMAINS, VIRTUAL_TABLES

_SCOPES = TTLCache(maxsize=512, ttl=300)
_LOCK = threading.RLock()
_LOADERS = [threading.Lock() for _ in range(64)]
_generation = 0

_REQUEST_SCOPE_CTX: ContextVar["ImmutableExecutionScope | None"] = ContextVar(
    "mcp_immutable_execution_scope",
    default=None,
)


def invalidate_scope_cache() -> None:
    global _generation
    with _LOCK:
        _generation += 1
        _SCOPES.clear()
        invalidate_accounts()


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



def table_grants(grants, name):
    """A class headcount or rollup has no group ID to match a MOVING grant."""
    domains = VIRTUAL_TABLE_TO_DOMAINS.get(name, ())
    return tuple(g for g in grants
                 if (g.domain in domains or '__any__' in domains)
                 and (g.grant_level != 'MOVING' or name not in ('hierarchy_rollup', 'org_hierarchy')))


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
    year_label: str
    revision: str
    generation: int
    grants: tuple[ScopeGrant, ...]
    org_tree_summary: tuple[MappingProxyType, ...]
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

    def grants_for_vtable(self, vtable_name: str) -> tuple[ScopeGrant, ...]:
        return table_grants(self.grants, vtable_name)

    def allowed_school_ids_for_vtable(self, vtable_name: str) -> list[int]:
        return sorted({g.school_id for g in self.grants_for_vtable(vtable_name)})

    def describe_vtable_scope(self, vtable_name: str) -> str:
        matched = self.grants_for_vtable(vtable_name)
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
            "username": self.username,
            "full_name": self.full_name,
            "role_code": self.role_code,
            "federated_identities": [
                {"school_id": s, "local_account_id": u} for s, u in self.identity_pairs
            ],
            "school_year_id": self.school_year_id,
            "school_year_label": self.year_label,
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
            "full_name": self.full_name,
            "role_code": self.role_code,
            "identity_pairs": [{"school_id": s, "account_id": u} for s, u in self.identity_pairs],
            "uid_keys": list(self.uid_keys),
            "active_school_ids": list(self.active_school_ids),
            "school_year_id": self.school_year_id,
            "can_debug_inspector": self.can_debug_inspector,
            "db_principal_used": "mcp_auth_reader / ai_core.permission",
            "scope_fingerprint": self.scope_fingerprint,
            "scope_cache_hit": self.scope_cache_hit,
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


def require_same_scope(scope):
    """Nested MCP calls may narrow neither the identity nor change a turn's revision."""
    bound = _REQUEST_SCOPE_CTX.get()
    if bound is not None and bound.scope_fingerprint != scope.scope_fingerprint:
        raise MiddlewareError('Quyền đã thay đổi. Hãy hỏi lại.', stage='STEP_1_AUTH_SCOPE')
    return scope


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
        _, claims = verify_app_jwt(raw_jwt, strict_tenant_header)
    except ValueError as exc:
        raise MiddlewareError(str(exc), stage="STEP_1_AUTH_SCOPE", http_status=401) from exc

    # Validate the ticket and tenant header on every call, even on a cache hit.
    sid = claims.get('sid') or claims.get('jti') or hashlib.sha256(raw_jwt.encode()).hexdigest()
    if (not isinstance(sid, str) or not claims.get('is_active', True)
            or not isinstance(claims.get('username'), str) or not claims['sub']):
        raise MiddlewareError('Tài khoản không hoạt động.', stage='STEP_1_AUTH_SCOPE')
    pairs = tuple(sorted((m['school_id'], m['account_id']) for m in claims['memberships']))
    tenants = set(claims['_verified_requested_schools'])
    selected = tuple(p for p in pairs if p[0] in tenants)
    session = eng, sid
    # Serialize misses within a session, including switches to a different account.
    with _LOADERS[hash(session) % len(_LOADERS)]:
        try:
            with _LOCK:
                generation = _generation
            version = eng.authorization_version()
            account = accounts(eng, version).get(claims['username'])
            if (not account or not account.is_active or account.sso_subject != claims['sub']
                    or account.memberships != pairs or account.user_id != claims['uid']
                    or account.school_year_id != claims['school_year_id']
                    or account.school_id != claims['school_id']):
                raise MiddlewareError('Tài khoản hoặc cơ sở đã thay đổi.', stage='STEP_1_AUTH_SCOPE')
            key = account, selected, version, generation
            with _LOCK:
                prior = _SCOPES.get(session)
                if not prior or prior[0] != key:
                    _SCOPES.pop(session, None)
            if prior and prior[0] == key:
                scope = require_same_scope(prior[1])
                eng.ensure_principal(scope.db_user)
                with _LOCK:
                    if generation != _generation:
                        raise MiddlewareError('Quyền đã thay đổi.', stage='STEP_1_AUTH_SCOPE')
                return replace(scope, scope_cache_hit=True,
                               load_duration_ms=round((time.perf_counter()-t0)*1000, 2))
            scope = _load(eng, account, selected, version, generation, t0)
            check_current(scope, eng)
            with _LOCK:
                if generation != _generation:
                    raise MiddlewareError('Quyền đã thay đổi.', stage='STEP_1_AUTH_SCOPE')
                _SCOPES[session] = key, scope
            return scope
        except MiddlewareError:
            raise
        except Exception:
            raise MiddlewareError('Không đọc được quyền ClickHouse.', stage='STEP_1_AUTH_SCOPE', http_status=503) from None


def _load(eng, account, pairs, version, generation, start):
    year, subject = account.school_year_id, account.sso_subject
    keys = tuple(f'{s}:{u}' for s, u in pairs)
    grants = tuple(ScopeGrant(identity_key=f"{row['school_id']}:{row['user_id']}", **row)
                   for row in eng.fetch_permissions(subject, year, keys)
                   if (row['school_id'], row['user_id']) in pairs)
    if not grants:
        raise MiddlewareError('Tài khoản không có quyền trong phạm vi yêu cầu.', stage='STEP_1_AUTH_SCOPE')
    schools = tuple(sorted({g.school_id for g in grants}))
    # The fingerprint changes even after a revoke followed by an equivalent grant.
    fingerprint = hashlib.sha256(repr((account, pairs, grants, version, generation)).encode()).hexdigest()
    scope = ImmutableExecutionScope(
        user_id=account.user_id, username=account.username, sso_subject=subject,
        full_name=account.full_name, role_code=account.role_code, primary_school_id=account.school_id,
        school_year_id=year, year_label=account.year_label, default_term_id=DEFAULT_ACTIVE_TERM_ID,
        can_debug_inspector=account.can_debug_inspector, identity_pairs=pairs, uid_keys=keys,
        active_school_ids=schools, revision=version, generation=generation, grants=grants,
        org_tree_summary=(), scope_fingerprint=fingerprint, scope_cache_hit=False,
        load_duration_ms=round((time.perf_counter()-start)*1000, 2),
    )
    require_same_scope(scope)
    eng.ensure_principal(scope.db_user)
    org = eng.fetch_auth_org_summary(scope.allowed_school_ids_for_vtable('org_hierarchy'), scope)
    return replace(scope, org_tree_summary=tuple(MappingProxyType(dict(r)) for r in org))


def check_current(scope, engine=default_engine):
    try:
        current = engine.authorization_version()
    except Exception:
        raise MiddlewareError('Không xác minh được quyền.', stage='STEP_1_AUTH_SCOPE', http_status=503) from None
    with _LOCK:
        if scope.generation != _generation or scope.revision != current:
            raise MiddlewareError('Quyền đã thay đổi. Hãy hỏi lại.', stage='STEP_1_AUTH_SCOPE')


def school_scope(account):
    tenants = ','.join(str(s) for s, _ in account.memberships)
    return authenticate_and_load_scope('Bearer ' + mint_app_jwt(account), tenants)
