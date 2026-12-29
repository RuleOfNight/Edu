"""Discover explicitly granted MCP views. Never enumerate business rows or expose raw tables."""
from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from math import log
from collections import Counter

logger = logging.getLogger(__name__)
NAME = re.compile(r'[a-z][a-z0-9_]{0,100}')
SCHOOL = {'p_school_ids': 'Array(UInt32)', 'p_auth_year_id': 'UInt32', 'p_year_ids': 'Array(UInt32)'}
TENANT = {'p_tenant_ids': 'Array(UInt32)'}
PARAMS = {**SCHOOL, **TENANT, 'p_term_ids': 'Array(UInt8)'}
METADATA = """
SELECT name, parameterized_view_parameters, comment, create_table_query
FROM system.tables
WHERE database = 'ai_mcp' AND engine = 'View' AND startsWith(name, 'v_')
AND name IN (SELECT table FROM system.grants WHERE role_name='mcp_query_views'
    AND database='ai_mcp' AND access_type='SELECT' AND isNull(column) AND is_partial_revoke=0)
ORDER BY name
"""


def contract(view, params, comment, ddl):
    """Only the project's restricted definer with a supported parameter contract."""
    if not NAME.fullmatch(view) or not view.startswith('v_') or view.startswith('v_auth_'):
        return None
    if not re.search(r'^CREATE VIEW ai_mcp[.]'+view+r' DEFINER = mcp_rls SQL SECURITY DEFINER AS ', ddl):
        return None
    types = {a['name']: a['type'] for a in params}
    if types == TENANT:
        context = 'tenant'
    elif types in (SCHOOL, {**SCHOOL, 'p_term_ids': 'Array(UInt8)'}):
        context = 'school'
    else:
        return None
    # A matching permission domain is mandatory. A DBA can map domains in the view comment.
    domains = [view[2:]]
    if comment.startswith('mcp:'):
        header, _, comment = comment.partition('|')
        domains = [x.strip() for x in header[4:].split(',')]
    if not all(NAME.fullmatch(d) for d in domains):
        return None
    return dict(context=context, domains=domains, term_scoped='p_term_ids' in types,
                description=' '.join(comment.split())[:300] or view[2:].replace('_',' '))


def discover(engine):
    from backend.config import DEMO_PERSONAS
    from backend.rls import principal
    from .registry import FORBIDDEN_HIDDEN_COLUMNS
    service = engine._get_client('service')
    persona = next(p for p in DEMO_PERSONAS if p.is_active and p.memberships)
    reader = engine._get_client(principal(persona.sso_subject, persona.school_year_id, persona.memberships))
    found = {}
    for view, params, comment, ddl in service.query(METADATA).result_rows:
        meta = contract(view, params, comment, ddl)
        if not meta:
            continue
        # system.columns is empty for parameterized views on 25.8. Use a restricted principal.
        args = ','.join(f"{a['name']}=CAST({'[]' if a['type'].startswith('Array') else '0'}, '{PARAMS[a['name']]}')" for a in params)
        try:
            result = reader.query(f'SELECT * FROM ai_mcp.{view}({args}) LIMIT 0')
        except Exception as exc:
            logger.warning('Skipping unavailable schema %s (%s)', view, type(exc).__name__)
            continue
        cols = dict(zip(result.column_names, (t.name for t in result.column_types)))
        # Refuse the entire new source if its projection contains a forbidden field.
        if not cols or any(not NAME.fullmatch(n) or n in FORBIDDEN_HIDDEN_COLUMNS for n in cols):
            continue
        found[view] = {**meta, 'columns': cols}
    return found


def fold(text):
    normalized = unicodedata.normalize('NFD', text.casefold().replace('đ', 'd'))
    return ' '.join(''.join(c for c in normalized if not unicodedata.combining(c)).split())


@lru_cache(maxsize=8192)
def words(text):
    return frozenset(re.findall('[a-z0-9]+', fold(text)))


# Split identifiers before folding case so names such as orderVATRate remain searchable.
_BOUNDARY = re.compile(r'(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])')


def _tokens(text):
    normalized = unicodedata.normalize('NFD', text.replace('Đ', 'D').replace('đ', 'd'))
    plain = ''.join(c for c in normalized if not unicodedata.combining(c))
    return re.findall(r'[^\W\d_]+|\d+', _BOUNDARY.sub(' ', plain).casefold())


