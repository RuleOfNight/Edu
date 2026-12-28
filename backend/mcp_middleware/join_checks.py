"""Refuse a total that a join would inflate.

Joining a student to eight subject rows repeats the student eight times, so SUM over a
student column would be eight times too large. The data decides: every source with an
added up column is numbered, joined exactly as written, and must not appear twice.
"""
from sqlglot import exp

from .auth_header import MiddlewareError
from .pruning import sources_of
from .registry import VIRTUAL_TABLES

# Repeated rows do not change these.
STEADY = (exp.Max, exp.Min, exp.AnyValue, exp.ArgMax, exp.ArgMin, exp.ApproxDistinct)
STEADY_NAMES = ('uniq', 'any', 'min', 'max', 'argmin', 'argmax', 'groupuniqarray', 'groupbit')
CONDITIONAL = (exp.CombinedAggFunc, exp.CombinedParameterizedAgg)
ROW = 'join_probe_row'


def unsafe_join():
    raise MiddlewareError(
        'Phép nối có thể nhân số dòng. Hãy tổng hợp từng nguồn riêng theo đúng khóa '
        '(ví dụ trường, năm, học sinh) trước khi nối hoặc truy vấn riêng.',
        stage='STEP_3_JOIN_CARDINALITY', http_status=400,
    )


def unclear_column(name):
    raise MiddlewareError(
        f'Cột `{name}` trong hàm tổng hợp chưa rõ thuộc bảng nào. Hãy ghi `bí_danh.{name}`.',
        stage='STEP_3_JOIN_CARDINALITY', http_status=400,
    )


def _name(node):
    return str(node.name or node.sql_name()).lower()


def _steady(node):
    if isinstance(node, STEADY) or isinstance(node.this, exp.Distinct):
        return True
    name = _name(node)
    return name.startswith(STEADY_NAMES) or 'distinct' in name


def _inside(select, kind):
    """Nodes of this SELECT, leaving out those of the queries nested in it."""
    stack = [x for key, value in select.args.items() if key not in ('from_', 'from', 'joins', 'with_', 'with')
             for x in (value if isinstance(value, list) else [value]) if isinstance(x, exp.Expression)]
    while stack:
        node = stack.pop()
        if isinstance(node, (exp.Subquery, exp.Query)):
            continue
        if isinstance(node, kind):
            yield node
        stack.extend(node.iter_expressions())


def _amounts(node):
    """Columns that give a value, leaving out those only tested by a condition."""
    if isinstance(node, (exp.Subquery, exp.Query)):
        return
    if isinstance(node, exp.Column):
        yield node
        return
    if isinstance(node, exp.Case):
        parts = [x.args.get('true') for x in node.args['ifs']] + [node.args.get('default')]
    elif isinstance(node, exp.If):
        parts = [node.args.get('true'), node.args.get('false')]
    elif isinstance(node, exp.Anonymous) and node.name.lower() == 'multiif':
        args = node.expressions
        parts = args[1:-1:2] + args[-1:]
    elif isinstance(node, exp.Predicate) or isinstance(node, exp.CountIf):
        parts = []
    elif isinstance(node, CONDITIONAL) and 'if' in _name(node):
        parts = node.expressions[:-1]
    else:
        parts = node.iter_expressions()
    for part in parts:
        if part is not None:
            yield from _amounts(part)


def _columns(source, ctes):
    """Output names of a source, or None when they cannot be listed."""
    if isinstance(source, exp.Table):
        name = source.name.lower()
        if source.db:
            for spec in VIRTUAL_TABLES.values():
                if spec['clickhouse_view'].lower().endswith('.' + name):
                    return {c.lower() for c in spec['columns']}
            return None
        query = ctes.get(name)
    else:
        query = source.this
    while isinstance(query, (exp.Subquery, exp.SetOperation)):
        query = query.this
    if not isinstance(query, exp.Select) or query.is_star:
        return None
    return {p.alias_or_name.lower() for p in query.expressions}


def visible_ctes(select):
    """CTEs that can be read from here, in order."""
    found, node = [], select
    while node is not None:
        clause = node.args.get('with_') or node.args.get('with')
        if clause:
            before = []
            for cte in clause.expressions:
                if select is cte or select.find_ancestor(exp.CTE) is cte or _within(select, cte):
                    break
                before.append(cte)
            found = before + found
        node = node.parent
    return found


