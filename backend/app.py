"""
Main FastAPI Application — Hệ thống Giáo dục Liên cấp Sao Khuê (Sao Khuê Edu Group)
All-in-ClickHouse v5 Interactive Production Architecture Demo.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from contextlib import asynccontextmanager
import hmac
import re
import secrets
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Request, Query
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

from backend.analytics_engine import AI_CORE_TABLES, AI_MCP_VIEWS, engine
from backend.chat_host.llm_agent import (
    SYSTEM_PROMPT_PREFIX,
    call_mcp_over_http,
    clear_session,
    handle_chat_request,
    invalidate_session_tool_cache,
)
from backend.chat_host.packet_store import packet_store
from backend.config import (
    BASE_DIR,
    DEFAULT_LLM_MODEL,
    DEFAULT_LLM_PROVIDER,
    SCHOOL_SESSION, JWT_SECRET,
    KINGOFAPI_DEFAULT_BASE_URL,
    KINGOFAPI_DEFAULT_MODEL,
    KINGOFAPI_VN_BASE_URL,
    clickhouse_demo,
    mint_app_jwt,
)
from backend.feedback import router as feedback_router
from backend.permission_debug import router as permission_debug_router
from backend.school_accounts import accounts
from backend import live_schema
from backend.data_explorer import (
    inspect_ai_mcp_for_persona,
    inspect_postgres_table,
    invalidate_pg_cache,
    list_postgres_tables_meta,
    run_automated_security_suite,
)
from backend.live_schema import InvalidSchema, router as live_schema_router
from backend.mcp_middleware.auth_header import invalidate_scope_cache, MiddlewareError, school_scope
from backend.mcp_middleware.executor import get_cache_stats
from backend.mcp_middleware.registry import BUSINESS_DEFINITIONS, REGISTRY_VERSION, VIRTUAL_TABLES
from backend.mcp_middleware.server import MCP_TOOLS_SPEC, router as mcp_router
from backend.schema_chat import dispatch_chat
from backend.company_docs import documents
from backend.document_routes import router as document_router
from backend.sync_worker import load_last_sync_trace, run_one_way_sync

WEB_DIR = BASE_DIR / "web"
SIMULATION_DIR = BASE_DIR / "docs"
# Publish only assets used by the interactive lessons. Other docs remain private.
SIMULATION_ASSETS = frozenset({
    "luong-truy-van.html", "kientrucdongian.html", "quyen-mcp.html",
    "core-architecture.css", "core-architecture.js",
    "core-permissions.css", "core-permissions.js",
    "luong-truy-van/ban-hang-sqlite.html",
    "luong-truy-van/core.css", "luong-truy-van/trang.css",
    "luong-truy-van/du-lieu.js", "luong-truy-van/noi-dung.js",
    "luong-truy-van/so-do.js", "luong-truy-van/loi-dan.js",
    "luong-truy-van/bai-hoc.js", "luong-truy-van/trang.js",
    "luong-truy-van/kich-ban.js", "luong-truy-van/so-do-core.js",
    "luong-truy-van/core.js",
})


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if getattr(_app.state, 'mcp_session', None) is not None:
        yield
        return
    engine.ensure_initialized()
    # IAM is required before school traffic. Full academic ETL remains an explicit action.
    engine.authorization_version()
    if not clickhouse_demo() and engine.is_populated():
        cached_trace = load_last_sync_trace()
        if cached_trace:
            engine.last_sync_at = cached_trace.get("sync_timestamp")
            engine.last_sync_summary = cached_trace
    await documents.start()
    try:
        yield
    finally:
        await documents.stop()


app = FastAPI(
    title="Sao Khuê Edu Group — All-in-ClickHouse v5 MCP Policy & Hierarchical RAG Demo",
    version="5.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(mcp_router)
app.include_router(live_schema_router)
app.include_router(document_router)
app.include_router(feedback_router)
app.include_router(permission_debug_router)


@app.middleware('http')
async def demo_session(request: Request, call_next):
    # Reject requests to the entire source and sync namespaces before selecting a session.
    if clickhouse_demo() and (request.url.path + '/').startswith(('/api/explorer/postgres/', '/api/sync/')):
        return JSONResponse({'detail': 'Not Found'}, 404)
    # External SDK sessions and /mcp have their own authentication path.
    if (not request.url.path.startswith('/api/') or getattr(request.app.state, 'mcp_session', None) is not None
            or getattr(request.state, 'mcp_schema_subject', None) is not None):
        return await call_next(request)
    if os.getenv('MCP_SCHOOL_DEMO') != '1':
        return JSONResponse({'detail': 'Chức năng chọn tài khoản cục bộ đã tắt.'}, 403)
    headers = request.headers
    if (not request.client or request.client.host not in ('127.0.0.1', '::1')
            or len(headers.getlist('host')) != 1
            or not re.fullmatch(r'(localhost|127\.0\.0\.1|\[::1\])(:[0-9]{1,5})?', headers['host'], re.I)
            or len(headers.getlist('origin')) > 1
            or headers.get('origin') not in (None, str(request.base_url).rstrip('/'))
            or headers.get('sec-fetch-site') not in (None, 'same-origin', 'none')
            or any(k.startswith('x-forwarded') or k in ('forwarded', 'x-real-ip', 'via', 'x-original-host',
                      'cf-connecting-ip', 'x-mcp-schema-subject', 'x-mcp-docs-space') for k in headers)):
        return JSONResponse({'detail': 'Chỉ dùng tài khoản thử nghiệm trên máy cục bộ.'}, 403)

    def sign(sid):
        return hmac.digest(JWT_SECRET.encode(), b'school-session:' + sid.encode(), 'sha256').hex()

    sid, _, signature = request.cookies.get('school_session', '').partition('.')
    issue = (not re.fullmatch(r'[\w-]{32}', sid, re.ASCII) or not signature.isascii()
             or not hmac.compare_digest(sign(sid), signature))
    if issue:
        sid = secrets.token_urlsafe(24)
    token = SCHOOL_SESSION.set(sid)
    try:
        response = await call_next(request)
        if issue:
            response.set_cookie('school_session', f'{sid}.{sign(sid)}', path='/api', httponly=True,
                                samesite='strict', secure=request.url.scheme == 'https')
        response.headers['Cache-Control'] = 'no-store'
        return response
    finally:
        SCHOOL_SESSION.reset(token)


@app.exception_handler(MiddlewareError)
async def authorization_error(request, exc):
    return JSONResponse({'detail': exc.message}, exc.http_status)


class ChatRequest(BaseModel):
    persona: str = Field(default="", max_length=128)
    session_id: str = Field(default="")
    message: str
    llm_provider: str = Field(default=DEFAULT_LLM_PROVIDER)
    llm_api_key: str = Field(default="")
    llm_model: str = Field(default="")
    llm_base_url: str = Field(default="")
    debug_inspector: bool = Field(default=True)
    schema_id: str | None = Field(default=None, strict=True, pattern=r'^[A-Za-z0-9_-]{32}$')

    @model_validator(mode='before')
    @classmethod
    def validate_binding(cls, data):
        # A stale tab must never turn an invalid binding into default school access.
        if isinstance(data, dict) and ({'analysis_id', 'review_revision'} & data.keys()
                                      or 'schema_id' in data and data['schema_id'] is None):
            raise ValueError('Phiên đã chọn không hợp lệ.')
        return data


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    # The default validation response can echo the entire chat payload, including the API key.
    if request.url.path in ('/api/chat', '/api/chat/stream'):
        return JSONResponse({'detail': 'Yêu cầu chat không hợp lệ. Kiểm tra câu hỏi và phiên đã chọn.'}, 422)
    return await request_validation_exception_handler(request, exc)


class LabMcpRequest(BaseModel):
    persona: str = Field(min_length=1, max_length=128)
    tool_name: str = Field(default="query_data")
    arguments: dict[str, Any] = Field(default_factory=dict)
    override_tenant: str | int | None = Field(default=None)
    tamper_jwt: bool = Field(default=False)
    debug_inspector: bool = Field(default=True)


@app.get("/api/bootstrap")
async def api_bootstrap() -> dict[str, Any]:
    personas_out = [p.display() for p in accounts().values()]
    return {
        "app_name": "AI Học vụ Liên cấp — V1 Demo (KingOfAPI + MCP + ClickHouse)",
        "registry_version": REGISTRY_VERSION,
        "business_definitions": BUSINESS_DEFINITIONS,
        "virtual_tables_meta": {
            k: {
                "view": v["clickhouse_view"],
                "domains": v["domains"],
                "description": v["description"],
                "col_count": len(v["columns"]),
                "columns": list(v["columns"].keys()),
            }
            for k, v in VIRTUAL_TABLES.items()
        },
        "system_prompt_prefix_preview": SYSTEM_PROMPT_PREFIX[:900] + "\n...",
        "engine": engine.get_engine_info(),
        "cache": get_cache_stats(),
        "default_llm": {
            "provider": DEFAULT_LLM_PROVIDER,
            "model": DEFAULT_LLM_MODEL,
            "kingofapi_default_base_url": KINGOFAPI_DEFAULT_BASE_URL,
            "kingofapi_vn_base_url": KINGOFAPI_VN_BASE_URL,
            "kingofapi_default_model": KINGOFAPI_DEFAULT_MODEL,
        },
        "personas": personas_out,
        "ai_core_tables": AI_CORE_TABLES,
        "ai_mcp_views": AI_MCP_VIEWS,
        "mcp_tools_spec": MCP_TOOLS_SPEC,
        "sync_trace_available": not clickhouse_demo() and load_last_sync_trace() is not None,
    }


@app.get('/api/school-session')
def school_session(request: Request, persona: str):
    account = live_schema.default_persona(request, persona)
    scope = school_scope(account)
    return {**account.display(), 'history_key': scope.scope_fingerprint}


async def _dispatch_chat(request: Request, req: ChatRequest, emit=None):
    session = getattr(request.app.state, 'mcp_session', None)
    if session is not None:
        if req.schema_id is not None:
            raise InvalidSchema(403, 'Phiên MCP ngoài không sử dụng được kết nối lược đồ này.')
        from backend.chat_host.application import ask_application
        # Only backend code binds the principal, client, model and allowed actions.
        async with session(request) as options:
            return await ask_application(message=req.message, emit=emit, **options)
    return await dispatch_chat(request, req, handle_chat_request, emit)


@app.post("/api/chat")
async def api_chat(req: ChatRequest, request: Request) -> dict[str, Any]:
    return await _dispatch_chat(request, req)


@app.post("/api/chat/stream")
async def api_chat_stream(req: ChatRequest, request: Request) -> StreamingResponse:
    if getattr(request.app.state, 'mcp_session', None) is None and req.persona not in accounts():
        raise HTTPException(status_code=404, detail='Unknown persona')
    queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

    async def emit(event_name: str, data: dict[str, Any]) -> None:
        if event_name == 'wire_log' and not req.debug_inspector:
            return
        if event_name == 'done':
            # Selected rows have already been delivered via table_ready, including on cache hits.
            data = {k: v for k, v in data.items() if k not in ('steps', 'tables', 'primary_table')}
        await queue.put((event_name, data))

    async def runner() -> None:
        try:
            await _dispatch_chat(request, req, emit)
        except Exception as exc:
            status = exc.status_code if isinstance(exc, HTTPException) else 500
            message = exc.detail if isinstance(exc, HTTPException) else 'Không thể xử lý câu hỏi.'
            await emit('error', {'status': status, 'message': message,
                                 'invalid_schema': isinstance(exc, InvalidSchema)})
        finally:
            await queue.put(None)

    task = asyncio.create_task(runner())

    async def event_generator():
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                ev_name, ev_data = item
                payload_str = json.dumps(ev_data, ensure_ascii=False, default=str)
                yield f"event: {ev_name}\ndata: {payload_str}\n\n"
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.delete("/api/chat/{session_id}")
async def api_clear_chat(session_id: str) -> dict[str, Any]:
    clear_session(session_id)
    return {"cleared": True, "session_id": session_id}


postgres_router = APIRouter()


@postgres_router.get("/api/sync/trace")
async def api_get_sync_trace() -> dict[str, Any]:
    trace = engine.last_sync_summary or load_last_sync_trace()
    if not trace:
        raise HTTPException(404, "Chưa có lần đồng bộ nào.")
    return trace


@postgres_router.post("/api/sync/run")
async def api_run_sync() -> dict[str, Any]:
    trace_id = packet_store.start_trace(
        source="sync_worker_v5",
        username="etl_1way_saokhue",
        role_code="ETL_OWNER",
        summary="Đồng bộ 1 chiều: Aiven PostgreSQL (29 bảng Sao Khuê Edu) → ClickHouse 25.8 (`EXCHANGE TABLES`)",
    )
    t0 = time.perf_counter()
    engine.authorization_version(force=True)
    trace = run_one_way_sync(engine)
    invalidate_scope_cache()
    invalidate_session_tool_cache()
    invalidate_pg_cache()

    packet_store.add_packet(
        trace_id=trace_id,
        direction="Aiven PostgreSQL OLTP → 1-Way ETL Gate",
        layer="T3_OLAP",
        protocol="PostgreSQL SSL (Read-Only)",
        endpoint="defaultdb (29 Sao Khuê Edu tables)",
        status="OK",
        duration_ms=trace["pg_extract_ms"],
        payload={
            "source_counts": trace["source_postgres_counts"],
            "dropped_pii_columns": trace["dropped_pii_columns"],
            "filtered_out_records": trace["filtered_out_records"],
        },
        summary=f"Đọc {trace['source_postgres_total_rows']} dòng từ 29 bảng Postgres | Cắt 10 cột PII | Chuẩn hóa Khối & Tag gỡ trùng",
    )
    packet_store.add_packet(
        trace_id=trace_id,
        direction="1-Way ETL Worker → ClickHouse 25.8 (`ai_owner`)",
        layer="T3_OLAP",
        protocol=trace["engine_mode"],
        endpoint="EXCHANGE TABLES ai_core.* (11 bảng + HNSW Vector 64D)",
        status="OK",
        duration_ms=trace["olap_swap_ms"],
        payload={
            "target_counts": trace["target_ai_core_counts"],
            "swap_steps": trace["swap_steps"],
        },
        summary=f"Tráo nguyên tử {trace['target_ai_core_total_rows']} dòng vào ClickHouse 25.8 ({round((time.perf_counter() - t0) * 1000, 1)}ms)",
    )
    return {**trace, "trace_id": trace_id}


@postgres_router.get("/api/sync/trace/download")
async def api_download_sync_trace() -> Response:
    trace = engine.last_sync_summary or load_last_sync_trace() or {}
    raw = json.dumps(trace, ensure_ascii=False, indent=2)
    return Response(
        content=raw.encode("utf-8"),
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="saokhue_1way_sync_trace_v5.json"'},
    )


@postgres_router.get("/api/explorer/postgres/tables")
async def api_pg_tables() -> dict[str, Any]:
    return {"tables": list_postgres_tables_meta()}


@postgres_router.get("/api/explorer/postgres/{table_name}")
async def api_pg_table_rows(
    table_name: str,
    limit: int = Query(default=80, ge=1, le=300),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    try:
        return inspect_postgres_table(table_name, limit=limit, offset=offset)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


if not clickhouse_demo():
    app.include_router(postgres_router)


@app.get("/api/explorer/ai-core/tables")
async def api_core_tables() -> dict[str, Any]:
    return {"engine": engine.get_engine_info(), "tables": engine.list_ai_core_counts()}


@app.get("/api/explorer/ai-core/{table_name}")
async def api_core_table_rows(
    table_name: str,
    limit: int = Query(default=80, ge=1, le=300),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    if table_name == "permission":
        raise HTTPException(403, "Xem quyền của tài khoản đang chọn trong thẻ Debug.")
    try:
        return engine.inspect_ai_core_table(table_name, limit=limit, offset=offset)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/explorer/ai-mcp/{view_name}")
async def api_mcp_view_rows(
    view_name: str,
    persona: str = Query(min_length=1, max_length=128),
    limit: int = Query(default=100, ge=1, le=200),
) -> dict[str, Any]:
    if persona not in accounts():
        raise HTTPException(status_code=404, detail=f"Unknown persona: {persona}")
    try:
        return inspect_ai_mcp_for_persona(persona, view_name, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/lab/mcp-call")
async def api_lab_mcp_call(req: LabMcpRequest) -> dict[str, Any]:
    persona = accounts().get(req.persona)
    if not persona:
        raise HTTPException(status_code=404, detail=f"Unknown persona: {req.persona}")

    token = mint_app_jwt(persona)
    if req.tamper_jwt:
        token = token[:-6] + ("ABCDEF" if not token.endswith("ABCDEF") else "123456")

    thdr = str(req.override_tenant) if req.override_tenant is not None else ",".join(str(s) for s, _ in persona.memberships)
    trace_id = packet_store.start_trace(
        source="red_team_lab_v5",
        username=persona.username,
        role_code=persona.role_code,
        summary=f"[Red-Team Lab] {persona.username} → {req.tool_name}",
    )
    res = await call_mcp_over_http(
        app=app,
        trace_id=trace_id,
        jwt_token=token,
        school_id=thdr,
        tool_name=req.tool_name,
        arguments=req.arguments,
        step_num=1,
        debug_inspector=req.debug_inspector,
    )
    trace_obj = packet_store.get_trace(trace_id)
    return {"trace_id": trace_id, "trace": trace_obj, **res}


@app.post("/api/security-suite/run")
async def api_run_security_suite() -> dict[str, Any]:
    return await run_automated_security_suite(app)


@app.get("/api/packets")
async def api_get_packets(limit: int = Query(default=40, ge=1, le=100)) -> dict[str, Any]:
    return {"traces": packet_store.list_recent_traces(limit=limit)}


@app.get("/api/packets/trace/{trace_id}")
async def api_get_single_trace(trace_id: str) -> dict[str, Any]:
    tr = packet_store.get_trace(trace_id)
    if not tr:
        raise HTTPException(status_code=404, detail=f"Trace not found: {trace_id}")
    return tr


@app.get("/api/packets/trace/{trace_id}/download")
async def api_download_trace(trace_id: str) -> Response:
    tr = packet_store.get_trace(trace_id)
    if not tr:
        raise HTTPException(status_code=404, detail=f"Trace not found: {trace_id}")
    raw = json.dumps(tr, ensure_ascii=False, indent=2)
    return Response(
        content=raw.encode("utf-8"),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="saokhue_mcp_trace_{trace_id}.json"'},
    )


@app.get("/mo-phong/{asset:path}", include_in_schema=False)
def serve_simulation(asset: str) -> FileResponse:
    if asset not in SIMULATION_ASSETS or (clickhouse_demo() and asset == "luong-truy-van/ban-hang-sqlite.html"):
        raise HTTPException(status_code=404)
    path = SIMULATION_DIR / asset
    if path.resolve() != path or not path.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(path, headers={"X-Content-Type-Options": "nosniff"})


app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


@app.get("/")
async def serve_spa_index() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")
