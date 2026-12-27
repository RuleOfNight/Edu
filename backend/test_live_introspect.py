"""Contract tests for read-only catalog queries, scope and composite-key visibility."""
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from backend.mcp_middleware import live_introspect as live


def _connection(*results):
    conn = MagicMock()
    cursor = conn.cursor.return_value.__enter__.return_value
    cursor.fetchall.side_effect = results
    return conn, cursor


def _client(rows, *access):
    conn = MagicMock()
    conn.query.return_value = SimpleNamespace(result_rows=rows)
    conn.command.side_effect = access
    return conn


class RemoteInspection(unittest.TestCase):
    def test_postgres_qualified_names_and_composite_order(self):
        cols = [('Sales', 'Orders', 'Account', 'integer', False),
                ('Sales', 'Orders', 'Branch', 'integer', False),
                ('Sales', 'Orders', 'cost', 'numeric(10,2)', True),
                ('Archive', 'Orders', 'Id', 'integer', False),
                ('Archive', 'Orders', 'Office', 'integer', False)]
        keys = [('Archive', 'Orders', 'p', 42, 1, 2, 'Id', None, None, None),
                ('Archive', 'Orders', 'p', 42, 2, 2, 'Office', None, None, None),
                ('Sales', 'Orders', 'f', 3, 2, 2, 'Branch', 'Archive', 'Orders', 'Office'),
                ('Sales', 'Orders', 'f', 3, 1, 2, 'Account', 'Archive', 'Orders', 'Id')]
        conn, cursor = _connection(cols, keys)
        result = live.inspect_remote('postgres', conn, 'OnlyThisDatabase')
        child, parent = result['tables']
        self.assertEqual(result['dialect'], 'postgres')
        self.assertEqual(parent['primary_key'], ['Id', 'Office'])
        self.assertEqual(child['columns'][2], dict(name='cost', type='numeric(10,2)', kind='number', nullable=True))
        self.assertEqual(child['foreign_keys'], [dict(schema_name='Archive', table='Orders',
                                                      columns=['Account', 'Branch'], references=['Id', 'Office'])])
        for call in cursor.execute.call_args_list:
            stmt, params = call.args
            self.assertEqual(params, ('OnlyThisDatabase',))
            self.assertNotIn('OnlyThisDatabase', stmt)
            for clause in ('has_schema_privilege', 'has_column_privilege', "'SELECT'", "'pg_'", 'information_schema', 'LIMIT'):
                self.assertIn(clause, stmt)
        self.assertIn('indpred IS NULL', stmt)
        self.assertIn('indexprs IS NULL', stmt)
        conn.close.assert_not_called()

    def test_no_partial_or_unreadable_key(self):
        cols = [('app', 'child', 'x', 'int', False), ('app', 'parent', 'id', 'int', False)]
        keys = [('app', 'child', 'p', 10, 1, 2, 'x', None, None, None),
                ('app', 'child', 'u', 11, 1, 2, 'x', None, None, None),
                ('app', 'child', 'u', 11, 2, 2, 'private', None, None, None),
                ('app', 'child', 'f', 12, 1, 2, 'x', 'app', 'parent', 'id'),
                ('app', 'child', 'f', 13, 1, 1, 'x', 'app', 'parent', 'private'),
                ('app', 'child', 'f', 14, 1, 1, 'x', 'app', 'missing', 'id'),
                ('app', 'child', 'f', 15, 1, 0, 'x', 'app', 'parent', 'id')]
        for dialect in ('postgres', 'mysql'):
            conn, _ = _connection(cols, keys)
            result = live.inspect_remote(dialect, conn, 'app')
            child = result['tables'][0]
            self.assertEqual(child['primary_key'], [])
            self.assertEqual(child['unique_keys'], [])
            self.assertEqual(child['foreign_keys'], [])
            self.assertNotIn('private', str(result))

    def test_mysql_columns_require_select_and_keys_are_scoped(self):
        cols = [('app', 'People', 'Code', 'varchar', 0), ('app', 'People', 'Parent', 'varchar', 1)]
        keys = [('app', 'People', 'u', 'ByCode', 1, None, 'Code', None, None, None),
                ('app', 'People', 'f', 'ParentCode', 1, 1, 'Parent', 'app', 'People', 'Code')]
        conn, cursor = _connection(cols, keys, [])
        table, = live.inspect_remote('mysql', conn, 'app')['tables']
        self.assertEqual(table['unique_keys'], [['Code']])
        self.assertEqual(table['foreign_keys'][0]['columns'], ['Parent'])
        self.assertIs(table['columns'][0]['nullable'], False)
        self.assertIs(table['columns'][1]['nullable'], True)
        columns, keys = (call.args[0] for call in cursor.execute.call_args_list)
        self.assertIn("FIND_IN_SET('select', LOWER(PRIVILEGES))", columns)
        self.assertIn('BINARY DATABASE()', columns)
        self.assertIn('BINARY k.REFERENCED_TABLE_SCHEMA = BINARY k.TABLE_SCHEMA', keys)
        self.assertIn('UNIQUE_CONSTRAINT_NAME', keys)
        self.assertEqual(live.inspect_remote('mysql', conn, 'app')['tables'], [])
        self.assertEqual(cursor.execute.call_count, 3)

    def test_clickhouse_check_grant_including_column_denials(self):
        conn = _client([('Shop', 'Parts', 'key', 'UInt64'),
                        ('Shop', 'Parts', 'price', 'Nullable(Decimal(10, 2))'),
                        ('Shop', 'Parts', 'private', 'String'),
                        ('Shop', 'OnlyShow', 'x', 'String'),
                        ('other', 'Omitted', 'x', 'String')], 0, 0, '1', 1, '0', 0, 0)
        result = live.inspect_remote('clickhouse', conn, 'Shop')
        table, = result['tables']
        self.assertEqual(table['schema_name'], 'Shop')
        self.assertEqual(table['columns'], [dict(name='key', type='UInt64', kind='integer', nullable=False),
                                             dict(name='price', type='Decimal(10, 2)', kind='number', nullable=True)])
        self.assertEqual((table['primary_key'], table['unique_keys'], table['foreign_keys']), ([], [], []))
        self.assertEqual(conn.query.call_args.kwargs['parameters'], {'db': 'Shop'})
        self.assertIn('currentDatabase()', conn.query.call_args.args[0])
        self.assertEqual(conn.query.call_args.kwargs['settings']['readonly'], 1)
        for call in conn.command.call_args_list:
            self.assertTrue(call.args[0].startswith('CHECK GRANT SELECT'))
            self.assertEqual(call.kwargs['settings']['readonly'], 1)

    def test_clickhouse_database_select_and_nested_types(self):
        conn = _client([('shop', 'items', 'name', 'LowCardinality(Nullable(String))'),
                        ('shop', 'counts', 'created', "DateTime64(3, 'UTC')"),
                        ('shop', 'counts', 'state', "Enum8('private' = 1)")], 1)
        items, counts = live.inspect_remote('clickhouse', conn, 'shop')['tables']
        self.assertEqual(items['columns'][0]['kind'], 'string')
        self.assertTrue(items['columns'][0]['nullable'])
        self.assertEqual(counts['columns'][0]['kind'], 'date')
        self.assertNotIn('private', str(counts))
        self.assertEqual(conn.command.call_count, 1)

    def test_clickhouse_backticks_and_permission_errors(self):
        rows = [('shop', 't`b', 'c`x', 'UInt32')]
        conn = _client(rows, 0, 0, 1)
        live.inspect_remote('clickhouse', conn, 'shop')
        self.assertEqual(conn.command.call_args.args[0], 'CHECK GRANT SELECT(`c\\`x`) ON `shop`.`t\\`b`')
        for failure in ('unknown', None, ValueError('permission denied')):
            with self.assertRaises(ValueError):
                live.inspect_remote('clickhouse', _client(rows, failure), 'shop')

    def test_metadata_limits_fail_closed(self):
        cols = [('shop', 'T', 'id', 'integer', False)]
        with patch.object(live, '_MAX_ROWS', 1):
            for results in ((cols * 2,), (cols, [None] * 2)):
                conn, _ = _connection(*results)
                with self.assertRaises(ValueError):
                    live.inspect_remote('postgres', conn, 'shop')
        with patch.object(live, '_MAX_CHECKS', 1):
            with self.assertRaises(ValueError):
                live.inspect_remote('clickhouse', _client([('shop', 'T', 'id', 'UInt64')], '0'), 'shop')
        for dialect, database in [('mysql', 'Performance_schema'), ('clickhouse', 'SYSTEM'),
                                  ('mysql', 'sys'), ('sqlite', 'shop'), ('postgres', '')]:
            with self.assertRaises(ValueError):
                live.inspect_remote(dialect, None, database)


if __name__ == '__main__':
    unittest.main()
