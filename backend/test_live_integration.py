"""Exercise the live FastAPI routes in process, without starting ClickHouse or billing a model."""
from html.parser import HTMLParser
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from urllib.parse import urljoin

import httpx

from backend.school_fixtures import fake_directory
from backend.app import app


class LessonResources(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paths = set()

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == 'script' and attributes.get('src'):
            self.paths.add(attributes['src'])
        if tag == 'link' and attributes.get('rel') == 'stylesheet':
            self.paths.add(attributes['href'])


class LiveIntegrationTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        fake_directory(self)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1')
        self.addAsyncCleanup(self.client.aclose)

    async def test_simulations_and_local_dependencies(self):
        assets = set()
        for page in ('luong-truy-van.html', 'kientrucdongian.html', 'quyen-mcp.html',
                     'luong-truy-van/ban-hang-sqlite.html'):
            with self.subTest(page=page):
                url = '/mo-phong/' + page
                response = await self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertIn('text/html', response.headers['content-type'])
                parser = LessonResources()
                parser.feed(response.text)
                self.assertTrue(parser.paths)
                assets.update(urljoin(url, ref) for ref in parser.paths)
        for asset in sorted(assets):
            with self.subTest(asset=asset):
                self.assertTrue(asset.startswith('/mo-phong/'))
                response = await self.client.get(asset)
                self.assertEqual(response.status_code, 200)
                self.assertIn('javascript' if asset.endswith('.js') else 'text/css', response.headers['content-type'])
                self.assertEqual(response.headers['x-content-type-options'], 'nosniff')

    async def test_unpublished_files_and_traversal_return_404(self):
        for asset in ('', 'thu-schema.html', 'luong-truy-van%20-%20Copy.html',
                      'luong-truy-van/unpublished.js', '06-ket-noi-ung-dung-mcp.md',
                      '%2e%2e%2fbackend/app.py', '%2e%2e%5c.env', 'luong-truy-van/%2e%2e/quyen-mcp.html',
                      'core-architecture.js%00', 'core-permissions.js%3A%3A$DATA'):
            with self.subTest(asset=asset):
                response = await self.client.get('/mo-phong/' + asset)
                self.assertEqual(response.status_code, 404)

    async def test_schema_router_on_main_app_requires_same_origin(self):
        url = '/api/live-schema/sample'
        sample = await self.client.get(url, headers={'origin': 'http://127.0.0.1'})
        self.assertEqual(sample.status_code, 200)
        self.assertIn('CREATE TABLE', sample.json()['sql'].upper())
        self.assertEqual(sample.headers['cache-control'], 'no-store')
        self.assertIn('httponly', sample.headers['set-cookie'].lower())
        blocked = await self.client.get(url, headers={'origin': 'https://example.invalid'})
        self.assertEqual(blocked.status_code, 403)

    async def test_startup_reuses_existing_data_without_source_sync(self):
        trace = {'sync_timestamp': '2026-01-31T10:00:00Z'}
        with patch('backend.app.engine') as engine, patch('backend.app.run_one_way_sync') as sync, \
                patch('backend.app.load_last_sync_trace', return_value=trace), \
                patch('backend.app.documents.start', new_callable=AsyncMock) as start, \
                patch('backend.app.documents.stop', new_callable=AsyncMock) as stop:
            engine.is_populated.return_value = True
            async with app.router.lifespan_context(app):
                start.assert_awaited_once_with()
                stop.assert_not_awaited()
                engine.ensure_initialized.assert_called_once_with()
                self.assertEqual(engine.last_sync_summary, trace)
            sync.assert_not_called()
            stop.assert_awaited_once_with()

    async def test_live_chat_preserves_config_and_streams_events(self):
        home = await self.client.get('/')
        self.assertEqual(home.status_code, 200)
        self.assertIn('/static/main.js', home.text)
        config = dict(provider='openai', model='model-for-test', api_key='test-value',
                      base_url='https://api.openai.com/v1')

        async def chat(**kwargs):
            await kwargs['emit']('wire_log', {'text': 'debug-only'})
            await kwargs['emit']('table_ready', {'rows': [{'n': 10}]})
            return dict(answer='OK', tables=[{'rows': [{'n': 10}]}], usage={'model_calls': 1},
                        sources=[{'source': 'rules.md', 'version': 'abc'}], tools_used=['query_data'])

        payload = dict(persona='gv_thilan', message='test', session_id='live-test', debug_inspector=False,
                       **{'llm_' + key: value for key, value in config.items()})
        with patch('backend.app.handle_chat_request', side_effect=chat) as handler:
            response = await self.client.post('/api/chat/stream', json=payload)
        self.assertEqual(response.status_code, 200)
        self.assertIn('text/event-stream', response.headers['content-type'])
        handler.assert_awaited_once()
        arguments = handler.await_args.kwargs
        self.assertEqual(arguments['llm_config'], config)
        self.assertEqual(arguments['persona'].username, payload['persona'])
        self.assertEqual(arguments['session_id'], payload['session_id'])
        self.assertEqual([line for line in response.text.splitlines() if line.startswith('event:')],
                         ['event: thinking_done', 'event: table_ready', 'event: answer_delta', 'event: done'])
        self.assertIn('rules.md', response.text)
        self.assertIn('query_data', response.text)
        self.assertEqual(response.text.count('"rows"'), 1)
        self.assertNotIn(config['api_key'], response.text)
