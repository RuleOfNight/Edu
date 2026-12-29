"""Run with CLICKHOUSE_BINARY=/path/to/clickhouse python3 clickhouse/test_tenant_row_permissions.py -v.

Uses the official 25.8 Linux binary as both server and client. All databases,
users and policies live in a new temporary directory for this run only.
"""

import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
import unittest


BINARY = os.getenv('CLICKHOUSE_BINARY') or shutil.which('clickhouse')
INSTALLER = Path(__file__).with_name('tenant_row_permissions.sql')


@unittest.skipUnless(BINARY, 'Set CLICKHOUSE_BINARY to the ClickHouse 25.8 executable')
class TenantRowPermissions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix='tenant-rls-')
        cls.addClassCleanup(temp.cleanup)
        cls.root = root = Path(temp.name)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        password = secrets.token_hex(16)
        instance = 'test_' + secrets.token_hex(12)
        (root / 'config.xml').write_text(f'''<clickhouse>
            <logger><level>warning</level><console>true</console></logger>
            <path>{root}/data/</path><access_control_path>{root}/access/</access_control_path>
            <listen_host>127.0.0.1</listen_host><tcp_port>{port}</tcp_port>
            <display_name>{instance}</display_name>
            <background_schedule_pool_size>8</background_schedule_pool_size>
            <users_config>users.xml</users_config>
        </clickhouse>''')
        (root / 'users.xml').write_text(f'''<clickhouse>
            <profiles><default/></profiles><quotas><default/></quotas>
            <users><admin><password>{password}</password><networks><ip>127.0.0.1</ip></networks>
                <profile>default</profile><quota>default</quota><access_management>1</access_management>
            </admin></users>
        </clickhouse>''')
        (root / 'client.xml').write_text(f'''<config>
            <host>127.0.0.1</host><port>{port}</port><password>{password}</password>
        </config>''')
        with (root / 'server.log').open('w') as log:
            cls.server = subprocess.Popen([BINARY, 'server', '--config-file=config.xml'],
                                          cwd=root, stdout=log, stderr=subprocess.STDOUT)
        cls.addClassCleanup(cls.stop_server)
        deadline = time.monotonic() + 20
        while cls.server.poll() is None and time.monotonic() < deadline:
            try:
                with socket.create_connection(('127.0.0.1', port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise RuntimeError((root / 'server.log').read_text())
        if cls.sql('SELECT displayName()') != instance:
            raise RuntimeError('Refusing to modify an unknown ClickHouse server')
        cls.sql('''
            CREATE DATABASE school;
            CREATE DATABASE other;
            CREATE TABLE school.marks (campus UInt32, class_id String, subject_id Nullable(String), label String)
                ENGINE = Memory;
            INSERT INTO school.marks VALUES
                (1,'A','math','a-math'), (1,'A','bio','a-bio'), (1,'B','math','b-math'),
                (1,'B','bio','b-bio'), (2,'A','math','other-campus'), (1,'A',NULL,'null-subject');
            CREATE TABLE school.history AS school.marks ENGINE = Memory;
            CREATE TABLE other.marks AS school.marks ENGINE = Memory;
            INSERT INTO school.history SELECT * FROM school.marks;
            INSERT INTO other.marks SELECT * FROM school.marks;
            CREATE TABLE school.sales (company String, branch String, label String) ENGINE = Memory;
            INSERT INTO school.sales VALUES ('red','X','red-x'), ('red','Y','red-y'), ('blue','X','blue-x');
        ''')
        cls.template = INSTALLER.read_text(encoding='utf-8')
        for db, table in [('school', 'marks'), ('school', 'history'), ('other', 'marks')]:
            cls.sql(cls.render(db, table, 'campus', 'class_id', 'subject_id'))
        cls.sql(cls.render('school', 'sales', 'company', 'branch', 'branch'))
        for name in ['reader', 'colleague', 'empty_reader']:
            cls.sql(f'''
                CREATE USER {name} IDENTIFIED WITH sha256_password BY '{password}' HOST IP '127.0.0.1';
                GRANT SELECT ON school.* TO {name};
                GRANT SELECT ON other.marks TO {name};
                GRANT SELECT ON tenant_acl.read_grants TO {name};
            ''')
        cls.sql('''
            INSERT INTO tenant_acl.read_grants VALUES
                ('reader', '1', 'school', 'marks', 'A', 'math'),
                ('reader', '1', 'school', 'marks', 'B', 'bio'),
                ('reader', 'red', 'school', 'sales', 'X', 'X'),
                ('colleague', '2', 'school', 'marks', 'A', 'math'),
                ('colleague', '2', 'school', 'marks', 'A', 'math');
        ''')
        # Reinstall without losing any grants. A permissive rule must not bypass the guards.
        cls.sql(cls.render('school', 'marks', 'campus', 'class_id', 'subject_id'))
        cls.sql('''
            CREATE ROW POLICY another_rule ON school.marks AS PERMISSIVE FOR SELECT USING 1 TO ALL;
            CREATE ROW POLICY another_rule ON tenant_acl.read_grants AS PERMISSIVE FOR SELECT USING 1 TO ALL;
        ''')

    @classmethod
    def stop_server(cls):
        cls.server.terminate()
        try:
            cls.server.wait(timeout=15)
        except subprocess.TimeoutExpired:
            cls.server.kill()
            cls.server.wait()

    @classmethod
    def sql(cls, query, user='admin', *params):
        if cls.server.poll() is not None:
            raise RuntimeError((cls.root / 'server.log').read_text())
        result = subprocess.run([BINARY, 'client', '--config-file=client.xml', '--multiquery',
                                 '--user=' + user, *params], cwd=cls.root, input=query,
                                text=True, capture_output=True, timeout=25)
        if result.returncode:
            raise RuntimeError(result.stderr)
        return result.stdout.strip()

    @classmethod
    def render(cls, db, table, tenant, scope, pair):
        return cls.sql(cls.template, 'admin', f'--param_data_db={db}', f'--param_data_table={table}',
                       f'--param_tenant_col={tenant}', f'--param_scope_col={scope}', f'--param_pair_col={pair}')

    def test_exact_pairs_and_tenant(self):
        self.assertEqual(self.sql('SELECT label FROM school.marks ORDER BY label', 'reader'),
                         'a-math\nb-bio')
        self.assertEqual(self.sql('SELECT count() FROM school.marks WHERE campus = 2', 'reader'), '0')

    def test_resource_isolation(self):
        for table in ['other.marks', 'school.history']:
            with self.subTest(table=table):
                self.assertEqual(self.sql(f'SELECT count() FROM {table}', 'reader'), '0')

    def test_branch_only(self):
        self.assertEqual(self.sql('SELECT label FROM school.sales', 'reader'), 'red-x')

    def test_no_grants(self):
        for table in ['school.marks', 'school.sales', 'tenant_acl.read_grants']:
            with self.subTest(table=table):
                self.assertEqual(self.sql(f'SELECT count() FROM {table}', 'empty_reader'), '0')

    def test_own_grants_only(self):
        self.assertEqual(self.sql('SELECT principal, count() FROM tenant_acl.read_grants GROUP BY principal',
                                  'reader'), 'reader\t3')
        with self.assertRaisesRegex(RuntimeError, 'ACCESS_DENIED|Not enough privileges'):
            self.sql("INSERT INTO tenant_acl.read_grants VALUES ('reader','1','school','history','A','math')",
                     'reader')

    def test_revoke_all_duplicates(self):
        query = 'SELECT label FROM school.marks'
        self.assertEqual(self.sql(query, 'colleague'), 'other-campus')
        self.sql('''
            ALTER TABLE tenant_acl.read_grants DELETE WHERE principal = 'colleague'
                AND tenant_id = '2' AND resource_db = 'school' AND resource_table = 'marks'
                AND scope_id = 'A' AND pair_id = 'math' SETTINGS mutations_sync = 1;
        ''')
        self.assertEqual(self.sql(query, 'colleague'), '')
        self.assertEqual(self.sql('SELECT count() FROM school.marks', 'reader'), '2')

    def test_invalid_mapping_rejected(self):
        with self.assertRaisesRegex(RuntimeError, 'Use simple names'):
            self.render('school', 'marks', 'campus', 'class-id', 'subject_id')
        with self.assertRaisesRegex(RuntimeError, 'Check the target table'):
            self.sql(self.render('school', 'marks', 'campus', 'missing', 'subject_id'))


if __name__ == '__main__':
    if not BINARY:
        raise SystemExit('Set CLICKHOUSE_BINARY to a ClickHouse 25.8 executable')
    unittest.main()
