"""Show the current school account's effective grants and a live, scoped RLS check."""
from __future__ import annotations

import re
from contextlib import contextmanager

from fastapi import APIRouter, HTTPException, Query, Request
from psycopg2.extensions import parse_dsn

from assistant_core.review import _words
from backend import live_schema
from backend.analytics_engine import engine
from backend.config import SCHOOL_SESSION, require_postgres_url
from backend.mcp_middleware.ast_firewall import parse_and_validate_sql
from backend.mcp_middleware.auth_header import check_current, school_scope
from backend.mcp_middleware.live_introspect import _MAX_ROWS, _check_size
from backend.mcp_middleware.schema_session import _visible
from backend.mcp_middleware.registry import VIRTUAL_TABLES, authorized_tables
from backend.mcp_middleware.view_rewriter import intersect_and_rewrite_ast
from backend.permission_source import source_database
from backend.school_permissions import _security

router = APIRouter()


def _school_account(request, persona, schema_id):
    # Only demo_session sets this after checking the loopback peer, host and origin.
    if (not SCHOOL_SESSION.get() or getattr(request.app.state, 'mcp_session', None) is not None
            or getattr(request.state, 'mcp_schema_subject', None) is not None
            or getattr(request.state, 'mcp_docs_space', None) is not None):
        raise HTTPException(403, 'Chỉ xem quyền trong phiên trường học cục bộ.')
    owner = live_schema._owner(request)
    with live_schema._LOCK:
        current = live_schema._CONNECTIONS.get(owner)
    # Reject a different source before get_schema could open a database reader.
    if current and (current['kind'] != 'school' or schema_id is None):
        raise live_schema.InvalidSchema(409, 'Cần chọn đúng kết nối trường học hiện tại.')
    if schema_id is None:
        return live_schema.default_persona(request, persona)
    connection, account, _ = live_schema.get_schema(request, schema_id, persona)
    if connection['kind'] != 'school':
        raise live_schema.InvalidSchema(403, 'Kết nối này không dùng quyền trường học.')
    return account


@contextmanager
def _validated_school(request, persona, schema_id):
    account = _school_account(request, persona, schema_id)
    scope = school_scope(account)
    check_current(scope)
    yield account, scope
    if _school_account(request, persona, schema_id) != account:
        raise HTTPException(409, 'Tài khoản đã thay đổi. Hãy tải lại quyền.')
    check_current(scope)


def _policies():
    # The same metadata checks as IAM refresh also verify the definer and its grants.
    policies, _, _ = _security(engine._get_client('owner'))
    return [dict(name=name, table='ai_core.' + table, filter=expression, applies_to=roles)
            for table, name, expression, roles, _, _ in policies]


def _score_probe(scope, allowed):
    # Compile exactly like query_data. Only an aggregate leaves the scoped runner.
    for name in ('subject_scores', 'student_all_subjects'):
        if name in allowed:
            sql = parse_and_validate_sql(f'SELECT count() AS visible_count FROM {name}', allowed_tables=allowed)
            plan = intersect_and_rewrite_ast(sql, scope)
            result = engine.execute_as_query_runner(plan.compiled_sql_clickhouse, plan.bound_params, scope=scope)
            return dict(view=VIRTUAL_TABLES[name]['clickhouse_view'], count=int(result['rows'][0]['visible_count']))
    return None


def _grants(scope):
    # v_auth_permission selects the bound year and mcp_permissions requires is_active=1.
    fields = ('school_id', 'user_id', 'school_name', 'domain', 'grant_level', 'edu_level_code',
              'program_id', 'program_name', 'grade_level_num', 'classroom_id', 'classroom_name',
              'moving_group_id', 'moving_group_name', 'subject_id', 'subject_name')
    return [dict(school_year_id=scope.school_year_id, is_active=1,
                 **{key: getattr(row, key) for key in fields}) for row in scope.grants]


