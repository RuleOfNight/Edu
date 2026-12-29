"""No-key routing with real scoped SQLite, local documents and the MCP clients."""
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from assistant_core.schema_import import inspect_schema
from backend.company_docs import CompanyDocuments
from backend.school_fixtures import fixture_account, fake_directory
from backend.local_chat import local_reply
from backend.mcp_middleware.schema_reader import demo_schema, get_reader

RETAIL = 'Tổng doanh thu theo chi nhánh'
POLICY = 'Thời hạn đổi trả là bao lâu?'
SCHOOL = 'Thời hạn nộp đơn phúc khảo là bao lâu?'


class LocalChatTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.accounts = fake_directory(self)
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for key in ('MCP_SCHEMA_CONFIG', 'MCP_DOCS_DIR'):
            os.environ.pop(key, None)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.docs = CompanyDocuments(self.root)
        manager = patch('backend.company_docs.documents', self.docs)
        manager.start()
        self.addCleanup(manager.stop)
        self.policy = self.root / 'retail' / 'doi-tra.md'
        self.policy.parent.mkdir()
        self.policy.write_text('Thời hạn đổi trả là 13 ngày.', encoding='utf8')
        self.persona = self.accounts['gv_thilan']
        self.catalog = inspect_schema(demo_schema()['sql'], 'sqlite')
        self.reader = get_reader(self.catalog, self.persona)
        self.retail = dict(kind='data', catalog=self.catalog, subject=None)
        self.request = SimpleNamespace(app=object())

    async def retail_chat(self, message):
        return await local_reply(self.request, SimpleNamespace(message=message), self.persona,
                                 self.retail, self.reader)

    async def test_combined_data_and_document_in_both_orders(self):
        for message in (f'{RETAIL} và {POLICY}', f'{POLICY} {RETAIL}?'):
            result = await self.retail_chat(message)
            self.assertEqual(result['tools_used'], ['query_data', 'search_documents'])
            self.assertEqual(result['tables'][0]['rows'], [{'branches.name': 'Hà Nội', 'sum_amount': 400000}])
            self.assertIn('13 ngày', result['answer'])
            self.assertIn('doi-tra.md', result['answer'])
            self.assertTrue(result['sources'][0]['version'])
            self.assertEqual(result['usage']['model_calls'], 0)
            self.assertEqual(result['usage']['total_tokens'], 0)

    async def test_changes_and_deletion_refresh_immediately(self):
        first = await self.retail_chat('Đổi trả trong bao nhiêu ngày?')
        self.assertEqual(first['tools_used'], ['search_documents'])
        self.assertIn('13 ngày', first['answer'])
        self.policy.write_text('Thời hạn đổi trả là 23 ngày.', encoding='utf8')
        latest = await self.retail_chat(POLICY)
        self.assertIn('23 ngày', latest['answer'])
        self.assertNotEqual(latest['sources'], first['sources'])
        self.policy.unlink()
        deleted = await self.retail_chat(POLICY)
        self.assertEqual(deleted['sources'], [])
        self.assertNotIn('23 ngày', deleted['answer'])

    async def test_cannot_release_a_stale_snippet(self):
        with patch.object(self.docs, 'status', return_value={'revision': 'new'}):
            result = await self.retail_chat(f'{RETAIL} và {POLICY}')
        self.assertEqual(result['tools_used'], ['query_data'])
        self.assertNotIn('13 ngày', result['answer'])
        self.assertEqual(result['sources'], [])

    async def test_unknown_filter_or_ambiguous_clause_cannot_become_a_total(self):
        for text in ('Tổng doanh thu hôm nay và thời hạn đổi trả?', 'Tổng doanh thu và chỉ ở Hà Nội?',
                     'Tổng doanh thu và thời hạn đổi trả và chỉ tại Hà Nội?',
                     'Đếm đơn hàng theo trạng thái tháng 6?', 'Tổng doanh thu; WHERE branch_id=3'):
            result = await self.retail_chat(text)
            self.assertEqual(result['tables'], [], text)
            self.assertNotIn('query_data', result['tools_used'])

    async def test_unbound_ddl_only_keeps_metadata_and_never_searches_school_or_retail(self):
        catalog = inspect_schema('CREATE TABLE x (id INTEGER PRIMARY KEY); '
                                 'CREATE TABLE y (x_id INTEGER REFERENCES x(id));', 'sqlite')
        connection = dict(kind='metadata', catalog=catalog)
        for message in ('Các bảng liên kết với nhau như thế nào?', SCHOOL, POLICY, 'Có bao nhiêu học sinh?'):
            result = await local_reply(self.request, SimpleNamespace(message=message), self.persona,
                                       connection, None)
            self.assertEqual(result['tables'], [])
            self.assertEqual(result['sources'], [])
            self.assertEqual(result['tools_used'], [])
            if message.startswith('Các'):
                self.assertIn('y(x_id) → x(id)', result['answer'])

    async def test_school_count_and_duration_use_correct_tools_and_hide_diagnostics(self):
        folder = self.root / 'school'
        folder.mkdir()
        (folder / 'phuc-khao.md').write_text('Phúc khảo trong 9 ngày.', encoding='utf8')

        async def call(**kwargs):
            name = kwargs['tool_name']
            self.assertFalse(kwargs['debug_inspector'])
            self.assertEqual(kwargs['school_id'], ','.join(str(s) for s, _ in self.persona.memberships))
            args = kwargs['arguments']
            if name == 'query_data':
                self.assertIn('sum(active_student_count)', args['sql'])
                self.assertIn('org_hierarchy', args['sql'])
                data = dict(rows=[{'student_count': 41}], compiled_sql_clickhouse='private-details')
            else:
                self.assertEqual(name, 'search_documents')
                data = self.docs.search('school', self.persona.username, **args)
            return dict(is_error=False, structured=data, tool_name=name)

        with patch('backend.local_chat.call_mcp_over_http', side_effect=call) as mcp:
            req = SimpleNamespace(message='Có bao nhiêu học sinh và phúc khảo trong bao nhiêu ngày?')
            result = await local_reply(self.request, req, self.persona, None, None)
            self.assertEqual(mcp.await_count, 2)
            self.assertEqual(result['tools_used'], ['query_data', 'search_documents'])
            self.assertIn('9 ngày', result['answer'])
            self.assertIn('41', result['answer'])
            self.assertNotIn('private-details', str(result))
            self.assertEqual(result['tables'][0]['rows'], [{'student_count': 41}])

    async def test_unsupported_school_filter_never_yields_unfiltered_headcount(self):
        with patch('backend.local_chat.call_mcp_over_http', new_callable=AsyncMock) as mcp:
            for message in ('Có bao nhiêu học sinh theo từng khối?', 'Sĩ số học sinh khối 9?',
                            'Có bao nhiêu học sinh trong trường 999 và hạn nộp phúc khảo?'):
                result = await local_reply(self.request, SimpleNamespace(message=message), self.persona, None, None)
                self.assertIn('API key', result['answer'])
                self.assertEqual(result['tables'], [])
            mcp.assert_not_awaited()
