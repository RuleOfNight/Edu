"""Compile typed, read-only aggregates from a database account's current grants."""
from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import date, time, timedelta
from decimal import Decimal
from typing import Annotated, Literal, NamedTuple
from uuid import UUID

from pydantic import Field

from assistant_core.review import _identifier, _key_columns, _words, sensitive_name
from .schema_reader import _Filter, _Strict, _check_value, _require, _terms, _type_check
from .schema_session import _visible

_MAX_ROWS = 50
_MAX_HOPS = 4
_MAX_GROUPS = 3
_MAX_LOOKUPS = 64
_ERROR = 'Không thể truy vấn với quyền, cấu trúc hoặc tham số hiện tại.'
_LABELS = {'count': 'Số dòng', 'sum': 'Tổng', 'avg': 'Trung bình', 'min': 'Nhỏ nhất',
           'max': 'Lớn nhất', 'distinct': 'Số giá trị khác nhau', 'count_distinct': 'Số giá trị khác nhau'}
_Dimension = Annotated[str, Field(min_length=1, max_length=770)]


class _Condition(_Filter):
    column: _Dimension


class _Query(_Strict):
    table: str = Field(min_length=1, max_length=513, description='Tên đầy đủ từ describe_data, gồm cả schema nếu có.')
    metric: Literal['count', 'sum', 'avg', 'min', 'max', 'distinct', 'count_distinct']
    column: str | None = Field(default=None, min_length=1, max_length=256)
    group_by: _Dimension | Annotated[list[_Dimension], Field(min_length=1, max_length=_MAX_GROUPS)] | None = None
    filters: list[_Condition] = Field(default_factory=list, max_length=8)
    limit: int = Field(default=20, ge=1, le=_MAX_ROWS)


def _spec():
    schema = _Query.model_json_schema()
    schema['properties']['filters']['items'] = schema.pop('$defs')['_Condition']
    return dict(name='query_data', inputSchema=schema, description=(
        'Tổng hợp trên bảng được cấp quyền. Lấy tên chính xác từ describe_data. count đếm dòng, bỏ column. '
        'distinct hoặc count_distinct đếm giá trị khác NULL phân biệt của column trong bảng. '
        'sum, avg, min, max dùng column trong metrics. group_by nhận tối đa ba cột. '
        'Nhóm và lọc bằng cột gốc hoặc tên trong lookups. Các filters so sánh bằng, kết hợp AND.'))


def _safe(name):
    if not _visible(name) or name != name.strip() or re.search(r'\d{10,}', name):
        return False
    # The shared denylist matches singular words. Check plural field/table names as well.
    return not sensitive_name(re.sub(r's\b', '', _words(name)))


def _name(schema, table):
    return f'{schema}.{table}' if schema else table


class _Edge(NamedTuple):
    parent: str
    local: tuple[str, ...]
    remote: tuple[str, ...]


def _project(catalog, database):
    """Copy only usable columns and whole visible constraints. Never pass through comments or grants."""
    dialect = catalog['dialect']
    tables, fields, raw = {}, {}, {}
    for table in catalog['tables']:
        schema, name = table['schema_name'], table['name']
        if not _safe(name) or schema is not None and not _safe(schema):
            continue
        if dialect in ('clickhouse', 'mysql'):
            _require(schema == database)
        else:
            _require((schema is None) == (dialect == 'sqlite'))
        key = _name(schema, name)
        _require(key not in tables)
        cols = {}
        for c in table['columns']:
            if not _safe(c['name']) or c['kind'] not in ('integer', 'number', 'string', 'date'):
                continue
            dtype = c['type']
            if not re.fullmatch(r'[\w ]{1,64}(?:\([0-9, ]{1,16}\))?', dtype) or sensitive_name(dtype):
                dtype = c['kind'].upper()
            _require(c['name'] not in cols)
            cols[c['name']] = dict(name=c['name'], type=dtype, kind=c['kind'], nullable=bool(c['nullable']))
        if not cols:
            continue
        primary = table['primary_key']
        keys = _key_columns(table)
        metrics = [col for col, spec in cols.items() if spec['kind'] in ('integer', 'number')
                   and col not in keys and not _identifier(col)
                   and not re.search(r'\b(is|has|bool|boolean|flag|active|enabled)\b', _words(col))]
        tables[key] = dict(name=name, schema_name=schema, columns=list(cols.values()),
                           primary_key=list(primary) if set(primary) <= cols.keys() else [],
                           unique_keys=[list(k) for k in table['unique_keys'] if k and set(k) <= cols.keys()],
                           foreign_keys=[], metrics=metrics, lookups=[])
        fields[key], raw[key] = cols, table['foreign_keys']
    _require(tables)
    edges = {key: [] for key in tables}
    if dialect == 'clickhouse':  # A sorting key does not guarantee uniqueness.
        return tables, fields, edges
    for child, fks in raw.items():
        for fk in fks:
            schema = fk.get('schema_name') or tables[child]['schema_name']
            parent = _name(schema, fk['table'])
            if parent not in tables or parent == child:
                continue
            target = tables[parent]
            local = fk['columns']
            remote = fk['references'] or target['primary_key']
            if (not 0 < len(local) <= 16 or len(local) != len(remote) or len(local) != len(set(local))
                    or len(remote) != len(set(remote)) or not set(local) <= fields[child].keys()
                    or not set(remote) <= fields[parent].keys() or not any(set(k) == set(remote)
                    for k in [target['primary_key'], *target['unique_keys']])):
                continue
            if any(fields[child][a]['kind'] != fields[parent][b]['kind'] for a, b in zip(local, remote)):
                continue
            edge = _Edge(parent, tuple(local), tuple(remote))
            if edge not in edges[child]:
                edges[child].append(edge)
                tables[child]['foreign_keys'].append(dict(columns=list(local), references=list(remote),
                                                          schema_name=schema, table=target['name']))
    return tables, fields, edges


