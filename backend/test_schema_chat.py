"""End-to-end DDL session tests, with an in-process HTTP transport and no external model."""
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException

from backend import live_schema as live
from backend.school_fixtures import fake_directory
from backend.app import app
from backend.company_docs import CompanyDocuments

PREFIX = '/api/live-schema'
CHAT = '/api/chat'
STREAM = CHAT + '/stream'
SQL = """CREATE TABLE gardens (id INTEGER PRIMARY KEY, area INTEGER, password_hash TEXT DEFAULT 'raw-value');
INSERT INTO gardens VALUES (5, 1000, 'never-executed'); -- private-comment"""
CONNECT = dict(sql=SQL, dialect='sqlite', persona='gv_thilan')
KEY = 'secret-key-for-schema'
MODEL = dict(llm_api_key=KEY, llm_provider='kingofapi', llm_model='gpt-6-luna')
MESSAGE = dict(persona=CONNECT['persona'], message='Bảng gardens có cột nào?')


def events(response):
    assert response.status_code == 200, response.text
    assert response.headers['content-type'].startswith('text/event-stream')
    return [(name.removeprefix('event: '), json.loads(body.removeprefix('data: ')))
            for name, body in (entry.splitlines() for entry in response.text.strip().split('\n\n'))]


class SchemaChatTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        fake_directory(self)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='https://127.0.0.1')
        self.addAsyncCleanup(self.client.aclose)
        self.school = self.mock('backend.app.handle_chat_request', new_callable=AsyncMock)
        self.model = self.mock('backend.chat_host.application.run_model', new_callable=AsyncMock)
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('MCP_SCHEMA_CONFIG', None)
        os.environ.pop('MCP_DOCS_DIR', None)

    def mock(self, name, **kwargs):
        target = patch(name, **kwargs)
        self.addCleanup(target.stop)
        return target.start()

    async def connect(self, **kwargs):
        response = await self.client.post(PREFIX + '/connect', json={**CONNECT, **kwargs})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertIn('HttpOnly', response.headers['set-cookie'])
        self.assertIn('Secure', response.headers['set-cookie'])
        self.assertIn('SameSite=strict', response.headers['set-cookie'])
        self.assertEqual(len(response.json()['schema_id']), 32)
        return response.json()

    async def fixture(self, name, **kwargs):
        ddl = (await self.client.get(PREFIX + '/' + name)).json()
        return await self.connect(sql=ddl['sql'], dialect=ddl['dialect'], **kwargs)

    async def denied(self, payload, status, *, invalid=True, headers=None):
        for url in (CHAT, STREAM):
            response = await self.client.post(url, json=payload, headers=headers)
            self.assertNotIn(KEY, response.text)
            self.assertNotIn('secret-error', response.text)
            if url == CHAT:
                self.assertEqual(response.status_code, status, response.text)
            else:
                [(event, error)] = events(response)
                self.assertEqual((event, error['status'], error['invalid_schema']), ('error', status, invalid))

    async def test_connect_requires_real_ddl_and_rejects_external_inputs(self):
        for fields in (dict(sql=''), dict(sql='\ufeff  '), dict(sql='DROP TABLE gardens;'),
                       dict(api_key=KEY), dict(reader='arbitrary'), dict(authenticated_subject='admin'),
                       dict(dialect='illegal'), dict(sql='á' * 140000), dict(persona='unknown'),
                       dict(persona='gv_bikhoa')):
            result = await self.client.post(PREFIX + '/connect', json={**CONNECT, **fields})
            self.assertIn(result.status_code, {403, 413, 422}, fields.keys())
            self.assertNotIn(KEY, result.text)
        for headers in ({'Origin': 'https://other'}, {'Sec-Fetch-Site': 'same-site'}):
            for route in ('demo', 'connection'):
                self.assertEqual((await self.client.get(PREFIX + '/' + route, headers=headers)).status_code, 403)
            result = await self.client.post(PREFIX + '/connect', json=CONNECT, headers=headers)
            self.assertEqual(result.status_code, 403)
        self.assertIsNone((await self.client.get(PREFIX + '/connection')).json()['schema_id'])

    async def test_no_partial_or_conflicting_binding_falls_back(self):
        for url in (CHAT, STREAM):
            for change in (dict(schema_id=1), dict(schema_id=None), dict(schema_id=''), dict(schema_id='%' * 32),
                           dict(schema_id='x' * 32, analysis_id='a' * 32, review_revision=1),
                           dict(schema_id='x' * 32, review_revision=None), dict(analysis_id=None),
                           dict(review_revision=None), dict(analysis_id='a' * 32, review_revision=1),
                           dict(analysis_id=None, review_revision=None)):
                response = await self.client.post(url, json={**MESSAGE, **MODEL, **change})
                self.assertEqual(response.status_code, 422)
                self.assertNotIn(KEY, response.text)
        self.model.assert_not_awaited()
        self.school.assert_not_awaited()

    async def test_metadata_only_and_reload_are_private(self):
        info = await self.connect()
        self.assertEqual((info['kind'], info['connected'], info['table_count']), ('metadata', False, 1))
        self.assertEqual((await self.client.get(PREFIX + '/connection')).json(), info)
        payload = {**MESSAGE, 'schema_id': info['schema_id']}
        body = (await self.client.post(CHAT, json=payload)).json()
        stream = dict(events(await self.client.post(STREAM, json=payload)))
        self.assertEqual(body['answer'], stream['done']['answer'])
        self.assertEqual(body['usage']['model_calls'], 0)
        self.assertEqual(body['tables'], [])
        self.assertIn('gardens', body['answer'])
        self.assertNotIn('password_hash', body['answer'])
        for private in ('raw-value', 'private-comment', 'never-executed', 'CREATE TABLE'):
            self.assertNotIn(private, str(live._CONNECTIONS) + repr(body) + repr(info))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='https://127.0.0.1') as other:
            self.assertIsNone((await other.get(PREFIX + '/connection')).json()['schema_id'])
            self.assertEqual((await other.post(CHAT, json=payload)).status_code, 404)
        self.model.assert_not_awaited()
        self.school.assert_not_awaited()

    async def test_origin_owner_persona_external_and_replacement(self):
        first = await self.connect()
        payload = {**MESSAGE, **MODEL, 'schema_id': first['schema_id']}
        await self.denied({**payload, 'persona': 'gd_minhtri'}, 403)
        for url in (CHAT, STREAM):
            self.assertEqual((await self.client.post(url, json=payload, headers={'Origin': 'https://evil.test'})).status_code, 403)
        with patch.dict(app.state._state, {'mcp_session': object()}):
            await self.denied(payload, 403)
            self.assertEqual((await self.client.post(PREFIX + '/connect', json=CONNECT)).status_code, 403)
        second = await self.connect()
        self.assertNotEqual(first['schema_id'], second['schema_id'])
        await self.denied(payload, 404)
        with live._LOCK:
            del live._CONNECTIONS[self.client.cookies[live._COOKIE]]
        await self.denied({**payload, 'schema_id': second['schema_id']}, 404)
        self.model.assert_not_awaited()
        self.school.assert_not_awaited()

    async def test_demo_uses_allowed_aggregate_on_both_transports(self):
        info = await self.fixture('demo')
        self.assertEqual((info['kind'], info['connected']), ('data', True))
        self.assertEqual((await self.client.get(PREFIX + '/connection')).json(), info)
        payload = {**MESSAGE, 'schema_id': info['schema_id'], 'message': 'Tổng doanh thu theo chi nhánh?'}
        body = (await self.client.post(CHAT, json=payload)).json()
        stream = dict(events(await self.client.post(STREAM, json=payload)))
        rows = body['tables'][0]['rows']
        self.assertEqual(rows, [{'branches.name': 'Hà Nội', 'sum_amount': 400000}])
        self.assertEqual(stream['table_ready']['tables'], body['tables'])
        self.assertNotIn('tables', stream['done'])
        self.assertEqual(stream['done']['schema_id'], info['schema_id'])
        self.model.assert_not_awaited()
        self.school.assert_not_awaited()

    async def test_demo_personas_cannot_impersonate_server_subject(self):
        os.environ['MCP_SCHEMA_CONFIG'] = 'not-available.json'
        info = await self.fixture('demo')
        self.assertFalse(info['connected'])
        payload = {**MESSAGE, 'schema_id': info['schema_id'], 'message': 'Tổng doanh thu theo chi nhánh?',
                   'mcp_schema_subject': 'admin', 'authenticated_subject': 'gd_minhtri'}
        result = await self.client.post(CHAT, json=payload, headers={'X-MCP-Schema-Subject': 'admin'})
        self.assertEqual(result.status_code, 403)
        self.assertNotIn('400000', result.text)
        with patch('backend.mcp_middleware.schema_reader.get_reader') as reader:
            reader.return_value = None
            await self.fixture('demo')
            self.assertIsNone(reader.call_args.kwargs['authenticated_subject'])

    async def test_registered_source_changes_invalidate_connection(self):
        info = await self.fixture('demo')
        payload = {**MESSAGE, **MODEL, 'schema_id': info['schema_id']}
        for reader in (None, SimpleNamespace(binding_id='changed-grant')):
            with patch('backend.mcp_middleware.schema_reader.get_reader', return_value=reader):
                self.assertIsNone((await self.client.get(PREFIX + '/connection')).json()['schema_id'])
                await self.denied(payload, 409)
        self.model.assert_not_awaited()

    async def test_chat_model_calls_only_the_schema_tools_and_uses_approved_endpoint(self):
        info = await self.connect()
        payload = {**MESSAGE, **MODEL, 'schema_id': info['schema_id']}

        async def run(**args):
            self.assertEqual(args['base_url'], 'https://api.kingofapi.store/v1')
            self.assertEqual(args['api_key'], KEY)
            self.assertEqual({t['name'] for t in args['tool_specs']}, {'describe_data', 'finish'})
            result = await args['invoke']('describe_data', {'tables': ['gardens']}, 1)
            self.assertFalse(result['is_error'])
            self.assertIn('gardens', repr(result))
            for forbidden in ('CREATE TABLE', 'never-executed', 'password_hash', 'raw-value'):
                self.assertNotIn(forbidden, args['scope_note'] + repr(result))
            return 'Đã kiểm tra gardens', [result], {'model_calls': 1, 'result_ids': []}

        self.model.side_effect = run
        body = (await self.client.post(CHAT, json=payload)).json()
        stream = dict(events(await self.client.post(STREAM, json=payload)))
        self.assertEqual(body['answer'], 'Đã kiểm tra gardens')
        self.assertEqual(body['answer'], stream['answer_delta']['delta'])
        self.assertNotIn(KEY, repr(stream) + repr(body) + repr(live._CONNECTIONS))
        self.assertEqual(self.model.await_count, 2)
        self.school.assert_not_awaited()

    async def test_data_tool_receives_scoped_reader_only(self):
        info = await self.fixture('demo')
        payload = {**MESSAGE, **MODEL, 'schema_id': info['schema_id'], 'message': 'Doanh thu?'}

        async def run(**args):
            result = await args['invoke']('query_data', {'table': 'orders', 'metric': 'sum', 'column': 'amount'}, 1)
            self.assertFalse(result['is_error'])
            self.assertNotIn('tenant_id', args['scope_note'])
            return 'Đã tổng hợp.', [result], {'model_calls': 2, 'result_ids': [1]}

        self.model.side_effect = run
        body = (await self.client.post(CHAT, json=payload)).json()
        self.assertEqual(body['primary_table']['rows'], [{'sum_amount': 400000}])
        self.school.assert_not_awaited()

    async def test_invalid_endpoint_and_raw_transport_errors_never_reach_user(self):
        info = await self.connect()
        payload = {**MESSAGE, **MODEL, 'schema_id': info['schema_id']}
        for change in (dict(llm_provider='agy_cli'), dict(llm_base_url='http://127.0.0.1'),
                       dict(llm_base_url='https://api.kingofapi.store.other/v1'),
                       dict(llm_base_url='https://kingofapi.store/v1?next=evil'), dict(llm_api_key='sk-ant-other'),
                       dict(llm_model='bad model')):
            await self.denied({**payload, **change}, 422, invalid=False)
        self.model.assert_not_awaited()
        for error in (RuntimeError('secret-error'), HTTPException(502, 'secret-error')):
            self.model.side_effect = error
            await self.denied(payload, 502, invalid=False)
        self.model.side_effect = None
        for reply in (KEY, '❌ secret-error'):
            self.model.return_value = (reply, [], {'model_calls': 1})
            await self.denied(payload, 502, invalid=False)
        self.school.assert_not_awaited()

    async def test_changed_during_model_call_cannot_release_answers_or_rows(self):
        async def replace(**kwargs):
            await self.connect()
            return dict(answer='secret-error', tables=[{'rows': [{'value': KEY}]}], usage={})

        with patch('backend.chat_host.application.ask_application', side_effect=replace) as ask:
            for url in (CHAT, STREAM):
                info = await self.connect()
                payload = {**MESSAGE, **MODEL, 'schema_id': info['schema_id']}
                response = await self.client.post(url, json=payload)
                self.assertNotIn('secret-error', response.text)
                self.assertNotIn(KEY, response.text)
                self.assertIsNone(ask.call_args.kwargs['emit'])
                if url == CHAT:
                    self.assertEqual(response.status_code, 404)
                else:
                    [(event, data)] = events(response)
                    self.assertEqual((event, data['invalid_schema']), ('error', True))

    async def test_school_sample_preserves_metadata_and_scoped_model(self):
        info = await self.fixture('sample')
        self.assertEqual((info['connected'], info['kind']), (True, 'school'))
        payload = {**MESSAGE, 'schema_id': info['schema_id'], 'message': 'Có bao nhiêu học sinh theo từng khối?'}
        schema = await self.client.post(CHAT, json={**payload, 'message': info['questions'][0]})
        self.assertIn('bảng', schema.json()['answer'])
        self.assertNotIn('Chưa kết nối', schema.text)
        local = (await self.client.post(CHAT, json=payload)).json()
        self.assertIn('API key', local['answer'])
        self.assertNotIn('Chưa kết nối', local['answer'])
        self.school.assert_not_awaited()
        self.school.return_value = dict(answer='Đã hỏi MCP trường.', tables=[], usage={'model_calls': 1},
                                        jwt_preview=KEY, steps=[KEY], session_id='private-school-session')
        for url in (CHAT, STREAM):
            result = await self.client.post(url, json={**payload, **MODEL, 'session_id': 'other-session'})
            self.assertNotIn(KEY, result.text)
            self.assertIn('Đã hỏi MCP trường.', result.text)
            self.assertNotIn('jwt_preview', result.text)
            self.assertNotIn('private-school-session', result.text)
            call = self.school.call_args.kwargs
            self.assertEqual(call['persona'].username, CONNECT['persona'])
            self.assertNotEqual(call['session_id'], 'other-session')
            self.assertIsNone(call['emit'])
            self.assertEqual(call['llm_config']['api_key'], KEY)
        no_session = await self.client.post(CHAT, json={**payload, **MODEL})
        self.assertEqual(no_session.json()['session_id'], '')
        self.model.assert_not_awaited()

    async def test_automatic_example_questions_work_offline(self):
        file = Path(__file__).resolve().parents[1] / 'examples' / 'automatic' / 'schema.sql'
        info = await self.connect(sql=file.read_text(encoding='utf-8-sig'), dialect='auto')
        self.assertEqual(info['kind'], 'metadata')
        for message in info['questions']:
            response = await self.client.post(CHAT, json={**MESSAGE, 'message': message,
                                                           'schema_id': info['schema_id']})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn('factories', response.json()['answer'])
            self.assertIn('production_runs', response.json()['answer'])
        self.assertIn('factory_id', response.json()['answer'])
        self.model.assert_not_awaited()
        self.school.assert_not_awaited()

    async def test_verified_server_principal_is_bound_even_with_same_persona(self):
        source = Path(__file__).resolve().parents[1] / 'examples' / 'mcp_schema'
        with TemporaryDirectory() as root:
            cfg = Path(root) / 'profile.json'
            cfg.write_bytes((source / 'profile.json').read_bytes())
            ddl = (source / 'retail.sql').read_text(encoding='utf-8-sig')
            (Path(root) / 'retail.sql').write_text(ddl, encoding='utf8')
            with closing(sqlite3.connect(Path(root) / 'retail.sqlite')) as db:
                db.executescript(ddl)
                db.executescript((source / 'seed.sql').read_text(encoding='utf-8-sig'))
            os.environ['MCP_SCHEMA_CONFIG'] = str(cfg)
            subject = 'gv_quochung'
            space = 'org_a'
            org = Path(root) / space
            org.mkdir()
            (org / 'benefits.md').write_text('Quy định đổi trả trong vòng 8 ngày.', encoding='utf8')
            os.environ['MCP_DOCS_DIR'] = root

            async def verified_app(scope, receive, send):
                scope.setdefault('state', {}).update(mcp_schema_subject=subject, mcp_docs_space=space)
                await app(scope, receive, send)

            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=verified_app),
                                         base_url='https://127.0.0.1') as client:
                info = (await client.post(PREFIX + '/connect', json={**CONNECT, 'sql': ddl})).json()
                self.assertEqual(info['kind'], 'data')
                payload = {**MESSAGE, 'schema_id': info['schema_id'], 'message': 'Tổng doanh thu?'}
                response = await client.post(CHAT, json=payload)
                self.assertEqual(response.json()['primary_table']['rows'], [{'sum_amount': 999999}])
                status = '/api/documents'
                binding = {k: payload[k] for k in ('persona', 'schema_id')}
                received = (await client.get(status, params=binding)).json()
                self.assertEqual(received['space'], space)
                self.assertFalse(received['editable'])
                self.assertEqual([f['source'] for f in received['files']], ['benefits.md'])
                search = {**payload, 'message': 'Quy định đổi trả là gì?', 'mcp_docs_space': 'org_b'}
                answer = (await client.post(CHAT, json=search)).json()
                self.assertIn('8 ngày', answer['answer'])
                self.assertEqual(answer['sources'][0]['source'], 'benefits.md')
                self.assertNotIn(subject, repr(answer))
                self.assertEqual((await client.get(status, params={'persona': CONNECT['persona']})).status_code, 403)
                self.assertEqual((await client.post(CHAT, json=MESSAGE)).status_code, 403)
                space = 'org_b'
                self.assertEqual((await client.get(status, params=binding)).status_code, 403)
                self.assertEqual((await client.post(CHAT, json=search)).status_code, 403)
                self.assertIsNone((await client.get(PREFIX + '/connection')).json()['schema_id'])
                space = 'org_a'
                subject = 'gd_minhtri'
                self.assertIsNone((await client.get(PREFIX + '/connection')).json()['schema_id'])
                self.assertEqual((await client.post(CHAT, json=payload)).status_code, 403)

    async def test_keyed_retail_uses_both_tools_and_omits_stale_evidence(self):
        info = await self.fixture('demo')
        payload = {**MESSAGE, **MODEL, 'schema_id': info['schema_id'],
                   'message': 'Tổng doanh thu và thời hạn đổi trả là bao lâu?'}
        with TemporaryDirectory() as root, patch('backend.company_docs.documents', CompanyDocuments(Path(root))):
            folder = Path(root) / 'retail'
            folder.mkdir()
            policy = folder / 'returns.md'
            policy.write_text('Thời hạn đổi trả là 3 ngày.', encoding='utf8')
            change = False

            async def model(**args):
                self.assertIn('search_documents', [t['name'] for t in args['tool_specs']])
                query = {'table': 'orders', 'metric': 'sum', 'column': 'amount'}
                rows = await args['invoke']('query_data', query, 1)
                doc = await args['invoke']('search_documents', {'query': 'đổi trả'}, 2)
                self.assertFalse(doc['is_error'])
                snippet = doc['structured']['hits'][0]['snippet']
                if change:
                    policy.write_text('Thời hạn đổi trả là 7 ngày.', encoding='utf8')
                return snippet, [rows, doc], {'model_calls': 2, 'result_ids': [1]}

            self.model.side_effect = model
            body = (await self.client.post(CHAT, json=payload)).json()
            self.assertEqual(body['primary_table']['rows'], [{'sum_amount': 400000}])
            self.assertEqual(body['tools_used'], ['query_data', 'search_documents'])
            self.assertEqual(body['sources'][0]['source'], 'returns.md')
            self.assertIn('3 ngày', body['answer'])
            change = True
            stale = dict(events(await self.client.post(STREAM, json=payload)))
            self.assertNotIn('table_ready', stale)
            self.assertEqual(stale['done']['sources'], [])
            self.assertNotIn('3 ngày', repr(stale))
            change = False
            fresh = dict(events(await self.client.post(STREAM, json=payload)))
            self.assertIn('7 ngày', fresh['done']['answer'])
            self.assertNotEqual(body['sources'], fresh['done']['sources'])
            self.assertEqual(fresh['table_ready']['tables'], body['tables'])
