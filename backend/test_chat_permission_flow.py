"""Offline school chat through the real HTTP, signed-ticket, ACL and SQL adapters."""
from contextlib import ExitStack
from dataclasses import replace
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import Mock, patch

import httpx

from backend import school_permissions as sync
from backend.analytics_engine import engine
from backend.app import app
from backend.chat_host import llm_agent as host
from backend.config import mint_app_jwt
from backend.mcp_middleware import auth_header as auth
from backend.mcp_middleware.registry import authorized_tables
from backend.school_accounts import accounts
from backend.test_school_session import Source


class ChatPermissionTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.addCleanup(auth.invalidate_scope_cache)
        auth.invalidate_scope_cache()
        stack.enter_context(patch.dict('os.environ', MCP_SCHOOL_DEMO='1'))
        self.db = Source()
        self.db.granted = {1}
        for name in ('fetch_school_accounts', 'fetch_permissions', 'fetch_auth_org_summary', 'ensure_principal'):
            stack.enter_context(patch.object(engine, name, getattr(self.db, name)))
        self.version = stack.enter_context(patch.object(engine, 'authorization_version', side_effect=self.db.authorization_version))
        stack.enter_context(patch.object(engine, 'log_audit'))
        stack.enter_context(patch('backend.schema_chat.remember', return_value='offline'))
        stack.enter_context(patch.object(host, 'load_session_state', return_value=([], {})))
        self.saved = stack.enter_context(patch.object(host, 'save_chat_turn'))
        stack.enter_context(patch.object(host.knowledge, 'bind_documents', return_value=None))
        stack.enter_context(patch.dict(host._RESPONSE_CACHE, clear=True))
        self.run = stack.enter_context(patch.object(engine, 'execute_as_query_runner', side_effect=self.query))
        self.model = stack.enter_context(patch.object(host, 'run_model', side_effect=self.answer))
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1:8000')
        self.addAsyncCleanup(self.client.aclose)
        self.body = dict(persona='user_1', message='Có bao nhiêu học sinh?', session_id='offline')
        self.model_body = dict(self.body, llm_provider='openai', llm_api_key='offline-key-for-tests')
        self.count = 53117
        self.invalidate_during_query = False
        self.sent = []

    def query(self, sql, parameters, *, scope):
        if self.invalidate_during_query:
            self.db.version = 'replaced'
            self.db.granted = {2}
        return dict(rows=[{'student_count': self.count}], columns=['student_count'],
                    db_user=scope.db_user, engine_mode='offline')

    async def answer(self, **options):
        step = await options['invoke']('query_data', {'sql': 'SELECT count() AS student_count FROM subject_scores'}, 1)
        self.sent.append(step['llm_text'])
        return 'Đã kiểm tra.', [step], {'result_ids': [1]}

    async def test_model_fallback_cache_and_change_of_school(self):
        headers = {'x-strict-tenant': '20', 'x-user-id': '2', 'x-school-id': '20', 'x-year-id': '2027'}
        for payload in (self.body, self.model_body):
            response = await self.client.post('/api/chat', json=payload, headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['primary_table']['rows'], [{'student_count': self.count}])
        first_key = response.json()['history_key']
        self.assertEqual(self.db.reads, 1)
        queries = self.run.call_args_list
        self.assertIn('ai_mcp.v_org_hierarchy', queries[0].args[0])
        self.assertIn('ai_mcp.v_subject_scores', queries[-1].args[0])
        for query in queries:
            self.assertEqual(query.args[1]['t0_schools'], [10])
            self.assertEqual(query.args[1]['ctx_year'], 2030)
            self.assertTrue(query.kwargs['scope'].db_user.startswith('mcp_q_'))
        stream = await self.client.post('/api/chat/stream', json=self.model_body)
        self.assertIn('response_cache_hit', stream.text)
        self.assertEqual(self.model.await_count, 1)
        self.db.version, self.db.granted, self.count = 'narrowed', {2}, 27
        latest = await self.client.post('/api/chat', json=self.model_body)
        self.assertEqual(latest.status_code, 200, latest.text)
        self.assertNotEqual(first_key, latest.json()['history_key'])
        self.assertEqual(self.model.await_count, 2)
        self.assertEqual(self.run.call_args.args[1]['t0_schools'], [20])
        self.assertNotIn('53117', latest.text)
        self.db.version, self.db.granted = 'revoked', set()
        denied = await self.client.post('/api/chat', json=self.model_body)
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(self.model.await_count, 2)

    async def test_revocation_during_sql_discards_model_input_stream_and_history(self):
        self.invalidate_during_query = True
        for i, body in enumerate((self.body, self.model_body)):
            self.db.version, self.db.granted = str(i), {1}
            response = await self.client.post('/api/chat/stream', json=body)
            self.assertIn('event: error', response.text)
            for hidden in ('53117', 'event: table_ready', 'event: answer_delta', 'event: wire_log'):
                self.assertNotIn(hidden, response.text)
        self.assertFalse(self.sent)
        self.saved.assert_not_called()
        self.assertFalse(host._RESPONSE_CACHE)

    async def test_policy_failure_blocks_even_a_warm_response(self):
        first = await self.client.post('/api/chat', json=self.model_body)
        self.assertEqual(first.status_code, 200)
        self.assertTrue(host._RESPONSE_CACHE)
        self.version.side_effect = RuntimeError('internal database error')
        response = await self.client.post('/api/chat', json=self.model_body)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('53117', response.text)
        self.assertNotIn('internal database error', response.text)
        self.assertEqual(self.model.await_count, 1)

    async def test_moving_group_does_not_authorize_class_rollups_or_other_domains(self):
        scope = auth.school_scope(accounts()['user_1'])
        moving = replace(scope.grants[0], grant_level='MOVING', moving_group_id='group-a', subject_id=18)
        scoped = replace(scope, grants=(moving,))
        self.assertEqual(authorized_tables(scoped), ['subject_scores'])
        self.assertEqual(scoped.to_public_scope_payload()['atomic_teaching_assignments'][0]['subject_id'], 18)
        only_notes = replace(moving, grant_level='CLASS', moving_group_id='', classroom_id=15,
                             domain='nhanxet_tuan', subject_id=0)
        self.assertEqual(set(authorized_tables(replace(scope, grants=(only_notes,)))), {'weekly_remarks', 'org_hierarchy'})
        with patch.object(engine, 'execute_as_query_runner', return_value={'rows': []}) as runner:
            type(engine).fetch_auth_org_summary(engine, [10], scope)
            self.assertIn('ai_mcp.v_org_hierarchy', runner.call_args.args[0])
            self.assertIs(runner.call_args.kwargs['scope'], scope)

    async def test_signed_mcp_rejects_scope_arguments_and_untrusted_debug_header(self):
        headers = {'Authorization': 'Bearer ' + mint_app_jwt(accounts()['user_1']),
                   'x-strict-tenant': '10', 'x-debug-inspector': '1'}
        args = {'sql': 'SELECT count() FROM subject_scores', 'user_id': 2}
        rpc = dict(method='tools/call', params=dict(name='query_data', arguments=args))
        self.assertEqual((await self.client.post('/mcp', json=rpc, headers=headers)).status_code, 400)
        self.run.assert_not_called()
        del args['user_id']
        response = await self.client.post('/mcp', json=rpc, headers=headers)
        self.assertFalse(response.json()['result']['_middleware_trace']['debug_sql_visible'])
        self.assertNotIn('bound_params', response.json()['result']['structuredContent'])


