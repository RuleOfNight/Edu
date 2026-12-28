"""The source line is read from the same rows as the answer."""
import re
from types import SimpleNamespace
from unittest import TestCase

import duckdb
import sqlglot
from sqlglot import exp

from backend.mcp_middleware.ast_firewall import parse_and_validate_sql
from backend.mcp_middleware.source_note import read_sources
from backend.mcp_middleware.view_rewriter import intersect_and_rewrite_ast

SCOPE = SimpleNamespace(
    grants=(), uid_keys=('101:1',), school_year_id=2026, username='u', role_code='R',
    allowed_school_ids_for_vtable=lambda name: [101], describe_vtable_scope=lambda name: name)


class SourceNoteTests(TestCase):
    def setUp(self):
        self.db = duckdb.connect()
        self.db.execute('''CREATE MACRO firstUniq(n, x) AS list_slice(list_distinct(list(x)), 1, n);
            CREATE MACRO uniqExact(x) AS count(DISTINCT x);
            CREATE TABLE v_subject_scores(school_id INT, school_name VARCHAR, school_year_id INT, school_year_label VARCHAR,
                term_id INT, classroom_id INT, classroom_name VARCHAR, subject_id INT, subject_name VARCHAR,
                student_id INT, ck DOUBLE);
            CREATE TABLE v_weekly_remarks AS SELECT school_id, school_name, school_year_id, school_year_label,
                classroom_id, classroom_name, student_id, 1 AS need_attention FROM v_subject_scores''')
        rows = [(101, 'Cầu Giấy', 2026, '2025-2026', 1, c, f'10A{c}', s, f'Môn {s}', c * 10 + p, 4.0 + p)
                for c in (1, 2) for s in (1, 2) for p in (0, 1, 2)]
        self.db.executemany('INSERT INTO v_subject_scores VALUES (?,?,?,?,?,?,?,?,?,?,?)', rows)
        self.db.execute('''INSERT INTO v_weekly_remarks SELECT DISTINCT school_id, school_name, school_year_id,
            school_year_label, classroom_id, classroom_name, student_id, 1 FROM v_subject_scores WHERE classroom_id = 1''')

    def run_sql(self, sql):
        tree = sqlglot.parse_one(re.sub(r'groupUniqArray\((\d+)\)\(', r'firstUniq(\1, ', sql), read='clickhouse')
        for table in list(tree.find_all(exp.Table)):
            if table.db == 'ai_mcp':
                table.replace(exp.to_table(table.this.name, alias=table.alias))
        result = self.db.execute(tree.sql(dialect='duckdb'))
        names = [c[0] for c in result.description]
        return dict(rows=[dict(zip(names, row)) for row in result.fetchall()])

    def notes(self, sql, run=None):
        rewrite = intersect_and_rewrite_ast(parse_and_validate_sql(sql), SCOPE)
        return read_sources(rewrite.source_probes, run or self.run_sql)

    def test_counts_follow_the_conditions(self):
        note, = self.notes("SELECT student_id, ck AS diem FROM subject_scores WHERE classroom_name = '10A1' "
                           'AND subject_id = 2 AND diem < 6')
        self.assertEqual((note['title'], note['classes'], note['subjects'], note['terms'], note['years']),
                         ('Điểm môn học', ['10A1'], ['Môn 2'], [1], ['2025-2026']))
        self.assertEqual(note['students_total'], 2)

    def test_join_counts_only_rows_that_joined(self):
        scores, remarks = self.notes('SELECT a.student_id FROM subject_scores a JOIN weekly_remarks b '
                                     'ON a.student_id = b.student_id WHERE a.subject_id = 1')
        self.assertEqual([scores['title'], remarks['title']], ['Điểm môn học', 'Nhận xét tuần'])
        self.assertEqual((scores['classes'], scores['students_total']), (['10A1'], 3))

    def test_cte_and_empty(self):
        inner = self.notes('WITH t AS (SELECT classroom_id, avg(ck) AS tb FROM subject_scores GROUP BY classroom_id) '
                           'SELECT tb FROM t')
        self.assertEqual([(n['title'], n['students_total']) for n in inner], [('Điểm môn học', 6)])
        empty, = self.notes('SELECT ck FROM subject_scores WHERE student_id = 999')
        self.assertEqual(empty['row_total'], 0)

    def test_a_failed_probe_never_breaks_the_answer(self):
        def broken(_):
            raise RuntimeError
        self.assertEqual(self.notes('SELECT ck FROM subject_scores', broken), [{'title': 'Điểm môn học'}])
