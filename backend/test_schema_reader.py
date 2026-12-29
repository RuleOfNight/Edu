"""Tests run without a provider, a running web server or a school database."""
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from assistant_core.dialect import detect
from assistant_core.schema_import import inspect_schema
from backend.school_fixtures import fixture_account, fake_directory
from backend.mcp_middleware.schema_reader import demo_schema, get_reader


ADMIN = fixture_account('gd_minhtri', uid=4, role='GROUP_DIRECTOR', pairs=((101, 4), (102, 7)))
TOTAL = dict(table='orders', metric='sum', column='amount', group_by='branches.name')


class DemoTests(unittest.TestCase):
    def setUp(self):
        self.accounts = fake_directory(self)
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop('MCP_SCHEMA_CONFIG', None)
        self.sql = demo_schema()['sql']
        self.catalog = inspect_schema(self.sql, 'sqlite')
        self.reader = get_reader(self.catalog, ADMIN)

    def test_demo_real_query_with_fk_and_scope_on_both_tables(self):
        cases = [('gd_minhtri', [('Hà Nội', 400000), ('Đà Nẵng', 500000)], 4),
                 ('gv_thilan', [('Hà Nội', 400000)], 2), ('gv_quochung', [('Cần Thơ', 999999)], 1)]
        for username, expected, count in cases:
            reader = get_reader(self.catalog, self.accounts[username])
            actual = reader.local_answer('Tổng doanh thu theo chi nhánh?')['tables'][0]
            self.assertEqual(actual['rows'], [{'branches.name': name, 'sum_amount': v} for name, v in expected])
            self.assertEqual(reader.local_answer('Có bao nhiêu đơn hàng?')['tables'][0]['rows'], [{'count': count}])
            self.assertTrue(all(reader.local_answer(q) for q in reader.questions))
            self.assertEqual(reader.query(TOTAL), actual)
        for persona in [replace(ADMIN, user_id=-1), replace(ADMIN, is_active=False), self.accounts['tts_ducminh']]:
            self.assertIsNone(get_reader(self.catalog, persona))

    def test_local_plan_and_render_do_not_execute_a_query(self):
        self.assertTrue(self.reader.is_demo)
        table = self.reader.query(TOTAL)
        with patch.object(self.reader, 'query', side_effect=AssertionError):
            plan = self.reader.local_plan('Tổng doanh thu theo chi nhánh?')
            self.assertEqual(plan, TOTAL)
            result = self.reader.format_local_answer(plan, table)
        self.assertEqual(result, self.reader.local_answer('Tổng doanh thu theo chi nhánh?'))

    def test_metadata_query_and_filter(self):
        exposed = json.dumps([self.reader.catalog, self.reader.tool_spec])
        for hidden in ['branch_id', 'tenant_id', 'order_id', 'sqlite_schema', 'gd_minhtri', 'profile.json']:
            self.assertNotIn(hidden, exposed)
        self.assertEqual(self.reader.tool_spec['name'], 'query_data')
        args = dict(TOTAL, metric='avg', filters=[dict(column='status', value='Đã giao')])
        result = self.reader.query(dict(args, limit=1))
        self.assertTrue(result['more'])
        self.assertEqual(result['column_labels'], {'branches.name': 'Chi nhánh', 'avg_amount': 'Trung bình doanh thu'})
        self.assertIn('đang giao', result['explanation'])
        self.assertEqual(result['rows'], [{'branches.name': 'Hà Nội', 'avg_amount': 200000}])
        args['filters'].append(dict(column='branches.name', value='Đà Nẵng'))
        self.assertEqual(self.reader.query(args)['rows'], [{'branches.name': 'Đà Nẵng', 'avg_amount': 320000}])
        self.assertEqual(self.reader.query(dict(TOTAL, filters=[dict(column='status', value="' OR 1=1 --")]))['rows'], [])

    def test_no_guessing_or_implicit_grants(self):
        for text in ('Tổng doanh thu hôm nay?', 'SUM orders.amount 今天', 'Tổng doanh thu theo', 'Không đếm đơn hàng',
                     'Có bao nhiêu đơn hàng ở Hà Nội?', 'Tổng doanh thu theo chi nhánh tháng 4?',
                     'Tổng doanh thu ở Mỹ', 'Tổng doanh thu > 10', 'Đếm orders không giao'):
            with self.subTest(text=text):
                self.assertIsNone(self.reader.local_answer(text))
        self.assertEqual(self.reader.local_answer('SUM orders.amount')['tables'][0]['rows'], [{'sum_amount': 900000}])
        base = dict(table='orders', metric='count')
        for changes in [dict(sql='SELECT *'), dict(database='secret.db'), dict(tenant_id=1), dict(table='sqlite_master'),
                        dict(metric='count(*)'), dict(column='amount'), dict(group_by=''), dict(group_by='tenant_id'),
                        dict(group_by='branches.branch_id'), dict(group_by='status --'), dict(limit=51), dict(limit=True),
                        dict(metric='sum', column='status'), dict(metric='sum', column='branch_id'),
                        dict(filters=[dict(column='amount', value=True)]), dict(filters=[dict(column='tenant_id', value=2)]),
                        dict(filters=[dict(column='status', value='a')] * 9)]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.reader.query(dict(base, **changes))

    def test_matching_requires_verified_compatible_catalog(self):
        detected = detect(self.sql)
        self.assertEqual(detected.catalog['dialect'], 'generic')
        self.assertIsNotNone(get_reader(dict(detected.catalog, candidates=detected.candidates), ADMIN))
        for catalog in [detected.catalog, dict(detected.catalog, candidates=['mysql']), dict(self.catalog, dialect='mysql'),
                        inspect_schema(self.sql.replace('amount INTEGER', 'amount REAL'), 'sqlite'),
                        inspect_schema(self.sql.replace('branch_id', 'another_id'), 'sqlite')]:
            self.assertIsNone(get_reader(catalog, ADMIN))
        extra = inspect_schema(self.sql + "DELETE FROM orders; INSERT INTO branches VALUES (1, 7, 'bad');", 'sqlite')
        self.assertEqual(get_reader(extra, ADMIN).query(TOTAL), self.reader.query(TOTAL))


