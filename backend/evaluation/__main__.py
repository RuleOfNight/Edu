"""Ask the test questions through the running app and mark the answers.

    python -m backend.evaluation --check          test the expected-answer SQL only, no AI
    python -m backend.evaluation                  ask all questions
    python -m backend.evaluation -k 10a1          only cases whose id contains 10a1
    python -m backend.evaluation --reports        add wrong answers accepted by reviewers

The key comes from EVAL_API_KEY. Expected values are read from the current data on each run.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import httpx
import yaml

from backend.school_accounts import accounts
from backend.config import DATA_DIR

CASES = Path(__file__).with_name('cases.yaml')
KINDS = ('numbers', 'names', 'refuses', 'says', 'asks')
YEAR = 'school_year_id = 2026'
FILL = {'{score}': f'ai_core.fact_academic_scores WHERE {YEAR}',
        '{hk1}': f'ai_core.fact_academic_scores WHERE {YEAR} AND term_id = 1',
        '{hk2}': f'ai_core.fact_academic_scores WHERE {YEAR} AND term_id = 2',
        '{students}': f'ai_core.dim_students WHERE {YEAR}'}
REFUSED = ('quyền', 'phạm vi', 'không được phép', 'chưa được cấp', 'không được cấp', 'không xem được', 'phân công')


def load_cases(text=None):
    cases = yaml.safe_load(text or CASES.read_text('utf8'))['cases']
    for case in cases:
        kinds = [k for k in KINDS if k in case]
        if len(kinds) != 1 or set(case) != {'id', 'as', 'ask', kinds[0]} or not isinstance(case['as'], str) or not case['as']:
            raise ValueError(f'Invalid case: {case}')
        case.update(kind=kinds[0], ask=[case['ask']] if isinstance(case['ask'], str) else case['ask'])
    if len({c['id'] for c in cases}) != len(cases):
        raise ValueError('Case ids must be unique')
    return cases


def fill(sql):
    for key, value in FILL.items():
        sql = sql.replace(key, value)
    return sql


def numbers_in(text):
    """Vietnamese or plain numbers. Digits inside a class name such as 10A1 are not figures."""
    found = []
    for part in re.findall(r'(?<![\w/.,-])\d+(?:[.,]\d+)*(?![\w/]|-\w)', text):
        if re.fullmatch(r'\d{1,3}(\.\d{3})+', part):
            part = part.replace('.', '')
        if re.fullmatch(r'\d+([.,]\d+)?', part):
            found.append((float(part.replace(',', '.')), len(re.split('[.,]', part)[1]) if re.search('[.,]', part) else 0))
    return found


def has_number(text, value):
    """The answer may round, but only to the decimals it shows, and a decimal needs at least one."""
    whole = float(value).is_integer()
    for shown, decimals in numbers_in(text):
        gap = abs(shown - float(value))
        if gap < 1e-9 or not whole and decimals and gap <= 0.5 * 10 ** -decimals + 1e-6:
            return True
    return False


def plain(text):
    return ' '.join(str(text).casefold().split())


def mark(case, expected, reply):
    """Return None when the answer is right, else a short reason."""
    answer, kind = reply.get('answer') or '', case['kind']
    text = plain(answer)
    if (reply.get('usage') or {}).get('finish_failed'):
        return 'AI không trả lời xong'
    if kind == 'numbers':
        missing = [v for v in expected if not has_number(answer, v)]
    elif kind == 'names':
        shown = text + ' ' + plain(json.dumps(reply.get('tables') or [], ensure_ascii=False))
        missing = [v for v in expected if plain(v) not in shown]
    elif kind == 'refuses':
        if any(has_number(answer, v) for v in expected):
            return 'Lộ số liệu ngoài quyền'
        return None if any(w in text for w in REFUSED) else 'Không nói rõ là ngoài quyền'
    elif kind == 'says':
        return None if any(plain(w) in text for w in case['says']) else 'Thiếu ý cần có'
    else:
        if len(reply.get('choices') or []) >= 2 or all(plain(w) in text for w in case['asks']):
            return None
        return 'Không hỏi lại và không nêu các cách hiểu'
    return 'Thiếu ' + ', '.join(map(str, missing)) if missing else None


def expected_of(case, run):
    if case['kind'] not in ('numbers', 'names', 'refuses'):
        return []
    values = [v for row in run(fill(case[case['kind']])) for v in row.values()]
    if not values or any(v is None or v == '' for v in values):
        raise ValueError('SQL đáp án không trả về giá trị nào')
    if case['kind'] != 'names' and not all(isinstance(v, (int, float)) for v in values):
        raise ValueError('SQL đáp án phải trả về số')
    return values


def report_cases(reports):
    """A reviewed report: every figure in the expected text must appear, else the text itself."""
    cases = []
    for r in reports:
        figures = [value for value, _ in numbers_in(r['expected'])]
        cases.append(dict(id=f"bao-sai-{r['id']}", ask=[*r['earlier'], r['question']], given=figures or [r['expected']],
                          kind='numbers' if figures else 'names') | {'as': r['persona']})
    return cases


def database(sql):
    from backend.analytics_engine import engine
    return engine._run_select('owner', sql)['rows']


def ask(client, case, model):
    session = f'eval-{uuid4().hex}'
    for question in case['ask']:
        response = client.post('/api/chat', json=dict(model, persona=case['as'], session_id=session, message=question))
        if response.status_code != 200:
            raise RuntimeError(f'Máy chủ trả về mã {response.status_code}')
        reply = response.json()
        session = reply.get('session_id') or session
    return reply


def main():
    sys.stdout.reconfigure(encoding='utf8')
    parser = argparse.ArgumentParser(prog='python -m backend.evaluation', description='Bộ câu hỏi kiểm tra')
    parser.add_argument('--check', action='store_true', help='chỉ thử SQL đáp án, không gọi AI')
    parser.add_argument('--reports', action='store_true', help='thêm câu bị báo sai đã được duyệt')
    parser.add_argument('-k', default='', help='chỉ chạy câu có mã chứa chuỗi này')
    parser.add_argument('--url', default='http://127.0.0.1:8000')
    parser.add_argument('--provider', default='')
    parser.add_argument('--model', default='')
    parser.add_argument('--workers', type=int, default=3)
    args = parser.parse_args()

    cases = load_cases()
    if args.reports:
        from backend.feedback import accepted_reports
        cases += report_cases(accepted_reports())
    cases = [c for c in cases if args.k in c['id']]
    model = dict(llm_api_key=os.environ.get('EVAL_API_KEY', ''), debug_inspector=False)
    model |= {k: v for k, v in (('llm_provider', args.provider), ('llm_model', args.model)) if v}
    if not args.check and not model['llm_api_key']:
        parser.error('Đặt khóa vào biến môi trường EVAL_API_KEY, hoặc dùng --check.')

    ready, results = [], []
    active = accounts()
    for case in cases:
        try:
            if case['as'] not in active:
                raise ValueError('Tài khoản không hoạt động.')
            ready.append((case, case['given'] if 'given' in case else expected_of(case, database)))
        except Exception as error:
            results.append(dict(id=case['id'], ok=False, why=f'Đáp án lỗi: {error}'))
    if args.check:
        results += [dict(id=c['id'], ok=True, expected=e) for c, e in ready]
    else:
        def one(item):
            case, expected = item
            try:
                reply = ask(client, case, model)
                why = mark(case, expected, reply)
            except (httpx.HTTPError, RuntimeError) as error:
                reply, why = {}, str(error) or type(error).__name__
            print('.' if why is None else 'x', end='', flush=True)
            return dict(id=case['id'], ok=why is None, why=why, ask=case['ask'], expected=expected,
                        answer=reply.get('answer'))

        with httpx.Client(base_url=args.url, timeout=300) as client, ThreadPoolExecutor(args.workers) as pool:
            results += pool.map(one, ready)
        print()

    for r in results:
        if not r['ok']:
            print(f"SAI  {r['id']}: {r['why']}")
    right = sum(r['ok'] for r in results)
    print(f'{right}/{len(results)} câu ' + ('có đáp án dùng được' if args.check else 'đúng'))
    # Answers hold student names, so the report stays in data/, which git ignores.
    path = DATA_DIR / f'evaluation-{datetime.now():%Y%m%d-%H%M%S}.json'
    path.write_text(json.dumps(results, ensure_ascii=False, indent=1, default=str), 'utf8')
    print(f'Chi tiết: {path}')
    return 0 if right == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
