"""Read the local IAM snapshot. A role is display metadata, never a school grant."""
from __future__ import annotations

import json
import os
import re
import threading
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from cachetools import TTLCache
from fastapi import HTTPException


@dataclass(frozen=True, slots=True)
class SchoolAccount:
    user_id: int
    username: str
    sso_subject: str
    full_name: str
    role_code: str
    role_label: str
    school_id: int
    school_year_id: int
    year_label: str
    memberships: tuple[tuple[int, int], ...]
    is_active: bool = True
    can_debug_inspector: bool = False

    def display(self):
        return dict(username=self.username, full_name=self.full_name, role_code=self.role_code,
                    role_label=self.role_label, school_year_label=self.year_label)


def snapshot_database() -> str:
    name = os.getenv('MCP_SCHOOL_DATABASE')
    if name is None:
        path = Path(os.environ['LOCALAPPDATA']) / 'mcpcheck' / 'school_full.json'
        name = json.loads(path.read_text(encoding='utf-8-sig'))['database']
    if not isinstance(name, str) or not re.fullmatch(r'school_full_[A-Za-z0-9_]{1,100}', name):
        raise ValueError('Invalid school snapshot database')
    return name


def build_directory(rows):
    groups = defaultdict(list)
    years = set()
    for row in rows:
        groups[row['sso_subject']].append(row)
        years.add((row['school_year_id'], row['year_label']))
    if not groups:
        return MappingProxyType({})
    if len(years) != 1:
        raise ValueError('Expected one active academic year')
    accounts = {}
    for subject, entries in groups.items():
        # One selectable identity per subject. Keep every active school-local account pair.
        first = min(entries, key=lambda row: (row['school_id'], row['user_id']))
        name = first['username']
        memberships = tuple(sorted({(r['school_id'], r['user_id']) for r in entries}))
        labels = sorted({r['role_label'] for r in entries})
        codes = sorted({r['role_code'] for r in entries})
        if (not subject.strip() or name in accounts or not re.fullmatch(r'[\w.-]{1,128}', name)
                or any(not value.strip() or '@' in value or value == subject
                       for value in (first['full_name'], name, first['year_label'], *labels, *codes))):
            raise ValueError('Ambiguous or invalid school account')
        accounts[name] = SchoolAccount(first['user_id'], name, subject, first['full_name'],
                                       ', '.join(codes), ', '.join(labels), first['school_id'],
                                       first['school_year_id'], first['year_label'], memberships)
    return MappingProxyType(accounts)


_lock = threading.RLock()
_directory = TTLCache(maxsize=4, ttl=300)


def invalidate_accounts():
    with _lock:
        _directory.clear()


def accounts(engine=None, revision=None):
    if engine is None:
        from backend.analytics_engine import engine
    try:
        key = engine, revision or engine.authorization_version()
        with _lock:
            if key not in _directory:
                directory = build_directory(engine.fetch_school_accounts())
                if engine.authorization_version() != key[1]:
                    raise ValueError('School snapshot changed during lookup')
                _directory[key] = directory
            return _directory[key]
    except Exception:
        raise HTTPException(503, 'Không xác minh được danh sách tài khoản trường học.') from None
