"""A wrong answer is reported, reviewed, and only then becomes a test case."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import feedback
from backend.school_fixtures import fake_directory
from backend.chat_host.source_line import source_line


class FeedbackTests(TestCase):
    def setUp(self):
        fake_directory(self)
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = patch.object(feedback, 'PATH', Path(folder.name) / 'feedback.sqlite')
        path.start()
        self.addCleanup(path.stop)
        feedback._ANSWERS.clear()
        app = FastAPI()
        app.include_router(feedback.router)
        self.web = TestClient(app)

    def keep(self, persona='gv_thilan'):
        return feedback.remember(persona, 'Điểm Toán của lớp 10A1?', dict(
            answer='Trung bình 7,1.', earlier_questions=['Chào'], source_line=None,
            steps=[dict(tool_name='query_data', arguments=dict(sql='SELECT 1'))]))

    def report(self, answer_id, persona='gv_thilan', **headers):
        return self.web.post('/api/feedback', json=dict(persona=persona, answer_id=answer_id, note=' Phải là 7,4 '),
                             headers=headers).status_code

    def waiting(self, persona):
        return self.web.get('/api/feedback', params=dict(persona=persona))

    def review(self, number, persona, accept=True, expected='7,4'):
        return self.web.post(f'/api/feedback/{number}/review',
                             json=dict(persona=persona, accept=accept, expected=expected)).status_code

    def test_whole_path(self):
        answer = self.keep()
        self.assertEqual([self.report(answer), self.report(answer)], [200, 200])
        self.assertEqual(feedback.accepted_reports(), [])
        found, = self.waiting('ht_quocbao').json()['reports']
        self.assertEqual([found[k] for k in ('question', 'earlier', 'note', 'queries')],
                         ['Điểm Toán của lớp 10A1?', ['Chào'], 'Phải là 7,4', ['SELECT 1']])
        self.assertEqual(self.review(found['id'], 'ht_quocbao', expected=' '), 422)
        self.assertEqual(self.review(found['id'], 'ht_quocbao'), 200)
        self.assertEqual(self.review(found['id'], 'gd_minhtri', accept=False), 409)
        self.assertEqual(self.waiting('ht_quocbao').json(), {'reports': [], 'accepted': 1})
        self.assertEqual([r['expected'] for r in feedback.accepted_reports()], ['7,4'])

    def test_only_own_answers_and_same_origin(self):
        answer = self.keep()
        self.assertEqual(self.report(answer, 'gv_quochung'), 404)
        self.assertEqual(self.report('made-up'), 404)
        self.assertEqual(self.report(answer, origin='https://other.example'), 403)
        with patch.object(feedback, 'SECONDS', -1):
            self.assertEqual(self.report(answer), 404)

    def test_reviewers_stay_in_their_schools(self):
        self.report(self.keep('gd_minhtri'), 'gd_minhtri')
        self.assertEqual(self.waiting('gv_thilan').status_code, 403)
        self.assertEqual(self.waiting('ht_quocbao').json()['reports'], [])
        self.assertEqual(self.review(1, 'ht_quocbao'), 404)
        self.assertEqual(len(self.waiting('gd_minhtri').json()['reports']), 1)

    def test_old_answers_are_dropped(self):
        with patch.object(feedback, 'KEEP', 3):
            answers = [self.keep() for _ in range(5)]
        self.assertEqual(list(feedback._ANSWERS), answers[-3:])


class SourceLineTests(TestCase):
    def step(self, **source):
        return dict(tool_name='query_data', structured=dict(source=source))

    def test_line(self):
        note = dict(title='Điểm môn học', row_total=40, terms=[1], terms_total=1, years=['2025-2026'], years_total=1,
                    schools=['Cầu Giấy'], schools_total=1, classes=['10A1', '10A2'], classes_total=2,
                    subjects=['a', 'b', 'c', 'd'], subjects_total=6, students_total=24)
        rule = dict(label='Điểm giỏi', formula='Từ 8.', provisional=True)
        step = self.step(notes=[note], formulas=[rule], updated_at='2026-12-28T08:00:00')
        line = source_line([step, step, dict(tool_name='find_entities', structured={})])
        self.assertEqual(line['lines'], ['Điểm môn học · học kỳ 1, năm học 2025-2026 · Cầu Giấy · lớp 10A1, 10A2 · '
                                         '6 môn · 24 học sinh'])
        self.assertEqual((line['formulas'], line['updated_at']), ([rule], '2026-12-28T08:00:00'))

    def test_nothing_to_show(self):
        self.assertIsNone(source_line([]))
        self.assertIsNone(source_line([dict(self.step(notes=[dict(title='x')]), is_error=True)]))
        empty = source_line([self.step(notes=[dict(title='Điểm môn học', row_total=0)])])
        self.assertIn('không có dòng nào', empty['lines'][0])
