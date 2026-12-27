"""No running database or external network is needed for these checks."""
import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, patch

from backend.mcp_middleware.live_connection import connect_source, demo_source


def _tables(source):
    return {table['name']: table for table in source.catalog()['tables']}


class SQLiteSources(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'sources'
        self.root.mkdir()
        env = patch.dict(os.environ, MCP_SQLITE_DIR=str(self.root))
        env.start()
        self.addCleanup(env.stop)

    def write(self, name, sql):
        with closing(sqlite3.connect(self.root / name)) as db:
            db.executescript(sql)

    def source(self, name):
        return connect_source(dict(dialect='sqlite', database=name))

    def test_demo_is_seeded_once_and_refreshes_after_schema_changes(self):
        with ThreadPoolExecutor(max_workers=3) as pool:
            sources = list(pool.map(lambda _: demo_source(), range(4)))
        source = sources[0]
        self.assertEqual({p.name for p in self.root.iterdir()}, {'live_demo.sqlite'})
        self.assertEqual(set(_tables(source)), {'customers', 'orders', 'products', 'order_items'})
        with source.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*), sum(total) FROM orders').fetchone(), (4, 900000))
            self.assertEqual(conn.execute('SELECT sum(quantity*unit_price) FROM order_items').fetchone(), (900000,))
        self.write(source.database, '''
            CREATE TABLE refunds (id INTEGER PRIMARY KEY, order_id INT REFERENCES orders);
            ALTER TABLE orders ADD COLUMN discount NUMERIC(10, 2);
            INSERT INTO refunds VALUES (1, 102);
        ''')
        for reader in [source, sources[-1], demo_source()]:
            tables = _tables(reader)
            self.assertEqual(tables['refunds']['foreign_keys'][0]['references'], ['id'])
            self.assertEqual(tables['orders']['columns'][-1]['kind'], 'number')
        self.write(source.database, 'DROP TABLE refunds;')
        self.assertNotIn('refunds', _tables(source))

    def test_concurrent_ddl_visible_only_to_the_next_read(self):
        self.write('stock.db', 'PRAGMA journal_mode=WAL; CREATE TABLE stock(qty INT); INSERT INTO stock VALUES(7);')
        source = self.source('stock.db')
        with source.connection() as snapshot:
            old = source.inspect(snapshot)
            self.write('stock.db', 'ALTER TABLE stock ADD COLUMN unit TEXT; UPDATE stock SET qty=20;')
            self.assertEqual(source.inspect(snapshot), old)
            self.assertEqual(snapshot.execute('SELECT * FROM stock').fetchone(), (7,))
            self.assertEqual(len(_tables(source)['stock']['columns']), 2)
        with source.connection() as current:
            self.assertEqual(current.execute('SELECT * FROM stock').fetchone(), (20, None))

    def test_ordered_keys_quoted_names_and_ordinary_tables(self):
        self.write('shop.db', '''
            CREATE TABLE parent (x INT, y INT, code TEXT, PRIMARY KEY(y, x), UNIQUE(code, x));
            CREATE UNIQUE INDEX extra_key ON parent(code);
            CREATE UNIQUE INDEX expression_key ON parent(upper(code));
            CREATE UNIQUE INDEX partial_key ON parent(y) WHERE x > 1;
            CREATE TABLE child (a INT, b INT, c INT, d INT,
                FOREIGN KEY(a, b) REFERENCES PARENT,
                FOREIGN KEY(c, d) REFERENCES parent(Y, X));
            CREATE TABLE "a'b" (id INTEGER PRIMARY KEY AUTOINCREMENT, content BLOB);
            CREATE VIEW hidden AS SELECT * FROM parent;
            CREATE TRIGGER tr AFTER INSERT ON parent BEGIN DELETE FROM child; END;
        ''')
        source = self.source('shop.db')
        tables = _tables(source)
        self.assertEqual(set(tables), {'parent', 'child', "a'b"})
        self.assertEqual(tables['parent']['primary_key'], ['y', 'x'])
        self.assertEqual(tables['parent']['unique_keys'], [['code'], ['code', 'x']])
        self.assertEqual(tables["a'b"]['columns'][1]['kind'], 'other')
        self.assertCountEqual(tables['child']['foreign_keys'], [
            dict(columns=pair, schema_name=None, table='parent', references=['y', 'x'])
            for pair in (['a', 'b'], ['c', 'd'])])
        with source.connection() as conn:
            for sql in ['SELECT * FROM hidden', 'SELECT * FROM sqlite_master', 'SELECT * FROM sqlite_sequence']:
                with self.subTest(sql=sql), self.assertRaises(sqlite3.DatabaseError):
                    conn.execute(sql)

    def test_readonly_no_escape_and_close_on_error(self):
        source = demo_source()
        with self.assertRaisesRegex(ArithmeticError, 'example'):
            with source.connection() as conn:
                self.assertEqual(conn.execute('PRAGMA query_only').fetchone(), (1,))
                self.assertEqual(conn.execute('PRAGMA trusted_schema').fetchone(), (0,))
                self.assertEqual(conn.execute('SELECT count(*) FROM orders').fetchone(), (4,))
                for sql in ['DELETE FROM orders', 'PRAGMA query_only=OFF', "ATTACH ':memory:' AS evil",
                            'CREATE TEMP TABLE t(i)', "SELECT load_extension('abc')", 'SELECT * FROM sqlite_schema']:
                    with self.subTest(sql=sql), self.assertRaises(sqlite3.DatabaseError):
                        conn.execute(sql)
                raise ArithmeticError('example')
        with self.assertRaises(sqlite3.ProgrammingError):
            conn.execute('SELECT 1')

    def test_no_virtual_or_shadow_tables(self):
        self.write('text.db', 'CREATE TABLE regular (body TEXT);')
        try:
            self.write('text.db', 'CREATE VIRTUAL TABLE searchable USING fts5(body);')
        except sqlite3.OperationalError as exc:
            if 'no such module' in str(exc):
                self.skipTest('SQLite build lacks FTS5')
            raise
        source = self.source('text.db')
        self.assertEqual(set(_tables(source)), {'regular'})
        with source.connection() as conn:
            for table in ('searchable', 'searchable_data'):
                with self.assertRaises(sqlite3.DatabaseError):
                    conn.execute(f'SELECT * FROM {table}')

    def test_independent_files_and_directory_revalidation(self):
        self.write('one.sqlite', 'CREATE TABLE invoices(amount INT); INSERT INTO invoices VALUES(7);')
        self.write('two.sqlite', 'CREATE TABLE invoices(amount INT); INSERT INTO invoices VALUES(13);')
        first, second = self.source('one.sqlite'), self.source('two.sqlite')
        with first.connection() as left, second.connection() as right:
            self.assertEqual(left.execute('SELECT * FROM invoices').fetchone(), (7,))
            self.assertEqual(right.execute('SELECT * FROM invoices').fetchone(), (13,))
        with patch.dict(os.environ, MCP_SQLITE_DIR=str(self.root.parent)):
            with self.assertRaises(RuntimeError):
                first.catalog()
        (self.root / first.database).unlink()
        with self.assertRaises(RuntimeError):
            first.catalog()
        self.assertFalse((self.root / first.database).exists())

    def test_only_real_files_under_operator_directory(self):
        outside = self.root.parent / 'private.sqlite'
        outside.touch()
        os.link(outside, self.root / 'link.db')
        for name in ('missing.db', '../private.sqlite', '..\\private.sqlite', str(outside), 'x.db?mode=rwc',
                     'file:x.db', ':memory:', 'con.db', 'other.xls', 'link.db', 'C:private.sqlite', 'foo.db:ads.db'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.source(name)
        self.assertFalse((self.root / 'missing.db').exists())
        self.write('live_demo.sqlite', 'CREATE TABLE unrelated(id INT);')
        with self.assertRaises(ValueError):
            demo_source()
        self.assertEqual(set(_tables(self.source('live_demo.sqlite'))), {'unrelated'})


class NetworkSources(unittest.TestCase):
    spec = dict(dialect='postgres', host='localhost', database='store', user='analyst', password='pw-secret')

    def setUp(self):
        env = patch.dict(os.environ, MCP_DB_ALLOWED_HOSTS='')
        env.start()
        self.addCleanup(env.stop)

    def test_strict_params_and_no_driver_options(self):
        for changes in [dict(port=True), dict(port=65536), dict(port='5432'), dict(port=0), dict(tls=1),
                        dict(dialect='invalid'), dict(dialect='sqlite'), dict(password=None), dict(user=''),
                        dict(database='dbname=prod host=evil'), dict(database='postgres://evil'),
                        dict(dsn='postgres://evil'), dict(options='-c foo=bar'), dict(sql='select 1'),
                        dict(host='h@127.0.0.1'), dict(host='/tmp'), dict(host='127.0.0.1:5432'),
                        dict(host='127.1'), dict(host='127.0.0.1,evil'), dict(host='::ffff:127.0.0.1'),
                        dict(host='localhost.'), dict(host='example.com'), dict(host='169.254.169.254')]:
            with self.subTest(change=changes), self.assertRaises(ValueError) as err:
                connect_source(dict(self.spec, **changes))
            self.assertNotIn('pw-secret', str(err.exception))

    def test_pg_tls_pinned_endpoint_and_revoked_allowlist(self):
        with patch.dict(os.environ, MCP_DB_ALLOWED_HOSTS='db.example:5433'):
            with self.assertRaises(ValueError):
                connect_source(dict(self.spec, host='db.example'))
            source = connect_source(dict(self.spec, host='db.example', port=5433, tls=True))
            address = [(2, 1, 6, '', ('192.0.2.10', 5433))]
            with patch('socket.getaddrinfo', return_value=address), patch('psycopg2.connect') as pg:
                with source.connection() as conn:
                    self.assertIs(conn, pg.return_value)
                    self.assertEqual(pg.call_args.kwargs['hostaddr'], '192.0.2.10')
                    self.assertEqual(pg.call_args.kwargs['host'], 'db.example')
                    self.assertEqual(pg.call_args.kwargs['sslmode'], 'verify-full')
                    self.assertTrue(conn.set_session.call_args.kwargs['readonly'])
                conn.close.assert_called_once()
            with patch('socket.getaddrinfo', return_value=[(2, 1, 6, '', ('169.254.169.254', 5433))]), patch('psycopg2.connect') as pg:
                with self.assertRaises(RuntimeError):
                    source.catalog()
                pg.assert_not_called()
        with patch('socket.getaddrinfo') as resolve, self.assertRaises(RuntimeError):
            source.catalog()
        resolve.assert_not_called()

    def test_no_credentials_in_exception_and_cleanup_on_setup_error(self):
        source = connect_source(self.spec)
        self.assertNotIn('pw-secret', repr(source))
        self.assertEqual(source.label, 'store')
        with patch('psycopg2.connect') as pg:
            pg.return_value.set_session.side_effect = Exception('pw-secret')
            with self.assertRaises(RuntimeError) as err:
                source.catalog()
            self.assertNotIn('pw-secret', str(err.exception))
            pg.return_value.close.assert_called_once()
        with patch('backend.mcp_middleware.live_introspect.inspect_remote', side_effect=Exception('pw-secret')):
            with self.assertRaises(RuntimeError) as err:
                source.inspect(MagicMock())
            self.assertNotIn('pw-secret', str(err.exception))

    def test_mysql_readonly_and_pinned_socket(self):
        source = connect_source(dict(self.spec, dialect='mysql', tls=True))
        with patch('pymysql.connect') as mysql, patch('socket.create_connection') as connect:
            with source.connection() as conn:
                self.assertEqual(connect.call_args.args[0], ('127.0.0.1', 3306))
                conn.connect.assert_called_once_with(sock=connect.return_value)
                self.assertFalse(mysql.call_args.kwargs['local_infile'])
                self.assertTrue(mysql.call_args.kwargs['ssl'].check_hostname)
                conn.cursor.return_value.__enter__.return_value.execute.assert_called_with('START TRANSACTION READ ONLY')
            conn.close.assert_called_once()
            connect.return_value.close.assert_called_once()

    def test_clickhouse_readonly_and_redirects_disabled(self):
        source = connect_source(dict(self.spec, dialect='clickhouse', tls=True))
        with patch('clickhouse_connect.get_client') as client:
            with source.connection() as conn:
                options = client.call_args.kwargs
                self.assertEqual(options['settings']['readonly'], 1)
                self.assertEqual(options['host'], '127.0.0.1')
                self.assertEqual(options['port'], 8443)
                self.assertTrue(options['verify'])
                with patch('urllib3.PoolManager.urlopen') as open_url:
                    options['pool_mgr'].urlopen('POST', 'https://127.0.0.1:8443', redirect=True)
                    self.assertFalse(open_url.call_args.kwargs['redirect'])
            conn.close.assert_called_once()
