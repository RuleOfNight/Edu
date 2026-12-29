"""Exercise the local ClickHouse demo through ASGI without opening a database."""
import os
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import httpx

from backend import config, live_schema, permission_source
from backend.app import app
from backend.mcp_middleware import live_connection
from backend.school_fixtures import fake_directory


BASE = '/api/live-schema/'
ORIGIN = 'http://127.0.0.1:8000'
ROLE = 'gv_thilan'
SECRET = 'test-only-credential'
DATABASE = 'school_full_test'
SERVER = dict(host='127.0.0.1', user='readonly', password=SECRET, database=DATABASE)


class ClickHouseDemoTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        fake_directory(self)
        env = patch.dict(os.environ, MCP_SCHOOL_DEMO='1', MCP_CLICKHOUSE_DEMO='1',
                         MCP_SCHOOL_DATABASE=DATABASE, MCP_PERMISSION_SOURCE='postgres')
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('MCP_SCHEMA_CONFIG', None)
        bindings = patch.object(live_schema, '_CONNECTIONS', {})
        bindings.start()
        self.addCleanup(bindings.stop)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                        base_url=ORIGIN, headers={'Origin': ORIGIN})
        self.addAsyncCleanup(self.client.aclose)

    def test_school_demo_uses_clickhouse_even_with_legacy_permission_setting(self):
        self.assertTrue(config.clickhouse_demo())
        self.assertEqual(permission_source.source_database(), DATABASE)
        with patch.object(config, 'POSTGRES_OLTP_URL', 'postgresql://reader:' + SECRET + '@localhost/db'):
            with self.assertRaises(RuntimeError) as blocked:
                config.require_postgres_url()
            self.assertNotIn(SECRET, str(blocked.exception))
        os.environ.pop('MCP_CLICKHOUSE_DEMO')
        self.assertTrue(config.clickhouse_demo())
        self.assertEqual(permission_source.source_database(), DATABASE)

    async def test_disallowed_database_never_reaches_connectors(self):
        with patch.object(live_connection, 'connect_source') as connect, \
                patch.object(live_connection, 'demo_source') as retail:
            for dialect, fields in (('demo', {}), ('sqlite', {'database': 'retail.sqlite'}),
                                    ('mysql', SERVER), ('postgres', SERVER)):
                with self.subTest(dialect=dialect):
                    response = await self.client.post(BASE + 'database', json=dict(
                        persona=ROLE, dialect=dialect, **fields))
                    self.assertEqual(response.status_code, 422, response.text)
                    self.assertNotIn(SECRET, response.text)
            connect.assert_not_called()
            retail.assert_not_called()
        self.assertIsNone((await self.client.get(BASE + 'connection')).json()['schema_id'])

    async def test_clickhouse_database_binds_and_does_not_echo_credentials(self):
        spec = dict(dialect='clickhouse', port=8123, **SERVER)
        with patch.object(live_connection, 'connect_source') as connect:
            source = connect.return_value
            source.dialect, source.database, source.label = 'clickhouse', DATABASE, 'ClickHouse'
            column = dict(name='grade', type='UInt8', kind='integer', nullable=False)
            table = dict(name='classes', schema_name=DATABASE, columns=[column],
                         primary_key=[], unique_keys=[], foreign_keys=[])
            source.catalog.return_value = dict(dialect='clickhouse', tables=[table])
            response = await self.client.post(BASE + 'database', json=dict(persona=ROLE, **spec))
            connect.assert_called_once_with(spec)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertNotIn(SECRET, response.text)
            info = response.json()
            self.assertEqual((info['kind'], info['dialect'], info['connected']), ('live', 'clickhouse', True))
            self.assertEqual(info['tables'][0]['name'], 'classes')
            connect.side_effect = RuntimeError(SECRET)
            failed = await self.client.post(BASE + 'database', json=dict(persona=ROLE, **spec))
            self.assertEqual(failed.status_code, 503)
            self.assertNotIn(SECRET, failed.text)
            self.assertEqual((await self.client.get(BASE + 'connection')).json(), info)

    async def test_other_dialects_refused_for_inspection_and_connection(self):
        examples = {'sqlite': 'CREATE TABLE t(id INTEGER PRIMARY KEY AUTOINCREMENT);',
                    'mysql': 'CREATE TABLE t(id INT AUTO_INCREMENT PRIMARY KEY) ENGINE=InnoDB;',
                    'postgres': 'CREATE TABLE t(id BIGSERIAL PRIMARY KEY);'}
        with patch('backend.mcp_middleware.schema_reader.get_reader') as reader:
            for route in ('inspect', 'connect'):
                for dialect, ddl in examples.items():
                    # A neutral statement isolates the dialect guard from syntax detection.
                    for hint, sql in ((dialect, 'CREATE TABLE t(id INT);'), ('auto', ddl), ('clickhouse', ddl)):
                        with self.subTest(route=route, dialect=dialect, hint=hint):
                            payload = dict(sql=sql, dialect=hint)
                            if route == 'connect':
                                payload['persona'] = ROLE
                            response = await self.client.post(BASE + route, json=payload)
                            self.assertEqual(response.status_code, 422, response.text)
            reader.assert_not_called()

    async def test_sample_round_trips_as_school_without_retail_demo(self):
        demo = await self.client.get(BASE + 'demo')
        self.assertNotIn('sqlite', demo.text.lower())
        self.assertEqual(demo.status_code, 404)
        sample = await self.client.get(BASE + 'sample')
        self.assertEqual(sample.status_code, 200, sample.text)
        ddl = sample.json()
        self.assertEqual(ddl['dialect'], 'clickhouse')
        self.assertNotIn('postgres', ddl['filename'].lower())
        payload = dict(sql=ddl['sql'], dialect=ddl['dialect'])
        inspected = await self.client.post(BASE + 'inspect', json=payload)
        self.assertEqual(inspected.status_code, 200, inspected.text)
        catalog = inspected.json()
        self.assertEqual(catalog['dialect'], 'clickhouse')
        self.assertEqual(catalog['candidates'], ['clickhouse'])
        self.assertGreater(catalog['table_count'], 0)
        connected = await self.client.post(BASE + 'connect', json=dict(persona=ROLE, **payload))
        self.assertEqual(connected.status_code, 200, connected.text)
        info = connected.json()
        self.assertEqual((info['kind'], info['dialect'], info['connected']), ('school', 'clickhouse', True))
        self.assertEqual(info['table_count'], catalog['table_count'])
        self.assertEqual((await self.client.get(BASE + 'connection')).json(), info)

    async def test_uploaded_clickhouse_schema_does_not_grant_school_access(self):
        ddl = (await self.client.get(BASE + 'sample')).json()['sql']
        with patch('backend.mcp_middleware.schema_reader.get_reader') as reader:
            response = await self.client.post(BASE + 'connect', json=dict(
                persona=ROLE, sql='-- custom upload\n' + ddl, dialect='auto'))
            self.assertEqual(response.status_code, 200, response.text)
            info = response.json()
            self.assertEqual((info['dialect'], info['kind'], info['connected']), ('clickhouse', 'metadata', False))
            reader.assert_not_called()

    async def test_legacy_explorer_sync_and_sqlite_lesson_are_unavailable(self):
        with patch('backend.app.list_postgres_tables_meta') as tables, \
                patch('backend.app.inspect_postgres_table') as rows, \
                patch('backend.app.run_one_way_sync') as sync, patch('backend.app.engine'), \
                patch('backend.app.packet_store'), patch('backend.app.load_last_sync_trace') as trace:
            for method, path in (('GET', '/api/explorer/postgres/tables'),
                                 ('GET', '/api/explorer/postgres/org_schools'),
                                 ('GET', '/api/sync/trace'), ('GET', '/api/sync/trace/download'),
                                 ('POST', '/api/sync/run'), ('GET', '/mo-phong/luong-truy-van/ban-hang-sqlite.html')):
                with self.subTest(path=path):
                    response = await self.client.request(method, path)
                    self.assertEqual(response.status_code, 404)
            for operation in (tables, rows, sync, trace):
                operation.assert_not_called()