@router.get('/api/debug/permissions')
def permissions(request: Request, persona: str = Query(min_length=1, max_length=128),
                schema_id: str | None = Query(None, pattern=r'^[A-Za-z0-9_-]{32}$')):
    with _validated_school(request, persona, schema_id) as (account, scope):
        try:
            database = source_database() or parse_dsn(require_postgres_url())['dbname']
            policies = _policies()
            allowed = authorized_tables(scope)
            tables = [dict(name=name, view=VIRTUAL_TABLES[name]['clickhouse_view'],
                           domains=sorted({row.domain for row in scope.grants_for_vtable(name)}))
                      for name in allowed]
            probe = _score_probe(scope, allowed)
        except Exception:
            # Driver errors can include credentials, query parameters or database principals.
            raise HTTPException(503, 'Không kiểm tra được quyền và chính sách ClickHouse.') from None
        return dict(source='ai_core.permission', database=database,
                    account=dict(username=account.username, full_name=account.full_name,
                                 role_label=account.role_label, school_year_label=account.year_label),
                    grants=_grants(scope), policies=policies, tables=tables, probe=probe)


# Query catalog metadata only. Neither defaults nor enum labels are safe to display.
_SCHOOL_COLUMNS = """
    SELECT table, name, left(type, 512)
    FROM system.columns
    WHERE database = {db:String} AND table IN (
        SELECT name FROM system.tables
        WHERE database = {db:String} AND is_temporary = 0
          AND engine NOT IN ('View', 'MaterializedView', 'LiveView', 'WindowView', 'Dictionary')
    )
    ORDER BY table, position
"""


def _public_identifier(name):
    # Extend the common schema filter with school identity fields and plural names.
    return (_visible(name) and not re.search(
        r'\b(sso\w*|oauth\w*|oidc|jwt|tokens?|secrets?|passwords?|sessions?|api ?keys?|'
        r'emails?|phones?|birth ?date|national ?id|full ?name|user ?name|guardian|student ?code)\b',
        _words(name)))


def _public_type(dtype):
    # Numeric parameters and common wrappers are structural. Enum labels, time zones
    # and field names in Tuple/Nested may contain arbitrary source text.
    if re.fullmatch(r'(?:(?:Nullable|LowCardinality|Array)\()*[A-Za-z0-9]+(?:\([0-9, ]+\))?\)*', dtype):
        return dtype
    return dtype.split('(', 1)[0]


def _school_tables(database):
    rows = engine._get_client('owner').query(
        _SCHOOL_COLUMNS + f' LIMIT {_MAX_ROWS + 1}', parameters={'db': database},
        settings={'readonly': 1, 'max_execution_time': 10, 'result_overflow_mode': 'throw'},
    ).result_rows
    tables = {}
    for table, name, dtype in _check_size(rows):
        if _public_identifier(table) and _public_identifier(name):
            tables.setdefault(table, []).append(dict(name=name, type=_public_type(dtype)))
    # A table name alone does not establish lineage to an MCP view.
    return [dict(name=name, columns=columns, views=[]) for name, columns in tables.items()]


@router.get('/api/debug/school-database')
def school_database(request: Request, persona: str = Query(min_length=1, max_length=128),
                    schema_id: str | None = Query(None, pattern=r'^[A-Za-z0-9_-]{32}$')):
    with _validated_school(request, persona, schema_id):
        try:
            database = source_database()
            if database is None:
                raise HTTPException(409, 'Nguồn Học vụ đang dùng PostgreSQL. Không có danh mục ClickHouse để xem.')
            tables = _school_tables(database)
            if source_database() != database:
                raise HTTPException(409, 'Nguồn Học vụ đã thay đổi. Hãy tải lại danh mục.')
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(503, 'Không đọc được cấu trúc cơ sở dữ liệu Học vụ trên ClickHouse.') from None
        return dict(database=database, tables=tables)
