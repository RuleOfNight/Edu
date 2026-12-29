"""Read only the fields used to authorize school accounts, never student or credential data."""
from __future__ import annotations

import os
from contextlib import closing

import psycopg2

from backend.config import clickhouse_demo, require_postgres_url
from backend.school_accounts import snapshot_database


COLUMNS = {
    'org_schools': 'id, group_id, name',
    'org_programs': 'id, name',
    'org_academic_years': 'id, label, is_current',
    'iam_accounts': 'id, school_id, sso_subject, username, full_name, is_active, deleted_at',
    'iam_roles': 'id, school_id, role_code, name, is_active, deleted_at',
    'iam_account_roles': 'id, role_id, account_id, is_active, deleted_at',
    'iam_permissions': 'id, code, is_action, env_enabled, deleted_at',
    'iam_role_permissions': 'id, role_id, permission_id, is_active, deleted_at',
    'iam_account_permissions': 'id, school_id, account_id, permission_id, scoped_program_id, is_active, deleted_at',
    'hr_faculty_profiles': 'id, school_id, account_id, deleted_at',
    'hr_qualified_subjects': 'id, school_id, faculty_profile_id, subject_id, deleted_at',
    'acad_classrooms': 'id, school_id, academic_year_id, edu_level_code, program_id, name, deleted_at',
    'acad_subjects': 'id, group_id, edu_level_code, name, deleted_at',
    'acad_class_curricula': 'id, classroom_id, subject_id',
    'acad_class_assignments': 'id, classroom_id, qualified_subject_id, assignment_type, deleted_at',
    'acad_moving_groups': 'id, school_id, academic_year_id, edu_level_code, subject_id, name, deleted_at',
    'acad_moving_instructors': 'id, moving_group_id, faculty_profile_id, deleted_at',
}


def source_database():
    mode = os.getenv('MCP_PERMISSION_SOURCE', 'clickhouse').strip().lower()
    if clickhouse_demo() or mode == 'clickhouse':
        return snapshot_database()
    if mode == 'postgres':
        return None
    raise ValueError('MCP_PERMISSION_SOURCE must be clickhouse or postgres')


def read_source(owner, db):
    if db is not None:
        return {name: list(owner.query(f'SELECT {cols} FROM {db}.{name} ORDER BY id').named_results())
                for name, cols in COLUMNS.items()}
    # Send one statement, obtaining a consistent snapshot even on a high latency link.
    sql = ' UNION ALL '.join(
        f"SELECT '{table}', row_to_json(r) FROM (SELECT {fields} FROM public.{table} ORDER BY id) AS r"
        for table, fields in COLUMNS.items())
    result = {table: [] for table in COLUMNS}
    with closing(psycopg2.connect(require_postgres_url(), connect_timeout=6,
                                  options='-c statement_timeout=15000')) as conn:
        conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
        with conn.cursor() as cur:
            cur.execute(sql)
            for name, row in cur:
                result[name].append(row)
    return result
