"""One chat entry point for school, authorized data readers and DDL-only sessions."""
from __future__ import annotations

import json
import re
from contextlib import nullcontext
from time import perf_counter

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool

from backend.feedback import remember
from backend import live_schema
from backend.chat_host import application
from backend.config import DEFAULT_LLM_MODEL
from backend.mcp_middleware.schema_session import SchemaSession
from backend.mcp_middleware.auth_header import bind_execution_scope, check_current, school_scope, MiddlewareError

_ERROR = 'Không thể xử lý câu hỏi. Kiểm tra nguồn dữ liệu và mô hình rồi thử lại.'
# A browser-supplied key must never go to an arbitrary host or a process-level override.
_HOSTS = {
    'kingofapi': ('https://api.kingofapi.store', 'https://kingofapi.store'),
    'openai': ('https://api.openai.com',),
    'anthropic': ('https://api.anthropic.com', 'https://api.kingofapi.store'),
    'gemini': ('https://generativelanguage.googleapis.com',),
}


def _model(req):
    if not req.llm_api_key:
        return None
    key = req.llm_api_key.strip()
    if not re.fullmatch(r'[!-~]{1,4096}', key):
        raise HTTPException(422, 'Kiểm tra API key.')
    hosts = _HOSTS.get(req.llm_provider)
    name = req.llm_model or ('gpt-4o-mini' if req.llm_provider == 'openai' else DEFAULT_LLM_MODEL)
    if not hosts or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,119}', name):
        raise HTTPException(422, 'Kiểm tra nhà cung cấp và tên mô hình.')
    base = (req.llm_base_url.strip() or hosts[0]).rstrip('/').removesuffix('/v1')
    if base not in hosts or (key.startswith('sk-ant-') and base != 'https://api.anthropic.com'):
        raise HTTPException(422, 'Địa chỉ API không phù hợp với nhà cung cấp hoặc API key.')
    return dict(provider=req.llm_provider, model=name, api_key=key, base_url=base + '/v1')


def _has_key(data, model):
    if not model:
        return False
    return json.dumps(model['api_key'])[1:-1] in json.dumps(data, ensure_ascii=False, default=str)


async def _recheck(snapshot, reader):
    connection, _, latest = await run_in_threadpool(live_schema.get_schema, *snapshot)
    if connection['kind'] == 'live' and latest.binding_id != reader.binding_id:
        raise HTTPException(409, 'Cấu trúc hoặc quyền đã thay đổi trong lúc xử lý. Hãy hỏi lại.')


class _LiveSession(SchemaSession):
    """Recheck a live grant before a tool result can leave the server for a provider."""

    def __init__(self, snapshot, reader):
        super().__init__(reader.catalog, reader=reader)
        self.snapshot = snapshot

    async def call_tool(self, name, arguments=None):
        live_schema._binding(*self.snapshot)
        result = await super().call_tool(name, arguments)
        await _recheck(self.snapshot, self._reader)
        return result


async def _answer(request, req, connection, persona, reader, model, school_chat, emit, activity):
    if model is None:
        from backend.local_chat import local_reply
        return await local_reply(request, req, persona, connection, reader, activity=activity)
    if connection is None or connection['kind'] == 'school':
        # Bound school sessions never share history with a browser-selected session ID.
        session = connection['school_session'] if connection else req.session_id or f'sk_demo_session_{persona.username}'
        return await school_chat(app=request.app, persona=persona, session_id=session, message=req.message,
                                 llm_config=model, debug_inspector=not connection and req.debug_inspector,
                                 emit=emit, activity=activity)
    catalog = reader.catalog if reader else connection['catalog']
    scope = live_schema.document_scope(connection, persona, reader)
    tools = dict(space=scope[0], subject=scope[1]) if scope else {}
    if connection['kind'] == 'live':
        session = await run_in_threadpool(_LiveSession, (request, req.schema_id, req.persona), reader)
    else:
        session = await run_in_threadpool(SchemaSession, catalog, reader=reader, **tools)
    context = await run_in_threadpool(session.context, req.message)
    return await application.ask_application(client=session, message=req.message, model=model,
                                             context=context, emit=None, activity=activity)


async def dispatch_chat(request, req, school_chat, emit=None):
    start = perf_counter()
    if not req.message.strip():
        raise HTTPException(422, 'Nhập câu hỏi.')
    live_schema._owner(request)
    snapshot = (request, req.schema_id, req.persona)
    if req.schema_id:
        connection, persona, reader = await run_in_threadpool(live_schema.get_schema, *snapshot)
    else:
        connection, persona, reader = None, live_schema.default_persona(request, req.persona), None
    model = _model(req)
    school = connection is None or connection['kind'] == 'school'
    try:
        grant = await run_in_threadpool(school_scope, persona) if school else None
    except MiddlewareError as exc:
        raise HTTPException(exc.http_status, exc.message) from None

    # Debug packets contain tool rows. Hold them until the same final check as the answer.
    packets = []
    # Bound sessions may stream public actions only. All other output stays behind the recheck.
    activity = application.PublicProgress(emit, model['api_key'] if model else '')

    async def progress(event, data):
        if event == 'wire_log' and req.debug_inspector and not _has_key(data, model):
            packets.append(data)
        elif event == 'thinking_step':
            await activity(event, data)

    try:
        with bind_execution_scope(grant) if grant else nullcontext():
            result = await _answer(request, req, connection, persona, reader, model, school_chat,
                                   progress if emit and connection is None else None, activity)
    except MiddlewareError as exc:
        raise HTTPException(exc.http_status, exc.message) from None
    except Exception:
        # Provider failures may contain SQL, authentication headers or the original request.
        raise HTTPException(502, _ERROR) from None
    finally:
        if connection:
            await _recheck(snapshot, reader)
        else:
            live_schema.default_persona(request, req.persona)
        if grant:
            try:
                await run_in_threadpool(check_current, grant)
            except MiddlewareError as exc:
                raise HTTPException(exc.http_status, exc.message) from None
    try:
        tables = result.get('tables', [])
        answer = result['answer']
        if not isinstance(answer, str) or not answer.strip() or answer.lstrip().startswith('❌'):
            raise ValueError
        public_session = req.session_id if connection else req.session_id or result.get('session_id', '')
        payload = dict(persona=persona.username, session_id=public_session,
                       trace_id=result.get('trace_id'), llm_provider=result.get('llm_provider', req.llm_provider),
                       llm_model=result.get('llm_model', req.llm_model), answer=answer, tables=tables,
                       primary_table=tables[0] if tables else None, result_ids=result.get('result_ids', []),
                       tools_used=result.get('tools_used', []), sources=result.get('sources', []),
                       choices=result.get('choices', []), source_line=result.get('source_line'),
                       usage=result['usage'], total_duration_ms=round((perf_counter() - start) * 1000, 2))
        if connection:
            payload['schema_id'] = req.schema_id
            if connection['kind'] == 'live':
                payload['revision'] = reader.binding_id
        if _has_key(payload, model):
            raise ValueError
    except Exception:
        raise HTTPException(502, _ERROR) from None
    # Only school answers can be reported. Other sources have no one here to review them.
    if connection is None:
        payload['history_key'] = grant.scope_fingerprint
        payload['answer_id'] = remember(persona.username, req.message.strip(), result)
    if emit:
        for packet in packets:
            await emit('wire_log', packet)
        await emit('thinking_done', {'total_ms': payload['total_duration_ms'],
                                     'failed': bool(payload['usage'].get('finish_failed'))})
        if tables:
            await emit('table_ready', {'tables': tables})
        await emit('answer_delta', {'delta': answer})
        await emit('done', payload)
    return payload
