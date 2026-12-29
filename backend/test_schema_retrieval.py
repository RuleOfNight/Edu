"""Regression coverage for permission-scoped catalogs and model-selected schema details."""
import json
import os
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

from backend.chat_host import llm_agent
from backend.chat_host.context_budget import catalog
from backend.school_fixtures import fixture_account
from backend.mcp_middleware import auth_header, discovery, registry

HEADCOUNT = 'Sĩ số lớp 10A1 là bao nhiêu?'
SCORES = 'Bao nhiêu học sinh lớp 10A1 đã có điểm cuối kỳ môn Toán?'


class SchemaCatalogTests(TestCase):
    def test_authorized_summaries_ignore_legacy_query(self):
        names = [name for name in registry.VIRTUAL_TABLES if name != 'subject_scores']
        expected = registry.describe_data(names, [], [])
        self.assertEqual(list(expected['tables']), names)
        for name, table in expected['tables'].items():
            self.assertEqual(table, {'description': registry.VIRTUAL_TABLES[name]['summary']})
        self.assertNotIn('subject_scores', json.dumps(expected))
        self.assertNotIn('ranked', expected)
        self.assertNotIn('matched_columns', expected)
        self.assertFalse(expected.get('join_hints'))
        for query in (HEADCOUNT, SCORES, 'followup', 'Tổng doanh thu theo chi nhánh', 'xyzzy987plugh'):
            with self.subTest(query=query):
                self.assertEqual(registry.describe_data(names, [], [], query=query), expected)

    def test_only_selected_permitted_tables_supply_columns_and_join_hints(self):
        selected = ['weekly_remarks', 'program_rubrics']
        allowed = [*selected, 'subject_scores']
        hidden = next(name for name in registry.VIRTUAL_TABLES if name not in allowed)
        data = registry.describe_data(allowed, [*selected, hidden, 'unknown_view'], [], query=SCORES)
        self.assertEqual(set(data['tables']), set(selected))
        self.assertEqual(data['definitions'], {})
        for name in selected:
            self.assertEqual(list(data['tables'][name]['columns']), list(registry.VIRTUAL_TABLES[name]['columns']))
        self.assertTrue(any('student_id' in hint['candidate_ids'] for hint in data['join_hints']))
        for hint in data['join_hints']:
            self.assertEqual({hint['left'], hint['right']}, set(selected))
        for name in (hidden, 'unknown_view', 'subject_scores'):
            self.assertNotIn(name, json.dumps(data))
        denied = registry.describe_data(allowed, [hidden], [], query=HEADCOUNT)
        self.assertEqual(denied['tables'], {})
        self.assertEqual(denied['definitions'], {})
        self.assertFalse(denied.get('join_hints'))
        single = registry.describe_data(allowed, [selected[0], hidden], [])
        self.assertEqual(list(single['tables']), selected[:1])
        self.assertFalse(single.get('join_hints'))

    def test_unrelated_tables_have_no_join_hints(self):
        tables = {
            'ledger': {'columns': {'row_id': {'type': 'UInt32'}, 'amount': {'type': 'Float64'}}},
            'journal': {'columns': {'row_id': {'type': 'String'}, 'amount': {'type': 'Float64'}}},
        }
        with patch.dict(registry.VIRTUAL_TABLES, tables, clear=True):
            data = registry.describe_data(list(tables), list(tables), [])
        self.assertEqual(set(data['tables']), set(tables))
        self.assertFalse(data.get('join_hints'))

    def test_named_definitions_stay_scoped_with_legacy_query(self):
        key = 'hoc_sinh_yeu_nguy_co'
        data = registry.describe_data(['subject_scores'], [], [key], query='xyzzy987plugh')
        self.assertEqual(data['tables'], {})
        self.assertEqual(list(data['definitions']), [key])
        self.assertEqual(data['definitions'][key]['tables'], ['subject_scores'])
        self.assertIn('sql_rule', data['definitions'][key])
        self.assertEqual(registry.describe_data([], [], [key], query=SCORES)['definitions'], {})
        self.assertEqual(registry.describe_data(['weekly_remarks'], [], [key])['definitions'], {})

    def test_dynamic_non_school_metadata(self):
        columns = {f'other_{i}': {'type': 'String'} for i in range(500)}
        columns['lineVATRate'] = {'type': 'Float64', 'aliases': ['thuế GTGT'], 'unit': '%'}
        columns['dueOn'] = {'type': 'Date', 'description': 'Ngày đáo hạn'}
        tables = {
            'ReceivableLedger': {'description': 'Hóa đơn', 'aliases': ['đối soát'], 'columns': columns},
            'private': {'description': 'thuế GTGT', 'columns': {'hidden_value': {}}},
        }
        names = ['ReceivableLedger']
        with patch.dict(registry.VIRTUAL_TABLES, tables, clear=True):
            preview = catalog(names)
            self.assertIn('ReceivableLedger', preview)
            self.assertIn('Hóa đơn', preview)
            self.assertNotIn('hidden_value', preview)
            self.assertNotIn('lineVATRate', preview)
            data = registry.describe_data(names, list(tables), [], query='thuế GTGT')
            self.assertNotIn('hidden_value', str(data))
            self.assertEqual(list(data['tables']), names)
            exact = data['tables'][names[0]]
            self.assertEqual(list(exact['columns']), list(columns))
            self.assertEqual(exact['columns']['lineVATRate']['unit'], '%')
            self.assertEqual(exact['columns']['dueOn']['description'], 'Ngày đáo hạn')
            self.assertNotIn('columns_truncated', exact)

        # The independent external-schema search still supports aliases and deep columns.
        docs = discovery.build_index(tables)
        for text in ['receivable_ledger', 'DOI SOAT', 'hoa don']:
            self.assertEqual(list(discovery.search(docs, names, text)), names)
        for text, key in [('ngay dao han', 'dueOn'), ('thue GTGT', 'lineVATRate'),
                          ('line_vat_rate', 'lineVATRate'), ('lineVATRate', 'lineVATRate')]:
            self.assertEqual(discovery.search(docs, names, text), {names[0]: [key]})

    def test_multiple_facets_and_rare_fields_over_repeated_columns(self):
        tables = {f'source_{n}': {'columns': {f'charge_{i}': {} for i in range(80)}} for n in range(20)}
        tables['journal'] = {'columns': {'rebate': {}, 'charge': {}}}
        tables['ledger'] = {'columns': {'settledOn': {}}}
        docs = discovery.build_index(tables)
        hits = discovery.rank(docs, list(tables), 'charge rebate settled on', 2)
        self.assertEqual(set(hits), {'ledger', 'journal'})


