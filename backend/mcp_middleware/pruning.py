"""Decide which years, terms and schools a view has to read.

The views take these values as parameters. A value may only be left out when the query
itself drops its rows, so only conditions joined by AND at the top of a WHERE or ON count.
A condition under OR or NOT, or inside a nested query, limits nothing for the outer one.
"""
from __future__ import annotations

import re

from sqlglot import exp

ALL_YEARS = frozenset(range(2020, 2036))
YEAR_ID, YEAR_LABEL = 'school_year_id', 'school_year_label'
YEAR_RE = re.compile(r'20\d{2}\s*[-–/]\s*(20\d{2})')


def conjuncts(node):
    if node is None:
        return
    node = node.unnest()
    if isinstance(node, exp.And):
        yield from conjuncts(node.this)
        yield from conjuncts(node.expression)
    else:
        yield node


def enclosing_select(node):
    return node.find_ancestor(exp.Select)


def sources_of(select):
    """The tables and subqueries a SELECT reads, by alias."""
    start = select.args.get('from_') or select.args.get('from')
    items = [start.this] if start else []
    items += [join.this for join in select.args.get('joins') or []]
    return {item.alias_or_name.lower(): item for item in items}


def _ints(items):
    if items and all(isinstance(x, exp.Literal) and x.is_int for x in items):
        return {int(x.this) for x in items}
    return None


def _years(labels):
    found = set()
    for label in labels:
        match = YEAR_RE.search(label)
        if not match:
            return None
        found.add(int(match[1]))
    return found


def _limit(node, name):
    """(column, values) when a condition limits the column to a fixed set."""
    if isinstance(node, exp.EQ):
        column, other = node.this, [node.expression]
        if not isinstance(column, exp.Column):
            column, other = node.expression, [node.this]
    elif isinstance(node, exp.In):
        column, other = node.this, node.expressions
    elif isinstance(node, (exp.Between, exp.Like, exp.ILike)):
        column, other = node.this, []
    else:
        return None
    if not isinstance(column, exp.Column):
        return None
    if column.name.lower() == name:
        if isinstance(node, exp.Between):
            ends = _ints([node.args['low'], node.args['high']])
            low, high = (int(node.args[k].this) for k in ('low', 'high')) if ends else (0, -1)
            values = {y for y in ALL_YEARS if low <= y <= high} if ends else None
        else:
            values = _ints(other)
    elif name == YEAR_ID and column.name.lower() == YEAR_LABEL:
        if isinstance(node, (exp.Like, exp.ILike)):
            other = [node.expression]
        texts = [x.this for x in other if isinstance(x, exp.Literal) and x.is_string]
        values = _years(texts) if other and len(texts) == len(other) else None
    else:
        return None
    return (column, values) if values is not None else None


def _conditions(select):
    """(condition, aliases it may limit). None stands for every source."""
    for key in ('where', 'prewhere'):
        clause = select.args.get(key)
        if clause:
            for node in conjuncts(clause.this):
                yield node, None
    for join in select.args.get('joins') or []:
        side = (join.side or '').upper()
        # An outer join keeps the rows of its other side even when ON is false.
        aliases = {'': None, 'LEFT': {join.this.alias_or_name.lower()}}.get(side, set())
        for node in conjuncts(join.args.get('on')):
            yield node, aliases


def _renamed(select, name):
    """ClickHouse reads an output alias before a column of the same name."""
    return any(isinstance(p, exp.Alias) and p.alias.lower() == name
               and not (isinstance(p.this, exp.Column) and p.this.name.lower() == name)
               for p in select.expressions)


def limits(select, name, alias=None):
    """Values the SELECT keeps for one source, or for any source when alias is None."""
    names = {name, YEAR_LABEL} if name == YEAR_ID else {name}
    if any(_renamed(select, n) for n in names):
        return None
    single = len(sources_of(select)) == 1
    found = None
    for node, aliases in _conditions(select):
        hit = _limit(node, name)
        if not hit:
            continue
        table = hit[0].table.lower()
        if alias is not None:
            if table != alias and not (single and not table):
                continue
            if aliases is not None and alias not in aliases:
                continue
            found = hit[1] if found is None else found & hit[1]
        else:
            found = (found or set()) | hit[1]
    return found


def _mentions(select, names, alias):
    """Whether another condition on this source uses the column in a way not understood."""
    parts = [select.args.get(k) for k in ('where', 'prewhere')]
    parts += [join.args.get('on') for join in select.args.get('joins') or []]
    for part in filter(None, parts):
        for column in part.find_all(exp.Column):
            if column.name.lower() not in names or column.table.lower() not in ('', alias):
                continue
            node = column.parent
            plain = _limit(node, YEAR_ID) if isinstance(node, exp.Expression) else None
            if column.table or plain is None or not _top(node, part):
                return True
    return False


def _top(node, part):
    return any(node is x for x in conjuncts(getattr(part, 'this', None)
                                          if isinstance(part, (exp.Where, exp.PreWhere)) else part))


def values_for(table, name, allowed):
    """Values of one column that this table has to return. All of them when unsure."""
    select = enclosing_select(table)
    found = select and limits(select, name, table.alias_or_name.lower())
    return sorted(set(allowed) & found) if found and set(allowed) & found else sorted(allowed)


def years_for(table, default):
    """Years for one table. A query that names no year means the current one."""
    select = enclosing_select(table)
    if select is None:
        return [default]
    alias = table.alias_or_name.lower()
    own = limits(select, YEAR_ID, alias)
    if own is not None:
        return sorted(own & ALL_YEARS) or [default]
    if _mentions(select, (YEAR_ID, YEAR_LABEL), alias):
        # The query filters by year in its own way (OR, >=, a join). It will drop the rest.
        return sorted(ALL_YEARS)
    # Otherwise take the year named beside this table, then by the queries around it.
    while select is not None:
        near = limits(select, YEAR_ID)
        if near:
            return sorted(near & ALL_YEARS) or [default]
        select = enclosing_select(select)
    return [default]
