"""Compare the figures in an answer with what the model was given.

This finds figures that came from nowhere or belong to another student. It cannot tell
whether the question was understood. Free advice has nothing to compare with.
"""
from __future__ import annotations

import json
import re
from contextvars import ContextVar
from decimal import Decimal, InvalidOperation

NUMBER = re.compile(r'(?<![\w,.])\d+(?:[.,]\d+)*(?!\w)')
CODE = re.compile(r'\bTEN\d+\b')
SENTENCE = re.compile(r'(?<=[.!?;])\s+|\n+')
# Classes, years, dates and list numbers are not figures.
LABELS = re.compile(
    r'\bTEN\d+\b|\b\d{1,2}[A-Za-z]\d+\b|\b20\d\d\s*[-–/]\s*(?:20)?\d\d\b|\b\d{1,2}/\d{1,2}(?:/\d{4})?\b'
    r'|\b(?:kỳ|học kỳ|khối|lớp|tuần|bước|năm|năm học|thứ|tiết|câu|bài|chương|điều|khoản|mục|trang|bảng|phiên bản|lúc)\s+\d+(?:\.\d+)*\b',
    re.I)
ADVICE = re.compile(
    r'^\s*(?:[-–]\s*\d+\s*)?(?:phút|giờ|tiếng|ngày|tuần|tháng|năm|bước|câu|bài|trang|'
    r'(?:lần|buổi|tiết|hôm)\s*(?:/|mỗi|một|trong|hằng|hàng)\s*(?:tuần|ngày|tháng))\b', re.I)
ABOUT = re.compile(
    r'(?:\b(?:dưới|trên|mức|mốc|thang|mục tiêu|ít nhất|tối thiểu|tối đa|gần|khoảng|hơn|xấp xỉ|ngưỡng|từ|đến|quá)'
    r'|[<>≤≥]=?)\s*(?:điểm\s*)?$', re.I)
PEOPLE = re.compile(r'^\s*(?:em|bạn|học sinh|sinh viên|hs|môn|lớp|trường|trường hợp|dòng)\b', re.I)
PERCENT = re.compile(r'^\s*(?:%|phần trăm)')
WARNING = ('\n\nLưu ý: có số trong câu trả lời chưa đối chiếu được với dữ liệu đã tra. '
           'Hãy kiểm tra lại trước khi dùng.')


def read(token):
    """Every way to read a number: 1.500 can be Vietnamese for 1500, 6.5 is a decimal."""
    found = set()
    if re.fullmatch(r'\d{1,3}(?:\.\d{3})+(?:,\d+)?', token):
        found.add(Decimal(token.replace('.', '').replace(',', '.')))
    if re.fullmatch(r'\d+(?:[.,]\d+)?', token):
        found.add(Decimal(token.replace(',', '.')))
    return found


def figures(text):
    return {v for m in NUMBER.finditer(text) for v in read(m[0])}


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        found = abs(Decimal(str(value)))
        return found if found.is_finite() else None
    except InvalidOperation:
        return None


