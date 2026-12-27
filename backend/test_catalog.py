from contextlib import ExitStack
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from backend.chat_host.llm_agent import get_system_prompt_prefix
from backend.mcp_middleware import ast_firewall, registry
from backend.mcp_middleware.auth_header import MiddlewareError
from backend.mcp_middleware.server import tools_for_tables
from backend.mcp_middleware.view_rewriter import intersect_and_rewrite_ast


class CatalogTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        for store in (registry.VIRTUAL_TABLES, registry.VIRTUAL_TABLE_TO_DOMAINS,
                      registry.ALLOWED_COLUMNS_BY_VTABLE, registry.VIRTUAL_TABLE_TO_VIEW):
            stack.enter_context(patch.dict(store))
        tables = {'payroll': 'VND', 'work_log': 'hours'}
        stack.enter_context(patch.object(ast_firewall, 'ALLOWED_VIRTUAL_TABLES', set(tables)))
        for name, unit in tables.items():
            registry.VIRTUAL_TABLES[name] = {
                'context': 'tenant', 'clickhouse_view': 'ai_mcp.v_' + name,
                'description': name, 'columns': {'employee_id': {'type': 'UInt32'}, 'amount': {'unit': unit, 'type': 'Float64'}},
            }
            registry.VIRTUAL_TABLE_TO_VIEW[name] = 'v_' + name
            registry.VIRTUAL_TABLE_TO_DOMAINS[name] = ['finance']
            registry.ALLOWED_COLUMNS_BY_VTABLE[name] = {'employee_id', 'amount'}

    def test_independent_units_and_tools(self):
        names = ['payroll', 'work_log']
        data = registry.describe_data(names, names, [])
        self.assertEqual([data['tables'][n]['columns']['amount']['unit'] for n in names], ['VND', 'hours'])
        self.assertEqual(data['definitions'], {})
        self.assertEqual({t['name'] for t in tools_for_tables(names)}, {'describe_data', 'query_data'})
        prompt = get_system_prompt_prefix(names)
        self.assertIn('payroll', prompt)
        self.assertNotIn('term_avg', prompt)
        self.assertNotIn('student', prompt)

    def test_hidden_source(self):
        self.assertEqual(registry.describe_data(['payroll'], ['work_log'], [])['tables'], {})
        with self.assertRaises(MiddlewareError):
            ast_firewall.parse_and_validate_sql('SELECT amount FROM work_log', allowed_tables=['payroll'])

    def test_tenant_sql_has_no_academic_filters(self):
        scope = SimpleNamespace(
            grants=(), uid_keys=('42:9',),
            allowed_school_ids_for_vtable=lambda name: [42, 43] if name == 'payroll' else [42],
            describe_vtable_scope=lambda name: 'finance',
        )
        fw = ast_firewall.parse_and_validate_sql(
            'SELECT p.amount, w.amount AS hours FROM payroll AS p JOIN work_log AS w ON p.employee_id = w.employee_id',
            allowed_tables=['payroll', 'work_log'],
        )
        result = intersect_and_rewrite_ast(fw, scope)
        self.assertEqual(result.bound_params, {'t0_tenants': [42], 't1_tenants': [42]})
        sql = result.compiled_sql_clickhouse.lower()
        for key in ['p_tenant_ids']:
            self.assertEqual(sql.count(key), 2)
        for key in ['p_year_ids', 'p_school_ids', 'p_term_ids']:
            self.assertNotIn(key, sql)

    def test_definition_requires_explicit_request(self):
        name = 'hoc_sinh_yeu_nguy_co'
        allowed = ['subject_scores']
        self.assertNotIn('sql_rule', registry.describe_data(allowed, [], [])['definitions'][name])
        self.assertEqual(registry.describe_data(allowed, allowed, [])['definitions'], {})
        definition = registry.describe_data(allowed, [], [name])['definitions'][name]
        self.assertEqual(definition['tables'], allowed)
        self.assertIn('sql_rule', definition)
        self.assertEqual(registry.describe_data([], [], [name])['definitions'], {})



class SessionTests(TestCase):
    def test_scope_changes_and_account_switches(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from fastapi import HTTPException
        from backend.chat_host import llm_agent as agent
        with TemporaryDirectory() as folder, patch.object(agent, 'CHAT_SQLITE_PATH', Path(folder) / 'chat.sqlite'):
            agent._init_chat_db()
            for i, scope in enumerate(('first', 'second', 'second', 'first')):
                ctx = {'scope_fingerprint': scope}
                agent.save_chat_turn('test-id', 'alice', str(i), 'ok', 'trace', ctx, ctx)
                turns, _ = agent.load_session_state('test-id', 'alice')
                self.assertEqual(len(turns), 4 if i == 2 else 2)
                self.assertEqual(turns[-2]['content'], str(i))
            with self.assertRaises(HTTPException) as denied:
                agent.load_session_state('test-id', 'bob')
            self.assertEqual(denied.exception.status_code, 403)
            with self.assertRaises(HTTPException):
                agent.save_chat_turn('test-id', 'bob', 'wrong', 'user', 'trace', ctx, ctx)
