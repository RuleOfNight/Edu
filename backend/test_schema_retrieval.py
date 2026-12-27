"""Regression coverage for the shared, permission-scoped schema search."""
import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

from backend.chat_host import llm_agent
from backend.chat_host.context_budget import catalog
from backend.config import DEMO_PERSONAS
from backend.mcp_middleware import auth_header, discovery, registry

QUESTION = 'Thống kê HS cần follow-up tuần 20 có điểm kỹ năng dưới 5'


class SchemaSearchTests(TestCase):
    def test_two_facets_in_mcp_and_chat(self):
        names = list(registry.VIRTUAL_TABLES)
        data = registry.describe_data(names, [], [], QUESTION)
        self.assertEqual(data['ranked'], registry.relevant(names, QUESTION, 3))
        self.assertEqual(list(data['tables']), data['ranked'])
        self.assertLessEqual(len(data['ranked']), 3)
        self.assertIn('week_no', data['matched_columns']['weekly_remarks'])
        self.assertIn('need_attention', data['matched_columns']['weekly_remarks'])
        self.assertEqual(data['matched_columns']['program_rubrics'][0], 'skill_score')
        self.assertTrue(any('student_id' in hint['candidate_ids'] for hint in data['join_hints']))
        step = dict(tool_name='describe_data', arguments={'query': QUESTION},
                    structured=data, llm_text=json.dumps(data))
        compact = llm_agent._compact_tool_result_for_llm(step)
        self.assertLessEqual(len(compact), 3200)
        self.assertEqual(json.loads(compact)['matched_columns'], data['matched_columns'])

    def test_no_results_or_unauthorized_topic(self):
        for query in ('xyzzy987plugh', '12 34', 'followup'):
            data = registry.describe_data(['program_rubrics'], [], [], query)
            self.assertEqual(data['tables'], {})
            self.assertEqual(data['ranked'], [])
            self.assertEqual(data['matched_columns'], {})
            self.assertEqual(data['join_hints'], [])
        data = registry.describe_data(['weekly_remarks'], ['program_rubrics'], [], QUESTION)
        self.assertEqual(data['ranked'], [])
        self.assertNotIn('weekly_remarks', json.dumps(data))
        self.assertNotIn('program_rubrics', json.dumps(data))

    def test_generic_words_do_not_suggest_school_sources(self):
        names = list(registry.VIRTUAL_TABLES)
        for query in ('Tổng doanh thu theo chi nhánh', 'Số đơn bị hủy trong tháng',
                      'Thong ke doanh thu quy 1', 'Tìm kiếm hóa đơn cho khách hàng'):
            with self.subTest(query=query):
                self.assertEqual(registry.describe_data(names, [], [], query)['ranked'], [])
        final = registry.search_schema(names, 'điểm cuối kỳ')
        self.assertEqual(final['subject_scores'][0], 'ck')
        self.assertTrue(registry.relevant(names, 'Điểm lớp 5A'))

    def test_dynamic_non_school_metadata(self):
        columns = {f'other_{i}': {'type': 'String'} for i in range(500)}
        columns['lineVATRate'] = {'type': 'Float64', 'aliases': ['thuế GTGT'], 'unit': '%'}
        columns['dueOn'] = {'type': 'Date', 'description': 'Ngày đáo hạn'}
        tables = {
            'ReceivableLedger': {'description': 'Hóa đơn', 'aliases': ['đối soát'], 'columns': columns},
            'private': {'description': 'thuế GTGT', 'columns': {'hidden_value': {}}},
        }
        names = ['ReceivableLedger']
        docs = discovery.build_index(tables)
        with patch.dict(registry.VIRTUAL_TABLES, tables, clear=True), patch.object(registry, '_INDEX', docs):
            for text in ['receivable_ledger', 'DOI SOAT', 'hoa don']:
                self.assertEqual(registry.relevant(names, text), names)
            for text, key in [('ngay dao han', 'dueOn'), ('thue GTGT', 'lineVATRate'),
                              ('line_vat_rate', 'lineVATRate'), ('lineVATRate', 'lineVATRate')]:
                data = registry.describe_data(names, [], [], text)
                self.assertEqual(data['ranked'], names)
                self.assertEqual(data['matched_columns'][names[0]], [key])
                self.assertNotIn('hidden_value', str(data))
                self.assertTrue(data['tables'][names[0]]['columns_truncated'])
                self.assertIn(key, data['tables'][names[0]]['columns'])
                preview = catalog(names, budget=40, matches=data['matched_columns'])
                self.assertLessEqual(len(preview), 40)
                self.assertIn(key, preview)
            exact = registry.describe_data(names, names, [])['tables'][names[0]]
            self.assertEqual(len(exact['columns']), len(columns))
            self.assertEqual(exact['columns']['lineVATRate']['unit'], '%')
            self.assertNotIn('columns_truncated', exact)

    def test_multiple_facets_and_rare_fields_over_repeated_columns(self):
        tables = {f'source_{n}': {'columns': {f'charge_{i}': {} for i in range(80)}} for n in range(20)}
        tables['journal'] = {'columns': {'rebate': {}, 'charge': {}}}
        tables['ledger'] = {'columns': {'settledOn': {}}}
        docs = discovery.build_index(tables)
        hits = discovery.rank(docs, list(tables), 'charge rebate settled on', 2)
        self.assertEqual(set(hits), {'ledger', 'journal'})

    def test_all_catalog_characters_count_against_budget(self):
        names = list(registry.VIRTUAL_TABLES)
        for matches in (None, {}, registry.search_schema(names, QUESTION)):
            for size in (0, 10, 40, 90, 140, 250, 1200):
                self.assertLessEqual(len(catalog(names, size, matches=matches)), size)


class ChatSchemaTests(IsolatedAsyncioTestCase):
    async def test_authorized_schema_reaches_normal_chat(self):
        scope = SimpleNamespace(grants=(), scope_fingerprint='schema-test',
                                allowed_school_ids_for_vtable=lambda n: [] if n == 'subject_scores' else [1],
                                describe_vtable_scope=lambda n: 'group')
        persona = next(p for p in DEMO_PERSONAS if p.is_active and p.memberships)
        with (patch.object(auth_header, 'authenticate_and_load_scope', return_value=scope),
              patch.object(llm_agent, 'packet_store'), patch.object(llm_agent, 'mint_app_jwt', return_value='local'),
              patch.object(llm_agent, 'load_session_state', return_value=([], {})),
              patch.object(llm_agent, 'save_chat_turn'), patch.object(llm_agent, 'build_scope_note', return_value=''),
              patch.object(llm_agent, 'run_model', return_value=('ok', [], {})) as model):
            await llm_agent.handle_chat_request(app=None, persona=persona, session_id='schema-retrieval',
                                                message=QUESTION, llm_config={'provider': 'agy_cli'})
        prompt = model.await_args.kwargs['system_prompt']
        self.assertLessEqual(len(prompt), 1200)
        self.assertRegex(prompt, r'weekly_remarks: .*need_attention.*week_no')
        self.assertRegex(prompt, r'program_rubrics: .*skill_score')
        self.assertNotIn('subject_scores', prompt)
        self.assertNotIn('subject_scores', model.await_args.kwargs['scope_note'])
