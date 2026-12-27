"""Đo JSON metadata trên DDL mẫu, không chạy SQL. Dùng --show để xem gói rút gọn.

Hai ý định, alias và bằng chứng nghiệp vụ được đặt trước để minh họa.
Chỉ hỗ trợ kiểu CREATE TABLE và REFERENCES nội tuyến của tệp này.
"""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

import sqlglot
from sqlglot import exp

DDL = Path(__file__).resolve().parents[1] / 'db' / 'postgres_oltp_schema.sql'
NOTES, YEARS, SCORES = 'acad_weekly_notes', 'org_academic_years', 'acad_secondary_assessments'
KEY = ('school_id', 'academic_year_id', 'student_id')
FLAGS = dict.fromkeys(('cần lưu ý', 'follow-up'), 'requires_followup')
AVERAGES = dict.fromkeys(('đtb môn trung học', 'secondary subject term average'), 'term_average')
# Giả định bên ngoài DDL. Không tự suy ra HK1 từ CHECK (term_id IN (1, 2)).
EVIDENCE = {'session_school', 'notes_history', 'scores_history', 'approved_match', 'HK1=1'}


def read_tables():
    statements = sqlglot.parse(DDL.read_text(encoding='utf-8-sig'), read='postgres')
    return {s.this.this.name: s.this.expressions for s in statements
            if isinstance(s, exp.Create) and s.kind == 'TABLE'}


def context(tables, evidence, flag, average=None):
    required = {'session_school', 'notes_history'}
    if average is not None:
        required.update(('scores_history', 'approved_match', 'HK1=1'))
    if required - evidence:
        raise ValueError(f'Missing evidence: {sorted(required - evidence)}')
    if flag not in FLAGS or (average is not None and average not in AVERAGES):
        raise ValueError('Unknown or ambiguous alias')

    fields = {NOTES: (*KEY, 'week_no', FLAGS[flag]), YEARS: ('id', 'label')}
    rules = {
        'snapshot_id': 'example-01', 'schema': 'public',
        'scope': 'school_id = :session_school trên mọi bảng có school_id',
        'e7': f'{NOTES}.academic_year_id N:1 {YEARS}.id',
        'metric': f'count_distinct({NOTES}.student_id)',
        'where': {'label': '2025-2026', 'week_no': 20, FLAGS[flag]: True},
        'meaning': 'Cờ cần lưu ý theo học sinh và tuần. Đã xác minh lịch sử theo năm.',
    }
    if average is not None:
        fields[SCORES] = (*KEY, 'term_id', AVERAGES[average])
        rules['exists'] = {'table': SCORES, 'match': KEY, 'term_id': 1,
                           AVERAGES[average]: '< 5',
                           'meaning': 'Ít nhất một ĐTB môn trung học HK1 dưới 5. Bỏ NULL.'}

    columns = {t: {c.name: c for c in items if isinstance(c, exp.ColumnDef)}
               for t, items in tables.items()}
    for table, names in fields.items():
        if not set(names) <= columns.get(table, {}).keys():
            raise ValueError(f'Missing field: {table}')
    if not columns[YEARS]['label'].find(exp.UniqueColumnConstraint):
        raise ValueError('Year label must be unique')
    for table in fields.keys() - {YEARS}:
        # Cùng tham chiếu một khóa chưa đủ để duyệt phép đối chiếu hai bảng.
        for key, target in zip(KEY, ('org_schools', YEARS, 'stu_profiles')):
            col = columns[table][key]
            ref = col.find(exp.Reference)
            pk = columns.get(target, {}).get('id')
            if (not ref or ref.this.this.name != target or [i.name for i in ref.this.expressions] != ['id']
                    or not pk or not pk.find(exp.PrimaryKeyColumnConstraint) or pk.kind != col.kind):
                raise ValueError(f'Missing or incompatible reference: {table}.{key}')

    def pack(items):
        metadata = {t: [c.sql('postgres', comments=False) for c in row] for t, row in items.items()}
        return json.dumps({'tables': metadata, **rules}, ensure_ascii=False, separators=(',', ':'))

    selected = {t: [columns[t][name] for name in names] for t, names in fields.items()}
    return pack(tables), pack(selected)


def offline_encoder():
    # Đọc trực tiếp cache để thiếu file hoặc sai checksum cũng không tải qua mạng.
    def cached_only(url, expected_hash):
        default = str(Path(tempfile.gettempdir()) / 'data-gym-cache')
        root = os.getenv('TIKTOKEN_CACHE_DIR', os.getenv('DATA_GYM_CACHE_DIR', default))
        if not root:
            raise OSError('Cache disabled')
        data = (Path(root) / hashlib.sha1(url.encode()).hexdigest()).read_bytes()
        if hashlib.sha256(data).hexdigest() != expected_hash:
            raise OSError('Invalid cache')
        return data

    try:
        import tiktoken
        with patch('tiktoken.load.read_file_cached', cached_only):
            return tiktoken.get_encoding('o200k_base')
    except (ImportError, OSError):
        return None


def main():
    tables = read_tables()
    encoder = offline_encoder()
    n_columns = sum(isinstance(c, exp.ColumnDef) for row in tables.values() for c in row)
    print(f'{len(tables)} tables, {n_columns} columns')
    for flag, avg in [('cần lưu ý', None), ('follow-up', 'secondary subject term average')]:
        full, small = context(tables, EVIDENCE, flag, avg)
        print('weekly + HK1' if avg else 'weekly', f'chars {len(full)} -> {len(small)}')
        if encoder:
            print(f'o200k_base {len(encoder.encode(full))} -> {len(encoder.encode(small))}')
        if '--show' in sys.argv:
            print(small)

    no_key = {**tables, SCORES: [c for c in tables[SCORES] if c.name != 'school_id']}
    for source, proof, alias in [(no_key, EVIDENCE, 'đtb môn trung học'),
                                 (tables, EVIDENCE, 'điểm cuối kỳ'),
                                 *((tables, EVIDENCE - {item}, 'đtb môn trung học') for item in sorted(EVIDENCE))]:
        try:
            context(source, proof, 'follow-up', alias)
        except ValueError as exc:
            print('STOP', exc)
        else:
            raise AssertionError('Expected rejection')


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()
