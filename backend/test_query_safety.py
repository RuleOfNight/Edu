"""Queries that used to give a wrong figure without any error."""
import random
from types import SimpleNamespace
from unittest import TestCase

import duckdb
import sqlglot

from backend.mcp_middleware.ast_firewall import parse_and_validate_sql
from backend.mcp_middleware.auth_header import MiddlewareError
from backend.mcp_middleware.join_checks import join_checks
from backend.mcp_middleware.view_rewriter import intersect_and_rewrite_ast

ALL_YEARS = list(range(2020, 2036))
SCOPE = SimpleNamespace(
    grants=(), uid_keys=('101:1',), school_year_id=2026, username='u', role_code='R',
    allowed_school_ids_for_vtable=lambda name: [101, 102], describe_vtable_scope=lambda name: name,
)


def rewrite(sql):
    return intersect_and_rewrite_ast(parse_and_validate_sql(sql), SCOPE)


def read(sql, kind):
    params = rewrite(sql).bound_params
    return [params[k] for k in sorted(params) if k.endswith(kind)]


class PruningTests(TestCase):
    def terms(self, where):
        return read(f'SELECT student_id FROM subject_scores WHERE {where}', 'terms')[0]

    def test_only_conditions_that_always_hold_limit_the_term(self):
        for where, expected in [
            ('term_id = 1', [1]), ("term_id = 'HK2'", [2]), ('(ck < 5 AND 1 = term_id)', [1]),
            ('term_id IN (1, 2)', [1, 2]), ('term_id = 1 OR ck < 5', [1, 2]),
            ('NOT (term_id = 1)', [1, 2]), ('NOT term_id IN (1)', [1, 2]), ('term_id > 1', [1, 2]),
            ('student_id IN (SELECT student_id FROM subject_scores WHERE term_id = 1)', [1, 2]),
        ]:
            with self.subTest(where):
                self.assertEqual(self.terms(where), expected)

    def test_each_table_of_a_join_has_its_own_term(self):
        sql = ('SELECT a.ck, b.ck AS later FROM subject_scores a JOIN subject_scores b '
               'ON a.student_id = b.student_id AND a.subject_id = b.subject_id {}')
        self.assertEqual(read(sql.format('WHERE a.term_id = 1 AND b.term_id = 2'), 'terms'), [[1], [2]])
        self.assertEqual(read(sql.format('WHERE a.term_id = 1'), 'terms'), [[1], [1, 2]])
        self.assertEqual(read(sql.format('AND b.term_id = 2'), 'terms'), [[1, 2], [2]])
        left = sql.replace('JOIN', 'LEFT JOIN').format('AND a.term_id = 1 AND b.term_id = 2')
        self.assertEqual(read(left, 'terms'), [[1, 2], [2]])

    def test_schools(self):
        q = 'SELECT student_id FROM subject_scores WHERE '
        self.assertEqual(read(q + 'school_id = 101', 'schools'), [[101]])
        self.assertEqual(read(q + 'school_id = 101 OR school_id = 102', 'schools'), [[101, 102]])
        self.assertEqual(read(q + 'school_id = 999', 'schools'), [[101, 102]])

    def test_years(self):
        q = 'SELECT student_id FROM subject_scores WHERE '
        for where, expected in [
            ('ck < 5', [2026]), ('school_year_id = 2025', [2025]),
            ('school_year_id BETWEEN 2025 AND 2026', [2025, 2026]),
            ("school_year_label = '2024-2025'", [2025]), ("school_year_label LIKE '%2024-2025%'", [2025]),
            ('school_year_id = 2025 OR ck < 5', ALL_YEARS), ('school_year_id < 2026', ALL_YEARS),
            ('NOT school_year_id = 2026', ALL_YEARS),
        ]:
            with self.subTest(where):
                self.assertEqual(read(q + where, 'years')[0], expected)

    def test_a_year_does_not_cross_into_another_cte(self):
        cte = 'SELECT student_id, avg(ck) AS tb FROM subject_scores {} GROUP BY student_id'
        sql = (f"WITH cu AS ({cte.format('WHERE school_year_id = 2025')}), moi AS ({cte.format('')}) "
               'SELECT cu.student_id, moi.tb FROM cu JOIN moi ON cu.student_id = moi.student_id')
        self.assertEqual(read(sql, 'years'), [[2025], [2026]])

    def test_a_year_applies_to_tables_beside_and_below_it(self):
        beside = ('SELECT a.ck, b.skill_score FROM subject_scores a JOIN program_rubrics b '
                  'ON a.student_id = b.student_id WHERE {}')
        self.assertEqual(read(beside.format('a.school_year_id = 2025'), 'years'), [[2025]] * 2)
        self.assertEqual(read(beside.format('school_year_id = 2025'), 'years'), [[2025]] * 2)
        joined = beside.format('a.school_year_id = 2025 AND a.school_year_id = b.school_year_id')
        self.assertEqual(read(joined, 'years'), [[2025], ALL_YEARS])

    def test_a_table_without_alias_can_still_be_named(self):
        sql = rewrite('SELECT subject_scores.ck FROM subject_scores').compiled_sql_clickhouse
        self.assertIn('AS subject_scores', sql)


