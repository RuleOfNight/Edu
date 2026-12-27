"""Check direct equality joins using only the two views already scoped by the rewriter."""
from sqlglot import exp
from .auth_header import MiddlewareError


def unsafe_join():
    raise MiddlewareError(
        'Phép nối có thể nhân số dòng. Hãy tổng hợp từng nguồn riêng theo đúng khóa '
        '(ví dụ trường, năm, học sinh) trước khi nối hoặc truy vấn riêng.',
        stage='STEP_3_JOIN_CARDINALITY', http_status=400,
    )


def join_checks(ast):
    for select in ast.find_all(exp.Select):
        joins = select.args.get('joins') or []
        if not joins or not select.find(exp.AggFunc):
            continue
        base = select.args.get('from_') or select.args.get('from')
        left = base.this if base else None
        for join in joins:
            right = join.this
            # Derived tables/CTEs have their own grouping and need separate reasoning.
            if not all(isinstance(t, exp.Table) and t.db == 'ai_mcp' for t in (left, right)):
                continue
            if len(joins) > 1:
                unsafe_join()
            pairs = [(col, col) for col in join.args.get('using') or []]
            on = join.args.get('on')
            if on:
                for cond in on.flatten() if isinstance(on, exp.And) else [on]:
                    if not isinstance(cond, exp.EQ) or not all(isinstance(c, exp.Column) for c in (cond.left,cond.right)):
                        unsafe_join()
                    x,y = cond.left,cond.right
                    if x.table == right.alias:
                        x,y = y,x
                    if not x.table or not y.table or (x.table,y.table) != (left.alias,right.alias):
                        unsafe_join()
                    pairs.append((x,y))
            if not pairs:
                unsafe_join()
            sides = []
            for idx,table in enumerate((left,right)):
                cols = ', '.join(pair[idx].sql(dialect='clickhouse') for pair in pairs)
                sides.append(f'SELECT tuple({cols}) AS join_key FROM {table.sql(dialect="clickhouse")} GROUP BY {cols} HAVING count() > 1')
            yield f'SELECT 1 FROM ({sides[0]}) WHERE join_key IN ({sides[1]}) LIMIT 1'
