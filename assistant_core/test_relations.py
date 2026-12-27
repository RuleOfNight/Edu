"""Offline, tenant-scoped DDL compilation tests."""
import io
import json
import unittest
from contextlib import redirect_stderr
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from .access import Settings
from .schema_import import ImportErrorDDL, build_config, build_federated, inspect_schema, main


DDL = '''
CREATE TABLE stores(org TEXT, code TEXT, zone TEXT, UNIQUE(org, code));
CREATE TABLE orders(org TEXT, store_code TEXT, amount INTEGER,
    FOREIGN KEY (org, store_code) REFERENCES stores(org, code));
'''


class CompilerCases(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ddl = self.root / 'sales.sql'
        self.ddl.write_text(DDL, encoding='utf-8-sig')
        self.source = dict(source='sqlite', database='sales.db', ddl='sales.sql', tenant_columns={'stores': 'org'})
        self.sales = dict(source_id='shop', table='orders', tenant_column='org', dimensions=['store_code'],
                          lookups={'zone': dict(table='stores', column='zone')}, value='amount', metric='sum',
                          grain='order', label='Revenue', keywords=['revenue'])
        self.mapping = dict(issuer='host', tenant_id='t', audience='core', keys={'k': 'public.pem'},
                            sources={'shop': self.source}, resources={'sales': self.sales})

    def compile(self):
        return build_federated(self.mapping, self.root)['resources']['sales']

    def test_cli_relative_paths_offline_and_no_overwrite(self):
        path = self.root / 'mapping.json'
        out = self.root / 'config.json'
        path.write_text(json.dumps(self.mapping), encoding='utf-8')
        args = ['federate', '--mapping', str(path), '--out', str(out)]
        with patch('sqlite3.connect', side_effect=AssertionError('Unexpected database connection')):
            main(args)
        raw = out.read_bytes()
        config = json.loads(raw)
        self.assertEqual(config['sources'], {'shop': {'source': 'sqlite', 'database': 'sales.db'}})
        self.assertNotIn('source', config)
        resource = Settings.model_validate(config).resources['sales']
        self.assertEqual(resource.columns, ['amount', 'store_code', 'zone'])
        self.assertEqual(resource.dimensions, {'store_code': 'string', 'zone': 'string'})
        edge, = resource.lookups['zone'].path
        self.assertEqual((edge.local, edge.remote), (['org', 'store_code'], ['org', 'code']))
        self.assertEqual(edge.tenant_column, 'org')
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            main(args)
        self.assertEqual(out.read_bytes(), raw)

    def test_explicit_hidden_columns_and_reused_target(self):
        self.sales.update(columns=['amount', 'zone'])
        self.sales['lookups']['store'] = {'table': 'stores', 'column': 'code'}
        before = deepcopy(self.mapping)
        item = self.compile()
        self.assertEqual(item['columns'], ['amount', 'zone'])
        self.assertEqual(set(item['dimensions']), {'store_code', 'zone', 'store'})
        self.assertEqual(item['lookups']['zone']['path'], item['lookups']['store']['path'])
        self.assertEqual(before, self.mapping)

    def test_schema_and_implicit_primary_key(self):
        sql = '''CREATE TABLE ref.stores(org TEXT, code TEXT PRIMARY KEY, zone INT);
                 CREATE TABLE sales.orders(org TEXT, store_code TEXT REFERENCES ref.stores, amount INT);'''
        self.ddl.write_text(sql, encoding='utf-8')
        self.source.update(source='postgres', database='db', tenant_columns={'ref.stores': 'org'})
        self.sales.update(schema_name='sales', dimensions=[])
        self.sales['lookups']['zone'].update(schema_name='ref')
        resource = self.compile()
        self.assertEqual(resource['dimensions'], {'zone': 'integer'})
        edge, = resource['lookups']['zone']['path']
        self.assertEqual((edge['schema_name'], edge['remote']), ('ref', ['code']))

    def test_missing_partial_wrong_type_or_ambiguous_key(self):
        for sql in (DDL.replace(', UNIQUE(org, code)', ''),
                    DDL.replace('(org, store_code) REFERENCES stores(org, code)', '(store_code) REFERENCES stores(code)'),
                    DDL.replace('stores(org, code)', 'stores(code, org)'),
                    DDL.replace('store_code TEXT', 'store_code INTEGER'),
                    DDL.replace('amount INTEGER,', 'amount INTEGER, another TEXT, '
                                'FOREIGN KEY (org, another) REFERENCES stores(org, code),')):
            self.ddl.write_text(sql, encoding='utf-8')
            with self.subTest(sql=sql), self.assertRaises(ImportErrorDDL):
                self.compile()

    def test_intermediate_tenants_and_depth(self):
        for length in (4, 5):
            sql = ['CREATE TABLE orders(org TEXT, amount INT, store_code INT REFERENCES t1(id));']
            for i in range(1, length + 1):
                extra = f', parent_id INT REFERENCES t{i + 1}(id)' if i < length else ', zone TEXT'
                sql.append(f'CREATE TABLE t{i}(company TEXT, id INT PRIMARY KEY{extra});')
            self.ddl.write_text('\n'.join(sql), encoding='utf-8')
            self.source['tenant_columns'] = {f't{i}': 'company' for i in range(1, length + 1)}
            self.sales['lookups']['zone']['table'] = f't{length}'
            if length == 4:
                path = self.compile()['lookups']['zone']['path']
                self.assertEqual([s['table'] for s in path], ['t1', 't2', 't3', 't4'])
                self.assertTrue(all(s['tenant_column'] == 'company' for s in path))
                del self.source['tenant_columns']['t2']
            with self.assertRaises(ImportErrorDDL):
                self.compile()

    def test_reject_unreviewed_lookup_and_manual_path(self):
        for request in ({'table': 'stores', 'column': 'org'}, {'table': 'stores', 'column': 'missing'},
                        {'table': 'stores', 'column': 'zone', 'path': []},
                        {'table': 'stores', 'column': 'zone', 'source_id': 'shop'},
                        {'table': 'stores', 'column': 'zone', 'sql': 'unsafe'}, []):
            self.sales['lookups']['zone'] = request
            with self.subTest(request=request), self.assertRaises(ImportErrorDDL):
                self.compile()
        del self.mapping['sources']
        self.mapping['source'] = 'sqlite'
        del self.sales['source_id']
        self.sales['lookups'] = {'store_code': {'column': 'zone', 'path': [
            {'local': ['store_code'], 'remote': ['code'], 'table': 'stores', 'tenant_column': 'org'}]}}
        with self.assertRaises(ImportErrorDDL):
            build_config(inspect_schema(DDL, 'sqlite'), self.mapping)

    def test_root_tenant_must_agree_even_without_joins(self):
        self.sales.pop('lookups')
        self.source['tenant_columns'] = {'orders': 'org'}
        self.assertEqual(self.compile()['lookups'], {})
        self.source['tenant_columns']['orders'] = 'store_code'
        with self.assertRaises(ImportErrorDDL):
            self.compile()

    def test_source_boundaries(self):
        (self.root / 'other.sql').write_text('CREATE TABLE stores(org TEXT, code TEXT, zone TEXT, UNIQUE(org, code));', encoding='utf-8')
        self.mapping['sources']['other'] = dict(self.source, ddl='other.sql', database='other.db')
        self.ddl.write_text(DDL[DDL.index('CREATE TABLE orders'):], encoding='utf-8')
        self.source['tenant_columns'] = {}
        with self.assertRaises(ImportErrorDDL):
            self.compile()
        for value in (None, 'other', 'missing', []):
            self.sales['source_id'] = value
            with self.subTest(value=value), self.assertRaises(ImportErrorDDL):
                self.compile()

    def test_paths_and_connection_details_rejected(self):
        for changes in [{'ddl': name} for name in ('../sales.sql', str(self.ddl), r'C:\sales.sql',
                                                  r'\\server\file.sql', 'NUL', 'sales.sql:stream', None)] + [
                    {'dsn': 'private-secret'}, {'database': '../tenant.sqlite'}, {'tenant_columns': None}]:
            before = self.source.copy()
            self.source.update(changes)
            with self.subTest(changes=changes), self.assertRaises(ImportErrorDDL) as caught:
                self.compile()
            self.assertNotIn('private-secret', str(caught.exception))
            self.mapping['sources']['shop'] = self.source = before


if __name__ == '__main__':
    unittest.main()
