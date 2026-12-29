"""Reports of wrong answers, and their review by someone in charge.

The server keeps what it answered for a while. A report names that answer by id, so the
browser cannot send a made-up answer. Reports stay in data/, which git ignores.
"""
from __future__ import annotations

import json
import secrets
import sqlite3
import threading
from collections import OrderedDict
from contextlib import closing
from time import monotonic

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from backend import live_schema
from backend.school_accounts import accounts
from backend.config import DATA_DIR

PATH = DATA_DIR / 'feedback.sqlite'
KEEP, SECONDS = 500, 2 * 60 * 60
REVIEWERS = ('GROUP_DIRECTOR', 'PRINCIPAL')
_ANSWERS: OrderedDict[str, tuple[float, dict]] = OrderedDict()
_LOCK = threading.Lock()
_TABLE = '''CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY, answer_id TEXT UNIQUE NOT NULL, persona TEXT NOT NULL, question TEXT NOT NULL,
    earlier TEXT NOT NULL, answer TEXT NOT NULL, source TEXT NOT NULL, queries TEXT NOT NULL, note TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new', expected TEXT NOT NULL DEFAULT '', reviewer TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, reviewed_at TEXT)'''


def remember(persona, question, result):
    """Keep one answer so that it can be reported. Return its id."""
    queries = [sql for step in result.get('steps') or [] if step.get('tool_name') == 'query_data'
               and isinstance(sql := (step.get('arguments') or {}).get('sql'), str)]
    item = dict(persona=persona, question=question, earlier=result.get('earlier_questions') or [],
                answer=result['answer'], source=result.get('source_line') or {}, queries=queries)
    answer_id = secrets.token_urlsafe(18)
    with _LOCK:
        _ANSWERS[answer_id] = (monotonic(), item)
        while len(_ANSWERS) > KEEP or monotonic() - next(iter(_ANSWERS.values()))[0] > SECONDS:
            _ANSWERS.popitem(last=False)
    return answer_id


def _connect():
    db = sqlite3.connect(PATH, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute(_TABLE)
    return closing(db)


def _public(row):
    item = dict(row)
    for key in ('earlier', 'source', 'queries'):
        item[key] = json.loads(item[key])
    reporter = accounts().get(item['persona'])
    item['reporter'] = reporter.full_name if reporter else item['persona']
    return item


def accepted_reports():
    """Reviewed reports, used as extra cases by the evaluation runner."""
    if not PATH.exists():
        return []
    with _connect() as db:
        return [_public(r) for r in db.execute("SELECT * FROM reports WHERE status = 'accepted' ORDER BY id")]


def _may_review(reviewer, username):
    """A reviewer sees only people whose campuses are all in their own charge."""
    reporter = accounts().get(username)
    return bool(reporter and {s for s, _ in reporter.memberships} <= {s for s, _ in reviewer.memberships})


def _reviewer(request, username):
    persona = live_schema.default_persona(request, username)
    if persona.role_code not in REVIEWERS:
        raise HTTPException(403, 'Chỉ ban giám hiệu được xem và xử lý câu bị báo sai.')
    return persona


def _same_origin(request: Request):
    live_schema._owner(request)
    if getattr(request.app.state, 'mcp_session', None) is not None:
        raise HTTPException(403, 'Phiên này không dùng được chức năng báo sai.')


router = APIRouter(prefix='/api/feedback', dependencies=[Depends(_same_origin)])


class Report(BaseModel):
    persona: str
    answer_id: str = Field(max_length=64)
    note: str = Field(default='', max_length=1000)


class Review(BaseModel):
    persona: str
    accept: bool
    expected: str = Field(default='', max_length=1000)


@router.post('')
def report(data: Report, request: Request):
    persona = live_schema.default_persona(request, data.persona)
    with _LOCK:
        kept = _ANSWERS.get(data.answer_id)
    if not kept or monotonic() - kept[0] > SECONDS or kept[1]['persona'] != persona.username:
        raise HTTPException(404, 'Câu trả lời này đã quá lâu để báo sai. Hãy hỏi lại rồi báo.')
    item = kept[1]
    with _connect() as db, db:
        db.execute('INSERT OR IGNORE INTO reports (answer_id, persona, question, earlier, answer, source, queries, note) '
                   'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                   (data.answer_id, item['persona'], item['question'], json.dumps(item['earlier'], ensure_ascii=False),
                    item['answer'], json.dumps(item['source'], ensure_ascii=False),
                    json.dumps(item['queries'], ensure_ascii=False), data.note.strip()))
    return {'saved': True}


@router.get('')
def waiting(persona: str, request: Request):
    reviewer = _reviewer(request, persona)
    with _connect() as db:
        rows = db.execute("SELECT * FROM reports WHERE status = 'new' ORDER BY id DESC").fetchall()
        added = db.execute("SELECT persona FROM reports WHERE status = 'accepted'").fetchall()
    return {'reports': [_public(r) for r in rows if _may_review(reviewer, r['persona'])],
            'accepted': sum(_may_review(reviewer, r['persona']) for r in added)}


@router.post('/{report_id}/review')
def review(report_id: int, data: Review, request: Request):
    reviewer = _reviewer(request, data.persona)
    expected = data.expected.strip()
    if data.accept and not expected:
        raise HTTPException(422, 'Nhập đáp án đúng trước khi thêm vào bộ kiểm tra.')
    with _connect() as db, db:
        row = db.execute('SELECT persona FROM reports WHERE id = ?', (report_id,)).fetchone()
        if row is None or not _may_review(reviewer, row['persona']):
            raise HTTPException(404, 'Không tìm thấy câu bị báo sai này.')
        changed = db.execute("UPDATE reports SET status = ?, expected = ?, reviewer = ?, reviewed_at = CURRENT_TIMESTAMP "
                             "WHERE id = ? AND status = 'new'",
                             ('accepted' if data.accept else 'dismissed', expected, reviewer.username, report_id)).rowcount
    if not changed:
        raise HTTPException(409, 'Câu này đã được người khác xử lý.')
    return {'status': 'accepted' if data.accept else 'dismissed'}