class PolicyValidationTests(TestCase):
    def test_exact_policy_binding_is_required(self):
        owner = Mock()
        definitions = {('permission', 'mcp_permissions'): 'SELECT active',
                       ('fact_academic_scores', 'mcp_scores'): 'SELECT scoped'}
        policies = [(table, name, expression[7:], ['mcp_rls'], 0, [], 0)
                    for (table, name), expression in definitions.items()]
        for field, invalid in [(0, 'permission'), (2, '1'), (3, ['other_role']), (4, 1), (5, ['other_role']), (6, 1)]:
            changed = list(policies[1])
            changed[field] = invalid
            owner.query.return_value.result_rows = [policies[0], tuple(changed)]
            with patch.object(sync, '_expected_definitions', return_value=definitions.copy()):
                with self.assertRaises(RuntimeError):
                    sync._security(owner)

    def test_direct_revoke_is_never_republished_by_chat(self):
        service = sync.SchoolPermissions()
        projection = SimpleNamespace(accounts=(), grants=('permitted',))
        db = Mock()
        with (patch.object(sync, 'source_database', return_value='school_full_test'),
              patch.object(sync, '_state', return_value=('iam', 'initial', 'policy')) as state,
              patch.object(sync, 'read_source'), patch.object(sync, 'project', return_value=projection),
              patch.object(sync, '_rows', return_value=projection.grants) as rows,
              patch.object(sync, '_security'), patch.object(sync, '_publish') as publish):
            service.refresh(db)
            state.return_value, rows.return_value = ('iam', 'revoked', 'policy'), ()
            for _ in range(2):
                with self.assertRaises(RuntimeError):
                    service.refresh(db)
            publish.assert_not_called()