class Sources:
    """What the model has read, in pieces that belong together."""

    def __init__(self):
        self.pieces = []
        self.counts = set()
        self.columns = []

    def piece(self, text, numbers=()):
        self.pieces.append((frozenset(CODE.findall(text)), figures(text) | set(numbers)))

    def add(self, text):
        for part in SENTENCE.split(str(text)):
            self.piece(part)

    def result(self, text):
        try:
            self._walk(json.loads(text))
        except ValueError:
            self.add(text)

    def _record(self, values):
        self.piece(' | '.join(v for v in values if isinstance(v, str)),
                   {n for v in values if (n := number(v)) is not None})

    def _walk(self, node):
        if isinstance(node, dict):
            rows = node.get('rows')
            if isinstance(rows, list) and rows and all(isinstance(r, list) for r in rows):
                self._table(rows)
                node = {k: v for k, v in node.items() if k != 'rows'}
            self._record([v for v in node.values() if not isinstance(v, (dict, list))])
            for value in node.values():
                if isinstance(value, (dict, list)):
                    self._walk(value)
        elif isinstance(node, list):
            self.counts.add(Decimal(len(node)))
            self._record([v for v in node if not isinstance(v, (dict, list))])
            for value in node:
                if isinstance(value, (dict, list)):
                    self._walk(value)

    def _table(self, rows):
        self.counts.add(Decimal(len(rows)))
        for row in rows:
            flat = [x for v in row for x in (v if isinstance(v, list) else [v])]
            self._record(flat)
        for column in zip(*rows):
            texts = [str(v) for v in column]
            self.counts |= {Decimal(texts.count(t)) for t in set(texts)}
            numbers = [n for v in column if (n := number(v)) is not None]
            if numbers:
                self.columns.append(numbers)

    def derived(self):
        """Totals, averages and gaps a reader could work out from one column."""
        found = set()
        for numbers in self.columns:
            found |= {sum(numbers), sum(numbers) / len(numbers)}
            if len(numbers) <= 20:
                found |= {abs(a - b) for a in numbers for b in numbers}
        return found

    def tallies(self, limits):
        found = set(self.counts)
        for numbers in self.columns:
            for limit in limits:
                below = sum(n < limit for n in numbers)
                equal = sum(n == limit for n in numbers)
                above = len(numbers) - below - equal
                found |= {Decimal(n) for n in (below, equal, above, below + equal, above + equal)}
        return found


def near(value, known, *, whole=False):
    """Whether a figure equals a known one after rounding to its own decimals."""
    step = Decimal(1).scaleb(value.as_tuple().exponent)
    return (whole or step < 1) and any(abs(k - value) <= step / 2 for k in known)


def problem(text, sources):
    """What is wrong with the answer, in words for the model, or None."""
    everything = set().union(*(n for _, n in sources.pieces)) | sources.counts
    # List numbers go first, or “7. TEN7” would be read as a sentence of its own.
    text = re.sub(r'(?m)^[\s*#>-]*\d{1,2}[.)]\s+', '', text)
    for sentence in SENTENCE.split(text):
        codes = set(CODE.findall(sentence))
        plain = LABELS.sub(lambda m: ' ' * len(m[0]), sentence)
        if not NUMBER.search(plain):
            continue
        about = [n for c, n in sources.pieces if not codes or not c or c & codes]
        known = set().union(*about) if about else set()
        for numbers in about:
            row = sorted(numbers)[:24]
            known |= {b - a for i, a in enumerate(row) for b in row[i + 1:]}
        known |= sources.derived()
        limits = figures(plain) | {Decimal(0), Decimal(5), Decimal(8)}
        for match in NUMBER.finditer(plain):
            before, after = plain[:match.start()], plain[match.end():]
            values = read(match[0])
            if not values or ADVICE.match(after):
                continue
            if values & known or any(near(v, known) for v in values):
                continue
            if PERCENT.match(after) and any(
                    near(v, known, whole=True) or near(v / 100, known) or v == 100 for v in values):
                continue
            whole = all(v == v.to_integral_value() for v in values)
            if whole and ABOUT.search(before):
                continue
            if PEOPLE.match(after):
                picked = re.search(r'\b(?:nhất|đầu|cuối|này|đó)\b', after[:40])
                if picked or min(values) == len(codes) or values & sources.tallies(limits):
                    continue
            if values & everything:
                if codes:
                    return f'số {match[0]} không phải của học sinh được nhắc trong câu đó'
                continue
            return f'số {match[0]} không có trong số liệu đã tra'
    return None


class Review:
    """Checks one turn. The first faulty answer is sent back, the second gets a warning."""

    def __init__(self, may_ask=False):
        self.may_ask = may_ask
        self.sources = Sources()
        self.fault = self.draft = None

    def check(self, answer):
        return problem(answer, self.sources)

    def note(self):
        if not self.fault:
            return ''
        return (f' Your last answer was not accepted: {self.fault}. Correct or drop that figure and keep the rest. '
                f'Do not mention this check. Last answer: {self.draft}')


REVIEW: ContextVar[Review | None] = ContextVar('answer_review', default=None)
