"""Offline connection hints and generic catalog handoff to the reviewed compiler."""
import json
import os
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from . import proposal
from .connection_mode import connection_hint
from .dialect import detect
from .relations import ImportErrorDDL
from .review import compile_reviewed, validate_proposals


class ConnectionCases(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def test_sources_are_independent(self):
        os.environ.update(ASSISTANT_SHOP_DIALECT='mysql', ASSISTANT_DB_DIALECT='clickhouse')
        profile = {'sources': {'shop': {'source': 'PostgreSQL'}, 'ops': {'database': 'data/file.SQLITE3'}}}
        self.assertEqual(connection_hint(profile, 'shop'), 'postgres')
        self.assertEqual(connection_hint(profile, 'ops'), 'sqlite')
        self.assertIsNone(connection_hint(profile, 'other'))
        self.assertEqual(connection_hint(None, 'shop'), 'mysql')
        self.assertEqual(connection_hint(None, 'main'), 'clickhouse')
        os.environ['ASSISTANT_MAIN_DIALECT'] = 'postgres'
        self.assertEqual(connection_hint(None, 'main'), 'postgres')
        self.assertEqual(connection_hint({'source': 'SQLite'}, 'main'), 'sqlite')

    def test_unambiguous_dsn_prefix_only(self):
        with patch('socket.create_connection', side_effect=AssertionError), patch('sqlite3.connect', side_effect=AssertionError):
            for scheme, expected in [('PostgreSQL+psycopg2', 'postgres'), ('mysql', 'mysql'),
                                     ('clickhouse+native', 'clickhouse'), ('sqlite', 'sqlite')]:
                for key in ('dsn', 'url', 'database'):
                    hint = connection_hint({key: f'{scheme}://user:secret@host/db'}, 'main')
                    self.assertEqual(hint, expected)
        for spec in ({'port': 5432}, {'database': 'shop.db'}, {'database': 'https://private/shop.sqlite'},
                     {'host': 'mysql', 'port': 3306}, {'dsn': 'https://host/?url=postgresql://server'}):
            self.assertIsNone(connection_hint(spec, 'main'))

    def test_invalid_input_is_redacted(self):
        for spec in ({'source': 'secret', 'database': 'shop.sqlite'}, {'source': None},
                     {'dsn': 'postgresql://secret@server', 'url': 'mysql://secret@host'}):
            with self.assertRaises(ImportErrorDDL) as caught:
                connection_hint(spec, 'main')
            self.assertNotIn('secret', str(caught.exception))


class GenericBuildCases(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.sql = ('CREATE TABLE stores(org TEXT, id INT, name TEXT, PRIMARY KEY(org,id));'
                    'CREATE TABLE orders(org TEXT, site INT, quantity INT, '
                    'FOREIGN KEY(org,site) REFERENCES stores(org,id));')
        result = detect(self.sql)
        self.catalogs = {'shop': {**result.catalog, 'candidates': list(result.candidates)}}
        tenants = {'stores': 'org', 'orders': 'org'}
        self.resource = dict(source_id='shop', table='orders', tenant_column='org', dimensions=['site'],
                             value='quantity', metric='sum', unit='sản phẩm', grain='Mỗi đơn hàng',
                             label='Số lượng', keywords=['số lượng'], lookups={'area': {'table': 'stores', 'column': 'name'}})
        self.raw = {'proposals': [{'id': 'units', 'question': '', 'options': [{'title': 'Đếm', 'resource': self.resource}]}],
                    'tenant_columns': {'shop': tenants}}
        self.source = dict(database='test', tenant_columns=tenants, scope_columns={'orders': ['site']})
        self.profile = dict(tenant_id='ours', issuer='test', audience='app', keys={'test': 'public.pem'},
                            sources={'shop': self.source})

    def build(self):
        return compile_reviewed(self.catalogs, self.raw, {}, self.profile, Path.cwd())

    def test_generic_metadata_and_build(self):
        self.catalogs['shop']['dsn'] = 'secret'
        before = deepcopy(self.catalogs)
        with patch.object(proposal, '_request', return_value=self.raw) as request:
            self.assertEqual(proposal.propose(self.catalogs), self.raw)
            packet = request.call_args.args[0]
            self.assertEqual(packet['shop']['dialect'], 'generic')
            self.assertNotIn('secret', json.dumps(packet))
            self.assertNotIn('candidates', packet['shop'])
        for target in ('sqlite', 'postgres', 'mysql'):
            with self.subTest(target):
                self.source.update(source=target, database='test')
                config = self.build()
                self.assertEqual(config['sources']['shop'], {'source': target, 'database': 'test'})
                self.assertEqual(config['resources']['units']['lookups']['area']['path'][0]['local'], ['org', 'site'])
        self.assertEqual(self.catalogs, before)

    def test_missing_or_incompatible_driver_stops_build(self):
        with self.assertRaisesRegex(ImportErrorDDL, 'sources.shop.source'):
            self.build()
        self.source['source'] = 'clickhouse'
        with self.assertRaisesRegex(ImportErrorDDL, 'NULL'):
            self.build()
        self.catalogs['shop']['candidates'].append('clickhouse')
        with self.assertRaisesRegex(ImportErrorDDL, 'JOIN'):
            self.build()
        self.catalogs['shop'] = detect(self.sql, hint='postgres').catalog
        with self.assertRaisesRegex(ImportErrorDDL, 'không khớp'):
            self.build()
        del self.source['source']
        self.assertEqual(self.build()['sources']['shop']['source'], 'postgres')

    def test_driver_derived_from_filename_or_environment(self):
        self.source['database'] = 'shop.sqlite'
        self.assertEqual(self.build()['sources']['shop']['source'], 'sqlite')
        self.source['database'] = 'shop'
        os.environ['ASSISTANT_SHOP_DIALECT'] = 'postgresql'
        self.assertEqual(self.build()['sources']['shop']['source'], 'postgres')
        self.source['dsn'] = 'postgresql://private-user:secret@server/shop'
        with self.assertRaises(ImportErrorDDL) as error:
            self.build()
        self.assertNotIn('secret', str(error.exception))

    def test_validate_again_for_sqlite_date_columns(self):
        result = detect(self.sql.replace('quantity INT', 'quantity INT, created_at TEXT'))
        self.catalogs['shop'] = {**result.catalog, 'candidates': list(result.candidates)}
        self.assertFalse(validate_proposals(self.catalogs, self.raw)['proposals'][0]['question'])
        self.source['source'] = 'sqlite'
        with self.assertRaisesRegex(ImportErrorDDL, 'analyze'):
            self.build()

    def test_validate_again_for_postgres_identifier_limit(self):
        key = 'zone_' + 'x' * 60
        result = detect(self.sql.replace('name TEXT', f'{key} TEXT'))
        self.catalogs['shop'] = {**result.catalog, 'candidates': list(result.candidates)}
        self.resource['lookups']['area']['column'] = key
        self.source['source'] = 'postgres'
        with self.assertRaisesRegex(ImportErrorDDL, '63 byte'):
            self.build()
