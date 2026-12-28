"""Put the shared formulas into a query.

The model writes quy_uoc('name') and the server replaces it with the rule kept in
semantic_registry.yaml. Two questions about the same measure then use the same formula.
"""
from __future__ import annotations

import sqlglot
from sqlglot import exp

from .auth_header import MiddlewareError
from .pruning import enclosing_select, limits, sources_of
from .registry import BUSINESS_DEFINITIONS, UNAVAILABLE_MEASURES, VIRTUAL_TABLES

CALL = 'quy_uoc'


def _parse(name):
    return sqlglot.parse_one(BUSINESS_DEFINITIONS[name]['sql_rule'], read='clickhouse')


def is_measure(name):
    """A measure adds up rows. Any other rule is a condition on one row."""
    return _parse(name).find(exp.AggFunc) is not None


def _refuse(message, hint):
    raise MiddlewareError(message, stage='STEP_2_AST_FIREWALL', http_status=400,
                          details={'rule': 'BUSINESS_DEFINITION', 'recovery_hint': hint})


def _text(node):
    return node.this if isinstance(node, exp.Literal) and node.is_string else None


def _source(select, alias, name):
    sources = sources_of(select) if select else {}
    if alias is None and len(sources) == 1:
        alias = next(iter(sources))
    if alias not in sources:
        _refuse(f"`{CALL}('{name}')` chưa rõ áp dụng cho bảng nào.",
                f"Write {CALL}('{name}', alias) with an alias from FROM or JOIN of the same SELECT.")
    return alias, sources[alias]


def _grouped(select):
    group = select.args.get('group')
    found = set()
    for key in group.expressions if group else []:
        if isinstance(key, exp.Literal) and key.is_int and 0 < int(key.this) <= len(select.expressions):
            key = select.expressions[int(key.this) - 1].unalias()
        if isinstance(key, exp.Column):
            found.add(key.name.lower())
    return found


def _check_grain(select, alias, name):
    """A term average mixes two terms unless the query keeps them apart."""
    grouped = _grouped(select)
    for column in BUSINESS_DEFINITIONS[name].get('per', []):
        if column not in grouped and len(limits(select, column, alias) or ()) != 1:
            _refuse(f"Quy ước `{name}` tính riêng theo `{column}`.",
                    f'GROUP BY {column}, or filter {column} to one value.')


def expand(ast):
    """Replace every quy_uoc call in place. Return the names used, in order."""
    used = []
    for call in list(ast.find_all(exp.Anonymous)):
        if call.name.lower() != CALL:
            continue
        args = [_text(a) if i == 0 or not isinstance(a, exp.Column) else a.name.lower()
                for i, a in enumerate(call.expressions)]
        name = args[0] if args else None
        if name not in BUSINESS_DEFINITIONS or len(args) > 2 or (len(args) == 2 and not args[1]):
            _refuse(f'Không có quy ước `{name}`.', 'Defined names: ' + ', '.join(BUSINESS_DEFINITIONS))
        select = enclosing_select(call)
        alias, source = _source(select, args[1].lower() if len(args) == 2 else None, name)
        if isinstance(source, exp.Table) and source.name.lower() in VIRTUAL_TABLES:
            allowed = BUSINESS_DEFINITIONS[name]['tables']
            if source.name.lower() not in allowed:
                _refuse(f'Quy ước `{name}` không áp dụng cho bảng `{source.name}`.', 'Use it on: ' + ', '.join(allowed))
        rule = _parse(name)
        if rule.find(exp.AggFunc):
            _check_grain(select, alias, name)
        else:
            # A missing score is not a match, and NOT must keep that student.
            rule = exp.Coalesce(this=rule, expressions=[exp.false()])
        for column in list(rule.find_all(exp.Column)):
            column.set('table', exp.to_identifier(alias))
        rule = exp.paren(rule)
        if call is ast:
            return used
        call.replace(rule)
        if name not in used:
            used.append(name)
    return used


def explain(names):
    """What the reader is told about the formulas behind an answer."""
    return [dict(label=spec['label'], formula=spec['formula'], provisional=bool(spec.get('provisional')))
            for spec in (BUSINESS_DEFINITIONS[n] for n in names)]


def guidance(allowed):
    """Names for the prompt, limited to rules on tables this person may read."""
    names = [n for n, spec in BUSINESS_DEFINITIONS.items() if set(spec['tables']) & set(allowed)]
    if not names:
        return ''
    row = [n for n in names if not is_measure(n)]
    total = [n for n in names if n not in row]
    text = (f"\nShared formulas. In SQL write {CALL}('name'), or {CALL}('name', alias) after a join. Never retype "
            'their thresholds. Use your own criterion only if the user states one. ')
    if row:
        text += 'Row conditions: ' + ', '.join(row) + '. '
    if total:
        text += 'Aggregates: ' + ', '.join(total) + '. '
    if UNAVAILABLE_MEASURES:
        text += 'Not recorded in this source, so say so and never estimate: ' + ', '.join(
            spec['label'] for spec in UNAVAILABLE_MEASURES.values()) + '.'
    return text