class ChatSchemaTests(IsolatedAsyncioTestCase):
    async def chat(self, question, *, history=None, denied=(), model=None):
        scope = SimpleNamespace(grants=(), scope_fingerprint='schema-test',
                                allowed_school_ids_for_vtable=lambda n: [] if n in denied else [1],
                                describe_vtable_scope=lambda n: 'group')
        session = (history or [], {'scope_fingerprint': scope.scope_fingerprint})
        with (patch.object(auth_header, 'authenticate_and_load_scope', return_value=scope),
              patch.object(llm_agent, 'packet_store'), patch.object(llm_agent, 'mint_app_jwt', return_value='local'),
              patch.object(llm_agent.knowledge, 'bind_documents', return_value=None),
              patch.object(llm_agent, 'load_session_state', return_value=session),
              patch.object(llm_agent, 'save_chat_turn'), patch.object(llm_agent, 'build_scope_note', return_value=''),
              patch.object(llm_agent, 'run_model', side_effect=model, return_value=('ok', [], {})) as run):
            await llm_agent.handle_chat_request(app=None, persona=fixture_account(), session_id='schema-retrieval',
                                                message=question, llm_config={'provider': 'agy_cli'})
        return run.await_args.kwargs

    async def test_full_catalog_is_independent_of_question_and_history(self):
        history = [{'role': 'user', 'content': 'Thống kê HS cần follow-up tuần 20', 'meta': {}},
                   {'role': 'assistant', 'content': 'Đã thống kê.', 'meta': {}}]
        with patch.dict(os.environ, {'CHAT_CATALOG_CHARS': '1200'}):
            first = await self.chat(HEADCOUNT)
            for message, prior in [(SCORES, []), ('Lớp 10A1 có mấy em?', []), ('xyzzy987plugh', []),
                                   ('xyzzy987plugh', history)]:
                with self.subTest(message=message, history=bool(prior)):
                    turn = await self.chat(message, history=prior)
                    self.assertEqual(len(turn['history']), len(prior))
                    self.assertEqual(turn['system_prompt'], first['system_prompt'])
                    self.assertEqual(turn['scope_note'], first['scope_note'])
        prompt = first['system_prompt']
        positions = [prompt.index(name) for name in registry.VIRTUAL_TABLES]
        self.assertEqual(positions, sorted(positions))
        for name, table in registry.VIRTUAL_TABLES.items():
            self.assertIn(table['summary'], prompt)
            self.assertIn(name, first['scope_note'])
        spec = next(tool for tool in first['tool_specs'] if tool['name'] == 'describe_data')
        properties = spec['inputSchema']['properties']
        self.assertIn('tables', properties)
        self.assertIn('definitions', properties)
        self.assertNotIn('query', properties)
        self.assertNotIn('query:', spec['description'].lower())

    async def test_large_catalog_and_access_keep_all_permitted_names_under_tiny_budget(self):
        tables = {f'source_{i:02d}': {'context': 'school', 'summary': f'Summary {i}', 'columns': {}}
                  for i in range(23)}
        denied = ['source_03', 'source_19']
        with (patch.dict(registry.VIRTUAL_TABLES, tables, clear=True),
              patch.dict(os.environ, {'CHAT_CATALOG_CHARS': '5'})):
            turn = await self.chat(SCORES, denied=denied)
        for field in ('system_prompt', 'scope_note'):
            text = turn[field]
            for name in denied:
                self.assertNotIn(name, text)
            positions = [text.index(name) for name in tables if name not in denied]
            self.assertEqual(positions, sorted(positions))

    async def test_model_can_request_details_without_question_keywords(self):
        selected = ['weekly_remarks', 'program_rubrics']
        allowed = [n for n in registry.VIRTUAL_TABLES if n != 'subject_scores']
        received = []

        async def model(*, invoke, compact, **kwargs):
            step = await invoke('describe_data', {'tables': selected}, 1)
            received.append(compact(step))
            return 'ok', [], {}

        def transport(*, tool_name, arguments, **kwargs):
            data = registry.describe_data(allowed, arguments['tables'], [])
            return dict(tool_name=tool_name, arguments=arguments, structured=data,
                        llm_text=json.dumps(data), is_error=False)

        with patch.object(llm_agent, 'call_mcp_over_http', side_effect=transport) as call:
            turn = await self.chat('xyzzy987plugh', denied=['subject_scores'], model=model)
        call.assert_awaited_once()
        self.assertEqual(call.await_args.kwargs['tool_name'], 'describe_data')
        self.assertEqual(call.await_args.kwargs['arguments'], {'tables': selected})
        self.assertNotIn('subject_scores', turn['system_prompt'])
        self.assertNotIn('subject_scores', turn['scope_note'])
        compact, = received
        self.assertLessEqual(len(compact), 3200)
        data = json.loads(compact)
        self.assertEqual(set(data['tables']), set(selected))
        for name in selected:
            self.assertIn(name, turn['system_prompt'])
            self.assertEqual(list(data['tables'][name]['columns']), list(registry.VIRTUAL_TABLES[name]['columns']))
        self.assertTrue(any('student_id' in hint['candidate_ids'] for hint in data['join_hints']))