def terms(text):
    """Index adjacent pairs as well as words. Ignore standalone numeric filter values."""
    tokens = _tokens(text)
    singles = {t for t in tokens if not t.isdecimal()}
    pairs = {f'{a} {b}' for a, b in zip(tokens, tokens[1:]) if not (a.isdecimal() or b.isdecimal())}
    return singles | pairs


@dataclass(frozen=True)
class _Field:
    labels: tuple[str, ...]
    terms: frozenset[str]


def _field(name, meta):
    aliases = meta.get('aliases') or ()
    if isinstance(aliases, str):
        aliases = (aliases,)
    labels = tuple(' '.join(_tokens(s)) for s in (name, *aliases) if isinstance(s, str) and s.strip())
    found = set()
    for text in (*labels, meta.get('desc'), meta.get('description'), meta.get('summary'), meta.get('unit')):
        if isinstance(text, str):
            found.update(terms(text))
    return _Field(labels, frozenset(found))


@dataclass(frozen=True)
class _Document:
    title: _Field
    columns: dict[str, _Field]
    terms: frozenset[str]


def build_index(tables):
    docs = {}
    for name, table in tables.items():
        title = _field(name, table)
        columns = {key: _field(key, spec) for key, spec in table['columns'].items()}
        docs[name] = _Document(title, columns, title.terms.union(*(c.terms for c in columns.values())))
    return docs


# Common request words cannot establish a topic by themselves. A full schema
# name or approved alias still wins even when it is a common word.
_QUERY_GLUE = frozenset((
    'bi cho co cua dang den duoc hay la mot nao nhung so tai theo toi tong trong tu va voi '
    'bao nhieu thong ke tim kiem liet danh sach duoi tren can '
    'a an and as by count for from get how in is list many of on show sum the to total up with'
).split())


def search(docs, allowed, query, limit=3):
    """Return table -> strongest matching columns, using only permitted documents."""
    text = query[:2048]
    query_terms = terms(text)
    normalized = ' ' + ' '.join(_tokens(text)) + ' '
    topics = {t for t in query_terms if ' ' not in t} - _QUERY_GLUE
    phrases = {t for t in query_terms if ' ' in t and topics.issuperset(t.split())}
    matches = {n: query_terms & docs[n].terms for n in allowed if n in docs}
    frequency = Counter(t for found in matches.values() for t in found)
    weights = {t: (2 if ' ' in t else 1) * (1 + log((1 + len(matches)) / (1 + df)))
               for t, df in frequency.items()}

    def evidence(field, all_topics):
        hits = field.terms & query_terms
        if not hits:
            return 0
        exact = any(f' {label} ' in normalized for label in field.labels if label)
        # An isolated syllable in a long comment is unreliable for a multi-word
        # topic, especially after accent folding. Names and phrases carry more signal.
        if not exact and not hits & phrases:
            if not hits & topics or (not all_topics and not topics.intersection(field.labels[0].split())):
                return 0
        return sum(weights[t] for t in sorted(hits)) + (5 if exact else 0)

    candidates = {}
    for name, found in matches.items():
        if not found:
            continue
        doc = docs[name]
        all_topics = topics.issubset(found)
        fields = {k: evidence(field, all_topics) for k, field in doc.columns.items() if field.terms & found}
        # One strong column counts as much as the title. Repeated fields get no extra votes.
        best = max(evidence(doc.title, all_topics), max(fields.values(), default=0))
        if not best:
            continue
        cutoff = max(fields.values(), default=0) * 0.25
        strongest = [key for key in sorted(fields, key=fields.get, reverse=True) if fields[key] and fields[key] >= cutoff]
        candidates[name] = best, strongest[:6]

    selected, covered = {}, set()
    while candidates and len(selected) < limit:
        # Prefer covering a different part of the request over several redundant projections.
        def score(name):
            best, _ = candidates[name]
            new = matches[name] - covered
            return best + sum(weights[t] for t in sorted(new))

        winner = max(candidates, key=score)
        selected[winner] = candidates.pop(winner)[1]
        covered.update(matches[winner])
    return selected


def rank(docs, allowed, query, limit=5):
    return list(search(docs, allowed, query, limit))


def join_hints(tables, selected):
    hints = []
    for j,left in enumerate(selected):
        a=tables[left]['columns']
        for right in selected[j+1:]:
            b=tables[right]['columns']
            keys = sorted(c for c in a.keys() & b.keys() if c.endswith('_id') and a[c].get('type')==b[c].get('type'))
            if keys:
                hints.append({'left':left, 'right':right, 'candidate_ids':keys,
                              'check':'Shared names only. Check grain and uniqueness before joining. Aggregate child rows per key first.'})
    return hints