class Demo:
    """The compiled checks, run on small tables in DuckDB."""

    def __init__(self, tables):
        self.db = duckdb.connect()
        self.db.execute('CREATE SCHEMA ai_mcp')
        for name, (columns, rows) in tables.items():
            self.db.execute(f"CREATE TABLE ai_mcp.v_{name} ({', '.join(c + ' INTEGER' for c in columns)})")
            if rows:
                marks = ', '.join('?' * len(columns))
                self.db.executemany(f'INSERT INTO ai_mcp.v_{name} VALUES ({marks})', rows)

    def run(self, sql):
        return self.db.execute(sqlglot.transpile(sql, read='clickhouse', write='duckdb')[0]).fetchall()

    def safe(self, sql):
        ast = sqlglot.parse_one(sql.replace('$', 'ai_mcp.v_'), read='clickhouse')
        return not any(self.run(probe) for probe in join_checks(ast))


class JoinTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.demo = Demo({
            'homeroom_eval': (['student_id', 'term_id', 'classroom_id'], [(1, 1, 7), (2, 1, 7), (1, 2, 7)]),
            'program_rubrics': (['student_id', 'term_id', 'skill_score'], [(1, 1, 5), (2, 1, 9), (1, 2, 6)]),
            'subject_scores': (['student_id', 'term_id', 'subject_id', 'ck'],
                               [(1, 1, 1, 4), (1, 1, 2, 6), (2, 1, 1, 8), (2, 1, 2, 9), (1, 2, 1, 7)]),
        })

    def check(self, sql, expected):
        with self.subTest(sql):
            self.assertIs(self.demo.safe(sql), expected)

    def test_repeated_side_cannot_be_added_up(self):
        join = 'FROM $program_rubrics r JOIN $subject_scores s ON r.student_id = s.student_id AND r.term_id = s.term_id'
        self.check(f'SELECT sum(r.skill_score) {join}', False)
        self.check(f'SELECT avg(s.ck) {join}', True)
        self.check(f'SELECT max(r.skill_score), uniqExact(r.student_id), any(r.skill_score) {join}', True)
        self.check(f'SELECT count() {join}', True)
        self.check(f'SELECT sumIf(r.skill_score, s.ck < 5) {join}', False)
        self.check(f'SELECT sum(if(r.skill_score > s.ck, 1, 0)), countIf(s.ck < r.skill_score) {join}', True)
        self.check(f'SELECT sum(r.skill_score) {join} WHERE s.subject_id = 1', True)
        self.check(f'SELECT s.subject_id, sum(r.skill_score) {join} GROUP BY s.subject_id', True)
        self.check(f'SELECT s.subject_id AS mon, sum(r.skill_score) {join} GROUP BY 1', True)
        self.check(f'SELECT r.term_id, sum(r.skill_score) {join} GROUP BY r.term_id', False)
        self.check(f'SELECT s.subject_id, sum(r.skill_score) OVER () AS t {join}', False)

    def test_ctes_and_derived_tables_are_checked(self):
        for source in ('(SELECT student_id, subject_id FROM $subject_scores WHERE term_id = 1)',):
            query = 'SELECT sum(r.skill_score) FROM $program_rubrics r JOIN {} d ON d.student_id = r.student_id'
            self.check(query.format(source), False)
            self.check(f'WITH x AS {source} ' + query.format('x'), False)
        mean = '(SELECT student_id, avg(ck) AS tb FROM $subject_scores WHERE term_id = 1 GROUP BY student_id)'
        self.check(f'SELECT avg(d.tb) FROM $homeroom_eval h JOIN {mean} d ON d.student_id = h.student_id '
                   'WHERE h.term_id = 1', True)

    def test_many_to_many_count_and_three_tables(self):
        self.check('SELECT count() FROM $program_rubrics r JOIN $subject_scores s ON r.student_id = s.student_id', False)
        self.check('SELECT sum(r.skill_score) FROM $homeroom_eval h '
                   'JOIN $program_rubrics r ON r.student_id = h.student_id AND r.term_id = h.term_id '
                   'JOIN $subject_scores s ON s.student_id = h.student_id AND s.term_id = h.term_id', False)
        self.check('SELECT sum(r.skill_score) FROM $homeroom_eval h '
                   'JOIN $program_rubrics r ON r.student_id = h.student_id AND r.term_id = h.term_id', True)

    def test_a_class_average_beside_each_mark(self):
        self.check('WITH m AS (SELECT subject_id, avg(ck) AS tb FROM $subject_scores GROUP BY subject_id) '
                   'SELECT s.student_id, sum(CASE WHEN s.ck < m.tb THEN 1 ELSE 0 END), avg(s.ck - m.tb) '
                   'FROM $subject_scores s JOIN m ON m.subject_id = s.subject_id GROUP BY s.student_id', True)

    def test_unmatched_rows_of_an_outer_join(self):
        self.check('SELECT sum(r.skill_score) FROM $homeroom_eval h LEFT JOIN $program_rubrics r '
                   'ON r.student_id = h.student_id AND r.term_id = h.term_id AND r.skill_score > 100', True)

    def test_output_names_in_where(self):
        self.check('SELECT r.skill_score + 1 AS diem, count() FROM $homeroom_eval h JOIN $program_rubrics r '
                   'ON r.student_id = h.student_id AND r.term_id = h.term_id WHERE diem > 5 GROUP BY diem', True)

    def test_unclear_columns_ask_for_an_alias(self):
        with self.assertRaisesRegex(MiddlewareError, 'bí_danh.term_id'):
            self.demo.safe('SELECT sum(term_id) FROM $homeroom_eval h JOIN $program_rubrics r '
                           'ON r.student_id = h.student_id')

    def test_random_joins_against_the_real_totals(self):
        """An accepted SUM must equal the sum over distinct rows that take part."""
        rng, accepted, refused = random.Random(7), 0, 0
        for _ in range(60):
            tables = {}
            for name in 'abc':
                rows = [(i, rng.randrange(3), rng.randrange(3), rng.randrange(1, 9)) for i in range(rng.randrange(1, 6))]
                tables[name] = (['id', 'k', 'g', 'v'], rows)
            demo = Demo(tables)
            for _ in range(4):
                keys = lambda x, y: ' AND '.join(f'{x}.{c} = {y}.{c}' for c in rng.choice([['k'], ['k', 'g'], ['id']]))
                source = f"$a a {rng.choice(['', 'LEFT '])}JOIN $b b ON {keys('a', 'b')}"
                if rng.random() < .5:
                    source += f" {rng.choice(['', 'LEFT '])}JOIN $c c ON {keys(rng.choice('ab'), 'c')}"
                if rng.random() < .5:
                    source += f" WHERE a.v > {rng.randrange(5)}"
                pick = rng.choice('ab')
                sql = f'SELECT sum({pick}.v) FROM {source}'
                if not demo.safe(sql):
                    refused += 1
                    continue
                accepted += 1
                body = source.replace('$', 'ai_mcp.v_')
                total = demo.run(f'SELECT sum({pick}.v) FROM {body}')
                true = demo.run(f'SELECT sum(v) FROM (SELECT DISTINCT {pick}.id, {pick}.v FROM {body}) AS d')
                self.assertEqual(total, true, sql)
        self.assertGreater(min(accepted, refused), 30)


