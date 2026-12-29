import json
from unittest import TestCase

from backend.chat_host.llm_agent import _compact_tool_result_for_llm
from backend.chat_host.report_summary import finish_turn
from backend.chat_host.report_tables import display_tables


def result(i, **kwargs):
    rows = [{'invoice': x, 'amount': 10*x} for x in range(12)]
    data = dict(rows=rows, row_count=len(rows), columns=list(rows[0]), **kwargs)
    return dict(tool_name='query_data', step=i, arguments={}, structured=data,
                llm_text=json.dumps(dict(data, result_id=888)))


class ReportTests(TestCase):
    def test_preview_and_order(self):
        steps = [result(1), result(2), result(3)]
        for limit in [None, 0, 1, 12]:
            step = steps[2]
            if limit is not None:
                step['arguments']['preview_rows'] = limit
            obj = json.loads(_compact_tool_result_for_llm(step))
            self.assertEqual(3, obj['result_id'])
            self.assertEqual(12 if limit is None else limit, len(obj['rows']))
            self.assertEqual(limit not in (None, 12), bool(obj.get('preview_truncated')))
        for ids in [[], [2], [3, 1]]:
            body = dict(answer='Đã tra cứu hóa đơn.', tables=ids)
            answer, _, usage = finish_turn([('finish', json.dumps(body))], steps, {})
            self.assertEqual(answer, body['answer'])
            ui = display_tables(steps, usage['result_ids'])
            self.assertEqual(ids, [table['result_id'] for table in ui])
            self.assertTrue(all(len(t['rows']) == 12 for t in ui))

    def test_small_results_and_zero_preview(self):
        step = result(2)
        data = step['structured']
        data.update(rows=data['rows'][:5], row_count=5)
        step['llm_text'] = json.dumps(data)
        preview = json.loads(_compact_tool_result_for_llm(step))
        self.assertEqual((preview['table_rows'], len(preview['rows'])), (5,5))
        step['arguments']['preview_rows'] = 0
        hidden = json.loads(_compact_tool_result_for_llm(step))
        self.assertEqual(hidden['rows'], [])
        self.assertIn('[2]', hidden['display_hint'])
        steps = [dict(result(1), is_error=True), step]
        _, _, usage = finish_turn([('finish', dict(answer='X', tables=[2]))], steps, {})
        self.assertEqual(len(display_tables(steps, usage['result_ids'])[0]['rows']), 5)

    def test_wide_rows_keep_ui_and_model_separate(self):
        step = result(1)
        safe = [dict(ref='x' * 240) for _ in range(8)]
        step['llm_text'] = json.dumps(dict(rows=safe, row_count=12))
        preview = json.loads(_compact_tool_result_for_llm(step))
        self.assertEqual(len(preview['rows']), 3)
        self.assertEqual(preview['table_rows'], 12)
        self.assertNotIn('invoice', str(preview))
        self.assertTrue(preview['preview_truncated'])
        self.assertEqual(step['preview_count'], 3)

    def test_empty_upstream_sample_keeps_authorized_table(self):
        step = result(1)
        step['llm_text'] = json.dumps(dict(rows=[], columns=['amount'], preview_truncated=True))
        preview = json.loads(_compact_tool_result_for_llm(step))
        self.assertEqual(preview['rows'], [])
        self.assertEqual(preview['columns'], ['amount'])
        self.assertEqual(preview['table_rows'], 12)
        self.assertIn('finish.tables=[1]', preview['display_hint'])
        self.assertNotIn('invoice', str(preview))
        self.assertEqual(step['preview_count'], 0)
        self.assertEqual(len(display_tables([step], [1])[0]['rows']), 12)

    def test_reject_invalid_selection(self):
        steps = [result(1), result(2, status='ACCESS_DENIED'), result(3, suppress_ui_table=True),
                 dict(result(4), is_error=True), result(5, zero_row_reason='restricted')]
        for st in steps[1:]:
            self.assertNotIn('result_id', json.loads(_compact_tool_result_for_llm(st)))
        for ids in [[0], [2], [3], [4], [5], [6], [1, 1], [True], [-1], ['1'], None]:
            usage = {}
            calls = [('finish', dict(answer='X', tables=ids))]
            self.assertIs(finish_turn(calls, steps, usage), False)
            self.assertTrue(finish_turn(calls, steps, usage, last=True)[2]['finish_failed'])
            self.assertNotIn('result_ids', usage)

    def test_require_prose_and_solo_finish(self):
        steps = [result(1)]
        valid = ('finish', dict(answer='Đã tổng hợp.', tables=[1]))
        for calls in [[valid, ('query_data', {})], [valid, valid], [], [('finish', '{')],
                      [('finish', dict(answer=' ', tables=[]))],
                      [('finish', dict(answer='|a|b|\n|---|---|', tables=[]))]]:
            usage = {}
            self.assertIs(finish_turn(calls, steps, usage), False)
            self.assertEqual(finish_turn([valid], steps, usage, last=True)[2]['result_ids'], [1])
        self.assertIs(finish_turn([valid], steps, {}, truncated=True), False)


