"""Scoped document status and a loopback-only editor for the shared demo files."""
from __future__ import annotations

import os
import re

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from backend import live_schema
from backend.company_docs import documents
from backend.config import mint_app_jwt
from backend.school_accounts import accounts
from backend.mcp_middleware.auth_header import MiddlewareError, authenticate_and_load_scope
from backend.mcp_middleware.registry import authorized_tables, has_school_context

_MAX_TEXT = 256 * 1024


class _Scope(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    persona: str = Field(min_length=1, max_length=128)
    schema_id: str | None = Field(None, pattern=r'^[A-Za-z0-9_-]{32}$')


class _Read(_Scope):
    name: str = Field(min_length=1, max_length=128)


class _Save(_Read):
    text: str = Field(min_length=1, max_length=_MAX_TEXT)
    version: str | None = Field(None, min_length=1, max_length=128)


def _same_origin(request: Request, response: Response):
    live_schema._owner(request)
    response.headers['Cache-Control'] = 'no-store'


router = APIRouter(prefix='/api/documents', dependencies=[Depends(_same_origin)])


def _editable(request, scope):
    # A demo persona is selectable, not authentication. Only the local operator can edit it.
    account = accounts().get(scope[1]) if scope[0] in ('school', 'retail') else None
    return bool(account and account.role_code == 'GROUP_DIRECTOR'
                and 'MCP_DOCS_DIR' not in os.environ and 'MCP_SCHEMA_CONFIG' not in os.environ
                and request.client and request.client.host in ('127.0.0.1', '::1')
                and re.fullmatch(r'(localhost|127\.0\.0\.1|\[::1\])(:[0-9]{1,5})?', request.headers.get('host', ''), re.I)
                and not any(key in request.headers for key in ('forwarded', 'x-forwarded-for', 'x-forwarded-host')))


def _scope(request, data):
    if data.schema_id:
        binding = live_schema.get_schema(request, data.schema_id, data.persona)
    else:
        binding = None, live_schema.default_persona(request, data.persona), None
    scope = live_schema.document_scope(*binding)
    if scope and scope[0] == 'school':
        persona = binding[1]
        tenants = ','.join(str(school) for school, _ in persona.memberships)
        try:
            grant = authenticate_and_load_scope('Bearer ' + mint_app_jwt(persona), tenants)
        except MiddlewareError:
            raise HTTPException(403, 'Không có quyền truy cập tài liệu trường học.') from None
        except Exception:
            raise HTTPException(503, 'Không xác minh được quyền đọc tài liệu.') from None
        if grant.username != persona.username or not has_school_context(authorized_tables(grant)):
            raise HTTPException(403, 'Không có quyền truy cập tài liệu trường học.')
    if scope is None:
        raise HTTPException(403, 'Nguồn đã chọn không có kho tài liệu được cấp quyền.')
    return scope


def _query(request, model):
    params = request.query_params
    if len(params.multi_items()) != len(params):
        raise HTTPException(422, 'Tham số tài liệu bị trùng.')
    try:
        return model.model_validate(dict(params))
    except ValidationError:
        raise HTTPException(422, 'Kiểm tra vai trò, nguồn dữ liệu và tên tài liệu.') from None


def _execute(request, data):
    scope = _scope(request, data)
    editable = _editable(request, scope)
    try:
        if isinstance(data, _Save):
            if not editable or not request.headers.get('origin'):
                raise HTTPException(403, 'Chỉ quản trị viên bản mẫu trên máy cục bộ được cập nhật tài liệu.')
            result = documents.save(*scope, data.name, data.text, version=data.version)
        elif isinstance(data, _Read):
            result = documents.read(*scope, data.name)
            result = {**result, 'name': result['source']}
        else:
            status = documents.status(*scope)
            editable = editable and status['editable']
            files = [{**f, 'readable': f['editable'], 'editable': editable and f['editable']}
                     for f in status['files']]
            result = {**status, 'space': scope[0], 'editable': editable, 'files': files}
    except FileExistsError:
        raise HTTPException(409, 'Tài liệu đã thay đổi. Hãy tải lại trước khi lưu.') from None
    except FileNotFoundError:
        raise HTTPException(404, 'Không tìm thấy tài liệu trong phạm vi đã chọn.') from None
    except ValueError:
        raise HTTPException(422, 'Kiểm tra tệp .md hoặc .txt, nội dung UTF-8 và kích thước tối đa 256 KiB.') from None
    except OSError:
        raise HTTPException(503, 'Không thể truy cập kho tài liệu. Hãy thử lại.') from None
    if scope != _scope(request, data):
        raise HTTPException(409, 'Phạm vi tài liệu đã thay đổi. Hãy tải lại.')
    return result


@router.get('')
def status(request: Request):
    return _execute(request, _query(request, _Scope))


@router.get('/read')
def read(request: Request):
    return _execute(request, _query(request, _Read))


@router.post('/save')
async def save(request: Request):
    if request.headers.get('content-type', '').split(';')[0].strip().lower() != 'application/json':
        raise HTTPException(415, 'Cần gửi JSON.')
    body = bytearray()
    async for chunk in request.stream():
        # Allow escaped Unicode in JSON while bounding memory before decoding the text.
        if len(body) + len(chunk) > 6 * _MAX_TEXT + 8192:
            raise HTTPException(413, 'Yêu cầu quá lớn.')
        body.extend(chunk)
    try:
        data = _Save.model_validate_json(body)
    except ValidationError:
        raise HTTPException(422, 'Thông tin tài liệu không hợp lệ.') from None
    if request.query_params or ('schema_id' in data.model_fields_set and data.schema_id is None):
        raise HTTPException(422, 'Kiểm tra nguồn tài liệu đã chọn.')
    if len(data.text.encode()) > _MAX_TEXT:
        raise HTTPException(413, 'Tài liệu tối đa 256 KiB UTF-8.')
    return await run_in_threadpool(_execute, request, data)
