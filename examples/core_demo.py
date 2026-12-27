"""Local, synthetic Core demo. Run via uvicorn examples.core_demo:create --factory --host 127.0.0.1 --port 8931."""
import hmac
import json
import os
import re
import secrets
import sqlite3
from contextlib import asynccontextmanager, closing
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse

from starlette.concurrency import run_in_threadpool

from assistant_core.dialect import detect
from assistant_core.schema_import import ImportErrorDDL, build_federated
from assistant_core.service import create as create_core
from examples.federated.test_flow import GRANTS, QUESTION, prepare
from sdk.assistant_lite import Assistant, Chat


HERE = Path(__file__).resolve().parent
DOCS = HERE.parent / 'docs'
ASSETS = {'.html', '.css', '.js', '.png', '.jpg', '.jpeg', '.webp', '.svg', '.gif', '.ico', '.avif'}
SCENARIOS = [
    {'id': 'school', 'title': 'Trường học',
     'description': 'Trường 101 · Tuần 20. Bạn được xem các lớp 6A, 6B và 6C.',
     'questions': ['Số học sinh và số nhận xét theo lớp', 'Số nhận xét tuần theo lớp',
                   'Số học sinh lớp 6A', 'Tổng số học sinh'],
     'sources': ['school.sqlite']},
    {'id': 'federated', 'title': 'Bán hàng và vận chuyển',
     'description': 'Ghép doanh thu và phí vận chuyển theo khu vực từ hai cơ sở dữ liệu.',
     'questions': [QUESTION, 'Doanh thu theo khu vực', 'Phí vận chuyển theo khu vực',
                   'Tổng doanh thu và phí vận chuyển'],
     'sources': ['shop.sqlite', 'ops.sqlite']},
]

SCHOOL_DDL = """
CREATE TABLE acad_classrooms (
    school_id INT NOT NULL, id INT NOT NULL, name TEXT NOT NULL,
    PRIMARY KEY (school_id, id), UNIQUE (school_id, name)
);
CREATE TABLE stu_profiles (
    school_id INT NOT NULL, id INT NOT NULL, homeroom_classroom_id INT NOT NULL,
    PRIMARY KEY (school_id, id),
    FOREIGN KEY (school_id, homeroom_classroom_id) REFERENCES acad_classrooms (school_id, id)
);
CREATE TABLE acad_weekly_notes (
    school_id INT NOT NULL, id INT NOT NULL, classroom_id INT NOT NULL, week_no INT NOT NULL,
    PRIMARY KEY (school_id, id),
    FOREIGN KEY (school_id, classroom_id) REFERENCES acad_classrooms (school_id, id)
);
"""


