"""Keep a person's name in the column called `student_name`.

The chat replaces names by codes before a result reaches the model, and finds them by that
column. A name that is cut, joined to other text or renamed would pass unnoticed.
"""
from sqlglot import exp

from .auth_header import MiddlewareError

NAME = 'student_name'
# The result is still a whole name, or a list of whole names.
WHOLE = (exp.Paren, exp.Min, exp.Max, exp.AnyValue, exp.ArgMax, exp.ArgMin, exp.Distinct,
         exp.Filter, exp.FirstValue, exp.LastValue, exp.Lag, exp.Lead, exp.ArrayAgg)
WHOLE_NAMES = {'any', 'anylast', 'grouparray', 'groupuniqarray', 'laginframe', 'leadinframe',
               'anyif', 'anylastif', 'minif', 'maxif', 'argminif', 'argmaxif',
               'grouparrayif', 'groupuniqarrayif'}
# The result says something about the name without containing it.
ABOUT = (exp.Predicate, exp.Count, exp.CountIf, exp.ApproxDistinct, exp.Connector, exp.Not)
PLACES = (exp.Where, exp.PreWhere, exp.Having, exp.Join, exp.Group, exp.Order, exp.Ordered, exp.Qualify)


def refuse(reason):
    raise MiddlewareError(
        f'Cột `{NAME}` {reason}. Chỉ được chọn nguyên tên, lọc, nhóm, sắp xếp hoặc đếm.',
        stage='STEP_2_NAME_RULES', http_status=400,
        details={'rule': 'STUDENT_NAME_STAYS_WHOLE',
                 'recovery_hint': f'Select {NAME} as is, or any({NAME}) AS {NAME}. '
                                  'Do not cut, concatenate or rename it.'},
    )


def _follow(node):
    """Walk up from a name to where it is used."""
    came, changed = node, False
    parent = node.parent
    while parent is not None:
        if isinstance(parent, exp.Alias):
            if parent.alias.lower() != NAME:
                refuse(f'không được đổi tên thành `{parent.alias}`')
        elif isinstance(parent, exp.Window):
            if came is not parent.this:
                return
        elif isinstance(parent, (*PLACES, *ABOUT)):
            return
        elif isinstance(parent, exp.Select):
            if changed:
                refuse('không được cắt, ghép hoặc biến đổi')
            if came.alias_or_name.lower() != NAME and not isinstance(came, exp.Distinct):
                refuse(f'cần giữ tên cột, ví dụ any({NAME}) AS {NAME}')
        elif isinstance(parent, exp.Subquery):
            if isinstance(parent.parent, (exp.From, exp.Join, exp.SetOperation)):
                return
        elif isinstance(parent, (exp.CTE, exp.SetOperation)):
            return
        elif isinstance(parent, exp.Tuple):
            if isinstance(parent.find_ancestor(exp.In, exp.EQ, exp.Group, exp.Select), exp.Select):
                refuse('không được gộp vào cột khác')
        elif isinstance(parent, exp.Func) and str(parent.name).lower().startswith(('uniq', 'count')):
            return
        elif not isinstance(parent, WHOLE) and str(getattr(parent, 'name', '')).lower() not in WHOLE_NAMES:
            # Fine inside a filter, not in the output.
            changed = True
        came, parent = parent, parent.parent


def _positions(query):
    query = query.unnest() if isinstance(query, exp.Subquery) else query
    if isinstance(query, exp.SetOperation):
        return _positions(query.this)
    if query.is_star:
        return None
    return {i for i, p in enumerate(query.expressions) if p.alias_or_name.lower() == NAME}


def check_names(ast):
    names = [c for c in ast.find_all(exp.Column) if c.name.lower() == NAME]
    if not names:
        return
    for column in names:
        _follow(column)
    for alias in ast.find_all(exp.TableAlias):
        if alias.args.get('columns'):
            refuse('không dùng được khi đặt lại tên cột của CTE')
    # UNION matches columns by position and keeps the names of the first part.
    for union in ast.find_all(exp.SetOperation):
        left, right = _positions(union.this), _positions(union.expression)
        if left is None or right is None or left != right:
            refuse('phải ở cùng vị trí trong mọi phần của UNION')
