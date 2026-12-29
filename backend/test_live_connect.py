"""Exercise local database sessions with actual SQLite metadata and no paid model calls."""
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import httpx

from backend import live_schema
from backend.school_fixtures import fake_directory
from backend.app import app

ORIGIN = 'http://127.0.0.1:8000'
BASE = '/api/live-schema/'
CONNECT = BASE + 'database'
STATUS = BASE + 'connection'
DISCONNECT = BASE + 'disconnect'
ROLE = 'gv_thilan'
DEMO = {'dialect': 'demo', 'persona': ROLE}
SECRET = 'private-not-a-real-password'


class LiveConnectTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        fake_directory(self)
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        env = patch.dict(os.environ, MCP_SQLITE_DIR=directory.name)
        self.addCleanup(env.stop)
        env.start()
        os.environ.pop('MCP_SCHEMA_CONFIG', None)
        self.client = self.browser()
        self.addCleanup(self.clear_cache)

    @staticmethod
    def clear_cache():
        with live_schema._LOCK:
            live_schema._CONNECTIONS.clear()

    def browser(self, host='127.0.0.1', origin=ORIGIN, server=app):
        transport = httpx.ASGITransport(app=server, client=(host, 30125))
        client = httpx.AsyncClient(transport=transport, base_url=origin, headers={'Origin': origin})
        self.addAsyncCleanup(client.aclose)
        return client

    def change(self, sql, name='sample.sqlite'):
        with closing(sqlite3.connect(self.root / name)) as db:
            db.executescript(sql)

    async def connect(self, **kwargs):
        response = await self.client.post(CONNECT, json={**DEMO, **kwargs})
        self.assertEqual(response.status_code, 200, response.text)
        cookie = response.headers['set-cookie'].lower()
        for field in ('httponly', 'samesite=strict', 'max-age=1800', 'path=/api'):
            self.assertIn(field, cookie)
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.info = response.json()
        self.binding = {k: self.info[k] for k in ('persona', 'schema_id')}
        return self.info

    async def chat(self, message, url='/api/chat', **kwargs):
        return await self.client.post(url, json={**self.binding, 'message': message, **kwargs})

    async def test_demo_permissions_and_no_key_chat(self):
        info = await self.connect()
        self.assertEqual((info['kind'], info['dialect'], info['connected']), ('live', 'sqlite', True))
        self.assertEqual(info['table_count'], len(info['tables']))
        self.assertGreater(info['fk_count'], 0)
        self.assertEqual((await self.client.get(STATUS)).json(), info)
        self.assertEqual((await self.client.get(STATUS, params=self.binding)).json(), info)
        for message in info['questions']:
            response = await self.chat(message)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['usage']['model_calls'], 0)
        total = (await self.chat('Tổng orders.total?')).json()
        self.assertEqual(total['tables'][0]['rows'], [{'sum_total': 900000}])
        self.assertEqual(total['sources'], [])
        schema = await self.chat('Các bảng liên kết với nhau như thế nào?')
        self.assertIn('customer_id', schema.text)
        self.assertEqual((await self.client.get('/api/documents', params=self.binding)).status_code, 403)
        self.assertEqual((await self.client.get('/api/documents', params={'persona': ROLE})).status_code, 409)
        unbound = await self.client.post('/api/chat', json={'persona': ROLE, 'message': 'Có bao nhiêu học sinh?'})
        self.assertEqual(unbound.status_code, 409)

    async def test_sqlite_live_refresh_without_reconnect(self):
        self.change('CREATE TABLE trips(id INTEGER PRIMARY KEY, distance INT, password_hash TEXT);'
                    "INSERT INTO trips VALUES(1, 200, 'secret-in-db');")
        info = await self.connect(dialect='sqlite', database='sample.sqlite')
        self.assertEqual(info['column_count'], 2)
        self.assertNotIn('password_hash', repr(info))
        self.assertNotIn('secret-in-db', repr(info))
        self.change('CREATE TABLE stops(id INTEGER PRIMARY KEY, trip_id INT REFERENCES trips(id));'
                    'INSERT INTO stops VALUES(1,1),(2,1); ALTER TABLE trips ADD COLUMN route TEXT;')
        rows = (await self.chat('Có bao nhiêu dòng trong stops?')).json()
        self.assertEqual(rows['tables'][0]['rows'], [{'count': 2}])
        current = (await self.client.get(STATUS)).json()
        self.assertNotEqual(info['revision'], current['revision'])
        self.assertEqual(rows['revision'], current['revision'])
        self.assertEqual(current['schema_id'], info['schema_id'])
        self.assertEqual(current['fk_count'], 1)
        self.assertIn('route', (await self.chat('Bảng trips có cột nào?')).text)
        self.change('DROP TABLE stops;')
        self.assertEqual((await self.client.get(STATUS)).json()['table_count'], 1)
        self.assertFalse((await self.chat('Có bao nhiêu dòng trong stops?')).json()['tables'])

    async def test_origin_operator_and_org_guards_precede_connect(self):
        with patch('backend.mcp_middleware.live_connection.demo_source') as start:
            for header in ({'origin': 'https://evil.invalid'}, {'sec-fetch-site': 'same-site'},
                           {'x-forwarded-for': '127.0.0.1'}, {'forwarded': 'for=127.0.0.1'},
                           {'x-forwarded-proto': 'https'}, {'x-real-ip': '127.0.0.1'},
                           {'x-mcp-schema-subject': 'admin'}):
                r = await self.client.post(CONNECT, json=DEMO, headers=header)
                self.assertEqual(r.status_code, 403, header)
            for browser in (self.browser('192.0.2.2'), self.browser(origin='http://evil.invalid')):
                self.assertEqual((await browser.post(CONNECT, json=DEMO)).status_code, 403)
            self.client.headers.pop('origin')
            self.assertEqual((await self.client.post(CONNECT, json=DEMO)).status_code, 403)
            self.client.headers['origin'] = ORIGIN
            with patch.dict(os.environ, {'MCP_SCHEMA_CONFIG': 'org.json'}):
                self.assertEqual((await self.client.post(CONNECT, json=DEMO)).status_code, 403)

            async def trusted(scope, receive, send):
                scope.setdefault('state', {}).update(mcp_schema_subject='org-account', mcp_docs_space='org_a')
                await app(scope, receive, send)

            self.assertEqual((await self.browser(server=trusted).post(CONNECT, json=DEMO)).status_code, 403)
            start.assert_not_called()

    async def test_owner_role_replacement_and_revocation(self):
        first = await self.connect()
        other = self.browser()
        self.assertEqual((await other.get(STATUS, params=self.binding)).status_code, 404)
        self.assertEqual((await other.post(DISCONNECT, json=self.binding)).status_code, 404)
        self.assertEqual((await self.chat('Có bao nhiêu dòng trong orders?', persona='gd_minhtri')).status_code, 403)
        self.assertEqual((await self.client.get(STATUS, params={'schema_id': first['schema_id']})).status_code, 422)
        forged = {**self.binding, 'persona': 'gd_minhtri'}
        self.assertEqual((await self.client.get(STATUS, params=forged)).status_code, 403)
        self.assertEqual((await self.client.post(DISCONNECT, json=forged)).status_code, 403)
        for headers in ({'x-forwarded-for': '::1'}, {'host': '127.0.0.1:8010', 'origin': 'http://127.0.0.1:8010'}):
            self.assertEqual((await self.client.get(STATUS, headers=headers)).status_code, 403)
        former = self.client.cookies[live_schema._COOKIE]
        await self.connect()
        self.assertNotEqual(former, self.client.cookies[live_schema._COOKIE])
        self.assertNotIn(former, live_schema._CONNECTIONS)
        self.assertEqual((await self.chat('orders', schema_id=first['schema_id'])).status_code, 404)
        with patch('backend.mcp_middleware.live_connection.LiveConnection.catalog', side_effect=RuntimeError(SECRET)):
            lost = await self.client.get(STATUS)
            self.assertEqual(lost.status_code, 503)
            self.assertNotIn(SECRET, lost.text)
            self.assertEqual((await self.chat('orders')).status_code, 503)
            self.assertEqual((await self.client.post(DISCONNECT, json=self.binding)).json(), {'schema_id': None})
        self.assertNotIn(live_schema._COOKIE, self.client.cookies)
        self.assertEqual((await self.chat('orders')).status_code, 404)
        self.assertEqual((await self.client.get(STATUS)).json(), {'schema_id': None})

    async def test_no_credential_echo_or_error_fallback(self):
        await self.connect()
        for extra in ({'sql': SECRET}, {'url': SECRET}, {'mcp_schema_subject': SECRET},
                      {'dialect': 'sqlite', 'database': '../' + SECRET + '.sqlite'},
                      {'dialect': 'postgres', 'host': 'https://example.invalid', 'user': 'read', 'database': 'db'},
                      {'dialect': 'postgres', 'port': True}):
            response = await self.client.post(CONNECT, json={**DEMO, **extra, 'password': SECRET})
            self.assertEqual(response.status_code, 422, response.text)
            self.assertNotIn(SECRET, response.text)
        response = await self.client.post(CONNECT, content=b'{"password":"' + SECRET.encode(),
                                          headers={'content-type': 'application/json'})
        self.assertEqual(response.status_code, 422)
        self.assertNotIn(SECRET, response.text)
        with patch('backend.mcp_middleware.live_connection.connect_source', side_effect=RuntimeError(SECRET)):
            lost = await self.client.post(CONNECT, json={**DEMO, 'dialect': 'postgres', 'password': SECRET})
            self.assertEqual(lost.status_code, 503)
            self.assertNotIn(SECRET, lost.text)
        self.assertNotIn(SECRET, repr(live_schema._CONNECTIONS))
        self.assertEqual((await self.client.get(STATUS)).json(), self.info)

    async def test_model_has_only_bound_schema_tools(self):
        await self.connect()

        async def model(**kwargs):
            self.assertEqual({tool['name'] for tool in kwargs['tool_specs']}, {'describe_data', 'query_data', 'finish'})
            args = dict(table='orders', metric='sum', column='total')
            step = await kwargs['invoke']('query_data', args, 1)
            self.assertFalse(step['is_error'])
            return 'Đã tính tổng.', [step], dict(model_calls=1, result_ids=[1])

        with patch('backend.chat_host.application.run_model', side_effect=model):
            res = await self.chat('Doanh thu?', llm_provider='openai', llm_api_key=SECRET)
        self.assertEqual(res.status_code, 200, res.text)
        self.assertNotIn(SECRET, res.text)
        self.assertEqual(res.json()['tables'][0]['rows'], [{'sum_total': 900000}])

    async def test_drift_suppresses_rows_on_both_transports_and_preserves_session(self):
        self.change('CREATE TABLE trips(id INTEGER PRIMARY KEY); INSERT INTO trips VALUES(1);')
        await self.connect(dialect='sqlite', database='sample.sqlite')
        for n, route in enumerate(('/api/chat', '/api/chat/stream')):
            async def model(**kwargs):
                step = await kwargs['invoke']('query_data', dict(table='trips', metric='count'), 1)
                self.assertEqual(step['structured']['rows'], [{'count': 1}])
                self.change(f'ALTER TABLE trips ADD COLUMN grade{n} TEXT;')
                return 'stale-output', [step], dict(model_calls=1, result_ids=[1])

            with patch('backend.chat_host.application.run_model', side_effect=model):
                res = await self.chat('Có bao nhiêu dòng trong trips?', route, llm_provider='openai', llm_api_key=SECRET)
            self.assertNotIn('stale-output', res.text)
            self.assertNotIn('rows', res.text)
            self.assertNotIn('table_ready', res.text)
            if route.endswith('stream'):
                lines = res.text.strip().splitlines()
                self.assertEqual(lines[0], 'event: error')
                error = json.loads(lines[1].removeprefix('data: '))
                self.assertEqual((error['status'], error['invalid_schema']), (409, False))
            else:
                self.assertEqual(res.status_code, 409, res.text)
            self.assertIn(f'grade{n}', (await self.chat('Bảng trips có cột nào?')).text)
