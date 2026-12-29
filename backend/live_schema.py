"""One browser binding for a DDL snapshot or a local, read-only database source."""
from __future__ import annotations

import asyncio
import os
import re
import secrets
import threading
from contextlib import asynccontextmanager, suppress
from functools import lru_cache
from pathlib import Path
from typing import Literal

from cachetools import TTLCache
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError
from starlette.concurrency import run_in_threadpool

from assistant_core.dialect import detect
from assistant_core.relations import ImportErrorDDL
from backend.config import clickhouse_demo
from backend.school_accounts import accounts

_PREFIX = '/api/live-schema'
_ROOT = Path(__file__).resolve().parents[1]
_SAMPLE = _ROOT / 'db' / 'postgres_oltp_schema.sql'
_SCHOOL_SAMPLE = _ROOT / 'clickhouse' / 'school_sample.sql'
_CLICKHOUSE_ONLY = 'Bản demo chỉ hỗ trợ ClickHouse.'
_MAX_DDL = 256 * 1024
_TTL = 1800
_COOKIE = 'live_schema_session'
_CONNECTIONS = TTLCache(maxsize=64, ttl=_TTL)  # owner -> one active binding
_LOCK = threading.Lock()


def _owner(request: Request):
    origin = request.headers.get('origin')
    if (len(request.headers.getlist('origin')) > 1 or (origin is not None and origin != str(request.base_url).rstrip('/'))
            or request.headers.get('sec-fetch-site') not in (None, 'same-origin', 'none')):
        raise HTTPException(403, 'Chỉ nhận yêu cầu cùng nguồn với trang chat.')
    owner = request.cookies.get(_COOKIE, '')
    if not re.fullmatch('[A-Za-z0-9_-]{32}', owner):
        return None
    with _LOCK:
        current = _CONNECTIONS.get(owner)
    if current and current['kind'] == 'live':
        _operator(request, current['origin'])
    return owner


async def _same_origin(request: Request, response: Response):
    owner = _owner(request)
    response.headers['Cache-Control'] = 'no-store'
    if request.url.path.endswith(('/sample', '/connect')):
        with _LOCK:
            if owner not in _CONNECTIONS:
                owner = secrets.token_urlsafe(24)
            elif request.url.path.endswith('/sample'):
                # Reading the example must not extend a live cookie past its absolute TTL.
                request.state.schema_owner = owner
                return
        _set_cookie(request, response, owner)
    request.state.schema_owner = owner


def _set_cookie(request, response, owner):
    response.set_cookie(_COOKIE, owner, path='/api', max_age=_TTL, httponly=True,
                        samesite='strict', secure=request.url.scheme == 'https')


@asynccontextmanager
async def _lifespan(app):
    # TTLCache denies expired reads immediately but only discards stale values on writes.
    async def expire_idle():
        while True:
            await asyncio.sleep(30)
            with _LOCK:
                _CONNECTIONS.expire()

    task = asyncio.create_task(expire_idle())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        with _LOCK:
            _CONNECTIONS.clear()


router = APIRouter(prefix=_PREFIX, dependencies=[Depends(_same_origin)], lifespan=_lifespan)