def _school(folder):
    folder.mkdir()
    (folder / 'school.sql').write_text(SCHOOL_DDL, encoding='utf-8')
    common = {'source_id': 'school', 'tenant_column': 'school_id', 'value': 'id',
              'lookups': {'classroom': {'table': 'acad_classrooms', 'column': 'name'}},
              'dimension_labels': {'classroom': 'Lớp'}, 'dimension_domains': {'classroom': 'classroom'}}
    mapping = {
        'issuer': 'school-demo', 'tenant_id': '101', 'audience': 'assistant-core', 'keys': {'sample': 'public.pem'},
        'sources': {'school': {'source': 'sqlite', 'ddl': 'school.sql', 'database': 'school.sqlite',
                               'tenant_columns': {'acad_classrooms': 'school_id'}}},
        'resources': {
            'students': {**common, 'table': 'stu_profiles', 'dimensions': ['homeroom_classroom_id'],
                         'scope_columns': ['homeroom_classroom_id'], 'metric': 'count_distinct',
                         'label': 'Số học sinh', 'unit': 'học sinh', 'grain': 'Một học sinh',
                         'keywords': ['học sinh', 'sĩ số', 'số lượng học sinh']},
            'notes': {**common, 'table': 'acad_weekly_notes', 'dimensions': ['classroom_id'],
                      'scope_columns': ['classroom_id'], 'metric': 'count',
                      'label': 'Số nhận xét tuần', 'unit': 'lượt', 'grain': 'Một nhận xét trong tuần',
                      'keywords': ['số nhận xét', 'nhận xét tuần', 'nhận xét', 'số ghi chú tuần', 'ghi chú tuần']},
        },
    }
    cfg = build_federated(mapping, folder)
    config = folder / 'config.json'
    config.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    (folder / 'public.pem').write_bytes(key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    with closing(sqlite3.connect(folder / 'school.sqlite')) as db, db:
        db.execute('PRAGMA foreign_keys=ON')
        db.executescript(SCHOOL_DDL)
        # The last two classes are outside the grant and in a different school respectively.
        for school, room, name, students, notes in (
            (101, 1, '6A', 32, 8), (101, 2, '6B', 29, 5), (101, 3, '6C', 31, 4),
            (101, 4, '6D', 23, 9), (202, 1, '6A', 37, 12),
        ):
            db.execute('INSERT INTO acad_classrooms VALUES (?, ?, ?)', (school, room, name))
            db.executemany('INSERT INTO stu_profiles VALUES (?, ?, ?)',
                           [(school, room * 100 + i, room) for i in range(students)])
            db.executemany('INSERT INTO acad_weekly_notes VALUES (?, ?, ?, 20)',
                           [(school, room * 100 + i, room) for i in range(notes)])
    return config, key


def _assistant(config, key, grants):
    cfg = json.loads(config.read_text(encoding='utf-8'))
    core = create_core(config, history=config.parent / 'history.sqlite')
    return Assistant(
        resolve_access=lambda subject: {'sub': subject, 'tenant_id': cfg['tenant_id'], 'grants': grants},
        private_key=key, kid='sample', tenant_id=cfg['tenant_id'], issuer=cfg['issuer'], audience=cfg['audience'],
        core_url='http://localhost', transport=httpx.ASGITransport(app=core),
    )


class DemoChat(Chat):
    scenario: Literal['school', 'federated'] = 'school'
    stream: Literal[False] = False


@asynccontextmanager
async def _lifespan(app):
    # The planner reads this variable at request time. Disable it for this dedicated process only.
    model = os.environ.pop('ASSISTANT_MODEL', None)
    try:
        with TemporaryDirectory(prefix='core-demo-') as tmp:
            root = Path(tmp)
            grants = [{'resource': resource, 'action': 'read',
                       'scope': {column: [1, 2, 3], 'classroom': ['6A', '6B', '6C']}}
                      for resource, column in [('students', 'homeroom_classroom_id'), ('notes', 'classroom_id')]]
            app.state.clients = {
                'school': _assistant(*_school(root / 'school'), grants),
                'federated': _assistant(*prepare(root / 'federated'), GRANTS),
            }
            yield
    finally:
        if model is not None:
            os.environ['ASSISTANT_MODEL'] = model


MAX_SCHEMA_BYTES = 512 * 1024


def _inspect(sql, hint=None):
    try:
        result = detect(sql, hint)
    except ImportErrorDDL as exc:
        raise HTTPException(422, str(exc)) from None
    catalog = result.catalog or {'dialect': None, 'tables': []}
    return {'dialect': catalog['dialect'], 'tables': catalog['tables'], 'candidates': result.candidates,
            'reason': result.reason, 'resolved': result.resolved}


async def _schema_input(request):
    if request.headers.get('content-type', '').split(';')[0].strip().lower() != 'application/json':
        raise HTTPException(415, 'Cần gửi dữ liệu JSON.')
    raw = bytearray()
    async for chunk in request.stream():
        if len(chunk) + len(raw) > MAX_SCHEMA_BYTES:
            raise HTTPException(413, 'Yêu cầu vượt quá 512 KiB. Hãy rút gọn DDL.')
        raw.extend(chunk)
    try:
        data = json.loads(raw.decode('utf-8'))
    except (ValueError, RecursionError):
        raise HTTPException(422, 'JSON không hợp lệ.') from None
    if (not isinstance(data, dict) or data.keys() - {'sql', 'dialect'} or not isinstance(data.get('sql'), str)
            or (data.get('dialect') is not None and not isinstance(data['dialect'], str))):
        raise HTTPException(422, 'Cần chuỗi sql và tùy chọn dialect.')
    return data


def create():
    app = FastAPI(lifespan=_lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    secret = secrets.token_bytes(32)

    def token(cookie):
        return hmac.digest(secret, cookie.encode('utf-8'), 'sha256').hex()

    @app.middleware('http')
    async def local_only(request: Request, call_next):
        host = request.headers.get('host', '')
        if not re.fullmatch(r'(?:localhost|127\.0\.0\.1|\[::1\])(?::\d{1,5})?', host):
            return JSONResponse({'detail': 'Host không hợp lệ.'}, status_code=400)
        origin = request.headers.get('origin')
        if (origin is not None or request.method == 'POST') and origin != f'http://{host}':
            return JSONResponse({'detail': 'Nguồn yêu cầu không hợp lệ.'}, status_code=403)
        response = await call_next(request)
        response.headers.update({'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
                                 'X-Frame-Options': 'SAMEORIGIN'})
        return response

    @app.get('/api/demo')
    def demo(request: Request, response: Response):
        cookie = request.cookies.get('core_demo', '')
        if not re.fullmatch(r'[0-9a-f]{64}', cookie):
            cookie = secrets.token_hex(32)
            response.set_cookie('core_demo', cookie, httponly=True, samesite='strict')
        return {'scenarios': SCENARIOS, 'csrf': token(cookie)}

    def verify(request):
        cookie = request.cookies.get('core_demo', '')
        if not re.fullmatch(r'[0-9a-f]{64}', cookie):
            raise HTTPException(401, 'Hãy tải lại trang để mở phiên demo.')
        csrf = request.headers.get('x-csrf-token', '')
        if not csrf.isascii() or not secrets.compare_digest(csrf, token(cookie)):
            raise HTTPException(403, 'Mã xác nhận không hợp lệ. Hãy tải lại trang.')
        return cookie

    @app.get('/schema')
    def schema_page():
        return FileResponse(DOCS / 'thu-schema.html')

    @app.get('/api/schema/sample')
    def sample():
        return _inspect((HERE.parent / 'db' / 'postgres_oltp_schema.sql').read_text(encoding='utf-8'))

    @app.post('/api/schema/inspect')
    async def inspect_schema(request: Request):
        verify(request)
        data = await _schema_input(request)
        return await run_in_threadpool(_inspect, data['sql'], data.get('dialect'))

    @app.post('/api/assistant/chat')
    async def chat(request: Request, body: DemoChat):
        cookie = verify(request)
        client = app.state.clients[body.scenario]
        message = Chat(message=body.message, session_id=body.session_id, stream=False)
        return await client.chat('demo-' + token(cookie)[:24], message)

    @app.get('/')
    def home():
        return FileResponse(HERE / 'core_demo.html')

    @app.get('/docs/{asset:path}')
    def document(asset: str):
        if '\x00' in asset or any(part in ('', '.', '..') for part in asset.split('/')) or ':' in asset or '\\' in asset:
            raise HTTPException(404)
        path = DOCS / asset
        if (path.suffix.lower() not in ASSETS or path.resolve() != path or not path.is_file()):
            raise HTTPException(404)
        return FileResponse(path)

    @app.get('/{asset}')
    def ui_asset(asset: str):
        if asset not in ('core_demo.js', 'core_demo.css'):
            raise HTTPException(404)
        return FileResponse(HERE / asset)

    return app
