"""Run with python -B -m unittest examples.test_core_demo."""
import os
import unittest
from contextlib import ExitStack
from unittest.mock import patch

from fastapi.testclient import TestClient

from examples.core_demo import create


ORIGIN = 'http://127.0.0.1:8931'
CHAT = '/api/assistant/chat'


class CoreDemo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stack = ExitStack()
        cls.addClassCleanup(stack.close)
        stack.enter_context(patch.dict(os.environ, ASSISTANT_MODEL='must-stay-offline'))
        cls.client = stack.enter_context(TestClient(create(), base_url=ORIGIN))

    def setUp(self):
        self.client.cookies.clear()
        data = self.client.get('/api/demo').json()
        self.school, self.federated = data['scenarios']
        self.headers = {'origin': ORIGIN, 'x-csrf-token': data['csrf']}
        self.body = {'session_id': 'demo', 'stream': False, 'message': self.school['questions'][0]}

    def ask(self, **fields):
        response = self.client.post(CHAT, json={**self.body, **fields}, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_school_scopes_and_grouping(self):
        rows = self.ask()['table']['rows']
        self.assertEqual(rows, [['6A', '32', '8'], ['6B', '29', '5'], ['6C', '31', '4']])
        self.assertIn('92 học sinh', self.ask(message='Tổng số học sinh')['answer'])
        self.assertIn('32 học sinh', self.ask(message='Số học sinh lớp 6A')['answer'])
        blocked = self.ask(message='Số học sinh lớp 6D')
        self.assertIsNone(blocked['table'])
        self.assertNotRegex(blocked['answer'], r'\d')

    def test_every_sample_works_offline(self):
        with patch('httpx.post') as post:
            for scenario in (self.school, self.federated):
                for message in scenario['questions']:
                    reply = self.ask(message=message, scenario=scenario['id'])
                    self.assertTrue(reply['answer'])
                    self.assertNotIn('?', reply['answer'])
            post.assert_not_called()
        report = self.ask(scenario='federated', message=self.federated['questions'][0])
        self.assertEqual(report['table']['rows'], [
            ['Bắc', '300000', '50000'], ['Nam', '—', '16000'], ['Trung', '90000', '—'],
        ])

    def test_local_origin_and_csrf(self):
        self.assertEqual(self.client.get('/api/demo', headers={'host': 'outside.example'}).status_code, 400)
        for headers in ({}, {'origin': ORIGIN}, {'x-csrf-token': self.headers['x-csrf-token']},
                        {**self.headers, 'origin': 'http://localhost:8931'}, {**self.headers, 'x-csrf-token': 'wrong'}):
            self.assertEqual(self.client.post(CHAT, json=self.body, headers=headers).status_code, 403)
        self.client.cookies.clear()
        self.assertEqual(self.client.post(CHAT, json=self.body, headers=self.headers).status_code, 401)
        self.client.get('/api/demo')
        self.assertEqual(self.client.post(CHAT, json=self.body, headers=self.headers).status_code, 403)

    def test_fixed_scenarios_and_sdk_contract(self):
        for fields in ({'scenario': 'other'}, {'session_id': '../test'}, {'stream': True}, {'grants': []},
                       {'tenant_id': '202'}, {'message': 'a' * 4001}):
            r = self.client.post(CHAT, json={**self.body, **fields}, headers=self.headers)
            self.assertEqual(r.status_code, 422)

    def test_document_allowlist(self):
        for path in ('/docs/luong-truy-van.html', '/docs/luong-truy-van/trang.css'):
            self.assertEqual(self.client.get(path).status_code, 200)
        for path in ('/core_demo.py', '/docs/05-nhung-tro-ly.md', '/docs/%2E%2E/examples/host.html',
                     '/docs/..%5Cexamples%5Chost.html', '/docs/.env', '/docs/luong-truy-van.html:alias.html'):
            self.assertEqual(self.client.get(path).status_code, 404)

    def test_sample_is_metadata_only(self):
        reply = self.client.get('/api/schema/sample')
        self.assertEqual(reply.status_code, 200)
        sample = reply.json()
        self.assertEqual(sample['resolved'], 'postgres')
        self.assertEqual(sample['dialect'], 'postgres')
        self.assertNotIn('CREATE TABLE', reply.text)
        self.assertNotIn('DROP TABLE', reply.text)
        tables = {table['name']: table for table in sample['tables']}
        self.assertEqual(tables['org_schools']['primary_key'], ['id'])
        self.assertIn('org_groups', [fk['table'] for fk in tables['org_schools']['foreign_keys']])
        self.assertIn('school_id', [c['name'] for c in tables['stu_profiles']['columns']])

    def test_schema_text_is_parsed_only(self):
        path = '/api/schema/inspect'
        sql = "CREATE TABLE rooms(id INT PRIMARY KEY, name TEXT); INSERT INTO rooms VALUES (1, 'PRIVATE');"
        with patch('sqlite3.connect') as connect, patch('httpx.post') as post:
            response = self.client.post(path, json={'sql': sql}, headers=self.headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertNotIn('PRIVATE', response.text)
            self.assertIsNone(response.json()['resolved'])
            self.assertIn('sqlite', response.json()['candidates'])
            chosen = self.client.post(path, json={'sql': sql, 'dialect': 'sqlite'}, headers=self.headers)
            self.assertEqual(chosen.json()['resolved'], 'sqlite')
            self.assertEqual(chosen.json()['tables'][0]['name'], 'rooms')
            connect.assert_not_called()
            post.assert_not_called()

    def test_schema_size_and_request_guard(self):
        path = '/api/schema/inspect'
        for data in ({'sql': 'DROP TABLE rooms;'}, {'sql': 2}, {'sql': 'a', 'path': 'secret'}, {'sql': ''}):
            self.assertEqual(self.client.post(path, json=data, headers=self.headers).status_code, 422)
        self.assertEqual(self.client.post(path, json={}, headers={'origin': ORIGIN}).status_code, 403)
        stream = iter([b'{"sql":"', b'a' * (512 * 1024), b'"}'])
        headers = {**self.headers, 'Content-Type': 'application/json'}
        with patch('examples.core_demo.detect') as detect:
            self.assertEqual(self.client.post(path, content=stream, headers=headers).status_code, 413)
            detect.assert_not_called()
