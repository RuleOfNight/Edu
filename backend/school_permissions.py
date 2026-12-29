"""Maintain the IAM-derived ClickHouse authorization table. Dry run by default."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import threading
import time
from collections import Counter
from uuid import uuid4

from backend.permission_policy import Grant, project
from backend.permission_source import COLUMNS, read_source, source_database


_STAGE = 'ai_core.permission_publish'
_TARGET = 'ai_core.permission'
_EXCHANGE = f'EXCHANGE TABLES {_TARGET} AND {_STAGE}'


def _digest(value):
    return hashlib.sha256(repr(value).encode()).hexdigest()


def _state(owner, db):
    """Watch every dependency, including empty tables and replacements with identical part names."""
    from backend.analytics_engine import AI_MCP_VIEWS
    parameters = {'db': db or '', 'names': list(COLUMNS), 'views': [*AI_MCP_VIEWS, 'v_auth_permission']}
    rows = owner.query("""
        SELECT database, name, engine, toString(uuid), toString(cityHash64(create_table_query))
        FROM system.tables WHERE (database = {db:String} AND name IN {names:Array(String)})
          OR (database = 'ai_core' AND name = 'permission')
        UNION ALL
        SELECT database, table, '', name, concat(toString(data_version), ':', hex(hash_of_all_files))
        FROM system.parts WHERE active AND ((database = {db:String} AND table IN {names:Array(String)})
          OR (database = 'ai_core' AND table = 'permission'))
        UNION ALL
        SELECT 'security', short_name, '', toString(id),
               toString(tuple(table, select_filter, is_restrictive, apply_to_list, apply_to_all, apply_to_except))
        FROM system.row_policies WHERE database='ai_core' AND table IN ('permission','fact_academic_scores')
        UNION ALL
        SELECT 'security', name, '', 'view', hex(SHA256(create_table_query))
        FROM system.tables WHERE database='ai_mcp' AND name IN {views:Array(String)}
        UNION ALL
        SELECT 'security', 'grant', '', '', toString(tuple(user_name, role_name, access_type, database,
                                                          table, column, is_partial_revoke, grant_option))
        FROM system.grants WHERE user_name IN ('mcp_rls', 'mcp_auth_reader') OR role_name='mcp_query_views'
          OR startsWith(user_name, 'mcp_q_')
        UNION ALL
        SELECT 'security', 'role', '', '', toString(tuple(user_name, role_name, granted_role_name))
        FROM system.role_grants WHERE user_name IN ('mcp_rls', 'mcp_auth_reader') OR role_name='mcp_query_views'
          OR (startsWith(user_name, 'mcp_q_') AND (granted_role_name != 'mcp_query_views' OR with_admin_option))
    """, parameters=parameters).result_rows
    tables = {row[1] for row in rows if row[2] == 'MergeTree'}
    if tables != ({'permission'} | (set(COLUMNS) if db else set())):
        raise RuntimeError('Incomplete IAM or permission table set')
    return (_digest(sorted(r for r in rows if r[0] == db)),
            _digest(sorted(r for r in rows if r[0] == 'ai_core')),
            _digest(sorted(r for r in rows if r[0] == 'security')))


def _expected_definitions(owner):
    """Ask the server to format the checked-in expressions without executing any DDL."""
    from backend.analytics_engine import AI_MCP_VIEWS, INIT_SQL_PATH, _split_sql_statements
    names = {*AI_MCP_VIEWS, 'v_auth_permission'}
    expected = {}
    for stmt in _split_sql_statements(INIT_SQL_PATH.read_text(encoding='utf8')):
        if stmt.startswith('CREATE ROW POLICY OR REPLACE '):
            _, _, _, _, _, name, _, table, *_ = stmt.split()
            expr = stmt.split('SELECT USING', 1)[1].rsplit('TO mcp_rls', 1)[0]
            expected[(table.removeprefix('ai_core.'), name)] = 'SELECT ' + expr
        elif stmt.startswith('CREATE OR REPLACE VIEW ai_mcp.'):
            name = stmt.split()[4].removeprefix('ai_mcp.')
            if name in names:
                expected[name] = stmt.replace('CREATE OR REPLACE VIEW', 'CREATE VIEW', 1)
    if set(expected) != names | {('permission', 'mcp_permissions'), ('fact_academic_scores', 'mcp_scores')}:
        raise RuntimeError('Missing authorization definitions')
    formatted = owner.query('SELECT formatQuerySingleLine(arrayJoin(%(definitions)s))',
                            parameters={'definitions': list(expected.values())}).result_rows
    return dict(zip(expected, (row[0] for row in formatted), strict=True))


def _security(owner):
    expected = _expected_definitions(owner)
    policies = owner.query("""
        SELECT table, short_name, select_filter, apply_to_list, apply_to_all, apply_to_except, is_restrictive
        FROM system.row_policies WHERE database='ai_core' AND table IN ('permission','fact_academic_scores')
        ORDER BY ALL
    """).result_rows
    if len(policies) != 2:
        raise RuntimeError('Missing or additional native ClickHouse row policies')
    for table, name, expr, roles, everyone, excluded, restrictive in policies:
        if (roles != ['mcp_rls'] or everyone or excluded or restrictive or not expr
                or expected.pop((table, name), None) != 'SELECT ' + expr):
            raise RuntimeError('Invalid native ClickHouse row policy')
    views = owner.query("""
        SELECT name, create_table_query FROM system.tables
        WHERE database='ai_mcp' AND engine='View' AND name IN {names:Array(String)} ORDER BY name
    """, parameters={'names': list(expected)}).result_rows
    # ClickHouse 25.8 persists the window function first_value as its alias any.
    def canonical(query):
        return query.replace('first_value(p.doc_title) OVER', 'any(p.doc_title) OVER')
    if {k: canonical(v) for k, v in views} != {k: canonical(v) for k, v in expected.items()}:
        raise RuntimeError('Invalid scoped ClickHouse view')
    grants = owner.query("""
        SELECT coalesce(user_name, role_name), database, table,
               access_type='SELECT' AND isNull(column) AND NOT is_partial_revoke AND NOT grant_option
        FROM system.grants WHERE user_name IN ('mcp_rls', 'mcp_auth_reader') OR role_name='mcp_query_views'
          OR startsWith(user_name, 'mcp_q_')
        UNION ALL
        SELECT '', '', '', 0 FROM system.role_grants
        WHERE user_name IN ('mcp_rls', 'mcp_auth_reader') OR role_name='mcp_query_views'
          OR (startsWith(user_name, 'mcp_q_') AND (granted_role_name != 'mcp_query_views' OR with_admin_option))
    """).result_rows
    required = {('mcp_rls', 'ai_core', table) for table in (
        'permission', 'agg_hierarchy_rollup', 'dim_org_entities', 'dim_students', 'fact_academic_scores',
        'fact_program_rubrics', 'homeroom_reviews', 'rag_child_chunks', 'rag_parent_sections',
        'score_entry_progress', 'weekly_notes')}
    required.add(('mcp_auth_reader', 'ai_mcp', 'v_auth_permission'))
    required.update(('mcp_query_views', 'ai_mcp', name) for name in expected if name != 'v_auth_permission')
    optional = {('mcp_auth_reader', 'ai_mcp', name) for name in ('v_auth_school_accounts', 'v_auth_org_summary')}
    active = {row[:3] for row in grants if row[3]}
    if (not required <= active or len(active) != len(grants)
            or any(user != 'mcp_query_views' or db != 'ai_mcp' or not table
                   or not table.startswith('v_') or table.startswith('v_auth_')
                   for user, db, table in active - required - optional)):
        raise RuntimeError('Invalid ClickHouse authorization grants')
    return [row[:6] for row in policies], views, sorted(active)


def _rows(owner, table):
    return tuple(sorted(Grant(*r) for r in owner.query(f"SELECT {', '.join(Grant._fields)} FROM {table}").result_rows))


def _publish(owner, auth_reader, expected, before, db):
    """CREATE without IF NOT EXISTS gives concurrent writers exclusive ownership of staging."""
    security = _security(owner)
    owner.command(f'CREATE TABLE {_STAGE} AS {_TARGET}')
    exchanged = False
    switching = False
    backup = 'ai_core.permission_backup_' + uuid4().hex
    try:
        if expected:
            owner.insert(_STAGE, list(expected), column_names=list(Grant._fields))
        if _rows(owner, _STAGE) != expected:
            raise RuntimeError('Staged authorization rows do not match IAM')
        if _state(owner, db) != before or db != source_database():
            raise RuntimeError('Authorization changed during projection')
        switching = True
        owner.command(_EXCHANGE)
        exchanged = True
        current = _state(owner, db)
        if (current[0] != before[0] or current[2] != before[2] or db != source_database()
                or _rows(owner, _TARGET) != expected or _security(owner) != security):
            raise RuntimeError('Authorization verification failed after exchange')
        if expected:
            sample = expected[0]
            keys = [f'{sample.school_id}:{sample.user_id}']
            actual = auth_reader.query("""
                SELECT * FROM ai_mcp.v_auth_permission(p_subject={sub:String},
                    p_year_id={year:UInt32}, p_keys={keys:Array(String)})
            """, parameters={'sub': sample.sso_subject, 'year': sample.school_year_id, 'keys': keys}).result_rows
            if sorted(actual) != [r for r in expected if r[:4] == sample[:4]]:
                raise RuntimeError('Authorized view disagrees with projection')
        owner.command(f'RENAME TABLE {_STAGE} TO {backup}')
        return current, backup
    except Exception:
        # Unknown DDL outcome on timeout. Never drop a table that may now contain the prior ACL.
        if switching and not exchanged:
            raise
        if exchanged:
            owner.command(_EXCHANGE)
        owner.command(f'DROP TABLE {_STAGE} SYNC')
        raise


def _report(previous, projection):
    old, new = Counter(previous), Counter(projection.grants)
    return dict(previous=len(previous), generated=len(projection.grants),
                subjects=len({r.sso_subject for r in new}), accounts=len({r.user_id for r in new}),
                added=sum((new - old).values()), removed=sum((old - new).values()),
                scopes=dict(Counter(g.grant_level for g in projection.grants)))


class SchoolPermissions:
    """One projection per stable source revision. No authorization survives a failed refresh."""

    def __init__(self):
        self.lock = threading.Lock()
        self._state = None
        self._accounts = ()
        self._revision = ''
        self._verified_grants = None
        self._expires = 0.0

    def refresh(self, engine, *, force=False):
        with self.lock:
            owner = engine._get_client('owner')
            db = source_database()
            state = _state(owner, db)
            if (not force and self._state == (db, state)
                    and (db is not None or time.monotonic() < self._expires)):
                return self._revision
            self._state = None
            self._accounts = ()
            interval = int(os.getenv('MCP_PERMISSION_REFRESH_SECONDS', '30'))
            if not 1 <= interval <= 300:
                raise ValueError('Invalid IAM refresh interval')
            projection = project(read_source(owner, db))
            current = _rows(owner, _TARGET)
            if current != projection.grants:
                # A direct revoke must survive the next chat, even after a failed refresh.
                # Only a new IAM snapshot or an empty first install can trigger a write.
                if self._verified_grants != _digest(current) and (current or self._verified_grants is not None):
                    raise RuntimeError('Permission table differs from verified IAM. Reconcile explicitly.')
                state, _ = _publish(owner, engine._get_client('auth_reader'), projection.grants, state, db)
            else:
                _security(owner)
            if _state(owner, db) != state or source_database() != db:
                raise RuntimeError('Authorization changed during refresh')
            self._accounts = projection.accounts
            self._state = db, state
            self._verified_grants = _digest(projection.grants)
            self._revision = _digest((self._state, projection.accounts, self._verified_grants))
            self._expires = time.monotonic() + interval
            return self._revision

    def account_rows(self):
        with self.lock:
            if self._state is None:
                raise RuntimeError('Missing verified school account directory')
            return self._accounts


def main():
    from backend.analytics_engine import engine
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Atomically replace divergent local permission rows')
    parser.add_argument('--compare-postgres', action='store_true', help='Require matching read-only PostgreSQL data')
    args = parser.parse_args()
    try:
        db = source_database()
        owner = engine._get_client('owner')
        before = _state(owner, db)
        projection = project(read_source(owner, db))
        report = _report(_rows(owner, _TARGET), projection)
        report.update(source='clickhouse' if db else 'postgres', applied=False)
        if args.compare_postgres:
            if not db or projection != project(read_source(None, None)):
                raise RuntimeError('Source comparison failed')
            report['postgres_equal'] = True
        if before != _state(owner, db) or source_database() != db:
            raise RuntimeError('Authorization changed during validation')
        _security(owner)
        if args.apply and (report['added'] or report['removed']):
            _, report['backup'] = _publish(owner, engine._get_client('auth_reader'), projection.grants, before, db)
            report['applied'] = True
        print(json.dumps(report, sort_keys=True))
    except Exception as exc:
        # Driver exception strings can contain DSNs or query parameters.
        raise SystemExit(f'Permission refresh failed ({type(exc).__name__}). Check IAM, RLS and staging state.') from None


if __name__ == '__main__':
    main()
