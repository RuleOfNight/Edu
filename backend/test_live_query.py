"""Real, temporary SQLite files exercise grant projection, compilation and refresh."""
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing, contextmanager
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from jsonschema import validate

from backend.mcp_middleware.live_connection import connect_source
from backend.mcp_middleware.live_query import LiveReader


_DDL = '''
CREATE TABLE countries (code TEXT UNIQUE, title TEXT);
CREATE TABLE shops (
    region INTEGER, id INTEGER, name TEXT, country TEXT REFERENCES countries(code),
    email TEXT, password_hash TEXT, PRIMARY KEY (region, id)
);
CREATE TABLE orders (
    id INTEGER PRIMARY KEY, region INTEGER, shop INTEGER, status TEXT, amount NUMERIC,
    FOREIGN KEY (region, shop) REFERENCES shops(region, id)
);
CREATE TABLE shipments (
    id INTEGER PRIMARY KEY, region INTEGER, origin INTEGER, destination INTEGER,
    FOREIGN KEY (region, origin) REFERENCES shops,
    FOREIGN KEY (region, destination) REFERENCES shops
);
CREATE TABLE mirrors (id INTEGER PRIMARY KEY, shop INTEGER, region INTEGER);
CREATE TABLE contacts (id INTEGER, country TEXT REFERENCES countries(title));
CREATE TABLE accounts (password TEXT, otp TEXT);
CREATE TABLE access_tokens (id INTEGER, api_key TEXT);
CREATE TABLE password_log (id INTEGER, notes TEXT);
INSERT INTO countries VALUES ('SG', 'Singapore'), ('VN', 'Việt Nam');
INSERT INTO shops VALUES (1, 7, 'North', 'VN', 'hidden@example.org', 'secret'),
                         (2, 7, 'South', 'SG', NULL, NULL);
INSERT INTO orders VALUES (1, 1, 7, 'paid', 10), (2, 2, 7, 'paid', 20),
                          (3, 1, 7, 'pending', 60), (4, 1, 7, NULL, NULL);
'''
_TOTAL = dict(table='orders', metric='sum', column='amount')


class LiveQueryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        environment = patch.dict(os.environ, MCP_SQLITE_DIR=directory.name)
        environment.start()
        self.addCleanup(environment.stop)
        self.file = Path(directory.name) / 'case.sqlite'
        self.execute(_DDL)
        self.source = connect_source(dict(dialect='sqlite', database=self.file.name))
        self.reader = LiveReader(self.source)

    def execute(self, sql):
        with closing(sqlite3.connect(self.file)) as conn:
            conn.executescript(sql)

    def test_all_metrics_local_and_fresh_values(self):
        for metric, column, expected in [('count', None, 4), ('avg', 'amount', 30), ('sum', 'amount', 90),
                                         ('min', 'amount', 10), ('max', 'amount', 60),
                                         ('distinct', 'status', 2), ('count_distinct', 'id', 4)]:
            with self.subTest(metric=metric):
                data = self.reader.query(dict(table='orders', metric=metric, column=column))
                self.assertEqual(data['rows'], [{data['columns'][0]: expected}])
        self.assertFalse(self.reader.is_demo)
        self.assertTrue(self.reader.questions)
        for question in self.reader.questions + ['Có bao nhiêu đơn hàng?', 'Tổng orders.amount theo countries.title?']:
            plan = self.reader.local_plan(question)
            validate(plan, self.reader.tool_spec['inputSchema'])
            data = self.reader.query(plan)
            with patch.object(self.reader, 'query', side_effect=AssertionError):
                self.assertEqual(self.reader.format_local_answer(plan, data)['tables'], [data])
        for message in ['Không đếm orders', 'Tổng orders.amount hôm qua', 'Đếm orders > 1',
                        'Đếm orders theo nope', 'Đếm orders theo', 'SUM orders.amount 今天', 'Số đơn hàng chưa giao']:
            self.assertIsNone(self.reader.local_plan(message))
        self.execute('UPDATE orders SET amount=110 WHERE id=1;')
        self.assertEqual(self.reader.query(_TOTAL)['rows'], [{'sum_amount': 190}])

    def test_composite_two_hop_and_shared_path(self):
        q = dict(_TOTAL, group_by=['countries.title', 'shops.name'])
        data = self.reader.query(q)
        self.assertEqual(data['rows'], [
            {'countries.title': 'Singapore', 'shops.name': 'South', 'sum_amount': 20},
            {'countries.title': 'Việt Nam', 'shops.name': 'North', 'sum_amount': 70},
        ])
        page = self.reader.query(dict(q, limit=1))
        self.assertTrue(page['more'])
        self.assertEqual(page['row_count'], 1)
        self.assertEqual(page['rows'], data['rows'][:1])
        filtered = self.reader.query(dict(q, filters=[dict(column='shops.name', value='North'),
                                                        dict(column='status', value='paid')]))
        self.assertEqual(filtered['rows'][0]['sum_amount'], 10)

    def test_projection_and_refusals(self):
        public = json.dumps([self.reader.catalog, self.reader.tool_spec])
        for forbidden in ['password', 'api_key', 'email', 'otp', 'accounts', 'access_tokens', 'case.sqlite']:
            self.assertNotIn(forbidden, public)
        self.assertNotIn('orders', json.dumps(self.reader.tool_spec))
        cases = [dict(sql='SELECT 1'), dict(database='another'), dict(table='other.orders'),
                 dict(table='sqlite_master'), dict(table='orders; DROP TABLE orders'), dict(metric='delete'),
                 dict(metric='count'), dict(column='id'), dict(column='shop'), dict(column='status'),
                 dict(column='bad'), dict(column='shops.id'), dict(group_by=['status', 'status']),
                 dict(group_by=['status'] * 4), dict(group_by='shops.email'), dict(group_by='accounts.otp'),
                 dict(group_by='shops.name;'), dict(group_by='bad'), dict(limit=51), dict(limit=True),
                 dict(filters=[dict(column='amount', value='1')]), dict(filters=[dict(column='amount', value=True)]),
                 dict(filters=[dict(column='amount', value=float('nan'))]),
                 dict(filters=[dict(column='status', value='paid')] * 9),
                 dict(filters=[dict(column='shops.password_hash', value='private')])]
        for changes in cases:
            with self.subTest(changes=changes), self.assertRaises(ValueError) as exc:
                self.reader.query(dict(_TOTAL, **changes))
            self.assertNotIn('private', str(exc.exception))
        bad = dict(column='status', value="' OR 1=1 --")
        self.assertEqual(self.reader.query(dict(_TOTAL, filters=[bad]))['rows'], [{'sum_amount': None}])

    def test_ambiguous_missing_reverse_or_nonunique_paths(self):
        for name, dimension in [('shipments', 'shops.name'), ('shipments', 'countries.title'),
                                ('mirrors', 'shops.name'), ('countries', 'orders.status'),
                                ('contacts', 'countries.code')]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.reader.query(dict(table=name, metric='count', group_by=dimension))
        self.execute('ALTER TABLE orders ADD COLUMN home TEXT REFERENCES countries(code);')
        with self.assertRaises(ValueError):  # Direct FK plus a two-hop path
            LiveReader(self.source).query(dict(_TOTAL, group_by='countries.title'))

    def test_drift_rechecked_on_same_connection_and_mixed_sqlite_values(self):
        self.execute('ALTER TABLE orders ADD COLUMN fee NUMERIC DEFAULT 2;')
        with self.assertRaises(ValueError):
            self.reader.query(_TOTAL)
        fresh = LiveReader(self.source)
        self.assertNotEqual(self.reader.binding_id, fresh.binding_id)
        self.assertEqual(fresh.query(dict(_TOTAL, column='fee'))['rows'], [{'sum_fee': 8}])
        inspected = []
        inspect = self.source.inspect

        def changed_after_select(source, conn):
            inspected.append(conn)
            catalog = inspect(conn)
            if len(inspected) == 2:
                catalog['tables'].pop()
            return catalog

        with patch.object(type(self.source), 'inspect', changed_after_select), self.assertRaises(ValueError):
            fresh.query(_TOTAL)
        self.assertEqual(len(inspected), 2)
        self.assertIs(inspected[0], inspected[1])
        self.execute("UPDATE orders SET amount='bad' WHERE id=3;")
        with self.assertRaises(ValueError):
            fresh.query(dict(_TOTAL, group_by='status', limit=1))

    def test_quoted_identifiers_and_column_scope(self):
        self.execute('CREATE TABLE "order" ("select" REAL); INSERT INTO "order" VALUES (2.5);')
        fresh = LiveReader(self.source)
        self.assertEqual(fresh.query(dict(table='order', metric='sum', column='select'))['rows'],
                         [{'sum_select': 2.5}])
        subset = self.source.catalog()
        for t in subset['tables']:
            if t['name'] == 'shops':
                t['columns'] = [c for c in t['columns'] if c['name'] != 'region']
        narrowed = LiveReader(self.source, subset)
        public = {t['name']: t for t in narrowed.catalog['tables']}
        self.assertFalse(public['shops']['primary_key'])
        self.assertFalse(public['orders']['lookups'])
        self.assertFalse(public['orders']['foreign_keys'])
        with self.assertRaises(ValueError):
            narrowed.query(dict(_TOTAL, group_by='shops.name'))

    def test_remote_parameter_binding_qualified_schema_and_error_redaction(self):
        attack = "' OR status = 'abc"
        for dialect in ('postgres', 'mysql', 'clickhouse'):
            with self.subTest(dialect=dialect):
                schema = 'tenant-a'
                raw = deepcopy(self.source.catalog())
                raw['dialect'] = dialect
                for t in raw['tables']:
                    t['schema_name'] = schema
                calls = []

                def capture(sql, parameters, **kw):
                    calls.append((sql, parameters))
                    return SimpleNamespace(result_rows=[(Decimal('19.25'),)])

                @contextmanager
                def cursor():
                    yield SimpleNamespace(execute=capture, fetchall=lambda: [(Decimal('19.25'),)])

                @contextmanager
                def session():
                    yield SimpleNamespace(cursor=cursor, query=capture)

                source = SimpleNamespace(database=schema, dialect=dialect, label='Remote',
                                         connection=session, inspect=lambda conn: raw)
                reader = LiveReader(source, raw)
                plan = dict(_TOTAL, table=f'{schema}.orders', filters=[dict(column='status', value=attack)])
                self.assertEqual(reader.query(plan)['rows'], [{'sum_amount': 19.25}])
                [(sql, params)] = calls
                self.assertNotIn(attack, sql)
                self.assertIn(attack, params.values() if isinstance(params, dict) else params)
                quote = '"' if dialect == 'postgres' else '`'
                self.assertIn(f'{quote}{schema}{quote}.{quote}orders{quote}', sql)
                with self.assertRaises(ValueError):
                    reader.query(_TOTAL)
                if dialect == 'clickhouse':
                    with self.assertRaises(ValueError):
                        reader.query(dict(plan, group_by=f'{schema}.shops.name'))
                with patch.object(source, 'inspect', side_effect=RuntimeError('private-driver-error')):
                    with self.assertRaises(ValueError) as error:
                        reader.query(plan)
                self.assertNotIn('private-driver-error', str(error.exception))