class FirewallTests(TestCase):
    def refused(self, sql, rule):
        with self.subTest(sql), self.assertRaises(MiddlewareError) as caught:
            parse_and_validate_sql(sql)
        self.assertEqual(caught.exception.details.get('rule'), rule)

    def test_unlisted_functions(self):
        for call in ['hostName()', 'currentUser()', 'version()', "readWKT('x')", "generateUUIDv4()",
                     "evil(ck)", "urlCluster('x','y')"]:
            self.refused(f'SELECT {call} AS x FROM subject_scores', 'FUNCTION_ALLOWLIST')
        self.refused("SELECT dictGet('a','b',1) AS x FROM subject_scores", 'BLOCKED_FUNCTION')

    def test_usual_functions(self):
        for expr in ['round(avg(ck), 2)', 'countIf(ck < 5)', 'uniqExactIf(student_id, ck < 5)', 'quantile(0.5)(ck)',
                     'sum(ck) / nullIf(count(ck), 0)', "multiIf(max(ck) > 8, 'G', 'K')", 'median(ck)',
                     'toFloat64(sum(ck))', 'row_number() OVER (ORDER BY sum(ck))', 'topK(3)(subject_name)',
                     'stddevPop(ck)', 'groupArray(ck)', 'argMax(subject_name, ck)', 'avgOrNull(ck)',
                     'coalesce(avg(ck), 0)', 'countDistinct(student_id)', 'arraySum(groupArray(ck))']:
            with self.subTest(expr):
                parse_and_validate_sql(f'SELECT {expr} AS x FROM subject_scores')

    def test_names_stay_whole(self):
        base = 'FROM subject_scores'
        for sql in [
            f'SELECT student_name AS ten {base}', f'SELECT substring(student_name, 1, 3) AS x {base}',
            f"SELECT concat(student_name, '-') AS student_name {base}", f'SELECT any(student_name) {base}',
            f'SELECT upper(student_name) AS student_name {base}',
            f'SELECT groupArray((student_name, ck)) AS student_name {base}',
            f'SELECT if(ck < 5, student_name, subject_name) AS student_name {base}',
            f'SELECT (SELECT any(student_name) AS student_name {base}) AS x {base}',
            f'SELECT subject_name {base} UNION ALL SELECT student_name {base}',
            f'WITH a AS (SELECT student_name AS x {base}) SELECT x FROM a',
        ]:
            self.refused(sql, 'STUDENT_NAME_STAYS_WHOLE')

    def test_ordinary_use_of_names(self):
        base = 'FROM subject_scores'
        for sql in [
            f'SELECT student_name, ck {base} ORDER BY student_name', f'SELECT s.student_name {base} AS s',
            f'SELECT DISTINCT student_name {base}',
            f'SELECT student_id, any(student_name) AS student_name, avg(ck) AS tb {base} GROUP BY student_id',
            f'SELECT groupArray(student_name) AS student_name {base}',
            f"SELECT ck {base} WHERE student_name ILIKE '%An%' OR lower(student_name) = 'x'",
            f'SELECT uniqExact(student_name) AS n, count(DISTINCT student_name) AS m {base}',
            f'SELECT student_name, count() AS n {base} GROUP BY student_name HAVING count() > 1',
            f'WITH a AS (SELECT student_name, ck {base}) SELECT * FROM a',
            f'SELECT student_name {base} UNION ALL SELECT student_name {base}',
            f'SELECT ck, row_number() OVER (PARTITION BY student_name ORDER BY ck) AS stt {base}',
        ]:
            with self.subTest(sql):
                parse_and_validate_sql(sql)
