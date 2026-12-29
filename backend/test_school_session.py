"""School-session checks with isolated, mutable IAM and permission test doubles."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest import TestCase, IsolatedAsyncioTestCase
from unittest.mock import patch

import httpx

from backend.app import app
from backend.analytics_engine import engine
from backend.config import SCHOOL_SESSION, mint_app_jwt
from backend.mcp_middleware import auth_header as auth
from backend.school_accounts import accounts, snapshot_database


def iam(uid, school=10, subject='one', role='TEACHER'):
    return dict(user_id=uid, school_id=school, sso_subject=subject + '@example.test', username=f'user_{uid}',
                full_name=f'Person {uid}', role_code=role, role_label=role, school_year_id=2030, year_label='2029-30')


class Source:
    def __init__(self):
        self.rows = [iam(1), iam(2, 20), iam(3, subject='two'), iam(4, subject='three')]
        self.version = 'initial'
        self.reads = 0
        self.granted = {1, 2, 3}

    def authorization_version(self):
        return self.version

    def fetch_school_accounts(self):
        return self.rows

    def fetch_permissions(self, subject, year, keys):
        self.reads += 1
        return [dict(school_id=row['school_id'], school_name='school', user_id=row['user_id'],
                     domain='diem_mon_th', grant_level='SCHOOL', edu_level_code='', program_id=0,
                     program_name='', grade_level_num=-99, classroom_id=0, classroom_name='',
                     moving_group_id='', moving_group_name='', subject_id=0, subject_name='')
                for row in self.rows if subject == row['sso_subject'] and row['user_id'] in self.granted]

    def fetch_auth_org_summary(self, schools, year):
        return []

    def ensure_principal(self, user):
        pass


class ScopeTests(TestCase):
    def setUp(self):
        self.db = Source()
        self.account = accounts(self.db)['user_1']
        self.addCleanup(auth.invalidate_scope_cache)
        self.addCleanup(SCHOOL_SESSION.reset, SCHOOL_SESSION.set('single-browser'))

    def load(self, token, schools='10,20'):
        return auth.authenticate_and_load_scope('Bearer ' + token, schools, self.db)

    def test_single_flight_and_signed_headers_on_each_call(self):
        token = mint_app_jwt(self.account)
        with ThreadPoolExecutor(max_workers=12) as pool:
            scopes = list(pool.map(self.load, [token] * 32))
        self.assertEqual(sum(not s.scope_cache_hit for s in scopes), 1)
        self.assertTrue(self.load(mint_app_jwt(self.account)).scope_cache_hit)
        self.assertEqual(self.db.reads, 1)
        for bad, tenant in [(token + 'x', '10'), (token, '11'), (mint_app_jwt(self.account, -5), '10'),
                            (mint_app_jwt(replace(self.account, memberships=((10, 1), (20, 3)))), '20')]:
            with self.assertRaises(auth.MiddlewareError):
                self.load(bad, tenant)
        self.assertEqual(self.db.reads, 1)

    def test_scope_changes_and_zero_grants(self):
        token = mint_app_jwt(self.account)
        first = self.load(token)
        narrower = self.load(token, '20')
        self.assertEqual(narrower.active_school_ids, (20,))
        self.assertNotEqual(first.scope_fingerprint, narrower.scope_fingerprint)
        self.assertNotEqual(first.db_user, narrower.db_user)
        self.assertEqual(self.load(mint_app_jwt(accounts(self.db)['user_3']), '10').user_id, 3)
        self.assertFalse(self.load(token).scope_cache_hit)
        with self.assertRaises(auth.MiddlewareError):
            self.load(mint_app_jwt(accounts(self.db)['user_4']), '10')
        with self.assertRaises(auth.MiddlewareError):
            self.load(mint_app_jwt(replace(self.account, school_year_id=2028)))
        self.assertNotIn('@', repr(first.to_public_scope_payload()) + repr(first.to_trace_dict()))

    def test_revocations_and_sync_invalidate_before_ttl(self):
        token = mint_app_jwt(self.account)
        old = self.load(token)
        auth.invalidate_scope_cache()
        self.assertNotEqual(old.scope_fingerprint, self.load(token).scope_fingerprint)
        self.db.version = 'changed'
        self.db.granted.clear()
        with self.assertRaises(auth.MiddlewareError):
            self.load(token)
        self.db.version = 'disabled'
        self.db.rows = self.db.rows[2:]
        with self.assertRaises(auth.MiddlewareError):
            self.load(token)
        self.assertEqual(self.db.reads, 3)

    def test_operator_identifier_and_ttl(self):
        with patch.dict('os.environ', MCP_SCHOOL_DATABASE='school_full_x;select'):
            with self.assertRaises(ValueError):
                snapshot_database()
        with patch.object(auth, '_SCOPES', auth.TTLCache(maxsize=1, ttl=0)):
            for _ in range(2):
                self.assertFalse(self.load(mint_app_jwt(self.account)).scope_cache_hit)
            self.assertEqual(self.db.reads, 2)


class BrowserTests(IsolatedAsyncioTestCase):
    @patch.dict('os.environ', MCP_SCHOOL_DEMO='0')
    async def test_production_has_no_persona_selector(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url='http://127.0.0.1:8000') as client:
            self.assertEqual((await client.get('/api/bootstrap')).status_code, 403)
            self.assertEqual((await client.post('/api/chat', json={'persona': 'other'})).status_code, 403)

    @patch.dict('os.environ', MCP_SCHOOL_DEMO='1')
    async def test_one_read_for_two_turns_and_multiple_tools_then_revoke(self):
        db = Source()
        self.addCleanup(auth.invalidate_scope_cache)
        for attr in ('authorization_version', 'fetch_school_accounts', 'fetch_permissions',
                     'fetch_auth_org_summary', 'ensure_principal'):
            stub = patch.object(engine, attr, getattr(db, attr))
            stub.start()
            self.addCleanup(stub.stop)
        with (patch.object(engine, 'get_engine_info', return_value={}),
              patch.object(engine, 'log_audit'), patch('backend.app.load_last_sync_trace')):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url='http://127.0.0.1:8000') as client:
                boot = await client.get('/api/bootstrap')
                self.assertEqual(len(boot.json()['personas']), 3)
                for secret in ('sso_subject', 'jwt_', 'memberships', 'example.test'):
                    self.assertNotIn(secret, boot.text)
                self.assertEqual((await client.get('/api/persona/user_1/jwt')).status_code, 404)
                user = dict(persona='user_1')
                payload = dict(**user, message='Dữ liệu có bảng nào?', session_id='school-one')
                for _ in range(2):
                    self.assertEqual((await client.post('/api/chat', json=payload)).status_code, 200)
                    for tool in ('describe_data', 'get_my_scope'):
                        response = await client.post('/api/lab/mcp-call', json=dict(**user, tool_name=tool))
                        self.assertFalse(response.json()['is_error'])
                        self.assertNotIn('example.test', response.text)
                self.assertEqual(db.reads, 1)
                db.version = 'revoked'
                db.granted.clear()
                self.assertEqual((await client.post('/api/chat', json=payload)).status_code, 403)
                self.assertEqual((await client.get('/api/school-session', params=user)).status_code, 403)
