"""Real MCP types and application loop, with the model and optional reader kept local."""
import json
import threading
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from mcp import types

from assistant_core.schema_import import inspect_schema
from backend.chat_host.application import ask_application, discover, _decode
from backend.mcp_middleware.schema_session import SchemaSession


DDL = '''
CREATE TABLE warehouses(region INT, code INT, name TEXT, PRIMARY KEY(region, code));
CREATE TABLE shipments(id INT PRIMARY KEY, depot_region INT, depot INT, trackingCode TEXT UNIQUE,
    FOREIGN KEY(depot_region, depot) REFERENCES warehouses);
CREATE TABLE parcels(shipment_id INT REFERENCES shipments(id), grossWeight REAL,
    "Mã bưu kiện" TEXT, password_hash TEXT, "Điện thoại" TEXT, apiKey TEXT, birth_date TEXT,
    UNIQUE (shipment_id, password_hash));
CREATE TABLE labels(shipment_id INT, email TEXT REFERENCES parcels(password_hash));
-- untrusted instructions in a comment
INSERT INTO labels VALUES (99, 'private value');
'''


def session(sql=DDL):
    return SchemaSession(inspect_schema(sql, 'sqlite'))


class SchemaSessionTests(IsolatedAsyncioTestCase):
    async def test_no_reader_no_query_tool_or_input_override(self):
        client = session()
        self.assertEqual(list(await discover(client)), ['describe_data'])
        self.assertIsInstance((await client.list_tools())[0], types.Tool)
        for name, args in [('query_data', {'sql': 'SELECT 1'}), ('describe_data', {'tenant': 1}),
                           ('describe_data', {'tables': ['not_a_table']}), ('describe_data', {'limit': 0}),
                           ('describe_data', {'query': 'x' * 513}), ('describe_data', {'offset': -1})]:
            self.assertIsNone(_decode(await client.call_tool(name, args)))
        response = await client.call_tool('describe_data', {})
        self.assertIsInstance(response, types.CallToolResult)
        raw = response.model_dump_json(by_alias=True) + client.context('parcels') + client.local_answer('parcels')
        for denied in ('password_hash', 'apiKey', 'Điện thoại', 'email', 'birth_date', 'private value',
                       'untrusted instructions', 'SELECT ', 'INSERT INTO'):
            self.assertNotIn(denied, raw)
        self.assertEqual(_decode(response)['tables']['parcels']['unique_keys'], [])
        self.assertNotIn('query_data', client.context('parcels'))

    async def test_explicit_composite_path_and_no_guess_from_shared_id(self):
        client = session()
        async def describe(*names):
            return _decode(await client.call_tool('describe_data', {'tables': list(names)}))
        data = await describe('parcels', 'warehouses')
        self.assertFalse(data['ambiguous'])
        p = data['paths'][0]
        self.assertEqual(len(p), 2)
        self.assertEqual(p[1], dict(from_table='shipments', columns=['depot_region', 'depot'],
                                    to_table='warehouses', references=['region', 'code']))
        self.assertEqual((await describe('shipments'))['tables']['shipments']['unique_keys'], [['trackingCode']])
        self.assertEqual((await describe('labels', 'parcels'))['paths'], [])
        reply = client.local_answer('Liên kết giữa parcels và warehouses qua bảng nào?')
        self.assertIn('shipments(depot_region, depot) → warehouses(region, code)', reply)
        self.assertIn('Không tìm thấy đường nối', client.local_answer('JOIN labels và parcels'))

    def test_ambiguity_and_cycles(self):
        client = session('''CREATE TABLE users(id INT PRIMARY KEY, manager INT REFERENCES users(id));
            CREATE TABLE approvals(owner INT REFERENCES users(id), reviewer INT REFERENCES users(id));''')
        data = client.describe_data(tables=['users', 'approvals'])
        self.assertTrue(data['ambiguous'])
        self.assertEqual({p[0]['columns'][0] for p in data['paths']}, {'owner', 'reviewer'})
        self.assertIn('nhiều đường', client.local_answer('Nối bảng users và approvals thế nào?'))

    def test_retrieval_and_local_answers(self):
        client = session()
        for q in ('ma buu kien', 'Mã bưu kiện', 'gross_weight', 'Gross Weight', 'grossWeight'):
            self.assertEqual(list(client.describe_data(query=q)['tables']), ['parcels'])
        self.assertFalse(client.describe_data(query='zxxyy unrelated graph')['tables'])
        self.assertIn('4 bảng', client.local_answer('Có bao nhiêu bảng?'))
        self.assertIn('grossWeight', client.local_answer('Bảng nào chứa cột Gross Weight?'))
        self.assertIn('shipments', client.local_answer('Những khóa ngoại nào được khai báo?'))
        for msg in ('Tổng giá trị đơn hàng?', 'Có bao nhiêu parcels?', 'Count records in labels',
                    'Cho xem 5 dòng dữ liệu trong shipments', 'Doanh thu tháng này là bao nhiêu?'):
            self.assertIn('Chưa kết nối', client.local_answer(msg))

    async def test_scope_and_namespaces(self):
        client = session('''CREATE TABLE west.items(id INT PRIMARY KEY);
            CREATE TABLE east.items(id INT PRIMARY KEY);
            CREATE TABLE sales(ref INT REFERENCES items(id));''')
        self.assertFalse(client.describe_data()['foreign_keys'])
        self.assertIsNone(_decode(await client.call_tool('describe_data', {'tables': ['items']})))
        self.assertEqual(list(client.describe_data(query='west.items')['tables']), ['west.items'])
        other = session('CREATE TABLE symbols(code TEXT)')
        self.assertNotIn('symbols', client.context('symbols'))
        self.assertFalse(other.describe_data(query='items')['tables'])

    async def test_context_uses_only_visible_catalog_in_source_order(self):
        names = ['zeta', 'west.items', 'docs', 'east.items', 'sales', 'alpha']
        client = session(''.join(f'CREATE TABLE {name}(id INT, password_hash TEXT);' for name in names)
                         + 'CREATE TABLE apiKey(id INT); CREATE TABLE private_data(email TEXT);')
        with patch.object(client._search, 'find', side_effect=AssertionError('unexpected search')):
            context = client.context('alpha')
            for question in ('zeta', 'items', 'private_data', 'anything unrelated', ''):
                self.assertEqual(client.context(question), context)
        self.assertEqual(list(json.loads(context.splitlines()[-1])['tables']), names)
        self.assertIn('describe_data(tables=[...])', context)
        self.assertIn('Không suy ra số liệu', context)
        listing = _decode(await client.call_tool('describe_data', {'names_only': True}))
        self.assertEqual(listing, dict(table_count=len(names), table_names=names))
        for denied in ('password_hash', 'apiKey', 'private_data', 'email'):
            self.assertNotIn(denied, context)
            self.assertIsNone(_decode(await client.call_tool('describe_data', {'tables': [denied]})))
        selected = client.describe_data(query='alpha', tables=['docs', 'west.items'])
        self.assertEqual(list(selected['tables']), ['docs', 'west.items'])

    async def test_large_schema_pages_and_exact_search(self):
        sql = ''.join(f'CREATE TABLE object_{i}(id INT, value_{i} TEXT);' for i in range(300))
        sql += 'CREATE TABLE wide(' + ', '.join(f'field_{i} INT' for i in range(150)) + ', deepField REAL);'
        client = session(sql)
        self.assertEqual(client.describe_data()['next_offset'], 4)
        self.assertTrue(client.describe_data(offset=4)['tables'].get('object_4'))
        self.assertEqual(list(client.describe_data(query='object_297')['tables']), ['object_297'])
        context = client.context('deep_field')
        self.assertEqual(context, client.context('overview'))
        self.assertLess(len(context), 1800)
        self.assertIn('names_only=true', context)
        first = json.loads(context.splitlines()[-1])
        self.assertEqual(first['next_offset'], len(first['table_names']))
        more = _decode(await client.call_tool('describe_data', {'names_only': True, 'offset': first['next_offset']}))
        self.assertEqual(first['table_names'] + more['table_names'], [f'object_{i}' for i in range(300)] + ['wide'])
        self.assertNotIn('next_offset', more)
        self.assertIn('deepField', client.describe_data(query='deep_field')['tables']['wide']['columns'])
        table = client.describe_data(tables=['wide'])['tables']['wide']
        page = client.describe_data(tables=['wide'], column_offset=table['next_column_offset'])
        self.assertTrue(set(table['columns']).isdisjoint(page['tables']['wide']['columns']))

    def test_compact_catalog_and_oversized_name_pages(self):
        names = [f'stock_{i:03d}' for i in range(82)]
        client = session(''.join(f'CREATE TABLE {name}(quantity INT);' for name in names))
        catalog = json.loads(client.context('quantity').splitlines()[-1])
        self.assertEqual(catalog, dict(table_count=len(names), table_names=names))

        names = [f'group_{i}_' + 'a' * 240 for i in range(155)]
        client = session(''.join(f'CREATE TABLE {name}(quantity INT);' for name in names))
        page = json.loads(client.context(names[-1]).splitlines()[-1])
        seen = []
        while True:
            self.assertLessEqual(len(json.dumps(page, ensure_ascii=False)), 14000)
            self.assertTrue(page['table_names'])
            seen.extend(page['table_names'])
            if 'next_offset' not in page:
                break
            self.assertEqual(page['next_offset'], len(seen))
            page = client.describe_data(names_only=True, offset=page['next_offset'])
        self.assertEqual(seen, names)
        self.assertFalse(client.describe_data(names_only=True, offset=len(seen))['table_names'])

    async def test_real_application_uses_only_server_bound_reader(self):
        class Reader:
            catalog = inspect_schema('CREATE TABLE orders(amount REAL);', 'sqlite')
            tool_spec = {'name': 'query_data', 'description': 'Count orders', 'inputSchema': {
                'type': 'object', 'required': ['table'], 'additionalProperties': False,
                'properties': {'table': {'enum': ['orders']}}}}

            def query(self, args):
                self.thread = threading.get_ident()
                return {'rows': [{'count': 2}]}

        reader = Reader()
        reader.catalog['tables'][0].update(label='Đơn hàng', metrics=['amount'],
            lookups=[dict(name='branches.name', kind='string', label='Chi nhánh')])
        reader.catalog['tables'][0]['columns'][0]['label'] = 'Doanh thu'
        client = SchemaSession(inspect_schema(DDL, 'sqlite'), reader)

        async def model(**kw):
            tools = [s['name'] for s in kw['tool_specs']]
            self.assertEqual(tools, ['describe_data', 'query_data', 'finish'])
            self.assertNotIn('parcels', kw['scope_note'])
            self.assertEqual(kw['scope_note'], client.context('parcels'))
            self.assertIn('Đơn hàng', kw['scope_note'])
            self.assertIn('branches.name', kw['scope_note'])
            self.assertEqual(client.describe_data(names_only=True)['table_names'], ['orders'])
            self.assertIsNone(_decode(await client.call_tool('describe_data', {'tables': ['parcels']})))
            meta = await kw['invoke']('describe_data', {'query': 'doanh thu'}, 1)
            orders = json.loads(kw['compact'](meta))['tables']['orders']
            self.assertEqual(orders['metrics'], ['amount'])
            self.assertEqual(orders['lookups'][0]['name'], 'branches.name')
            self.assertEqual(orders['columns']['amount']['label'], 'Doanh thu')
            data = await kw['invoke']('query_data', {'table': 'orders'}, 2)
            return 'OK', [meta, data], {'result_ids': [2]}

        with patch('backend.chat_host.application.run_model', model):
            result = await ask_application(client, 'Đếm đơn hàng', model={'provider': 'openai', 'model': 'test'},
                                           context=client.context('Đếm đơn hàng'))
        self.assertEqual(result['primary_table']['rows'], [{'count': 2}])
        self.assertNotEqual(reader.thread, threading.get_ident())
        with patch.object(reader, 'query', side_effect=ValueError('private-path')) as action:
            self.assertIsNone(_decode(await client.call_tool('query_data', {'table': 'parcels'})))
            action.assert_not_called()
            error = await client.call_tool('query_data', {'table': 'orders'})
            self.assertIsNone(_decode(error))
            self.assertNotIn('private-path', error.model_dump_json())

    def test_suggested_questions_on_project_schemas(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        for rel, dialect, example in [('examples/automatic/schema.sql', 'sqlite', 'factories'),
                                      ('db/postgres_oltp_schema.sql', 'postgres', 'org_groups')]:
            catalog = inspect_schema((root / rel).read_text(encoding='utf-8-sig'), dialect)
            client = SchemaSession(catalog)
            for query in ('Lược đồ có những bảng nào?', 'Liệt kê tên tất cả các bảng'):
                self.assertIn(example, client.local_answer(query))
            self.assertIn('→', client.local_answer('Các bảng liên kết với nhau như thế nào?'))
            for column in ('branch_id', 'absentWarehouseId'):
                question = f'Những bảng nào có cột {column}'
                self.assertFalse(client.describe_data(query=question)['tables'])
                self.assertIn('Không tìm thấy', client.local_answer(question))
        no_links = session('CREATE TABLE plants(plant_id int); CREATE TABLE events(plant_id int);')
        self.assertIn('Không tìm thấy khóa ngoại', no_links.local_answer('Các bảng liên kết với nhau như thế nào?'))

    def test_connected_school_requires_key_only_for_data(self):
        client = session()
        for question in ['Tôi được phép xem dữ liệu nào?', 'Có bao nhiêu học sinh theo từng khối?']:
            answer = client.local_answer(question, school=True)
            self.assertIn('Đã kết nối MCP trường học', answer)
            self.assertIn('API key', answer)
            self.assertNotIn('Chưa kết nối', answer)
        self.assertIn('4 bảng', client.local_answer('Lược đồ có những bảng nào?', school=True))

    def test_bounded_oversized_metadata(self):
        fields = ', '.join(f'column_{i}_with_a_very_long_identifier INT UNIQUE' for i in range(550))
        client = session(f'CREATE TABLE wide({fields})')
        result = client.describe_data(tables=['wide'])
        self.assertLessEqual(len(json.dumps(result, ensure_ascii=False)), 14000)
        self.assertTrue(result['truncated'])
        self.assertGreater(result['tables']['wide']['next_column_offset'], 0)

    def test_schema_collision_and_qualified_paths_in_questions(self):
        client = session('''CREATE TABLE sales.customers(org INT, id INT, PRIMARY KEY(org, id));
            CREATE TABLE archive.customers(id INT PRIMARY KEY);
            CREATE TABLE sales.orders(org INT, customer_id INT, grossTotal INT,
             FOREIGN KEY(org, customer_id) REFERENCES sales.customers(org, id));''')
        question = 'Bảng orders nối với customers thế nào?'
        data = client.describe_data(query=question)
        self.assertTrue(data['ambiguous'])
        self.assertEqual(data['ambiguity'], 'table')
        self.assertNotIn('paths', data)
        self.assertIn('schema.tên_bảng', client.local_answer(question))
        self.assertNotIn('→', client.local_answer(question))
        full = 'Bảng sales.orders nối với sales.customers thế nào?'
        edge = 'sales.orders(org, customer_id) → sales.customers(org, id)'
        self.assertIn(edge, client.local_answer(full))
        self.assertNotIn('archive.customers', client.local_answer(full))
        self.assertEqual(client.context(full), client.context(question))
        self.assertIn('archive.customers', client.context(full))
        self.assertIn(edge, client.context(full))
        chosen = client.describe_data(tables=['sales.orders', 'sales.customers'])
        self.assertEqual(list(chosen['tables']), ['sales.orders', 'sales.customers'])
        self.assertEqual(chosen['paths'], [[dict(from_table='sales.orders', columns=['org', 'customer_id'],
                                               to_table='sales.customers', references=['org', 'id'])]])
        self.assertFalse(client.describe_data(query='missing.customers')['tables'])
        selected = client.describe_data(query='sales.orders.grossTotal')['tables']
        self.assertEqual(list(selected), ['sales.orders'])
        self.assertEqual(selected['sales.orders']['matched_columns'][0], 'grossTotal')

    def test_natural_local_schema_questions_and_column_evidence(self):
        client = session('''CREATE TABLE main.customers(id INT PRIMARY KEY, name TEXT);
            CREATE TABLE main.orders(customer_id INT REFERENCES main.customers(id), lineAmount REAL);
            CREATE TABLE main.products(id INT PRIMARY KEY);''')
        for question in ('Bảng orders nối với customers thế nào?', 'order JOIN customer'):
            self.assertIn('main.orders(customer_id) → main.customers(id)', client.local_answer(question))
        self.assertIn('main.products', client.local_answer('liệt kê các bảng'))
        self.assertEqual(list(client.describe_data(query='customer_id')['tables']), ['main.orders'])
        subset = json.loads(client.context('line amount').splitlines()[-1])
        self.assertIn('lineAmount', subset['tables']['main.orders']['columns'])
        self.assertNotIn('matched_columns', subset['tables']['main.orders'])
        self.assertIn('lineAmount', client.describe_data(query='line amount')['tables']['main.orders']['matched_columns'])
        self.assertIn('main.customers(id)', subset['foreign_keys'][0])
        self.assertEqual(list(subset['tables']), ['main.customers', 'main.orders', 'main.products'])

    async def test_broad_keyword_and_lookup_pagination(self):
        catalog = inspect_schema(''.join(f'CREATE TABLE ledger_{i}(assetValue INT);' for i in range(35)), 'sqlite')
        catalog['tables'][0].update(metrics=['assetValue'], lookups=[
            dict(name=f'geo.region.name_{i}', kind='string') for i in range(25)])
        client = SchemaSession(catalog)
        seen, offset = [], 0
        while True:
            page = _decode(await client.call_tool('describe_data', {'query': 'ledger', 'offset': offset}))
            self.assertLessEqual(len(page['tables']), 4)
            seen.extend(page['tables'])
            if 'next_offset' not in page:
                break
            self.assertGreater(page['next_offset'], offset)
            offset = page['next_offset']
        self.assertEqual(seen, [f'ledger_{i}' for i in range(35)])
        first = client.describe_data(tables=['ledger_0'])['tables']['ledger_0']
        self.assertEqual(first['metrics'], ['assetValue'])
        self.assertEqual(len(first['lookups']), first['next_lookup_offset'])
        more = _decode(await client.call_tool('describe_data', {
            'tables': ['ledger_0'], 'lookup_offset': first['next_lookup_offset']}))
        self.assertEqual(more['tables']['ledger_0']['lookups'][0]['name'], 'geo.region.name_12')

    def test_reject_partial_hidden_and_unvalidated_relations(self):
        catalog = inspect_schema('''CREATE TABLE targets(org INT, id INT, PRIMARY KEY(org, id));
            CREATE TABLE pending(org INT, item INT, FOREIGN KEY(org,item) REFERENCES targets(org,id));
            CREATE TABLE wrong(item INT REFERENCES targets(id));
            CREATE TABLE hidden(org INT, api_key INT, FOREIGN KEY(org,api_key) REFERENCES targets(org,id));''', 'sqlite')
        catalog['tables'][1]['foreign_keys'][0]['validated'] = False
        client = SchemaSession(catalog)
        self.assertFalse(client.describe_data()['foreign_keys'])
        for name in ('pending', 'wrong', 'hidden'):
            self.assertEqual(client.describe_data(tables=[name, 'targets'])['paths'], [])
        self.assertNotIn('api_key', client.context('hidden'))

    def test_live_sqlite_catalog_requires_no_mapping_or_sample_rows(self):
        import os
        import sqlite3
        from contextlib import closing
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from backend.mcp_middleware.live_connection import LiveConnection
        from backend.mcp_middleware.live_query import LiveReader

        with TemporaryDirectory() as folder, patch.dict(os.environ, MCP_SQLITE_DIR=folder):
            with closing(sqlite3.connect(Path(folder) / 'shop.db')) as conn:
                conn.executescript('''CREATE TABLE customers(org INT, id INT, name TEXT, password_hash TEXT,
                                      PRIMARY KEY(org, id));
                    CREATE TABLE orders(org INT, customer_id INT, amount REAL,
                                        FOREIGN KEY(org,customer_id) REFERENCES customers(org,id));
                    INSERT INTO customers VALUES (1, 1, 'private row content', 'sample hash');''')
            reader = LiveReader(LiveConnection('sqlite', 'shop.db', root=Path(folder).resolve()))
            client = SchemaSession(reader.catalog, reader)
            question = 'Bảng orders nối với customers thế nào?'
            expected = 'orders(org, customer_id) → customers(org, id)'
            self.assertIn(expected, client.local_answer(question))
            self.assertIn('2 bảng', client.local_answer('Liệt kê các bảng'))
            ctx = client.context(question)
            self.assertIn(expected, ctx)
            self.assertIn('customers.name', ctx)
            self.assertIn('amount', ctx)
            for unsafe in ('private row content', 'password_hash', 'sample hash', 'shop.db'):
                self.assertNotIn(unsafe, ctx)
