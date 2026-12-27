"""DDL inspection stays offline, with no review state or model calls."""
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import live_schema as live

PREFIX = '/api/live-schema'


class LiveSchemaTests(unittest.TestCase):
    def setUp(self):
        self.app = FastAPI()
        self.app.include_router(live.router)
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def test_sample_and_offline_inspection(self):
        with patch('httpx.post') as provider:
            sample = self.client.get(PREFIX + '/sample')
            self.assertEqual(sample.status_code, 200)
            self.assertIn('CREATE TABLE', sample.json()['sql'])
            self.assertEqual(sample.headers['cache-control'], 'no-store')
            inspected = self.client.post(PREFIX + '/inspect', json={'sql': ''}).json()
            self.assertEqual(inspected['dialect'], 'postgres')
            self.assertEqual(inspected['table_count'], len(inspected['tables']))
            self.assertGreater(inspected['fk_count'], 0)
            self.assertFalse(inspected['needs_dialect'])
            self.assertEqual(self.client.post(PREFIX + '/inspect', json={'sql': 'DROP TABLE marks'}).status_code, 422)
            provider.assert_not_called()

    def test_retired_routes_are_absent(self):
        self.assertEqual(self.client.get(PREFIX + '/current').status_code, 404)
        for route in ('/answer', '/analyze'):
            self.assertEqual(self.client.post(PREFIX + route, json={}).status_code, 404)

    def test_invalid_input_never_echoes_secrets(self):
        for route in ('/inspect', '/connect'):
            for body, status in (({'api_key': 'private-user-key'}, 422), ({'sql': 'á' * 150000}, 413)):
                response = self.client.post(PREFIX + route, json={**body, **({'persona': 'gv_thilan'} if route == '/connect' else {})})
                self.assertEqual(response.status_code, status)
                self.assertNotIn('private-user-key', response.text)
            malformed = self.client.post(PREFIX + route, headers={'Content-Type': 'application/json'},
                                         content=b'{"api_key": "private-user-key"')
            self.assertEqual(malformed.status_code, 422)
            self.assertNotIn('private-user-key', malformed.text)
            self.assertEqual(self.client.post(PREFIX + route, content=b'{}').status_code, 415)
            self.assertEqual(self.client.post(PREFIX + route, headers={'Origin': 'null'}, json={}).status_code, 403)