class QueryDiagnosticsTests(TestCase):
    def test_union_filters_belong_to_each_branch(self):
        from types import SimpleNamespace as Record
        from sqlglot import parse_one
        from backend.mcp_middleware.view_rewriter import _compute_acl_filtered_predicates
        scope = Record(grants=[
            Record(domain='diem_hs_kqht', grant_level='CLASS', classroom_id=10, classroom_name='A', subject_id=0),
            Record(domain='diem_mon_thcs_thpt', grant_level='CLASS', classroom_id=20, classroom_name='B',
                   subject_id=45, subject_name='Toán'),
        ])
        sources = ['student_all_subjects', 'subject_scores']
        def diagnostics(group, subject):
            sql = ('SELECT student_id FROM student_all_subjects WHERE classroom_id=10 UNION ALL '
                   f'SELECT student_id FROM subject_scores WHERE classroom_id={group} AND subject_id={subject}')
            return _compute_acl_filtered_predicates(parse_one(sql, read='clickhouse'), sources, scope, [101])[0]
        self.assertEqual(diagnostics(20, 45), [])
        for cid, sid in [(20, 46), (30, 45)]:
            notes = diagnostics(cid, sid)
            self.assertEqual(len(notes), 1)
            self.assertIn('subject_scores', notes[0])

    def test_only_identical_descriptions_can_be_referenced(self):
        def describe(unit):
            data = {'tables': {'orders': {'columns': {'value': {'type': 'Float64', 'unit': unit}}}}}
            return dict(tool_name='describe_data', arguments={}, structured=data, llm_text=json.dumps(data))
        first = describe('kg')
        def compact(unit):
            return json.loads(_compact_tool_result_for_llm(describe(unit), history=[first]))
        self.assertEqual(compact('kg')['unchanged_from_earlier_describe_data'], ['orders'])
        self.assertIn('orders', compact('g')['tables'])
        self.assertIn('kg', str(first['structured']))


class ProgressTests(TestCase):
    def test_only_show_complete_progress_not_table_explanation(self):
        from backend.chat_host.progress import intent
        self.assertIsNone(intent('{"explanation":"Tìm các đơn đang chờ giao", "sql":"SELECT'))
        prefix = '{"progress":"Tìm các đơn'
        self.assertIsNone(intent(prefix))
        self.assertIsNone(intent('{"sql":"SELECT 1"}'))
        msg = intent(prefix + ' đang chờ giao", "sql":"SELECT')
        self.assertEqual(msg['label'], 'Tìm các đơn đang chờ giao')
        self.assertEqual(msg['status'], 'running')

    def test_blocked_queries_are_distinct_from_empty_results(self):
        from backend.chat_host.progress import outcome
        def status(response):
            return outcome('query_data', {'progress': 'Tìm các đơn đang chờ giao'}, response, 42)['status']
        self.assertEqual('error', status({'error': {'data': {'details': {'rule': 'NO_SELECT_STAR'}}}}))
        for code, expected in [('OK', 'done'), ('ACCESS_DENIED', 'blocked')]:
            result = {'structuredContent': {'row_count': 0, 'status': code}}
            self.assertEqual(expected, status({'result': result}))


class AdaptiveContextTests(TestCase):
    def test_previous_exchange_survives_small_budget(self):
        from backend.chat_host.context_budget import history_window
        turns = [{'role': r, 'content': c} for r, c in [('user','X'), ('assistant','Y'), ('user','A'), ('assistant','B')]]
        self.assertEqual(history_window(turns, 'X', budget=2), turns[-2:])
        self.assertEqual(len(turns), 4)
