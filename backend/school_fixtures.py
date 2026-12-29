"""Minimal offline identities for tests of existing SQLite and schema fixtures."""
from unittest.mock import patch

from backend.school_accounts import SchoolAccount


def fixture_account(username='gv_thilan', *, uid=1, role='TEACHER', active=True, pairs=None):
    return SchoolAccount(uid, username, 'subject-' + username, 'Test ' + username, role, role,
                         101, 2026, '2025-2026', pairs or ((101, uid),), active)


def directory():
    return {name: fixture_account(name, uid=i) for i, name in enumerate((
        'gv_thilan', 'gv_quochung', 'tts_ducminh', 'gd_minhtri', 'gv_minhtuan', 'ht_quocbao'), 1)}


def fake_directory(test):
    # These offline fixtures also exercise external schemas and non-ClickHouse readers.
    demo = patch.dict('os.environ', MCP_SCHOOL_DEMO='1', MCP_CLICKHOUSE_DEMO='0')
    demo.start()
    test.addCleanup(demo.stop)
    fixture = directory()
    fixture['gd_minhtri'] = fixture_account('gd_minhtri', uid=4, role='GROUP_DIRECTOR', pairs=((101, 4), (102, 7)))
    fixture['ht_quocbao'] = fixture_account('ht_quocbao', uid=6, role='PRINCIPAL')
    for target in ('backend.mcp_middleware.schema_reader.accounts', 'backend.live_schema.accounts',
                   'backend.feedback.accounts', 'backend.document_routes.accounts', 'backend.app.accounts'):
        stub = patch(target, return_value=fixture)
        stub.start()
        test.addCleanup(stub.stop)
    for target in ('backend.schema_chat.school_scope', 'backend.schema_chat.check_current'):
        stub = patch(target)
        mock = stub.start()
        mock.return_value.scope_fingerprint = 'offline'
        test.addCleanup(stub.stop)
    return fixture
