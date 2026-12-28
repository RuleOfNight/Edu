"""Names stay away from the model, and its figures are compared with the data."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Record
from unittest import TestCase
from unittest.mock import patch

from backend.chat_host import llm_agent as agent
from backend.chat_host.privacy import Names
from backend.chat_host.verify import WARNING, Sources, problem

AN, BINH = 'Nguyễn Minh An', "Trần O'Bình"


class NameTests(TestCase):
    def test_round_trip(self):
        names = Names()
        names.learn(json.dumps({'rows': [{'student_name': AN, 'x': 'Tổ 1'}, {'student_name': [BINH]}]}))
        text = names.mask(f'{AN.upper()} và {BINH}, không phải {AN}h, Tổ 1')
        self.assertEqual(text, f'TEN1 và TEN2, không phải {AN}h, Tổ 1')
        self.assertEqual(names.reveal('TEN1, TEN2, TEN12'), f'{AN}, {BINH}, TEN12')
        self.assertEqual(names.reveal({'sql': "= 'TEN2'", 'q': ['TEN2']}), {'sql': "= 'Trần O''Bình'", 'q': [BINH]})
        self.assertEqual(Names(names.known).mask(BINH), 'TEN2')


class FigureTests(TestCase):
    def setUp(self):
        self.sources = Sources()
        self.sources.add('Năm học 2026, học kỳ 1')
        self.sources.result(json.dumps({'row_count': 3, 'columns': ['student_name', 'ck', 'gk', 'nghi'], 'rows': [
            ['TEN1', 7.25, 6.0, 3], ['TEN2', 4.5, 8.0, 0], ['TEN3', 3.9, 4.0, 11]]}))
        self.sources.result(json.dumps({'columns': ['ti_le'], 'rows': [[0.56521]]}))

    def test_right_answers(self):
        for text in ['**TEN1** được 7,25 điểm, tăng 1,25 so với giữa kỳ.', 'TEN1 được khoảng 7,3.',
                     'Có 2 em dưới 5 điểm.', 'Cả 3 em lớp 10A1.', 'Tỉ lệ là 56,5%, tức gần 57%.',
                     'Trung bình 5,22 điểm.', '7. TEN2: 4,5\n8. TEN3: 3,9', 'Nên ôn 30 phút mỗi ngày.',
                     'TEN1 hơn TEN2 2,75 điểm.', 'Năm học 2025-2026, kỳ 2.']:
            with self.subTest(text):
                self.assertIsNone(problem(text, self.sources))

    def test_wrong_answers(self):
        for text, word in [('TEN2 được 7,25 điểm.', 'không phải của học sinh'), ('TEN1 được 9,1 điểm.', 'không có'),
                           ('Có 27 em nghỉ học.', 'không có'), ('Tỉ lệ là 81%.', 'không có')]:
            with self.subTest(text):
                self.assertIn(word, problem(text, self.sources) or '')


class Chat(TestCase):
    """A whole turn, with the model and the database replaced."""

    def ask(self, script, message, session='s1'):
        sent, calls = [], []

        def reply(name, args):
            call = Record(id='c', function=Record(name=name, arguments=json.dumps(args, ensure_ascii=False)))
            message = Record(tool_calls=[call], model_dump=lambda **_: {'role': 'assistant', 'content': str(args)})
            return Record(usage=None, choices=[Record(message=message, finish_reason='tool_calls')])

        async def create(**kwargs):
            sent.append(json.dumps([kwargs['messages'], kwargs['tools']], ensure_ascii=False))
            return reply(*script.pop(0))

        async def tool(**kwargs):
            calls.append(kwargs['arguments'])
            rows = [{'student_id': 1, 'student_name': AN, 'ck': 4.5}, {'student_id': 2, 'student_name': BINH, 'ck': 8.0}]
            data = dict(rows=rows, row_count=2, columns=list(rows[0]))
            return dict(tool_name='query_data', step=kwargs['step_num'], arguments=kwargs['arguments'],
                        structured=data, llm_text=json.dumps(data, ensure_ascii=False), is_error=False)

        events = []

        async def emit(kind, data):
            events.append((kind, data))

        client = Record(chat=Record(completions=Record(create=create)))
        persona = Record(username='u', role_code='TEACHER', role_label='', full_name='Cô Lan', gender='female', user_id=1,
                         school_year_id=2026, memberships=[(101, 1)], can_debug_inspector=False)
        scope = Record(username='u', grants=(), scope_fingerprint='f', school_year_id=2026, default_term_id=1)
        with (patch('openai.AsyncOpenAI', return_value=client), patch.object(agent, 'call_mcp_over_http', tool),
              patch.object(agent, 'mint_app_jwt', return_value='x'), patch.object(agent, 'source_access', return_value=''),
              patch.object(agent, 'authorized_tables', return_value=['subject_scores']),
              patch.object(agent.knowledge, 'bind_documents', return_value=None),
              patch('backend.mcp_middleware.auth_header.authenticate_and_load_scope', return_value=scope)):
            result = asyncio.run(agent.handle_chat_request(
                app=None, persona=persona, session_id=session, message=message, emit=emit,
                llm_config=dict(provider='openai', api_key='key-for-test', model='m')))
        self.assertFalse(script, 'The model was asked fewer times than expected')
        return result, sent, calls, events

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = patch.object(agent, 'CHAT_SQLITE_PATH', Path(folder.name) / 'chat.sqlite')
        store.start()
        self.addCleanup(store.stop)
        agent._init_chat_db()
        agent.invalidate_session_tool_cache()

    def test_names_never_reach_the_model(self):
        query = ('query_data', {'sql': 'SELECT student_name, ck FROM subject_scores'})
        result, sent, _, events = self.ask(
            [query, ('finish', {'answer': 'TEN1 được 4,5 điểm.', 'tables': [1]})], 'Ai thấp nhất?')
        self.assertEqual(result['answer'], f'{AN} được 4,5 điểm.')
        self.assertEqual(result['tables'][0]['rows'][0]['student_name'], AN)
        self.assertNotIn(AN, ''.join(sent))
        self.assertIn(('answer_delta', {'delta': result['answer']}), events)
        # The next turn keeps the codes, in the history, in the question and in SQL.
        again = ('query_data', {'sql': "SELECT ck FROM subject_scores WHERE student_name = 'TEN2'"})
        _, sent, calls, _ = self.ask([again, ('finish', {'answer': 'TEN2 được 8 điểm.', 'tables': []})],
                                     f'Còn {BINH} so với {AN}?')
        self.assertFalse([n for n in (AN, BINH) if n in ''.join(sent)])
        self.assertIn('Còn TEN2 so với TEN1?', sent[0])
        self.assertIn("'Trần O''Bình'", calls[0]['sql'])

    def test_wrong_figure_is_corrected_once(self):
        query = ('query_data', {'sql': 'SELECT student_name, ck FROM subject_scores'})
        wrong = ('finish', {'answer': 'TEN1 được 9,7 điểm.', 'tables': [1]})
        right = ('finish', {'answer': 'TEN1 được 4,5 điểm.', 'tables': [1]})
        result, sent, _, _ = self.ask([query, wrong, right], 'Ai thấp nhất?')
        self.assertEqual(result['answer'], f'{AN} được 4,5 điểm.')
        self.assertIn('9,7 không có trong số liệu', sent[-1])
        result, *_ = self.ask([query, wrong, wrong], 'Ai thấp nhất?', session='s2')
        self.assertEqual(result['answer'], f'{AN} được 9,7 điểm.' + WARNING)

    def test_asking_back(self):
        question = 'Bạn muốn xem điểm cuối kỳ hay trung bình môn?'
        choices = ['Điểm cuối kỳ của TEN1?', 'Trung bình môn của TEN1?']
        query = ('query_data', {'sql': 'SELECT student_name, ck FROM subject_scores'})
        ask = ('finish', {'answer': question, 'tables': [], 'choices': choices})
        result, sent, _, _ = self.ask([query, ask], 'Em nào điểm kém?')
        self.assertEqual((result['answer'], result['choices']),
                         (question, [c.replace('TEN1', AN) for c in choices]))
        self.assertIsNone(result['source_line'])
        self.assertIn('"choices"', sent[0])
        # The user answered. A second question back is refused, and the model must give a result.
        result, sent, _, _ = self.ask([query, ask, ('finish', {'answer': 'TEN1 được 4,5 điểm.', 'tables': []})],
                                      result['choices'][0])
        self.assertEqual((result['answer'], result['choices']), (f'{AN} được 4,5 điểm.', []))
        self.assertNotIn('"minItems": 2', sent[0])
        self.assertIn('Trung bình môn của TEN1?', sent[0])
        self.assertEqual(result['earlier_questions'], ['Em nào điểm kém?'])

    def test_choices_must_be_usable(self):
        done = ('finish', {'answer': 'Chưa rõ câu hỏi.', 'tables': []})
        for i, choices in enumerate([['Một'], ['Một', 'một '], ['Một', ''], ['Một', 2], 'Một']):
            with self.subTest(choices):
                bad = ('finish', {'answer': 'Ý nào?', 'tables': [], 'choices': choices})
                result, *_ = self.ask([bad, done], 'Sao?', session=f'x{i}')
                self.assertEqual(result['answer'], 'Chưa rõ câu hỏi.')
