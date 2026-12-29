"""Offline checks for local, same-session permission diagnostics."""
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import httpx

from backend import live_schema
from backend.analytics_engine import engine
from backend.app import app
from backend.mcp_middleware.auth_header import invalidate_scope_cache
from backend.test_school_session import Source


URL = '/api/debug/permissions'
ORIGIN = 'http://127.0.0.1:8000'


POLICIES = [
    ('permission', 'mcp_permissions', 'is_active = 1 AND currentUser() = ...', ['mcp_rls'], False, []),
    ('fact_academic_scores', 'mcp_scores', 'real_score_filter', ['mcp_rls'], False, []),
]


class PermissionDebugTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        env = patch.dict('os.environ', MCP_SCHOOL_DEMO='1', MCP_CLICKHOUSE_DEMO='1', MCP_PERMISSION_SOURCE='clickhouse',
                         MCP_SCHOOL_DATABASE='school_full_test')
        env.start()
        self.addCleanup(env.stop)
        invalidate_scope_cache()
        self.addCleanup(invalidate_scope_cache)
        self.db = Source()
        for attr in ('authorization_version', 'fetch_school_accounts', 'fetch_permissions',
                     'fetch_auth_org_summary', 'ensure_principal'):
            self.stub(attr, side_effect=getattr(self.db, attr))
        self.owner = self.stub('_get_client')
        security = patch('backend.permission_debug._security', return_value=(POLICIES, [], []))
        self.security = security.start()
        self.addCleanup(security.stop)
        self.runner = self.stub('execute_as_query_runner', return_value={'rows': [{'visible_count': 123}]})
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN)
        self.addAsyncCleanup(self.client.aclose)

    def stub(self, method, **kwargs):
        stub = patch.object(engine, method, **kwargs)
        self.addCleanup(stub.stop)
        return stub.start()

    async def get(self, persona='user_1', **params):
        return await self.client.get(URL, params=dict(persona=persona, **params))

    def bind(self, kind='school'):
        owner, schema_id = 'o' * 32, 's' * 32
        self.client.cookies.set(live_schema._COOKIE, owner)
        binding = dict(kind=kind, schema_id=schema_id, persona='user_1', subject=None,
                       docs_space=None, origin=ORIGIN, catalog={'dialect': 'clickhouse'})
        with live_schema._LOCK:
            live_schema._CONNECTIONS[owner] = binding
        self.addCleanup(live_schema._CONNECTIONS.pop, owner, None)
        return binding

    async def test_effective_grants_scoped_count_and_fresh_data(self):
        response = await self.get()
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.owner.assert_called_once_with('owner')
        self.security.assert_called_once_with(self.owner.return_value)
        self.owner.return_value.query.assert_not_called()
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertEqual(data['database'], 'school_full_test')
        self.assertEqual(data['source'], 'ai_core.permission')
        self.assertEqual(data['account'], dict(username='user_1', full_name='Person 1',
                                              role_label='TEACHER', school_year_label='2029-30'))
        self.assertEqual([(r['school_id'], r['user_id']) for r in data['grants']], [(10, 1), (20, 2)])
        for row in data['grants']:
            self.assertEqual((row['school_year_id'], row['is_active']), (2030, 1))
            self.assertNotIn('sso_subject', row)
        for secret in ('@example.test', 'mcp_q_', 'identity_key', 'memberships'):
            self.assertNotIn(secret, response.text)
        tables = {t['name']: t for t in data['tables']}
        self.assertEqual(tables['subject_scores']['domains'], ['diem_mon_th'])
        self.assertNotIn('weekly_remarks', tables)
        self.assertEqual(data['policies'][1], dict(name='mcp_scores', table='ai_core.fact_academic_scores',
                                                   filter='real_score_filter', applies_to=['mcp_rls']))
        self.assertEqual(data['probe'], dict(view='ai_mcp.v_subject_scores', count=123))
        sql, params = self.runner.call_args.args
        self.assertIn('ai_mcp.v_subject_scores', sql)
        self.assertEqual(params, dict(t0_schools=[10, 20], t0_years=[2030], ctx_year=2030, t0_terms=[1, 2]))
        self.assertEqual(self.runner.call_args.kwargs['scope'].username, 'user_1')
        self.runner.return_value = {'rows': [{'visible_count': 0}]}
        self.assertEqual((await self.get()).json()['probe']['count'], 0)
        self.assertEqual(self.security.call_count, 2)
        switched = (await self.get('user_3')).json()
        self.assertEqual([r['user_id'] for r in switched['grants']], [3])
        self.assertEqual(self.runner.call_args.kwargs['scope'].username, 'user_3')

    async def test_no_scores_and_no_grants(self):
        grants = self.db.fetch_permissions('one@example.test', 2030, [])
        for grant in grants:
            grant['domain'] = 'nhanxet_tuan'
        with patch.object(engine, 'fetch_permissions', return_value=grants):
            response = await self.get()
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIsNone(response.json()['probe'])
        self.assertEqual((await self.get('user_4')).status_code, 403)
        self.runner.assert_not_called()

    async def test_moving_group_does_not_extend_to_classroom_or_rollup(self):
        moving, classroom = self.db.fetch_permissions('one@example.test', 2030, [])
        moving.update(grant_level='MOVING', moving_group_id='1fdbfe9d-6d43-4d7b-839e-d12bd6707e5a',
                      subject_id=45, subject_name='English')
        classroom.update(domain='nhanxet_tuan', grant_level='CLASS', classroom_id=7)
        with patch.object(engine, 'fetch_permissions', return_value=[moving, classroom]):
            response = await self.get()
        self.assertEqual(response.status_code, 200, response.text)
        tables = {t['name']: t['domains'] for t in response.json()['tables']}
        self.assertEqual(tables['org_hierarchy'], ['nhanxet_tuan'])
        self.assertNotIn('hierarchy_rollup', tables)
        self.assertEqual(tables['subject_scores'], ['diem_mon_th'])
        self.assertEqual(self.runner.call_args.args[1]['t0_schools'], [10])

    async def test_binding_must_match_browser_and_account(self):
        binding = self.bind()
        self.assertEqual((await self.get()).status_code, 409)
        self.assertEqual((await self.get(schema_id='x' * 32)).status_code, 404)
        self.assertEqual((await self.get('user_3', schema_id=binding['schema_id'])).status_code, 403)
        self.assertEqual((await self.get(schema_id=binding['schema_id'])).status_code, 200)
        for kind in ('data', 'metadata', 'live'):
            binding['kind'] = kind
            self.assertEqual((await self.get()).status_code, 409)
            self.assertEqual((await self.get(schema_id=binding['schema_id'])).status_code, 409)
        self.runner.assert_called_once()

    async def test_reject_external_sessions_and_raw_permission_rows(self):
        with patch.object(app.state, 'mcp_session', object(), create=True):
            self.assertEqual((await self.get()).status_code, 403)
        with patch.dict('os.environ', MCP_SCHOOL_DEMO='0'):
            self.assertEqual((await self.get()).status_code, 403)
        foreign = await self.client.get(URL, params=dict(persona='user_1'), headers={'Origin': 'https://foreign.test'})
        self.assertEqual(foreign.status_code, 403)
        inspect = self.stub('inspect_ai_core_table')
        self.assertEqual((await self.client.get('/api/explorer/ai-core/permission')).status_code, 403)
        inspect.assert_not_called()
        self.owner.assert_not_called()
        self.runner.assert_not_called()

    async def test_revocation_and_replaced_binding_discard_result(self):
        def revoke(*_args, **_kwargs):
            self.db.version = 'revoked'
            return {'rows': [{'visible_count': 314159}]}

        self.runner.side_effect = revoke
        response = await self.get()
        self.assertEqual(response.status_code, 403)
        self.assertNotIn('314159', response.text)
        binding = self.bind()

        def replace_binding(*_args, **_kwargs):
            binding.update(schema_id='x' * 32)
            return {'rows': [{'visible_count': 314159}]}

        self.runner.side_effect = replace_binding
        response = await self.get(schema_id=binding['schema_id'])
        self.assertEqual(response.status_code, 404)
        self.assertNotIn('314159', response.text)

    async def test_driver_errors_and_postgres_credentials_stay_private(self):
        with patch.dict('os.environ', MCP_CLICKHOUSE_DEMO='0', MCP_PERMISSION_SOURCE='postgres'), patch(
                'backend.permission_debug.require_postgres_url', return_value='postgresql://u:secret@host/iam_test'):
            response = await self.get()
            self.assertEqual(response.json()['database'], 'iam_test')
            self.assertNotIn('secret', response.text)
        self.runner.side_effect = RuntimeError('private clickhouse credentials')
        response = await self.get()
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('private', response.text)
        self.runner.reset_mock()
        self.security.side_effect = RuntimeError('private policy details')
        response = await self.get()
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('private', response.text)
        self.runner.assert_not_called()

    async def catalog(self, persona='user_1', **params):
        return await self.client.get('/api/debug/school-database', params=dict(persona=persona, **params))

    async def test_catalog_uses_only_current_database_metadata(self):
        query = self.owner.return_value.query
        query.return_value.result_rows = [
            ('acad_classrooms', 'id', 'UInt64'),
            ('acad_classrooms', 'grade', 'Nullable(Decimal(10, 2))'),
            ('acad_classrooms', 'status', "Enum8('private@host.test' = 1)"),
            ('acad_classrooms', 'extra', 'Tuple(sso_subject String)'),
            ('iam_accounts', 'school_id', 'Int32'),
            ('iam_credentials', 'id', 'Int32'),
            ('auth_refresh_tokens', 'id', 'Int32'),
            ('private', 'password', 'String'),
            *[('iam_accounts', field, 'String') for field in ('email', 'sso_subject', 'session_id', 'token',
              'leaked_guardian_phone_trap', 'full_name', 'password_hash', 'apiKey', 'national_id', 'birth_date')],
        ]
        response = await self.catalog(database='untrusted_db')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertEqual(response.json(), dict(database='school_full_test', tables=[
            dict(name='acad_classrooms', views=[], columns=[dict(name='id', type='UInt64'),
                 dict(name='grade', type='Nullable(Decimal(10, 2))'), dict(name='status', type='Enum8'),
                 dict(name='extra', type='Tuple')]),
            dict(name='iam_accounts', views=[], columns=[dict(name='school_id', type='Int32')]),
        ]))
        query.assert_called_once()
        sql, = query.call_args.args
        self.assertIn('FROM system.tables', sql)
        self.assertIn('FROM system.columns', sql)
        self.assertNotIn('count(', sql.lower())
        self.assertNotIn('school_full_', sql)
        self.assertEqual(query.call_args.kwargs['parameters'], {'db': 'school_full_test'})
        self.assertEqual(query.call_args.kwargs['settings']['readonly'], 1)
        self.runner.assert_not_called()
        query.return_value.result_rows = [('org_schools', 'id', 'Int32')]
        self.assertEqual((await self.catalog()).json()['tables'][0]['name'], 'org_schools')

    async def test_catalog_requires_current_school_connection_and_local_grant(self):
        with patch.object(app.state, 'mcp_session', object(), create=True):
            self.assertEqual((await self.catalog()).status_code, 403)
        self.assertEqual((await self.catalog('user_4')).status_code, 403)
        binding = self.bind('data')
        sid = binding['schema_id']
        self.assertEqual((await self.catalog(schema_id=sid)).status_code, 409)
        binding['kind'] = 'school'
        self.assertEqual((await self.catalog()).status_code, 409)
        self.assertEqual((await self.catalog('user_3', schema_id=sid)).status_code, 403)
        self.owner.assert_not_called()
        query = self.owner.return_value.query
        query.return_value.result_rows = [('org_schools', 'id', 'Int32')]
        self.assertEqual((await self.catalog(schema_id=sid)).status_code, 200)

        def replace_binding(*args, **kwargs):
            binding.update(schema_id='x' * 32)
            return query.return_value

        query.side_effect = replace_binding
        response = await self.catalog(schema_id=sid)
        self.assertEqual(response.status_code, 404)
        self.assertNotIn('org_schools', response.text)

    async def test_catalog_refuses_postgres_errors_and_mid_read_changes(self):
        with patch.dict('os.environ', MCP_CLICKHOUSE_DEMO='0', MCP_PERMISSION_SOURCE='postgres'):
            response = await self.catalog()
            self.assertEqual(response.status_code, 409)
            self.assertIn('PostgreSQL', response.text)
        self.owner.assert_not_called()
        query = self.owner.return_value.query
        query.side_effect = RuntimeError('private details')
        response = await self.catalog()
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('private', response.text)
        query.side_effect = None
        query.return_value.result_rows = [('org_schools', 'id', 'Int32')]
        with patch('backend.permission_debug.source_database', side_effect=['school_full_a', 'school_full_b']):
            response = await self.catalog()
            self.assertEqual(response.status_code, 409)
            self.assertNotIn('org_schools', response.text)

        def revoke(*args, **kwargs):
            self.db.version = 'revoked'
            return query.return_value

        query.side_effect = revoke
        response = await self.catalog()
        self.assertEqual(response.status_code, 403)
        self.assertNotIn('org_schools', response.text)