def _paths(root, edges):
    """Only expose one-to-one or many-to-one paths. A second path of ANY supported length is ambiguous."""
    paths = {}
    pending = [(root, (), {root})]
    visited = 0
    while pending:
        child, path, seen = pending.pop()
        for edge in edges[child]:
            visited += 1
            if visited > 1024:
                return {}  # A partial traversal cannot prove that a route is unique.
            if edge.parent in seen:
                continue
            route = (*path, edge)
            paths[edge.parent] = None if edge.parent in paths else route
            if len(route) < _MAX_HOPS:
                pending.append((edge.parent, route, seen | {edge.parent}))
    return {k: v for k, v in paths.items() if v}


def _value(value):
    if isinstance(value, Decimal):
        _require(value.is_finite())
        if value == value.to_integral_value():
            return int(value)
        rounded = float(value)
        return rounded if Decimal(str(rounded)) == value else str(value)
    if isinstance(value, (date, time, timedelta, UUID)):
        return str(value)
    if isinstance(value, str):
        _require(len(value) <= 128 and value.isprintable() and not re.search(r'@|\d{10,}', value))
    else:
        _require(value is None or type(value) is int or type(value) is float and math.isfinite(value))
    return value


class _Statement:
    """One compiled SELECT. SQL identifiers always come from the validated catalog."""
    def __init__(self, reader, query):
        self.dialect, self.reader, self.query = reader.dialect, reader, query
        self.params = {} if self.dialect == 'clickhouse' else []
        self.joins, self.invalid = [], []
        self.aliases = {query.table: 't0'}
        self.columns = []
        self.labels = {}
        self.sql = self._compile()

    def _quote(self, name):
        _require(_safe(name))
        delimiter = '`' if self.dialect in ('mysql', 'clickhouse') else '"'
        return delimiter + name + delimiter

    def _table(self, key):
        table = self.reader._tables[key]
        schema = table['schema_name'] or 'main'
        return self._quote(schema) + '.' + self._quote(table['name'])

    def _bind(self, value):
        if self.dialect == 'clickhouse':
            key = f'p{len(self.params)}'
            self.params[key] = value
            dtype = {int: 'Int64', float: 'Float64', str: 'String'}[type(value)]
            return '{' + key + ':' + dtype + '}'
        self.params.append(value)
        return '?' if self.dialect == 'sqlite' else '%s'

    def _field(self, key):
        root = self.query.table
        if key in self.reader._fields[root]:
            target, name = root, key
        else:
            target, _, name = key.rpartition('.')
            _require(key in self.reader._lookups[root])
            child = root
            for parent, local, remote in self.reader._paths[root][target]:
                if parent not in self.aliases:
                    alias = f't{len(self.aliases)}'
                    self.aliases[parent] = alias
                    source = self.aliases[child]
                    on = [f'{alias}.{self._quote(b)} = {source}.{self._quote(a)}' for a, b in zip(local, remote)]
                    self.joins.append(f" LEFT JOIN {self._table(parent)} AS {alias} ON " + ' AND '.join(on))
                child = parent
        spec = self.reader._fields[target][name]
        return f"{self.aliases[target]}.{self._quote(spec['name'])}", spec['kind']

    def _guard(self, field, kind):
        if self.dialect == 'sqlite':
            self.invalid.append(f'({field} IS NOT NULL AND NOT {_type_check(field, kind)})')

    def _measure(self):
        q = self.query
        if q.metric == 'count':
            _require(q.column is None)
            return 'COUNT(*)', 'count'
        _require(q.column in self.reader._fields[q.table])
        field, kind = self._field(q.column)
        self._guard(field, kind)
        if q.metric in ('distinct', 'count_distinct'):
            expression = f'uniqExact({field})' if self.dialect == 'clickhouse' else f'COUNT(DISTINCT {field})'
        else:
            _require(q.column in self.reader._tables[q.table]['metrics'])
            fn = q.metric + 'OrNull' if self.dialect == 'clickhouse' else q.metric.upper()
            expression = f'{fn}({field})'
        return expression, f'{q.metric}_{q.column}'

    def _compile(self):
        q = self.query
        expression, output = self._measure()
        dimensions = [q.group_by] if isinstance(q.group_by, str) else q.group_by or []
        _require(len(set(dimensions)) == len(dimensions) and output not in dimensions)
        self.columns = [*dimensions, output]
        self.labels = {d: d for d in dimensions}
        self.labels[output] = f'{_LABELS[q.metric]} {q.column or q.table}'
        selection, groups, conditions = [], [], []
        for d in dimensions:
            field, kind = self._field(d)
            self._guard(field, kind)
            groups.append(field)
            if kind == 'string' or self.dialect == 'sqlite' and kind == 'date':
                if self.dialect == 'postgres':
                    field = f'CAST({field} AS text)'
                fn = 'substringUTF8' if self.dialect == 'clickhouse' else 'substr'
                field = f'{fn}({field}, 1, 129)'
            selection.append(field)
        for condition in q.filters:
            field, kind = self._field(condition.column)
            _check_value(kind, condition.value)
            if self.dialect == 'sqlite':
                conditions.append(_type_check(field, kind))
            conditions.append(f'{field} = {self._bind(condition.value)}')
        selection.append(expression)
        if self.invalid:
            marker = ' OR '.join(self.invalid)
            selection.insert(0, f'MAX(CASE WHEN {marker} THEN 1 ELSE 0 END)')
        relation = self._table(q.table) + ' AS t0' + ''.join(self.joins)
        sql = f"SELECT {', '.join(selection)} FROM {relation}"
        if conditions:
            sql += ' WHERE ' + ' AND '.join(conditions)
        if groups:
            order = ', '.join(groups)
            # Invalid SQLite storage classes sort first, even on a truncated page.
            sql += f' GROUP BY {order} ORDER BY ' + ('1 DESC, ' if self.invalid else '') + order
        return sql + ' LIMIT ' + self._bind(q.limit + 1)

    def execute(self, conn):
        if self.dialect == 'clickhouse':
            rows = conn.query(self.sql, parameters=self.params, settings={
                'readonly': 1, 'max_execution_time': 10, 'max_result_rows': _MAX_ROWS + 1,
                'result_overflow_mode': 'throw', 'max_memory_usage': 268435456,
            }).result_rows
        elif self.dialect == 'sqlite':
            rows = conn.execute(self.sql, self.params).fetchall()
        else:
            with conn.cursor() as cursor:
                cursor.execute(self.sql, tuple(self.params))
                rows = cursor.fetchall()
        q = self.query
        result = []
        for row in rows:
            if self.invalid:
                _require(not row[0])
                row = row[1:]
            _require(len(row) == len(self.columns))
            result.append(dict(zip(self.columns, map(_value, row))))
        return dict(columns=self.columns, rows=result[:q.limit], row_count=min(len(result), q.limit),
                    more=len(result) > q.limit, column_labels=self.labels,
                    explanation=f'Tổng hợp từ {q.table} theo quyền đọc của kết nối hiện tại.')


