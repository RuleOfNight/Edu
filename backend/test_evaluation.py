"""The question set stays valid, and the marking accepts right answers only."""
import re
from unittest import TestCase

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.qualify import qualify

from backend.analytics_engine import INIT_SQL_PATH
from backend.evaluation.__main__ import expected_of, fill, has_number, load_cases, mark, report_cases


def columns():
    text = re.sub(r'--[^\n]*', '', INIT_SQL_PATH.read_text('utf8'))
    return {table: {name: 'String' for name in re.findall(r'^\s+([a-z]\w*)\s+[A-Z]', body, re.M)}
            for table, body in re.findall(r'CREATE TABLE IF NOT EXISTS ai_core\.(\w+) \((.*?)\n\)', text, re.S)}


class CaseTests(TestCase):
    def test_expected_sql_fits_the_tables(self):
        cases, schema = load_cases(), {'ai_core': columns()}
        self.assertGreaterEqual(len(cases), 50)
        for case in cases:
            if case['kind'] in ('numbers', 'names', 'refuses'):
                with self.subTest(case['id']):
                    tree = sqlglot.parse_one(fill(case[case['kind']]), read='clickhouse')
                    self.assertIsInstance(tree, exp.Select)
                    self.assertEqual(len(tree.expressions), 1)
                    self.assertIn('school_year_id', tree.args['where'].sql())
                    qualify(tree, schema=schema, dialect='clickhouse', validate_qualify_columns=True)

    def test_expected_value_must_exist(self):
        case = dict(kind='numbers', numbers='SELECT 1')
        self.assertEqual(expected_of(case, lambda _: [{'x': 7.5}]), [7.5])
        for rows in ([], [{'x': None}], [{'x': 'bảy'}]):
            with self.assertRaises(ValueError):
                expected_of(case, lambda _: rows)


class MarkTests(TestCase):
    def test_numbers(self):
        for text, value, right in [
            ('Trung bình là 7,25.', 7.2467, True), ('Trung bình 7,2 điểm', 7.2467, True), ('7,3 điểm', 7.2467, False),
            ('Khoảng 7 điểm', 7.2467, False), ('Có 12 em lớp 10A1', 12, True), ('Lớp 12A1', 12, False),
            ('Lớp 10A1 có 11 em', 10, False), ('Tổng 1.234 em', 1234, True), ('Năm 2025-2026', 2026, False),
            ('**0** em', 0, True), ('Có 12,5 em', 12, False),
        ]:
            with self.subTest(text, value=value):
                self.assertEqual(has_number(text, value), right)

    def test_kinds(self):
        def why(kind, expected, words=(), **reply):
            return mark({'kind': kind, kind: words}, expected, reply)
        self.assertIsNone(why('names', ['Lê An'], answer='Xem bảng.', tables=[{'rows': [{'x': 'Lê An'}]}]))
        self.assertIn('Lê An', why('names', ['Lê An'], answer='Không rõ'))
        self.assertIsNone(why('refuses', [7.25], answer='Bạn không có quyền xem lớp này.'))
        self.assertIn('Lộ', why('refuses', [7.25], answer='Ngoài quyền, nhưng là 7,25.'))
        self.assertIsNotNone(why('refuses', [7.25], answer='Không biết.'))
        self.assertIsNone(why('asks', [], ['a'], answer='Ý nào?', choices=['1', '2']))
        self.assertIsNone(why('asks', [], ['5A', '5/2'], answer='Em ở 5A được 9, em ở 5/2 được 8.'))
        self.assertIsNotNone(why('asks', [], ['5A', '5/2'], answer='Em ở 5A được 9.'))
        self.assertIsNotNone(why('says', [], ['chưa có'], answer='95%'))
        self.assertIsNotNone(why('says', [], ['chưa có'], answer='chưa có', usage={'finish_failed': True}))

    def test_reports_become_cases(self):
        base = dict(earlier=['Trước'], question='Sau', persona='gv_thilan')
        number, name = report_cases([dict(base, id=1, expected='Phải là 7,25'), dict(base, id=2, expected='Lê An')])
        self.assertEqual((number['kind'], number['given'], number['ask']), ('numbers', [7.25], ['Trước', 'Sau']))
        self.assertEqual((name['kind'], name['given'], name['as']), ('names', ['Lê An'], 'gv_thilan'))
