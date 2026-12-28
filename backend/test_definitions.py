"""One formula for each measure, whoever writes the query."""
from types import SimpleNamespace
from unittest import TestCase

import duckdb
import sqlglot

from backend.mcp_middleware.ast_firewall import parse_and_validate_sql
from backend.mcp_middleware.auth_header import MiddlewareError
from backend.mcp_middleware.definitions import explain, guidance, is_measure
from backend.mcp_middleware.registry import (
    ALLOWED_COLUMNS_BY_VTABLE, BUSINESS_DEFINITIONS, UNAVAILABLE_MEASURES, VIRTUAL_TABLES)
from backend.mcp_middleware.view_rewriter import intersect_and_rewrite_ast

SCOPE = SimpleNamespace(
    grants=(), uid_keys=('101:1',), school_year_id=2026, username='u', role_code='R',
    allowed_school_ids_for_vtable=lambda name: [101], describe_vtable_scope=lambda name: name)


def sql_of(sql):
    return parse_and_validate_sql(sql).ast.sql(dialect='clickhouse')


class RegistryTests(TestCase):
    def test_every_rule_runs_on_each_of_its_tables(self):
        for name, spec in BUSINESS_DEFINITIONS.items():
            self.assertTrue(spec['label'] and spec['formula'].endswith('.'), name)
            columns = {c.name for c in sqlglot.parse_one(spec['sql_rule'], read='clickhouse').find_all(sqlglot.exp.Column)}
            for table in spec['tables']:
                with self.subTest(name, table=table):
                    self.assertLessEqual(columns | set(spec.get('per', [])), ALLOWED_COLUMNS_BY_VTABLE[table])
                    keys = ', '.join(spec.get('per', ['school_id']))
                    call = f"quy_uoc('{name}')"
                    query = (f'SELECT {keys}, {call} AS x FROM {table} GROUP BY {keys}' if is_measure(name)
                             else f'SELECT student_id FROM {table} WHERE {call}')
                    self.assertEqual(parse_and_validate_sql(query).definitions_used, [name])
        self.assertTrue(all(t['title'] for t in VIRTUAL_TABLES.values()))
        self.assertIn('chuyen_can', UNAVAILABLE_MEASURES)

    def test_prompt_names_only_readable_rules(self):
        text = guidance(['hierarchy_rollup'])
        self.assertIn('lop_yeu_nhat_xep_hang', text)
        self.assertNotIn('hoc_sinh_yeu_nguy_co', text)
        self.assertIn('chuyên cần', text)
        self.assertEqual(guidance(['org_hierarchy']), '')

    def test_reader_sees_the_formula(self):
        told = explain(['hoc_sinh_yeu_nguy_co', 'distinct_students'])
        self.assertIn('dưới 5', told[0]['formula'])
        self.assertEqual([t['provisional'] for t in told], [True, False])


class ExpandTests(TestCase):
    def test_columns_follow_the_alias(self):
        sql = sql_of("SELECT quy_uoc('distinct_students', a) AS n FROM subject_scores a JOIN weekly_remarks b "
                     "ON a.student_id = b.student_id WHERE quy_uoc('tut_diem_manh', a)")
        self.assertIn('uniqExact(a.student_id)', sql)
        self.assertIn('a.gk - a.ck', sql)
        self.assertNotIn('quy_uoc', sql)

    def test_refused(self):
        for sql, text in [
            ("SELECT student_id FROM subject_scores WHERE quy_uoc('la')", 'Không có quy ước'),
            ("SELECT student_id FROM subject_scores WHERE quy_uoc(ck)", 'Không có quy ước'),
            ("SELECT student_id FROM weekly_remarks WHERE quy_uoc('tut_diem_manh')", 'không áp dụng'),
            ("SELECT a.student_id FROM subject_scores a JOIN weekly_remarks b ON a.student_id = b.student_id "
             "WHERE quy_uoc('tut_diem_manh')", 'chưa rõ'),
            ("SELECT student_id, quy_uoc('diem_trung_binh_hoc_sinh') AS tb FROM student_all_subjects "
             'GROUP BY student_id', 'term_id'),
            ("SELECT quy_uoc('diem_trung_binh_hoc_sinh') AS tb FROM student_all_subjects WHERE term_id = 1",
             'student_id'),
        ]:
            with self.subTest(sql), self.assertRaises(MiddlewareError) as caught:
                parse_and_validate_sql(sql)
            self.assertIn(text, caught.exception.message)

    def test_grain_can_be_grouped_or_filtered(self):
        rule = "quy_uoc('diem_trung_binh_hoc_sinh')"
        for tail in ('GROUP BY student_id, term_id', 'WHERE term_id = 1 GROUP BY 1',
                     'WHERE term_id = 2 AND student_id = 7'):
            with self.subTest(tail):
                sql_of(f'SELECT student_id, {rule} AS tb FROM student_all_subjects {tail}')

    def test_figures(self):
        db = duckdb.connect()
        db.execute('CREATE TABLE t(student_id INT, term_id INT, is_numeric INT, gk DOUBLE, ck DOUBLE, term_avg DOUBLE, '
                   'achievement_level VARCHAR, pass_fail_grade VARCHAR)')
        db.executemany('INSERT INTO t VALUES (?, 1, ?, ?, ?, ?, ?, ?)', [
            (1, 1, 8, 4, 6, None, None), (1, 1, 7, 7, 8, None, None), (1, 0, None, None, None, None, 'D'),
            (2, 1, 5, 5, 5, None, None), (3, 0, None, None, None, None, 'CD'), (4, 1, 9, None, None, None, None)])

        def run(sql):
            ast = intersect_and_rewrite_ast(parse_and_validate_sql(sql), SCOPE).compiled_sql_clickhouse
            tree = sqlglot.parse_one(ast, read='clickhouse')
            for table in list(tree.find_all(sqlglot.exp.Table)):
                table.replace(sqlglot.exp.to_table('t', alias=table.alias))
            text = tree.sql(dialect='duckdb').replace('AVGIF(', 'avgIf(')
            return db.execute(text).fetchall()

        db.execute('CREATE MACRO avgIf(x, c) AS avg(CASE WHEN c THEN x END)')
        at_risk = 'SELECT DISTINCT student_id FROM subject_scores WHERE {} ORDER BY 1'
        self.assertEqual(run(at_risk.format("quy_uoc('hoc_sinh_yeu_nguy_co')")), [(1,), (3,)])
        # Student 4 has no final score yet. NOT must not lose that student.
        self.assertEqual(run(at_risk.format("NOT quy_uoc('hoc_sinh_yeu_nguy_co')")), [(1,), (2,), (4,)])
        self.assertEqual(run("SELECT student_id, quy_uoc('diem_trung_binh_hoc_sinh') AS tb FROM student_all_subjects "
                             'WHERE term_id = 1 GROUP BY student_id ORDER BY 1')[:2], [(1, 7.0), (2, 5.0)])