def _within(node, parent):
    while node is not None and node is not parent:
        node = node.parent
    return node is parent


def _owner(column, sources, ctes):
    table = column.table.lower()
    if table:
        return table if table in sources else unclear_column(column.name)
    lists = {alias: _columns(source, ctes) for alias, source in sources.items()}
    hits = [a for a, names in lists.items() if names and column.name.lower() in names]
    if len(hits) != 1 or None in lists.values():
        unclear_column(column.name)
    return hits[0]


def use_real_columns(query, select, keys):
    """WHERE may use an output name. A probe has no such output, so put the expression back."""
    outputs = {p.alias.lower(): p.this for p in select.expressions
               if isinstance(p, exp.Alias) and not p.find(exp.AggFunc, exp.Window)}
    for key in keys:
        clause = query.args.get(key)
        for column in list(clause.find_all(exp.Column)) if clause else []:
            meaning = outputs.get(column.name.lower())
            if not column.table and meaning is not None and column != meaning:
                column.replace(exp.paren(meaning.copy()))


def _probe(select, alias, by_group):
    """A query with a row when one row of this source appears twice after the join."""
    query = exp.Select(expressions=[exp.alias_(exp.Literal.number(1), 'hit')])
    for key in ('from_', 'from', 'joins', 'where', 'prewhere'):
        value = select.args.get(key)
        if value:
            query.set(key, [x.copy() for x in value] if isinstance(value, list) else value.copy())
    source = sources_of(query)[alias]
    inner = source.copy()
    inner.set('alias', None)
    number = exp.Window(this=exp.RowNumber(), over='OVER')
    numbered = exp.select(exp.Star(), exp.alias_(number, ROW)).from_(inner)
    source.replace(exp.Subquery(this=numbered, alias=exp.TableAlias(this=exp.to_identifier(alias))))
    # A row may appear once in each group: a student in each of eight subjects.
    row = exp.column(ROW, table=alias)
    group = select.args.get('group')
    keys = [k.copy() for k in group.expressions] if group and by_group else []
    for i, key in enumerate(keys):
        if isinstance(key, exp.Literal) and key.is_int:
            keys[i] = select.expressions[int(key.this) - 1].unalias().copy()
    query.set('group', exp.Group(expressions=[row, *keys]))
    use_real_columns(query, select, ('where', 'prewhere', 'group'))
    # An outer join leaves the number empty where nothing matched.
    query.set('having', exp.Having(this=exp.and_(
        exp.GT(this=exp.Count(this=exp.Star()), expression=exp.Literal.number(1)),
        exp.GT(this=row.copy(), expression=exp.Literal.number(0)))))
    query.set('limit', exp.Limit(expression=exp.Literal.number(1)))
    return query.sql(dialect='clickhouse')


def join_checks(ast):
    """Queries to run first. A row from any of them means the totals would be wrong."""
    done = []
    for select in ast.find_all(exp.Select):
        if not select.args.get('joins'):
            continue
        sources, wanted = None, []
        for node in _inside(select, exp.AggFunc):
            if isinstance(node.parent, exp.Window) and _name(node).endswith(('value', 'inframe', 'ntile')):
                continue
            if _steady(node):
                continue
            if sources is None:
                sources = sources_of(select)
                visible = visible_ctes(select)
                ctes = {c.alias.lower(): c.this for c in visible}
            used = {_owner(c, sources, ctes) for c in _amounts(node)}
            # Without a value of its own (COUNT, countIf) the rows are counted: some source
            # must still have one row each. So must one of the columns combined in a sum.
            used = used or {_owner(c, sources, ctes) for c in node.find_all(exp.Column)} or set(sources)
            by_group = not isinstance(node.parent, exp.Window)
            if (used, by_group) not in wanted:
                wanted.append((used, by_group))
        for used, by_group in wanted:
            parts = [_probe(select, alias, by_group) for alias in sorted(used)]
            sql = parts[0] if len(parts) == 1 else 'SELECT 1 AS hit FROM ' + ' CROSS JOIN '.join(
                f'({part}) AS p{i}' for i, part in enumerate(parts))
            if visible:
                sql = 'WITH ' + ', '.join(c.sql(dialect='clickhouse') for c in visible) + ' ' + sql
            if sql not in done:
                done.append(sql)
                yield sql
