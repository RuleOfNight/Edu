"""Kiểm tra chọn schema trên DDL mẫu. Chạy python -B -X utf8 -m examples.check_schema_retrieval."""
import json
import unittest

from sqlglot import exp

from examples.check_schema_context import read_tables
from examples.schema_retrieval import retrieve


NOTES, RUBRICS, SCORES = 'acad_weekly_notes', 'acad_program_rubrics', 'acad_secondary_assessments'
FOLLOW = {f'{NOTES}.week_no', f'{NOTES}.requires_followup'}
SKILL = {f'{RUBRICS}.skill_score'}
AVERAGE = {f'{SCORES}.term_average'}
YEAR = {'org_academic_years.id', 'org_academic_years.label'}
KEYS = ('school_id', 'academic_year_id', 'student_id')
PAIR = 'Học sinh cần lưu ý tuần 20 có ĐTB môn THCS dưới 5'


class RetrievalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = read_tables()

    def check(self, question, status, required=(), **options):
        result = retrieve(question, **options)
        self.assertEqual(result['status'], status, result['reason'])
        self.assertIsInstance(result['fields'], list)
        self.assertFalse(set(required) - set(result['fields']), question)
        return result

    def test_single_source(self):
        for question, fields in [
            ('Học sinh cần lưu ý trong nhận xét tuần 20 năm học 2025-2026', FOLLOW | YEAR),
            ('Hoc sinh can luu y tuan 20', FOLLOW),
            ('Which students need follow-up in week 20?', FOLLOW),
            ('Điểm kỹ năng của học sinh', SKILL),
            ('Student skill score', SKILL),
            ('ĐTB môn THCS', AVERAGE),
            ('Secondary subject term average', AVERAGE),
            ('acad_program_rubrics.skill_score', SKILL),
        ]:
            with self.subTest(question=question):
                self.check(question, 'ok', fields)

    def test_combined(self):
        for question, sources, fields in [
            (PAIR, [NOTES, SCORES], FOLLOW | AVERAGE),
            ('Skill score and secondary subject term average', [RUBRICS, SCORES], SKILL | AVERAGE),
            ('Điểm kỹ năng và ĐTB môn THCS của học sinh cần lưu ý tuần 20',
             [NOTES, RUBRICS, SCORES], FOLLOW | SKILL | AVERAGE),
        ]:
            with self.subTest(question=question):
                self.assertIn(retrieve(question)['status'], ('blocked', 'clarify'))
                keys = {f'{table}.{key}' for table in sources for key in KEYS}
                self.check(question, 'ok', fields | keys, approved_match=True)

    def test_incomplete_schema(self):
        self.check(PAIR, 'blocked', tables={}, approved_match=True)
        for table in (NOTES, SCORES):
            for key in KEYS:
                with self.subTest(table=table, key=key):
                    row = self.tables[table]
                    missing = [c for c in row if c.name != key]
                    self.check(PAIR, 'blocked', tables={**self.tables, table: missing}, approved_match=True)
                    # Giữ tên và kiểu, chỉ gỡ REFERENCES để thử riêng bằng chứng FK.
                    column = next(c.copy() for c in row if c.name == key)
                    column.find(exp.Reference).parent.pop()
                    self.check(PAIR, 'blocked', tables={**self.tables, table: [*missing, column]},
                               approved_match=True)

    def test_access(self):
        for allowed in (set(), set(self.tables) - {SCORES}):
            with self.subTest(allowed_count=len(allowed)):
                result = self.check(PAIR, 'blocked', approved_match=True, allowed=allowed)
                public = json.dumps(result, ensure_ascii=False)
                for hidden in set(self.tables) - allowed:
                    self.assertNotIn(hidden, public)
                self.assertNotIn('term_average', public)

    def test_unsupported_request(self):
        for question in ('Cần lưu ý tuần 20 và nợ học phí', 'student skill scores and attendance',
                         'acad_weekly_notes.skill_score'):
            with self.subTest(question=question):
                result = retrieve(question, approved_match=True)
                self.assertIn(result['status'], ('blocked', 'clarify'))
                self.assertEqual(result['fields'], [])

    def test_unspecified(self):
        self.check('TB', 'clarify')
        self.assertIn(retrieve('Dự báo thời tiết ngày mai')['status'], ('blocked', 'clarify'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