DDL = '''CREATE TABLE readings (
    org TEXT COLLATE NOCASE NOT NULL,
    sector TEXT COLLATE NOCASE NOT NULL,
    device TEXT NOT NULL,
    watts REAL,
    measurement_id INTEGER PRIMARY KEY,
    active BOOLEAN,
    password TEXT
);'''
SUBJECT = 'subject-from-middleware'


class ExternalTests(unittest.TestCase):
    def setUp(self):
        self.accounts = fake_directory(self)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.ddl = self.root / 'energy.sql'
        self.db = self.root / 'energy.sqlite'
        self.config = self.root / 'profiles.json'
        self.ddl.write_text(DDL, encoding='utf8')
        self.catalog = inspect_schema(DDL, 'sqlite')
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript(DDL + '''
                INSERT INTO readings VALUES ('acme','A','s1',5.5,1,1,'secret'),('acme','A','s2',7,2,1,'secret'),
                    ('acme','a','s3',200,3,0,'secret'),('ACME','A','s4',500,4,0,'secret'),
                    ('acme','B','s5',25,5,0,'secret');''')
        self.policy = dict(label='Đo điện', tenant_column='org', scope_column='sector',
                           columns=dict(device='Thiết bị', watts='Công suất', measurement_id='Mã đo'))
        self.profile = dict(label='Năng lượng', schema_file='energy.sql', database='energy.sqlite',
                            tables=dict(readings=self.policy), grants={
                                SUBJECT: dict(tenant='acme', scopes=dict(readings=['A'])),
                                'second': dict(tenant='acme', scopes=dict(readings=['B']))})
        self.write()
        env = patch.dict(os.environ, MCP_SCHEMA_CONFIG=str(self.config))
        env.start()
        self.addCleanup(env.stop)
        self.args = dict(table='readings', metric='sum', column='watts')

    def write(self, *profiles):
        self.config.write_text(json.dumps(dict(profiles=profiles or [self.profile])), encoding='utf8')

    def reader(self, subject=SUBJECT, persona=ADMIN):
        return get_reader(self.catalog, persona, authenticated_subject=subject)

    def test_verified_subject_only_and_automatic_numeric_columns(self):
        self.assertIsNone(get_reader(self.catalog, ADMIN))
        self.assertIsNone(self.reader(ADMIN.username))
        self.assertIsNone(get_reader(inspect_schema(demo_schema()['sql'], 'sqlite'), ADMIN))
        reader = self.reader()
        self.assertFalse(reader.is_demo)
        self.assertNotEqual(reader.binding_id, self.reader('second').binding_id)
        self.assertEqual(reader.catalog['tables'][0]['metrics'], ['watts'])
        self.assertNotIn('password', str(reader.catalog))
        self.assertEqual(reader.query(self.args)['rows'], [{'sum_watts': 12.5}])
        self.assertEqual(self.reader(persona=self.accounts['gv_thilan']).query(self.args)['rows'], [{'sum_watts': 12.5}])
        self.assertEqual(self.reader('second').query(self.args)['rows'], [{'sum_watts': 25.0}])
        self.assertEqual(reader.local_answer('Trung bình công suất?')['tables'][0]['rows'], [{'avg_watts': 6.25}])
        self.assertEqual(reader.local_answer('Đếm readings')['tables'][0]['rows'], [{'count': 2}])
        self.policy['metrics'] = []
        self.write()
        with self.assertRaises(ValueError):
            self.reader().query(self.args)

    def test_revocation_no_fallback_or_ambiguous_registration(self):
        reader = self.reader()
        self.write(self.profile, self.profile)
        self.assertIsNone(self.reader())
        del self.profile['grants'][SUBJECT]
        self.write()
        self.assertIsNone(self.reader())
        with self.assertRaises(ValueError):
            reader.query(self.args)
        self.config.write_text('{}', encoding='utf8')
        self.assertIsNone(self.reader())
        self.assertIsNone(get_reader(inspect_schema(demo_schema()['sql'], 'sqlite'), ADMIN))

    def test_invalid_registry(self):
        for changes in [dict(metrics=['measurement_id']), dict(metrics=['device']),
                        dict(columns=dict(password='Mật khẩu')), dict(columns=dict(org='Org')),
                        dict(columns=dict(active='Active')), dict(scope_column='org'), dict(scope_column='unknown')]:
            other = deepcopy(self.profile)
            other['tables']['readings'].update(changes)
            self.write(other)
            with self.subTest(changes=changes):
                self.assertIsNone(self.reader())
        for file in ['../energy.sqlite', 'db.sqlite?mode=rw', 'file:energy.sqlite', 'absent.sqlite']:
            self.write(dict(self.profile, database=file))
            self.assertIsNone(self.reader())
        self.assertFalse((self.root / 'absent.sqlite').exists())

    def test_read_only_storage_type_and_schema_drift(self):
        reader = self.reader()
        with reader._connection() as conn, self.assertRaises(sqlite3.OperationalError):
            conn.execute('DELETE FROM readings')
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript("UPDATE readings SET watts='invalid' WHERE measurement_id=1;")
        with self.assertRaises(ValueError):
            reader.query(self.args)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript('ALTER TABLE readings ADD COLUMN unknown TEXT;')
        self.assertIsNone(self.reader())
        with self.assertRaises(ValueError):
            reader.query(self.args)

    def test_secondary_profile_and_lookup_permissions(self):
        sample = Path(__file__).resolve().parents[1] / 'examples' / 'mcp_schema'
        profile = json.loads((sample / 'profile.json').read_text(encoding='utf-8-sig'))['profiles'][0]
        grants = dict(orders=[1, 2], branches=[1])
        profile['grants'] = {SUBJECT: dict(tenant=1, scopes=grants)}
        sql = demo_schema()['sql']
        catalog = inspect_schema(sql, 'sqlite')
        (self.root / 'retail.sql').write_text(sql, encoding='utf8')
        with closing(sqlite3.connect(self.root / 'retail.sqlite')) as conn:
            conn.executescript(sql + (sample / 'seed.sql').read_text(encoding='utf-8-sig'))
        self.write(self.profile, profile)
        self.assertEqual(self.reader().query(self.args)['rows'], [{'sum_watts': 12.5}])
        reader = get_reader(catalog, ADMIN, authenticated_subject=SUBJECT)
        self.assertEqual(reader.query(dict(table='branches', metric='count'))['rows'], [{'count': 1}])
        with self.assertRaises(ValueError):
            reader.query(dict(TOTAL, limit=1))
        del grants['branches']
        self.write(self.profile, profile)
        reader = get_reader(catalog, ADMIN, authenticated_subject=SUBJECT)
        self.assertNotIn('branches', json.dumps([reader.catalog, reader.tool_spec]))
        with self.assertRaises(ValueError):
            reader.query(TOTAL)
        self.assertEqual(reader.query(dict(table='orders', metric='count'))['rows'], [{'count': 4}])