def _signature(source, catalog):
    _require(source.dialect == catalog['dialect'] and source.dialect in ('sqlite', 'postgres', 'mysql', 'clickhouse'))
    data = json.dumps([source.dialect, source.database, catalog], sort_keys=True, allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


class LiveReader:
    is_demo = False

    def __init__(self, source, catalog=None):
        self._source, self.dialect, self.label = source, source.dialect, source.label
        if catalog is None:
            catalog = source.catalog()
        self.binding_id = _signature(source, catalog)
        self._tables, self._fields, edges = _project(catalog, source.database)
        self._paths, self._lookups = {}, {}
        for name, table in self._tables.items():
            paths = self._paths[name] = _paths(name, edges)
            lookups = self._lookups[name] = set()
            for parent in sorted(paths, key=lambda p: (len(paths[p]), p)):
                for col, spec in self._fields[parent].items():
                    if len(lookups) == _MAX_LOOKUPS:
                        break
                    key = f'{parent}.{col}'
                    lookups.add(key)
                    table['lookups'].append(dict(name=key, label=col, kind=spec['kind']))
        self.catalog = dict(dialect=self.dialect, tables=list(self._tables.values()))
        self.tool_spec = _spec()
        # Normalize each identifier only once. Prompt generation and no-key chat
        # share the same request-local index without caching private schema names globally.
        aliases = {'orders': 'don hang', 'customers': 'khach hang', 'products': 'san pham'}
        self._table_terms, self._column_terms = {}, {}
        for name, table in self._tables.items():
            short = _terms(table['name'])
            self._table_terms[name] = {_terms(name), short, aliases.get(short, short)}
            for col in self._fields[name]:
                if col not in self._column_terms:
                    self._column_terms[col] = _terms(col)
        self.questions = self._suggestions()

    def query(self, arguments):
        try:
            q = _Query.model_validate(arguments)
            _require(q.table in self._tables)
            statement = _Statement(self, q)
            with self._source.connection() as conn:
                _require(self.binding_id == _signature(self._source, self._source.inspect(conn)))
                result = statement.execute(conn)
                _require(self.binding_id == _signature(self._source, self._source.inspect(conn)))
                return result
        except Exception:
            # Validation and database errors can include user values, identifiers and driver details.
            raise ValueError(_ERROR) from None

    def _suggestions(self):
        candidates = []
        for name, table in self._tables.items():
            group = next((c['name'] for c in table['lookups'] if c['kind'] == 'string'), None)
            if not group and table['lookups']:
                group = table['lookups'][0]['name']
            col = table['metrics'][0] if table['metrics'] else None
            rank = (not group, not col, len(self._paths[name]), len(name))
            candidates.append((rank, name, col, group))
        prompts = []
        for _, name, col, group in sorted(candidates)[:4]:
            prompts.append(f'Có bao nhiêu dòng trong {name}?')
            if group:
                metric = f'Tổng {name}.{col}' if col else f'Đếm {name}'
                prompts.append(f'{metric} theo {group}?')
            if col:
                prompts.append(f'Tổng {name}.{col}?')
        questions = []
        for prompt in prompts:
            if self.local_plan(prompt):
                questions.append(prompt)
                if len(questions) == 3:
                    break
        return questions

    def local_plan(self, message):
        """Match complete, unambiguous templates only. Never drop an unknown filter or time range."""
        message = message.strip()
        if len(message) > 512 or not re.fullmatch(r'[\w .-]+\??', message):
            return None
        head, _, group = _terms(message).replace(' group by ', ' theo ').partition(' theo ')
        operations = {'co bao nhieu dong trong': 'count', 'co bao nhieu': 'count', 'dem': 'count',
                      'count': 'count', 'how many': 'count', 'tong': 'sum', 'sum': 'sum',
                      'trung binh': 'avg', 'avg': 'avg', 'min': 'min', 'nho nhat': 'min',
                      'max': 'max', 'lon nhat': 'max', 'distinct': 'distinct', 'dem phan biet': 'distinct',
                      'count distinct': 'count_distinct'}
        match = next((prefix for prefix in sorted(operations, key=len, reverse=True)
                      if head.startswith(prefix + ' ')), None)
        if not match:
            return None
        subject, metric = head[len(match) + 1:], operations[match]
        plans = []
        for name, table in self._tables.items():
            names = self._table_terms[name]
            if metric == 'count':
                columns = [None] if subject in names else []
            else:
                available = self._fields[name] if 'distinct' in metric else table['metrics']
                terms = {subject} | {subject[len(n) + 1:] for n in names if subject.startswith(n + ' ')}
                columns = [col for col in available if self._column_terms[col] in terms]
            if columns:
                dims = [*self._fields[name], *self._lookups[name]]
                groups = [d for d in dims if group == (self._column_terms.get(d) or _terms(d))] if group else [None]
                plans.extend(dict(table=name, metric=metric, column=col, group_by=d) for col in columns for d in groups)
                if len(plans) > 1:
                    return None
        return plans[0] if plans else None

    @staticmethod
    def format_local_answer(plan, result):
        if not result['rows']:
            answer = 'Không có nhóm phù hợp.'
        elif plan.get('group_by'):
            answer = 'Kết quả theo từng nhóm nằm trong bảng.'
            if result['more']:
                answer += f" Chỉ hiển thị {result['row_count']} nhóm đầu tiên."
        else:
            col = result['columns'][0]
            value = result['rows'][0][col]
            answer = ('Không có giá trị phù hợp.' if value is None
                      else f"{result['column_labels'][col]} là {value}.")
        return dict(answer=answer, tables=[result])