class _Input(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class _Inspect(_Input):
    sql: str = Field('', max_length=_MAX_DDL)
    dialect: str = Field('auto', max_length=24)


class _Connect(_Inspect):
    persona: str = Field(min_length=1, max_length=128)


class _Database(_Input):
    persona: str = Field(min_length=1, max_length=128)
    dialect: Literal['demo', 'sqlite', 'postgres', 'mysql', 'clickhouse']
    host: str | None = Field(None, min_length=1, max_length=253)
    port: int | None = Field(None, ge=1, le=65535)
    database: str | None = Field(None, min_length=1, max_length=256)
    user: str | None = Field(None, min_length=1, max_length=256)
    password: SecretStr | None = Field(None, max_length=4096)
    tls: bool | None = None


class _Binding(_Input):
    persona: str = Field(min_length=1, max_length=128)
    schema_id: str = Field(pattern=r'^[A-Za-z0-9_-]{32}$')


async def _read(request, model):
    # FastAPI's default 422 body may echo credentials, even for invalid JSON.
    if request.headers.get('content-type', '').split(';')[0].strip().lower() != 'application/json':
        raise HTTPException(415, 'Cần gửi JSON.')
    is_ddl = issubclass(model, _Inspect)
    limit = 2 * _MAX_DDL + 8192 if is_ddl else 32 * 1024
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            raise HTTPException(413, 'Yêu cầu quá lớn.')
        body.extend(chunk)
    try:
        data = model.model_validate_json(body)
    except ValidationError:
        detail = ('Dữ liệu không hợp lệ. Kiểm tra các trường và DDL tối đa 256 KiB.' if is_ddl
                  else 'Thông tin kết nối không hợp lệ. Kiểm tra các trường đã nhập.')
        raise HTTPException(422, detail) from None
    if isinstance(data, _Inspect) and len(data.sql.encode()) > _MAX_DDL:
        raise HTTPException(413, 'DDL tối đa 256 KiB UTF-8.')
    return data


def _inspection(data):
    sql = data.sql.removeprefix('\ufeff')
    hint = data.dialect.strip().lower()
    if clickhouse_demo():
        if hint not in ('', 'auto', 'clickhouse'):
            raise HTTPException(422, _CLICKHOUSE_ONLY)
        hint = 'clickhouse'
    if not sql.strip():
        sql = sample()['sql']
    try:
        detection = detect(sql, None if hint in ('', 'auto') else hint)
    except ImportErrorDDL as exc:
        raise HTTPException(422, str(exc)) from None
    except (ValueError, TypeError, RecursionError, OverflowError):
        raise HTTPException(422, 'Không đọc được cấu trúc bảng. Kiểm tra DDL.') from None
    catalog = detection.catalog or {}
    tables = catalog.get('tables', [])
    if clickhouse_demo() and any(t['foreign_keys'] or t['unique_keys'] for t in tables):
        raise HTTPException(422, 'ClickHouse không hỗ trợ ràng buộc FOREIGN KEY hoặc UNIQUE.')
    return {
        'dialect': catalog.get('dialect'), 'candidates': detection.candidates,
        'needs_dialect': not catalog, 'reason': detection.reason, 'tables': tables,
        'table_count': len(tables), 'column_count': sum(len(t['columns']) for t in tables),
        'fk_count': sum(len(t['foreign_keys']) for t in tables),
    }


@lru_cache(maxsize=1)
def _sample_catalog():
    return detect(_SAMPLE.read_text(encoding='utf-8-sig'), 'postgres').catalog


@router.get('/sample')
def sample():
    path, dialect = (_SCHOOL_SAMPLE, 'clickhouse') if clickhouse_demo() else (_SAMPLE, 'postgres')
    return {'sql': path.read_text(encoding='utf-8-sig'), 'dialect': dialect, 'filename': path.name}


@router.post('/inspect')
async def inspect_schema(request: Request):
    return await run_in_threadpool(_inspection, await _read(request, _Inspect))


class InvalidSchema(HTTPException):
    """An expired, replaced or unauthorized connection must never fall back to demo chat."""


def _principal(request, username, *, missing_status=403):
    if getattr(request.app.state, 'mcp_session', None) is not None:
        raise InvalidSchema(403, 'Phiên MCP ngoài không sử dụng được kết nối lược đồ này.')
    persona = accounts().get(username)
    if not persona or not persona.is_active:
        raise InvalidSchema(missing_status, 'Vai trò đã chọn không khả dụng.')
    # Only trusted server middleware may set this. A demo username or browser JWT is not a login.
    subject = getattr(request.state, 'mcp_schema_subject', None)
    if subject is not None and (not isinstance(subject, str) or not subject.strip() or len(subject) > 512):
        raise InvalidSchema(403, 'Danh tính đăng nhập không hợp lệ.')
    space = getattr(request.state, 'mcp_docs_space', None)
    if space is not None and (not subject or not isinstance(space, str)
                              or not re.fullmatch(r'org_[a-z0-9][a-z0-9_-]{0,47}', space)):
        raise InvalidSchema(403, 'Phạm vi tài liệu doanh nghiệp không hợp lệ.')
    return persona, subject, space


def _operator(request, bound_origin=None):
    """The demo role is not authentication. Never accept a forwarded peer or another app origin."""
    headers = request.headers
    origin = str(request.base_url).rstrip('/')
    if (not request.client or request.client.host not in ('127.0.0.1', '::1')
            or len(headers.getlist('host')) != 1
            or not re.fullmatch(r'(localhost|127\.0\.0\.1|\[::1\])(:[0-9]{1,5})?', headers['host'], re.I)
            or any(k.startswith('x-forwarded') or k in ('forwarded', 'x-real-ip', 'via',
                   'x-original-host', 'cf-connecting-ip', 'x-mcp-schema-subject', 'x-mcp-docs-space') for k in headers)
            or request.method != 'GET' and headers.get('origin') != origin
            or bound_origin is not None and origin != bound_origin
            or getattr(request.app.state, 'mcp_session', None) is not None
            or getattr(request.state, 'mcp_schema_subject', None) is not None
            or getattr(request.state, 'mcp_docs_space', None) is not None
            or 'MCP_SCHEMA_CONFIG' in os.environ):
        raise InvalidSchema(403, 'Chỉ kết nối trực tiếp từ trang chat cùng nguồn trên máy cục bộ.')
    return origin


def default_persona(request, username):
    with _LOCK:
        current = _CONNECTIONS.get(request.cookies.get(_COOKIE))
    if current and (current['kind'] == 'live' or (clickhouse_demo() and (
            current['kind'] != 'school' or current['catalog']['dialect'] != 'clickhouse'))):
        raise InvalidSchema(409, 'Cần gửi mã kết nối hiện tại hoặc ngắt kết nối trước.')
    persona, subject, _ = _principal(request, username, missing_status=404)
    if subject is not None:
        raise InvalidSchema(403, 'Cần chọn kết nối đã được cấp quyền.')
    return persona


def document_scope(connection, persona, reader):
    """Use only a verified data binding. A browser cannot select a folder or subject."""
    if connection is None or connection['kind'] == 'school':
        return ('school', persona.username)
    if connection['kind'] != 'data' or reader is None:
        return None
    if reader.is_demo:
        if connection['subject'] is None and 'MCP_SCHEMA_CONFIG' not in os.environ:
            return ('retail', persona.username)
    elif connection['docs_space'] and connection['subject'] and 'MCP_SCHEMA_CONFIG' in os.environ:
        return (connection['docs_space'], connection['subject'])
    return None


def _reader(catalog, persona, subject):
    from backend.mcp_middleware.schema_reader import get_reader
    try:
        return get_reader(catalog, persona, authenticated_subject=subject)
    except Exception:
        raise InvalidSchema(503, 'Không xác minh được quyền đọc nguồn dữ liệu. Hãy kết nối lại.') from None


def _connection_info(connection, reader):
    kind = connection['kind']
    catalog = reader.catalog if reader else connection['catalog']
    tables = catalog['tables']
    if kind == 'school':
        label = 'Dữ liệu trường học · MCP'
        questions = ['Lược đồ có những bảng nào?', 'Có bao nhiêu học sinh theo từng khối?']
    elif reader:
        label, questions = reader.label, reader.questions
    else:
        label = 'Chỉ có cấu trúc bảng'
        questions = ['Lược đồ có những bảng nào?', 'Các bảng liên kết với nhau như thế nào?']
    result = dict(schema_id=connection['schema_id'], kind=kind, persona=connection['persona'],
                  connected=kind != 'metadata', source_label=label, questions=questions,
                  dialect=catalog['dialect'], table_count=len(tables),
                  column_count=sum(len(t['columns']) for t in tables),
                  fk_count=sum(len(t.get('foreign_keys', [])) for t in tables))
    if kind == 'live':
        result.update(tables=tables, revision=reader.binding_id)
    return result


def _connect(request, data):
    # An empty upload must never select school data.
    if not data.sql.removeprefix('\ufeff').strip():
        raise HTTPException(422, 'Cần DDL chứa CREATE TABLE để bắt đầu chat.')
    inspection = _inspection(data)
    if inspection['needs_dialect']:
        raise HTTPException(422, inspection['reason'])
    persona, subject, space = _principal(request, data.persona)
    catalog = {k: inspection[k] for k in ('dialect', 'tables')}
    # Parsing discards statements and default values. Only the shipped sample may opt into school data.
    if clickhouse_demo():
        school = data.sql.removeprefix('\ufeff').replace('\r\n', '\n').strip() == sample()['sql'].strip()
    else:
        school = catalog == _sample_catalog()
    if subject is not None and (school or 'MCP_SCHEMA_CONFIG' not in os.environ):
        raise InvalidSchema(403, 'Cần kết nối nguồn dữ liệu doanh nghiệp được cấp quyền.')
    catalog['candidates'] = inspection['candidates']
    reader = None if school or clickhouse_demo() else _reader(catalog, persona, subject)
    connection = dict(schema_id=secrets.token_urlsafe(24), persona=persona.username, subject=subject, docs_space=space,
                      kind='school' if school else 'data' if reader else 'metadata', catalog=catalog,
                      binding_id=reader.binding_id if reader else None,
                      school_session=secrets.token_urlsafe(24) if school else None)
    summary = _connection_info(connection, reader)
    with _LOCK:
        _CONNECTIONS[request.state.schema_owner] = connection
    return summary


def _binding(request, schema_id, username):
    owner = _owner(request)
    persona, subject, space = _principal(request, username)
    with _LOCK:
        connection = _CONNECTIONS.get(owner)
    if not connection or connection['schema_id'] != schema_id:
        raise InvalidSchema(404, 'Kết nối lược đồ đã được thay thế hoặc hết hạn. Hãy kết nối lại.')
    if connection['persona'] != username or connection['subject'] != subject or connection['docs_space'] != space:
        raise InvalidSchema(403, 'Danh tính hoặc vai trò đã thay đổi. Hãy kết nối lại.')
    return owner, connection, persona


def _live_reader(source):
    from backend.mcp_middleware.live_query import LiveReader
    try:
        return LiveReader(source)
    except Exception:
        raise HTTPException(503, 'Không đọc được cấu trúc hiện tại. Kiểm tra kết nối và quyền đọc bảng.') from None


def get_schema(request, schema_id, username):
    """Resolve the current grant at the beginning of a question and again before publication."""
    owner, connection, persona = _binding(request, schema_id, username)
    if clickhouse_demo():
        kind = connection['kind']
        if kind == 'live':
            allowed = connection['source'].dialect == 'clickhouse'
        else:
            allowed = kind in ('school', 'metadata') and connection['catalog']['dialect'] == 'clickhouse'
        if not allowed:
            raise InvalidSchema(409, 'Nguồn không còn được hỗ trợ. Hãy kết nối lại với ClickHouse.')
    reader = None
    if connection['kind'] == 'live':
        reader = _live_reader(connection['source'])
    elif connection['kind'] == 'data':
        reader = _reader(connection['catalog'], persona, connection['subject'])
        if not reader or reader.binding_id != connection['binding_id']:
            raise InvalidSchema(409, 'Nguồn dữ liệu hoặc quyền đọc đã thay đổi. Hãy kết nối lại.')
    # A reader may perform I/O. Check again without ever holding the cache lock across I/O.
    with _LOCK:
        if _CONNECTIONS.get(owner) is not connection:
            raise InvalidSchema(409, 'Kết nối lược đồ đã thay đổi. Hãy kết nối lại.')
    return connection, persona, reader


@router.get('/demo', include_in_schema=not clickhouse_demo())
def demo():
    if clickhouse_demo():
        raise HTTPException(404)
    from backend.mcp_middleware.schema_reader import demo_schema
    return demo_schema()


@router.post('/connect')
async def connect(request: Request):
    return await run_in_threadpool(_connect, request, await _read(request, _Connect))


def _connect_database(request, data, origin):
    if clickhouse_demo() and data.dialect != 'clickhouse':
        raise HTTPException(422, _CLICKHOUSE_ONLY)
    from backend.mcp_middleware.live_connection import connect_source, demo_source
    persona, subject, space = _principal(request, data.persona)
    previous_owner = request.state.schema_owner
    with _LOCK:
        previous = _CONNECTIONS.get(previous_owner)
    spec = data.model_dump(exclude={'persona', 'password'}, exclude_none=True)
    if data.password is not None:
        spec['password'] = data.password.get_secret_value()
    try:
        if data.dialect == 'demo':
            if len(spec) != 1:
                raise ValueError
            source = demo_source()
        else:
            source = connect_source(spec)
    except ValueError:
        raise HTTPException(422, 'Thông tin không hợp lệ. Kiểm tra tên nguồn, máy chủ và cổng được phép.') from None
    except Exception:
        raise HTTPException(503, 'Không mở được nguồn dữ liệu. Kiểm tra kết nối và quyền đọc.') from None
    reader = _live_reader(source)
    connection = dict(schema_id=secrets.token_urlsafe(24), persona=persona.username, kind='live',
                      subject=subject, docs_space=space, source=source, origin=origin)
    summary = _connection_info(connection, reader)
    # Rotate the owner token as well as the public id when taking custody of credentials.
    owner = secrets.token_urlsafe(24)
    with _LOCK:
        if _CONNECTIONS.get(previous_owner) is not previous:
            raise InvalidSchema(409, 'Kết nối đã thay đổi trong khi mở nguồn. Hãy tải lại.')
        _CONNECTIONS.pop(previous_owner, None)
        _CONNECTIONS[owner] = connection
    return owner, summary


@router.post('/database')
async def database(request: Request, response: Response):
    origin = _operator(request)
    if request.query_params:
        raise HTTPException(422, 'Chỉ nhận thông tin kết nối qua nội dung JSON.')
    data = await _read(request, _Database)
    owner, summary = await run_in_threadpool(_connect_database, request, data, origin)
    _set_cookie(request, response, owner)
    return summary


@router.post('/disconnect')
async def disconnect(request: Request, response: Response):
    if request.query_params:
        raise HTTPException(422, 'Chỉ nhận thông tin kết nối qua nội dung JSON.')
    data = await _read(request, _Binding)
    # Revocation must work even after a server outage or a database grant change.
    owner, connection, _ = _binding(request, data.schema_id, data.persona)
    with _LOCK:
        if _CONNECTIONS.get(owner) is not connection:
            raise InvalidSchema(409, 'Kết nối đã thay đổi. Hãy tải lại.')
        del _CONNECTIONS[owner]
    response.delete_cookie(_COOKIE, path='/api', httponly=True, samesite='strict', secure=request.url.scheme == 'https')
    return {'schema_id': None}

@router.get('/connection')
def connection_status(request: Request):
    params = request.query_params
    if params:
        try:
            if len(params.multi_items()) != len(params):
                raise ValueError
            binding = _Binding.model_validate(dict(params))
        except ValueError:
            raise HTTPException(422, 'Kiểm tra mã kết nối và vai trò.') from None
        current, _, reader = get_schema(request, binding.schema_id, binding.persona)
        return _connection_info(current, reader)
    with _LOCK:
        connection = _CONNECTIONS.get(request.state.schema_owner)
    if connection:
        try:
            current, _, reader = get_schema(request, connection['schema_id'], connection['persona'])
            return _connection_info(current, reader)
        except InvalidSchema:
            if connection['kind'] == 'live' or clickhouse_demo():
                raise
    return {'schema_id': None}
