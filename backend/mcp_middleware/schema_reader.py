"""Scoped SQLite aggregate tools. The uploaded catalog is only a matching key."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import time
import unicodedata
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Annotated, Literal

from pydantic import ConfigDict, Field

from assistant_core.access import SourceSpec, Strict, valid_identifier
from assistant_core.data import _sqlite_path
from assistant_core.relations import Relations
from assistant_core.review import _identifier, _key_columns, _text, _words, sensitive_name
from assistant_core.schema_import import inspect_schema
from backend.school_accounts import accounts, SchoolAccount
from backend.config import BASE_DIR
from .registry import FORBIDDEN_HIDDEN_COLUMNS


_DEMO = BASE_DIR / 'examples' / 'mcp_schema'
_MAX_ROWS = 50
_FAILED = 'Không thể đọc dữ liệu với cấu trúc, quyền hoặc tham số hiện tại.'
_ERRORS = (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError, sqlite3.Error)


def demo_schema() -> dict:
    return dict(sql=(_DEMO / 'retail.sql').read_text(encoding='utf-8-sig'),
                dialect='sqlite', filename='retail.sql')


class _Strict(Strict):
    model_config = ConfigDict(str_strip_whitespace=False, allow_inf_nan=False)


class _Table(_Strict):
    label: str
    tenant_column: str
    scope_column: str
    columns: dict[str, str] = Field(min_length=1, max_length=128)
    metrics: list[str] | None = Field(default=None, max_length=128)
    note: str | None = None
    lookups: list[str] = Field(default_factory=list, max_length=32)


class _Grant(_Strict):
    tenant: str | int
    scopes: dict[str, Annotated[list[str | int], Field(min_length=1, max_length=128)]] = Field(min_length=1)


class _Profile(_Strict):
    label: str
    database: str
    schema_file: str
    tables: dict[str, _Table] = Field(min_length=1, max_length=128)
    grants: dict[str, _Grant] = Field(min_length=1)


class _Registry(_Strict):
    profiles: list[_Profile] = Field(min_length=1, max_length=32)


class _Filter(_Strict):
    column: str = Field(min_length=1, max_length=257)
    value: Annotated[str, Field(max_length=128)] | int | float


class _Query(_Strict):
    table: str = Field(min_length=1, max_length=128)
    metric: Literal['count', 'sum', 'avg', 'min', 'max']
    column: str | None = Field(default=None, description='Cột trong metrics. Bỏ qua khi đếm dòng.', max_length=128)
    group_by: str | None = Field(default=None, description='Tên cột hoặc tên lookup được cấp.', min_length=1, max_length=257)
    filters: list[_Filter] = Field(default_factory=list, max_length=8, description='Các điều kiện bằng, kết hợp bằng AND.')
    limit: int = Field(default=20, ge=1, le=_MAX_ROWS)


def _require(ok):
    if not ok:
        raise ValueError(_FAILED)


def _file(root, filename):
    SourceSpec(source='sqlite', database=filename)
    path = _sqlite_path(root, filename)
    _require(path.is_file())
    return path


def _unique(items):
    values = dict(items)
    _require(len(items) == len(values))
    return values


def _normalized(tables):
    # Ignore declaration order between tables, but compare column order, types,
    # nullability, primary keys, unique keys and foreign keys exactly.
    return json.dumps(sorted(tables, key=lambda t: t['name']), sort_keys=True, allow_nan=False)


def _label(text):
    _require(0 < len(text) <= 128 and _text(text) and not sensitive_name(text))
    _require(text.casefold() not in FORBIDDEN_HIDDEN_COLUMNS and not re.search(r"@|\d{10,}", text))
    return text


def _quote(name):
    _require(valid_identifier(name) and len(name) <= 128 and name == name.strip())
    return f'"{name}"'


def _check_value(kind, value):
    if kind == 'integer' or (kind == 'number' and type(value) is int):
        _require(type(value) is int and -(2**63) <= value < 2**63)
    elif kind == 'number':
        _require(type(value) is float and math.isfinite(value))
    else:
        _require(kind in ('string', 'date') and type(value) is str and len(value) <= 128 and value.isprintable())


def _terms(text):
    # Keep non-Latin terms in the comparison. Dropping an unknown qualifier
    # would turn a restricted question into a query for the entire scope.
    text = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', ' ', text)
    normalized = unicodedata.normalize('NFD', text.casefold().replace('đ', 'd'))
    words = ''.join(c for c in normalized if not unicodedata.combining(c))
    return ' '.join(re.findall(r'[^\W_]+', words))


def _type_check(column, kind):
    sqlite_types = {'integer': "'integer'", 'number': "'integer','real'", 'string': "'text'", 'date': "'text'"}
    return f'typeof({column}) IN ({sqlite_types[kind]})'


class SchemaReader:
    def __init__(self, profile, subject, registry_path, database, ddl_file, tables, revision):
        self._revision = revision
        self._profile = profile
        self._grant = profile.grants[subject]
        self._registry_path, self._ddl_file, self._database = registry_path, ddl_file, database
        self._schema = _normalized(tables)
        self._fields = {t['name']: {c['name']: c for c in t['columns']} for t in tables}
        self._joins = {}
        self.label = _label(profile.label)
        self.catalog = self._exposed_catalog(tables)
        self.questions = self._suggestions()
        self.tool_spec = self._spec()
        self.binding_id = hashlib.sha256(json.dumps([
            str(registry_path), str(database), subject, self._schema, profile.model_dump()
        ], sort_keys=True).encode()).hexdigest()

    def _exposed_catalog(self, tables):
        policies, scopes = self._profile.tables, self._grant.scopes
        physical = {(t['schema_name'], t['name']): t for t in tables}
        tenants = {name: policies[name].tenant_column for name in scopes}
        rel = Relations('sqlite', physical, tenants)
        public = []
        for name, policy in policies.items():
            if name not in scopes:
                continue
            _quote(_label(name))
            table = physical[None, name]
            fields = self._fields[name]
            tenant, scope = policy.tenant_column, policy.scope_column
            _require(tenant != scope and tenant not in policy.columns)
            for col, values in ((tenant, [self._grant.tenant]), (scope, scopes[name])):
                _quote(col)
                kind = fields[col]['kind']
                _require(kind in ('integer', 'string'))
                for value in values:
                    _check_value(kind, value)
            for col in policy.columns:
                _quote(_label(col))
                _require(fields[col]['kind'] in ('integer', 'number', 'string', 'date'))
            keys = _key_columns(table) | {scope, tenant}
            eligible = [col for col in policy.columns if fields[col]['kind'] in ('integer', 'number')
                        and col not in keys and not _identifier(col)
                        and not re.search(r'\b(is|has|bool|boolean|flag|active|enabled)\b', _words(col))]
            if 'metrics' not in policy.model_fields_set:
                policy.metrics = eligible
            _require(policy.metrics is not None and set(policy.metrics) <= set(eligible))
            if policy.note is not None:
                _label(policy.note)
        # Resolve approved lookups only after all target policies have been validated.
        for name, policy in policies.items():
            if name not in scopes:
                continue
            table, fields, tenant = physical[None, name], self._fields[name], policy.tenant_column
            visible = policy.columns.keys()
            lookups = []
            for path in policy.lookups:
                parent, col = path.split('.')
                if parent not in scopes:
                    continue
                target = policies[parent]
                _require(col in target.columns and col not in target.metrics)
                steps, = rel.paths((None, name), tenant, (None, parent))
                _require(len(steps) == 1)
                self._joins[name, path] = steps[0]
                lookups.append(dict(name=path, label=target.columns[col], kind=self._fields[parent][col]['kind']))
            foreign = []
            for fk in table['foreign_keys']:
                dest = fk['table']
                if dest in scopes and set(fk['columns']) <= visible:
                    refs = fk['references'] or physical[None, dest]['primary_key']
                    if set(refs) <= policies[dest].columns.keys():
                        foreign.append(fk)
            public.append(dict(name=name, schema_name=None, label=_label(policy.label),
                               columns=[dict(fields[col], label=_label(label)) for col, label in policy.columns.items()],
                               primary_key=table['primary_key'] if set(table['primary_key']) <= visible else [],
                               unique_keys=[key for key in table['unique_keys'] if set(key) <= visible],
                               foreign_keys=foreign, metrics=list(policy.metrics), lookups=lookups))
        return dict(dialect='sqlite', tables=public)

    def _spec(self):
        schema = _Query.model_json_schema()
        props = schema['properties']
        props['table']['enum'] = list(self._grant.scopes)
        props['filters']['items'] = schema.pop('$defs')['_Filter']
        return dict(name='query_data', inputSchema=schema,
                    description='Tổng hợp trong phạm vi được cấp. count đếm dòng. sum, avg, min, max cần cột '
                                'trong metrics. Có thể nhóm hoặc lọc bằng một lookup trực tiếp trong bảng.')

    @contextmanager
    def _connection(self):
        if self._database is None:
            conn = sqlite3.connect(':memory:')
        else:
            conn = sqlite3.connect(self._database.as_uri() + '?mode=ro', uri=True, timeout=1)
        with closing(conn):
            if self._database is None:
                # Only constant server-owned fixtures can enter this write phase.
                conn.executescript(demo_schema()['sql'])
                conn.executescript((_DEMO / 'seed.sql').read_text(encoding='utf-8-sig'))
            conn.execute('PRAGMA query_only=ON')
            conn.execute('PRAGMA trusted_schema=OFF')
            deadline = time.monotonic() + 3
            conn.set_progress_handler(lambda: time.monotonic() >= deadline, 5000)
            conn.execute('BEGIN')
            # Validate against the same database snapshot as the aggregate.
            rows = conn.execute("SELECT sql FROM main.sqlite_schema WHERE type='table' AND name NOT GLOB 'sqlite_*'")
            ddl = ';\n'.join(row[0] for row in rows)
            _require(len(ddl) <= 262144 and _normalized(inspect_schema(ddl, 'sqlite')['tables']) == self._schema)
            yield conn

    def _scope(self, name, alias, args):
        policy = self._profile.tables[name]
        clauses = []
        for key, values in ((policy.tenant_column, [self._grant.tenant]),
                            (policy.scope_column, self._grant.scopes[name])):
            col = f'{alias}.{_quote(key)}'
            clauses.append(_type_check(col, self._fields[name][key]['kind']))
            clauses.append(f"{col} COLLATE BINARY IN ({','.join('?' for _ in values)})")
            args.extend(values)
        return ' AND '.join(clauses)

    def _aggregate(self, conn, q):
        name = q.table
        _require(name in self._grant.scopes)
        policy = self._profile.tables[name]
        relation = f'{_quote(name)} AS t'
        args, invalid = [], []
        if q.metric == 'count':
            _require(q.column is None)
            aggregate, output = 'COUNT(*)', 'count'
        else:
            _require(q.column in policy.metrics)
            value = 't.' + _quote(q.column)
            check = _type_check(value, self._fields[name][q.column]['kind'])
            invalid.append(f'({value} IS NOT NULL AND NOT {check})')
            aggregate, output = f'{q.metric.upper()}({value})', f'{q.metric}_{q.column}'

        requested = {item.column for item in q.filters}
        if q.group_by:
            requested.add(q.group_by)
        fields = {}
        parent = None
        for field in requested:
            if field in policy.columns:
                fields[field] = 't.' + _quote(field), self._fields[name][field]['kind']
            else:
                edge = self._joins[name, field]
                dest, column = field.split('.')
                _require(parent in (None, dest))
                parent = dest
                fields[field] = 'p.' + _quote(column), self._fields[parent][column]['kind']
        missing = None
        if parent:
            on = [self._scope(parent, 'p', args)]
            for a, b in zip(edge['local'], edge['remote']):
                left, right = 't.' + _quote(a), 'p.' + _quote(b)
                on.extend([_type_check(left, self._fields[name][a]['kind']),
                           _type_check(right, self._fields[parent][b]['kind']),
                           f'{left} COLLATE BINARY = {right} COLLATE BINARY'])
            relation += f" LEFT JOIN {_quote(parent)} AS p ON {' AND '.join(on)}"
            missing = 'p.' + _quote(self._profile.tables[parent].tenant_column) + ' IS NULL'
            invalid.append(missing)
        where = [self._scope(name, 't', args)]
        for item in q.filters:
            col, kind = fields[item.column]
            _check_value(kind, item.value)
            condition = f'{_type_check(col, kind)} AND {col} COLLATE BINARY = ?'
            where.append(f'({condition} OR {missing})' if col.startswith('p.') else condition)
            args.append(item.value)
        group, columns, selection = '', [output], [aggregate]
        if q.group_by:
            col, kind = fields[q.group_by]
            _require(q.group_by != output and q.group_by not in policy.metrics)
            invalid.append(f'({col} IS NOT NULL AND NOT {_type_check(col, kind)})')
            group = f' GROUP BY {col} COLLATE BINARY ORDER BY 1 DESC, 2 COLLATE BINARY'
            columns.insert(0, q.group_by)
            selection.insert(0, f'substr({col}, 1, 129)' if kind in ('string', 'date') else col)
        # Sort invalid groups first, so truncating a page cannot hide a bad join or value.
        marker = ' OR '.join(invalid) or '0'
        selection.insert(0, f'MAX(CASE WHEN {marker} THEN 1 ELSE 0 END)')
        sql = f"SELECT {', '.join(selection)} FROM {relation} WHERE {' AND '.join(where)}{group} LIMIT ?"
        rows = conn.execute(sql, [*args, q.limit + 1]).fetchall()
        result = []
        for bad, *values in rows:
            _require(not bad and all(type(v) is not float or math.isfinite(v) for v in values))
            for value in values:
                if isinstance(value, str):
                    _require(len(value) <= 128 and not re.search(r'@|\d{10,}', value))
                    if value:
                        _text(value)
            result.append(dict(zip(columns, values)))
        metric_label = {'count': 'Số dòng', 'sum': 'Tổng', 'avg': 'Trung bình',
                        'min': 'Nhỏ nhất', 'max': 'Lớn nhất'}[q.metric]
        labels = {output: f"{metric_label} {policy.columns.get(q.column, policy.label).lower()}"}
        if q.group_by:
            if parent and '.' in q.group_by:
                labels[q.group_by] = self._profile.tables[parent].columns[q.group_by.split('.')[1]]
            else:
                labels[q.group_by] = policy.columns[q.group_by]
        explanation = f'{policy.label} trong phạm vi được cấp.'
        if policy.note and q.column:
            explanation += ' ' + policy.note
        return dict(columns=columns, column_labels=labels, rows=result[:q.limit], row_count=min(q.limit, len(result)),
                    more=len(result) > q.limit, explanation=explanation)

    def query(self, arguments) -> dict:
        try:
            q = _Query.model_validate(arguments)
            _require((self._database is None) == ('MCP_SCHEMA_CONFIG' not in os.environ))
            _require(self._registry_path == _registry_path())
            _require(self._revision == _revision(self._registry_path, self._ddl_file))
            with self._connection() as conn:
                return self._aggregate(conn, q)
        except _ERRORS:
            raise ValueError(_FAILED) from None

    @property
    def is_demo(self):
        return self._database is None

    def _suggestions(self):
        questions = []
        for table in self.catalog['tables']:
            if table['metrics']:
                col = table['metrics'][0]
                title = self._profile.tables[table['name']].columns[col].lower()
                suffix = ' theo ' + table['lookups'][0]['label'].lower() if table['lookups'] else ''
                questions.append(f'Tổng {title}{suffix}?')
            questions.append(f"Có bao nhiêu {table['label'].lower()}?")
            if len(questions) >= 3:
                break
        return [question for question in questions if self.local_plan(question)][:3]

    def local_plan(self, message):
        # Exact templates only. A date, filter, negation or ambiguity must not
        # silently become an unconditional total.
        message = message.strip()
        if len(message) > 256 or not re.fullmatch(r'[\w .]+\??', message):
            return None
        head, _, grouping = _terms(message).partition(' theo ')
        operations = {'co bao nhieu': 'count', 'dem': 'count', 'count': 'count',
                      'tong': 'sum', 'sum': 'sum', 'trung binh': 'avg', 'avg': 'avg'}
        matches = []
        for prefix, op in operations.items():
            if not head.startswith(prefix + ' '):
                continue
            subject = head[len(prefix) + 1:]
            for table in self.catalog['tables']:
                name = table['name']
                aliases = {_terms(name), _terms(table['label'])}
                dimensions = [c for c in table['columns'] + table['lookups'] if c['name'] not in table['metrics']]
                groups = [c['name'] for c in dimensions if grouping in (_terms(c['label']), _terms(c['name']))]
                for column in ([None] if op == 'count' else table['metrics']):
                    names = aliases
                    if column:
                        fields = {_terms(column), _terms(self._profile.tables[name].columns[column])}
                        names = fields | {f'{a} {f}' for a in aliases for f in fields}
                    if subject in names:
                        for group in (groups if grouping else [None]):
                            matches.append(dict(table=name, metric=op, column=column, group_by=group))
        return matches[0] if len(matches) == 1 else None

    def local_answer(self, message: str) -> dict | None:
        plan = self.local_plan(message)
        if not plan:
            return None
        return self.format_local_answer(plan, self.query(plan))

    def format_local_answer(self, plan, table):
        """Render a successful MCP aggregate without reading the source a second time."""
        if plan['group_by']:
            answer = 'Kết quả theo từng nhóm trong phạm vi được cấp nằm trong bảng.'
            if table['more']:
                answer += f" Chỉ hiển thị {table['row_count']} nhóm đầu tiên."
        else:
            value = table['rows'][0][table['columns'][0]]
            answer = 'Không có giá trị phù hợp.' if value is None else f'Kết quả trong phạm vi được cấp là {value}.'
        note = self._profile.tables[plan['table']].note
        if note and plan['column']:
            answer += ' ' + note
        return dict(answer=answer, tables=[table])


def _registry_path():
    configured = os.environ.get('MCP_SCHEMA_CONFIG')
    return Path(configured).resolve() if configured is not None else _DEMO / 'profile.json'


def _revision(registry, ddl):
    return tuple(hashlib.sha256(path.read_bytes()).digest() for path in (registry, ddl))


def get_reader(catalog: dict, persona: SchoolAccount, *, authenticated_subject: str | None = None) -> SchemaReader | None:
    """The external subject must come from trusted, independent server authentication."""
    try:
        demo = 'MCP_SCHEMA_CONFIG' not in os.environ
        subject = persona.username if demo else authenticated_subject
        if not subject or not persona.is_active or accounts().get(persona.username) != persona:
            return None
        if catalog['dialect'] != 'sqlite':
            candidates = catalog.get('candidates', ())
            _require(catalog['dialect'] == 'generic' and isinstance(candidates, (list, tuple)) and 'sqlite' in candidates)
        registry = _registry_path()
        raw = registry.read_bytes()
        profiles = _Registry.model_validate(json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_unique)).profiles
        fingerprint = _normalized(catalog['tables'])
        result = None
        for profile in profiles:
            if subject not in profile.grants:
                continue
            ddl = _file(registry.parent, profile.schema_file)
            source = ddl.read_bytes()
            trusted = inspect_schema(source.decode('utf-8-sig'), 'sqlite')['tables']
            if _normalized(trusted) != fingerprint:
                continue
            _require(result is None)
            database = None if demo else _file(registry.parent, profile.database)
            revision = hashlib.sha256(raw).digest(), hashlib.sha256(source).digest()
            result = SchemaReader(profile, subject, registry, database, ddl, trusted, revision)
            with result._connection():
                pass
        return result
    except _ERRORS:
        return None
