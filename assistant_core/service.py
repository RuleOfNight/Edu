import asyncio
import json
import logging
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from .access import Authority
from .data import Source
from .federation import NO_DATA, PERIOD_LABELS, federation_report, filter_label, metric_label
from .planner import choose, choose_many
from sdk.assistant_lite import Chat, History


ASSETS = Path(__file__).resolve().parents[1] / "widget"
log = logging.getLogger("uvicorn.error")


class Store:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS turns (scope TEXT, payload TEXT)")
            db.execute("CREATE INDEX IF NOT EXISTS turns_scope ON turns(scope)")

    def history(self, key):
        with closing(sqlite3.connect(self.path)) as db:
            result = db.execute("SELECT payload FROM turns WHERE scope=? ORDER BY rowid DESC LIMIT 20", (key,))
            return list(reversed([json.loads(row[0]) for row in result]))

    def save(self, key, turn):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO turns VALUES (?, ?)", (key, json.dumps(turn, ensure_ascii=False)))
            db.execute("DELETE FROM turns WHERE scope=? AND rowid NOT IN "
                       "(SELECT rowid FROM turns WHERE scope=? ORDER BY rowid DESC LIMIT 20)", (key, key))


def create(config=None, database=None, history=None):
    config = config or os.environ["ASSISTANT_CONFIG"]
    authority = Authority(config)
    cfg = authority.cfg
    source = Source(cfg, database or os.environ.get("ASSISTANT_DB"), config_dir=Path(config).resolve().parent)
    source.check()
    store = Store(history or os.environ["ASSISTANT_HISTORY"])
    api = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    api.mount("/widget/v1", StaticFiles(directory=ASSETS))
    headers = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}

    @api.get("/healthz")
    def ready():
        source.check()
        return {"ready": True}

    @api.post("/v1/chat")
    async def chat(body: Chat | History, authorization: str = Header(default="")):
        request_id = str(uuid4())

        def verify():
            return authority.verify(authorization, body.session_id)

        try:
            ctx = verify()
        except HTTPException as exc:
            log.info("request=%s config=%s decision=deny status=%s", request_id, authority.version, exc.status_code)
            raise
        log.info("request=%s config=%s subject=%r decision=allow", request_id, authority.version, ctx.ticket.sub)
        turns = await run_in_threadpool(store.history, ctx.partition)
        if isinstance(body, History):
            return JSONResponse({"context": ctx.partition, "turns": [
                {k: t[k] for k in ("message", "answer", "table")} for t in turns]}, headers=headers)

        async def answer():
            last = next((v["plan"] for v in reversed(turns) if v.get("plan")), None)
            verify()
            chooser = choose_many if cfg.sources else choose
            selection = await run_in_threadpool(chooser, cfg, ctx, body.message, last)
            items = selection.items if cfg.sources else [selection]
            record = {"message": body.message, "table": None, "resource": None}
            if selection.clarify or not items or (not cfg.sources and not ctx.scopes(selection.resource)):
                labels = [v.label for k, v in cfg.resources.items() if ctx.scopes(k)]
                record["answer"] = selection.clarify or "Bạn muốn xem mục nào? " + ", ".join(labels) + "."
            elif len(items) > 1:
                report = await run_in_threadpool(federation_report, cfg, source, verify, items)
                record.update(report, plan=selection.model_dump(), resource=[item.resource for item in items])
            else:
                plan = items[0]
                if not ctx.scopes(plan.resource):
                    raise HTTPException(403)
                name, group, when, filters = plan.resource, plan.by, plan.when, plan.filters
                res = cfg.resources[name]
                if group == "" or (group and res.metric == "document"):
                    raise HTTPException(422)
                result = await run_in_threadpool(source.read, verify(), name, group, filters, when)
                rows = [[str(v)[:3000] if v is not None else "" for v in row] for row in result["rows"]]
                record["plan"] = selection.model_dump()
                record["resource"] = name
                title = res.label + PERIOD_LABELS[when] + filter_label(res, filters)
                if not rows or rows == [[""]]:
                    record["answer"] = NO_DATA
                elif group or len(rows) > 1:
                    record["answer"] = title + (" (100 dòng đầu)" if result["more"] else "")
                    cols = [res.dimension_labels.get(group, group)] if group else []
                    record["table"] = {"columns": cols + [metric_label(res)],
                                       "rows": rows[:100]}
                else:
                    value = rows[0][0]
                    if value.isdecimal() and res.metric != "document":
                        value = f"{int(value):,}".replace(",", ".")
                    record["answer"] = f"{title}\n{value} {res.unit}".strip()
            verify()
            await run_in_threadpool(store.save, ctx.partition, record)
            return {"context":ctx.partition, **{k: record[k] for k in ("message", "answer", "table")}}

        if not body.stream:
            return JSONResponse(await answer(), headers=headers)

        def frame(event, value):
            return f"event: {event}\ndata: {json.dumps(value, ensure_ascii=False)}\n\n"

        async def events():
            yield frame("start", {"id": request_id, "context":ctx.partition})
            try:
                result = await answer()
                text = result["answer"]
                for i in range(0, len(text), 48):
                    yield frame("delta", {"text": text[i:i + 48]})
                    await asyncio.sleep(0)
                if result["table"]:
                    yield frame("table", result["table"])
                yield frame("done", {})
            except Exception as exc:
                log.warning("request=%s failed=%s", request_id, type(exc).__name__)
                yield frame("error", {"message": "Không thể hoàn tất. Vui lòng thử lại."})

        return StreamingResponse(events(), media_type="text/event-stream", headers=headers)

    return api
