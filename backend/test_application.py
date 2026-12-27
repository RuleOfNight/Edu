"""Only the model is simulated. MCP tools and both databases run locally."""
import json
import sqlite3
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import duckdb
try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer
from backend.chat_host.application import ask_application


class ApplicationTests(IsolatedAsyncioTestCase):
    async def run_chat(self, client, calls, ids, **options):
        async def model(**kwargs):
            self.names = [t['name'] for t in kwargs['tool_specs']]
            self.steps = [await kwargs['invoke'](name, args, i)
                          for i, (name, args) in enumerate(calls, 1)]
            self.previews = [json.loads(kwargs['compact'](step)) for step in self.steps]
            return 'OK', self.steps, {'result_ids': ids}
        with patch('backend.chat_host.application.run_model', model):
            return await ask_application(client, 'test', model=dict(provider='openai', model='test'), **options)

    async def test_switch_backend_and_scope(self):
        shop = MCPServer('A')
        db = sqlite3.connect(':memory:', check_same_thread=False)
        self.addCleanup(db.close)
        db.executescript("CREATE TABLE stock(code, depot); INSERT INTO stock VALUES('C7',1),('B3',2),('E4',1);")

        @shop.tool()
        async def vehicles():
            return {'rows':[{'code':r[0]} for r in db.execute('SELECT code FROM stock WHERE depot=?', (1,))]}

        result = await self.run_chat(shop, [('vehicles', {})], [1], preview_rows=1)
        self.assertEqual(result['primary_table']['rows'], [{'code':'C7'}, {'code':'E4'}])
        self.assertEqual(self.previews[0]['rows'], [{'code':'C7'}])
        self.assertTrue(self.previews[0]['preview_truncated'])

        library = MCPServer('B')
        loans = duckdb.connect(':memory:')
        self.addCleanup(loans.close)
        loans.execute('CREATE TABLE loan AS SELECT 8 AS book, FALSE AS returned')

        @library.tool()
        async def check_in(book: int):
            result = loans.execute('UPDATE loan SET returned=TRUE WHERE book=? RETURNING book', [book]).fetchone()
            return {'updated': bool(result)}

        async def reject(name, args):
            return False
        operations = [('vehicles', {}), ('check_in', {'book':'oops'}), ('check_in', {'book':8})]
        await self.run_chat(library, operations, [], authorize=reject)
        self.assertEqual(self.names, ['check_in','finish'])
        self.assertTrue(all(t['is_error'] for t in self.steps))
        self.assertFalse(loans.execute('SELECT returned FROM loan').fetchone()[0])
        await self.run_chat(library, operations[-1:], [])
        self.assertTrue(self.previews[0]['updated'])
        self.assertTrue(loans.execute('SELECT returned FROM loan').fetchone()[0])

    async def test_mcp_transport_and_large_catalog(self):
        import sys
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        code = '''
try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer
app = MCPServer('external')
@app.tool()
def list_items(count: int) -> dict:
    return {'rows': [{'n':i} for i in range(count)]}
app.run(transport='stdio')
'''
        params = StdioServerParameters(command=sys.executable, args=['-X', 'utf8', '-c', code])
        calls = [('inspect_tools', {'query':'list_items'}),
                 ('run_tool', {'name':'list_items', 'arguments':{'count':'bad'}}),
                 ('run_tool', {'name':'list_items', 'arguments':{'count':2}})]
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                result = await self.run_chat(session, calls, [3], catalog_chars=100)
        self.assertEqual(self.names, ['inspect_tools','run_tool','finish'])
        self.assertEqual(self.previews[0]['matches'][0]['name'], 'list_items')
        self.assertTrue(self.steps[1]['is_error'])
        self.assertEqual(result['primary_table']['rows'], [{'n':0}, {'n':1}])

    async def test_external_api_uses_authenticated_session(self):
        from contextlib import asynccontextmanager
        from fastapi.testclient import TestClient
        from backend.app import app, engine
        server = MCPServer('separate')
        @server.tool()
        async def scoped_items():
            return {'rows': [{'ref': 'allowed'}]}
        @asynccontextmanager
        async def session(request):
            yield dict(client=server, model={'provider':'openai', 'model':'server-choice'})
        async def model(**kwargs):
            self.assertEqual(kwargs['model_name'], 'server-choice')
            rows = await kwargs['invoke']('scoped_items', {}, 1)
            return 'OK', [rows], {'result_ids':[1]}
        payload = dict(persona='unknown', llm_model='browser-choice', message='test')
        with patch.dict(app.state._state, {'mcp_session': session}), patch.object(engine, 'ensure_initialized') as init:
            with patch('backend.chat_host.application.run_model', model), TestClient(app) as http:
                answer = http.post('/api/chat', json=payload).json()
                self.assertEqual(answer['tables'][0]['rows'], [{'ref':'allowed'}])
                events = http.post('/api/chat/stream', json=payload).text
                self.assertIn('event: table_ready', events)
                self.assertIn('event: done', events)
                init.assert_not_called()
