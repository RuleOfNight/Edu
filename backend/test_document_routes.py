"""Exercise the document HTTP boundary without writing the shared demo directory."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock, patch

import httpx

from backend.school_fixtures import fake_directory
from backend.app import app
from backend.company_docs import CompanyDocuments
from backend.config import verify_app_jwt
from backend.mcp_middleware.auth_header import MiddlewareError

URL = '/api/documents'
BASE = 'http://127.0.0.1:8000'
ORIGIN = {'Origin': BASE}
PERSONA = {'persona': 'gd_minhtri'}
SAVE = {**PERSONA, 'name': 'Chính sách.md', 'text': 'Thời hạn 12 ngày.'}


class DocumentRoutes(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        fake_directory(self)
        self.client = self._client()
        mock = patch('backend.document_routes.documents')
        self.store = mock.start()
        self.addCleanup(mock.stop)
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('MCP_SCHEMA_CONFIG', None)
        os.environ.pop('MCP_DOCS_DIR', None)
        def granted(token, header):
            _, claims = verify_app_jwt(token.removeprefix('Bearer '), header)
            return Mock(username=claims['username'])

        auth = patch('backend.document_routes.authenticate_and_load_scope', side_effect=granted)
        self.auth = auth.start()
        self.addCleanup(auth.stop)
        self.store.status.return_value = dict(
            revision='a', editable=True, files=[dict(source=SAVE['name'], version='v1', editable=True),
                                               dict(source='guide.pdf', version='v2', editable=False)])
        self.store.save.return_value = dict(source=SAVE['name'], version='v2', revision='b')
        self.store.read.return_value = dict(source=SAVE['name'], text=SAVE['text'], version='v1', revision='a')

    def _client(self, url=BASE, peer='127.0.0.1', application=app):
        transport = httpx.ASGITransport(app=application, client=(peer, 5005))
        client = httpx.AsyncClient(transport=transport, base_url=url)
        self.addAsyncCleanup(client.aclose)
        return client

    async def connect(self, fixture='demo', **kwargs):
        sql = (await self.client.get('/api/live-schema/' + fixture)).json()['sql']
        response = await self.client.post('/api/live-schema/connect', json={**PERSONA, 'sql': sql, **kwargs})
        self.assertEqual(response.status_code, 200, response.text)
        return {**PERSONA, 'schema_id': response.json()['schema_id']}

    async def test_status_read_create_edit_and_conflict(self):
        response = await self.client.get(URL, params=PERSONA)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertEqual(response.json()['space'], 'school')
        self.assertTrue(response.json()['editable'])
        self.assertFalse(response.json()['files'][1]['editable'])
        self.store.status.assert_called_once_with('school', PERSONA['persona'])
        guest = {'persona': 'gv_thilan'}
        status = (await self.client.get(URL, params=guest)).json()
        self.assertFalse(status['editable'])
        self.assertFalse(status['files'][0]['editable'])
        self.assertTrue(status['files'][0]['readable'])
        self.assertFalse(status['files'][1]['readable'])
        read = await self.client.get(URL + '/read', params={**guest, 'name': SAVE['name']})
        self.assertEqual(read.json()['text'], SAVE['text'])
        self.assertEqual(read.json()['name'], SAVE['name'])
        self.store.read.assert_called_once_with('school', guest['persona'], SAVE['name'])
        for version in ({}, {'version': 'v1'}):
            saved = await self.client.post(URL + '/save', json={**SAVE, **version}, headers=ORIGIN)
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertEqual(saved.json()['revision'], 'b')
            self.store.save.assert_called_with('school', PERSONA['persona'], SAVE['name'], SAVE['text'],
                                               version=version.get('version'))
        self.store.save.side_effect = FileExistsError('private-folder')
        stale = await self.client.post(URL + '/save', json=SAVE, headers=ORIGIN)
        self.assertEqual(stale.status_code, 409)
        self.assertNotIn('private-folder', stale.text)

    async def test_read_and_save_require_current_bound_data_source(self):
        retail = await self.connect()
        self.assertEqual((await self.client.get(URL, params=retail)).json()['space'], 'retail')
        self.assertEqual((await self.client.post(URL + '/save', headers=ORIGIN, json={**SAVE, **retail})).status_code, 200)
        self.store.save.assert_called_once_with('retail', PERSONA['persona'], SAVE['name'], SAVE['text'], version=None)
        other = {**retail, 'persona': 'gv_thilan'}
        self.assertEqual((await self.client.get(URL, params=other)).status_code, 403)
        self.assertEqual((await self._client().get(URL, params=retail)).status_code, 404)
        school = await self.connect('sample')
        self.assertEqual((await self.client.get(URL, params=school)).json()['space'], 'school')
        self.assertEqual((await self.client.get(URL, params=retail)).status_code, 404)
        metadata = await self.connect(sql='CREATE TABLE gardens (id INTEGER PRIMARY KEY);', dialect='sqlite')
        self.assertEqual((await self.client.get(URL, params=metadata)).status_code, 403)
        for payload in (metadata, other, school):
            read = await self.client.get(URL + '/read', params={**payload, 'name': SAVE['name']})
            self.assertIn(read.status_code, (403, 404))
            save = await self.client.post(URL + '/save', headers=ORIGIN, json={**SAVE, **payload})
            self.assertIn(save.status_code, (403, 404))
        self.store.read.assert_not_called()
        self.store.save.assert_called_once()

    async def test_foreign_origin_host_peer_role_or_configuration_cannot_write(self):
        for headers in ({}, {'Origin': 'null'}, {'Origin': 'https://other.test'},
                        {**ORIGIN, 'Sec-Fetch-Site': 'cross-site'}, {**ORIGIN, 'X-Forwarded-For': '192.0.2.1'}):
            response = await self.client.post(URL + '/save', headers=headers, json=SAVE)
            self.assertEqual(response.status_code, 403, headers)
        remote = 'http://example.invalid'
        for client, origin in ((self._client(url=remote), remote), (self._client(peer='192.0.2.3'), BASE)):
            status = await client.get(URL, params=PERSONA)
            self.assertEqual(status.status_code, 403)
            result = await client.post(URL + '/save', headers={'Origin': origin}, json=SAVE)
            self.assertEqual(result.status_code, 403)
        for username in ('gv_thilan', 'gv_bikhoa', 'bad-name'):
            result = await self.client.post(URL + '/save', headers=ORIGIN, json={**SAVE, 'persona': username})
            self.assertIn(result.status_code, (403, 404))
        for key in ('MCP_SCHEMA_CONFIG', 'MCP_DOCS_DIR'):
            with patch.dict(os.environ, {key: 'configured'}):
                self.assertFalse((await self.client.get(URL, params=PERSONA)).json()['editable'])
                self.assertEqual((await self.client.post(URL + '/save', headers=ORIGIN, json=SAVE)).status_code, 403)
        with patch.dict(app.state._state, {'mcp_session': object()}):
            self.assertEqual((await self.client.get(URL, params=PERSONA)).status_code, 403)
            self.assertEqual((await self.client.post(URL + '/save', headers=ORIGIN, json=SAVE)).status_code, 403)
        self.store.save.assert_not_called()

    async def test_untrusted_inputs_and_storage_failures_are_redacted(self):
        for changes in ({'space': 'retail'}, {'subject': 'root'}, {'schema_id': None}, {'schema_id': ''},
                        {'version': [1]}, {'root': 'private-folder'}, {'text': 'é' * 132000}):
            response = await self.client.post(URL + '/save', headers=ORIGIN, json={**SAVE, **changes})
            self.assertIn(response.status_code, (413, 422))
            self.assertNotIn('private-folder', response.text)
        self.store.save.assert_not_called()
        for params in ({**PERSONA, 'space': 'org_fake'}, {**PERSONA, 'subject': 'admin'},
                       [('persona', 'gv_thilan'), ('persona', 'gd_minhtri')]):
            self.assertEqual((await self.client.get(URL, params=params)).status_code, 422)
        for headers in ({'Origin': 'null'}, {'Sec-Fetch-Site': 'same-site'}):
            self.assertEqual((await self.client.get(URL, params=PERSONA, headers=headers)).status_code, 403)
        self.store.status.assert_not_called()
        for error, code in ((ValueError, 422), (OSError, 503), (FileNotFoundError, 404)):
            self.store.read.side_effect = error('private-folder')
            response = await self.client.get(URL + '/read', params={**PERSONA, 'name': 'unknown.md'})
            self.assertEqual(response.status_code, code)
            self.assertNotIn('private-folder', response.text)

    async def test_replaced_connection_cannot_release_old_document_contents(self):
        from backend import live_schema
        retail = await self.connect()

        def changed(*args):
            with live_schema._LOCK:
                del live_schema._CONNECTIONS[self.client.cookies[live_schema._COOKIE]]
            return self.store.read.return_value

        self.store.read.side_effect = changed
        read = await self.client.get(URL + '/read', params={**retail, 'name': SAVE['name']})
        self.assertEqual(read.status_code, 404)
        self.assertNotIn(SAVE['text'], read.text)

    async def test_missing_school_grant_hides_even_shared_files(self):
        self.auth.side_effect = MiddlewareError('private-folder', 'auth')
        for params in (PERSONA, {'persona': 'tts_ducminh'}, await self.connect('sample')):
            status = await self.client.get(URL, params=params)
            self.assertEqual(status.status_code, 403)
            self.assertNotIn('private-folder', status.text)
        self.store.status.assert_not_called()

    async def test_saved_document_is_immediately_searchable_without_a_key(self):
        binding = await self.connect()
        with TemporaryDirectory() as root:
            store = CompanyDocuments(Path(root))
            with patch('backend.document_routes.documents', store), patch('backend.company_docs.documents', store):
                for name in ('../a.md', 'C:/b.txt', 'a.pdf', '..', 'a.txt:private.txt', 'aux.txt'):
                    bad = await self.client.post(URL + '/save', headers=ORIGIN, json={**SAVE, **binding, 'name': name})
                    self.assertEqual(bad.status_code, 422, name)
                payload = {**SAVE, **binding, 'text': 'Thời hạn đổi trả là 6 ngày.'}
                saved = await self.client.post(URL + '/save', headers=ORIGIN, json=payload)
                self.assertEqual(saved.status_code, 200, saved.text)
                query = {**binding, 'message': 'Tổng doanh thu và thời hạn đổi trả là bao lâu?'}
                answer = (await self.client.post('/api/chat', json=query)).json()
                self.assertIn('6 ngày', answer['answer'])
                self.assertEqual(answer['sources'][0]['version'], saved.json()['version'])
                self.assertEqual(answer['tools_used'], ['query_data', 'search_documents'])
                payload.update(text='Thời hạn đổi trả là 16 ngày.', version=saved.json()['version'])
                edited = await self.client.post(URL + '/save', headers=ORIGIN, json=payload)
                self.assertEqual(edited.status_code, 200, edited.text)
                stale = await self.client.post(URL + '/save', headers=ORIGIN, json=payload)
                self.assertEqual(stale.status_code, 409)
                stream = await self.client.post('/api/chat/stream', json=query)
                self.assertIn('16 ngày', stream.text)
                self.assertIn(edited.json()['version'], stream.text)
                self.assertNotIn(saved.json()['version'], stream.text)
