"""Opt-in acceptance tests. From the project root run ``python -m backend.test_live_engines``.

Uses only the local images below. Each run creates disposable loopback containers,
never uses an existing database, and talks to FastAPI in process without an LLM.
"""
import asyncio
import os
import re
import secrets
import subprocess
import time
import unittest
from contextlib import contextmanager
from unittest.mock import patch

import httpx

IMAGES = {
    'postgres': ('postgres:16-alpine', 5432, '/var/lib/postgresql/data'),
    'mysql': ('mysql:8.4', 3306, '/var/lib/mysql'),
    'clickhouse': ('clickhouse/clickhouse-server:25.8-alpine', 8123, '/var/lib/clickhouse'),
}
HOST = '127.0.0.1'
ORIGIN = 'http://' + HOST
DATABASE = 'mcpfixture'
PERSONA = 'gv_thilan'


def _docker(*args, env=None, sql=None):
    result = subprocess.run(['docker', *args], input=sql, env={**os.environ, **(env or {})},
                            capture_output=True, encoding='utf-8', errors='replace', timeout=60)
    if result.returncode:
        # The Docker/SQL client can echo the fixture password on failure.
        raise RuntimeError(f'Docker {args[0]} failed (exit {result.returncode})')
    return result.stdout.strip()


@contextmanager
def database(engine):
    """Yield an unprivileged spec and a fixture-only SQL helper inside the new container."""
    endpoint = _docker('context', 'inspect', '--format', '{{.Endpoints.docker.Host}}')
    if os.getenv('DOCKER_HOST') or not endpoint.startswith(('npipe:////./pipe/', 'unix:///')):
        raise RuntimeError('This test needs a local Docker context')
    image, port, data_dir = IMAGES[engine]
    admin, password = secrets.token_hex(24), secrets.token_hex(24)
    variables = {
        'postgres': {'POSTGRES_PASSWORD': admin, 'POSTGRES_DB': DATABASE},
        'mysql': {'MYSQL_ROOT_PASSWORD': admin, 'MYSQL_DATABASE': DATABASE},
        'clickhouse': {'CLICKHOUSE_PASSWORD': admin, 'CLICKHOUSE_DB': DATABASE,
                       'CLICKHOUSE_DEFAULT_ACCESS_MANAGEMENT': '1'},
    }[engine]
    name = 'mcpcheck-test-' + engine + '-' + secrets.token_hex(8)
    cid = _docker('run', '--detach', '--rm', '--pull=never', '--name', name,
                  '--publish', f'{HOST}::{port}', '--tmpfs', f'{data_dir}:rw,size=1024m',
                  *(arg for key in variables for arg in ('--env', key)), image, env=variables)
    if not re.fullmatch('[0-9a-f]{64}', cid):
        raise RuntimeError('Expected a new container ID')
    try:
        address = _docker('port', cid, f'{port}/tcp')
        if not re.fullmatch(r'127\.0\.0\.1:\d+', address) or int(address.split(':')[1]) < 1024:
            raise RuntimeError('Expected only one high loopback port')
        spec = dict(dialect=engine, host=HOST, port=int(address.split(':')[1]), database=DATABASE,
                    user='fixture_reader', password=password, tls=False)
        client = {
            'postgres': (cid, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-h', HOST, '-U', 'postgres', '-d', DATABASE),
            'mysql': (cid, 'mysql', '--protocol=TCP', '-h', HOST, '-uroot', DATABASE),
            'clickhouse': (cid, 'clickhouse-client', '--multiquery', '--database', DATABASE),
        }[engine]
        key = {'postgres': 'PGPASSWORD', 'mysql': 'MYSQL_PWD', 'clickhouse': 'CLICKHOUSE_PASSWORD'}[engine]

        def admin_sql(sql):
            return _docker('exec', '-i', '--env', key, *client, env={key: admin}, sql=sql)

        deadline = time.monotonic() + 60
        while True:
            try:
                admin_sql('SELECT 1;')
                break
            except RuntimeError:
                if time.monotonic() >= deadline:
                    raise RuntimeError(f'{engine} was not ready in 60 seconds') from None
                time.sleep(0.5)
        admin_sql(_fixture(engine, password))
        yield spec, admin_sql
    finally:
        _docker('rm', '--force', cid)


def _fixture(engine, password):
    customers = 'region_id INT, id INT, name VARCHAR(32)'
    orders = 'id INT, region_id INT, customer_id INT, amount INT'
    if engine == 'clickhouse':
        ddl = f'''
            CREATE TABLE customers ({customers}) ENGINE=MergeTree ORDER BY (region_id, id);
            CREATE TABLE orders ({orders}) ENGINE=MergeTree ORDER BY id;
            CREATE TABLE hidden_table (id INT) ENGINE=Memory;
            CREATE USER fixture_reader IDENTIFIED BY '{password}';'''
    else:
        account = 'WITH LOGIN PASSWORD' if engine == 'postgres' else 'IDENTIFIED BY'
        ddl = f'''
            CREATE TABLE customers ({customers}, PRIMARY KEY (region_id, id));
            CREATE TABLE orders ({orders}, PRIMARY KEY (id),
                FOREIGN KEY (region_id, customer_id) REFERENCES customers(region_id, id));
            CREATE TABLE hidden_table (id INT);
            CREATE USER fixture_reader {account} '{password}';'''
    # The repeated customer ID makes a join missing either part of the key detectable.
    return ddl + '''
        INSERT INTO customers VALUES (1, 7, 'An'), (2, 7, 'Bao'), (1, 8, 'Chi');
        INSERT INTO orders VALUES (1, 1, 7, 10), (2, 2, 7, 40), (3, 1, 7, 20);
        GRANT SELECT ON orders TO fixture_reader;
        GRANT SELECT ON customers TO fixture_reader;'''


def _tables(catalog):
    return {table['name']: table for table in catalog['tables']}


@unittest.skipUnless(__name__ == '__main__', 'Opt in with python -m backend.test_live_engines')
class LiveEngineTests(unittest.TestCase):
    def test_live_engines(self):
        with patch('dotenv.load_dotenv'), patch.dict(os.environ):
            os.environ.pop('MCP_SCHEMA_CONFIG', None)
            for engine in IMAGES:
                with self.subTest(engine=engine), database(engine) as (spec, admin):
                    asyncio.run(self.exercise(spec, admin))

    async def exercise(self, spec, admin):
        from backend.app import app
        from backend.mcp_middleware.live_connection import connect_source
        from backend.mcp_middleware.live_query import LiveReader

        engine = spec['dialect']
        schema = 'public' if engine == 'postgres' else DATABASE
        orders, name = f'{schema}.orders', f'{schema}.customers.name'
        total = dict(table=orders, metric='sum', column='amount')
        source = connect_source(spec)
        # Even a broken permission check cannot insert a row with this predicate.
        with source.connection() as conn:
            sql = 'INSERT INTO orders SELECT * FROM orders WHERE 1=0'
            with self.assertRaises(Exception) as denied:
                if engine == 'clickhouse':
                    conn.command(sql)
                else:
                    with conn.cursor() as cursor:
                        cursor.execute(sql)
            error = denied.exception
            if engine == 'postgres':
                self.assertIn(error.pgcode, ('25006', '42501'))
            elif engine == 'mysql':
                self.assertIn(error.args[0], (1142, 1792))
            else:
                self.assertTrue(any(code in str(error) for code in ('ACCESS_DENIED', 'READONLY')))
        reader = LiveReader(source)
        self.assertEqual(set(_tables(reader.catalog)), {'orders', 'customers'})
        self.assertEqual(reader.query(total)['rows'], [{'sum_amount': 70}])
        filtered = dict(total, filters=[dict(column='region_id', value=1)])
        self.assertEqual(reader.query(filtered)['rows'], [{'sum_amount': 30}])
        links = _tables(reader.catalog)['orders']['foreign_keys']
        if engine == 'clickhouse':
            self.assertEqual(links, [])
        else:
            self.assertEqual(links[0]['columns'], ['region_id', 'customer_id'])
            self.assertEqual(links[0]['references'], ['region_id', 'id'])
            grouped = reader.query(dict(total, group_by=name))
            self.assertCountEqual(grouped['rows'], [{name: 'An', 'sum_amount': 30}, {name: 'Bao', 'sum_amount': 40}])

        transport = httpx.ASGITransport(app=app, client=(HOST, 50222))
        async with httpx.AsyncClient(transport=transport, base_url=ORIGIN, headers={'Origin': ORIGIN}) as client:
            async def request(path, body=None, params=None):
                response = await client.request('POST' if body else 'GET', '/api/' + path, json=body, params=params)
                self.assertFalse(spec['password'] in response.text, 'Password in response')
                self.assertNotIn('hidden_table', response.text)
                self.assertEqual(response.status_code, 200, path)
                return response.json()

            info = await request('live-schema/database', dict(spec, persona=PERSONA))
            self.assertEqual((info['kind'], info['table_count']), ('live', 2))
            binding = dict(persona=PERSONA, schema_id=info['schema_id'])

            async def check_chat(column, expected):
                body = await request('chat', dict(binding, message=f'Tổng {orders}.{column}?'))
                self.assertEqual(body['usage']['model_calls'], 0)
                self.assertTrue(body['tables'], body['answer'])
                self.assertEqual(body['tables'][0]['rows'], [{'sum_' + column: expected}])

            async def check_catalog(*expected):
                current = await request('live-schema/connection', params=binding)
                self.assertEqual(current['schema_id'], binding['schema_id'])
                table = _tables(current)['orders']
                self.assertEqual([col['name'] for col in table['columns']], list(expected))
                return table

            await check_chat('amount', 70)
            admin('INSERT INTO orders VALUES (4, 1, 8, 15);')
            await check_chat('amount', 85)
            keys = ['id', 'region_id', 'customer_id']
            admin('ALTER TABLE orders ADD COLUMN discount INT;')
            await check_catalog(*keys, 'amount', 'discount')
            with self.assertRaises(ValueError):
                reader.query(total)
            admin('ALTER TABLE orders RENAME COLUMN amount TO revenue;')
            await check_catalog(*keys, 'revenue', 'discount')
            await check_chat('revenue', 85)
            admin('ALTER TABLE orders DROP COLUMN discount;')
            await check_catalog(*keys, 'revenue')
            admin('REVOKE SELECT ON orders FROM fixture_reader; GRANT SELECT (revenue) ON orders TO fixture_reader;')
            reduced = await check_catalog('revenue')
            self.assertFalse(reduced['foreign_keys'])
            self.assertFalse(reduced['primary_key'])
            await check_chat('revenue', 85)
            restricted = LiveReader(source)
            admin('REVOKE SELECT (revenue) ON orders FROM fixture_reader;')
            denied = await request('chat', dict(binding, message=f'Tổng {orders}.revenue?'))
            self.assertEqual(denied['tables'], [])
            current = await request('live-schema/connection', params=binding)
            self.assertEqual(set(_tables(current)), {'customers'})
            with self.assertRaises(ValueError):
                restricted.query(dict(total, column='revenue'))
            self.assertIsNone((await request('live-schema/disconnect', binding))['schema_id'])


if __name__ == '__main__':
    unittest.main()
