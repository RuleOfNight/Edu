"""Truy hồi metadata mẫu bằng từ điển và DDL. Không tạo SQL hay xác nhận quyền chạy.

`ok` chỉ xác nhận trường và quan hệ cho các ý định đã hỗ trợ. Các giá trị
lọc, mã học kỳ, phạm vi phiên và độ đầy đủ lịch sử cần được kiểm tra riêng.
"""
import json
import re
import sys
import unicodedata

from sqlglot import exp

if __package__:
    from .check_schema_context import KEY, NOTES, SCORES, YEARS, read_tables
else:
    from check_schema_context import KEY, NOTES, SCORES, YEARS, read_tables

RUBRICS = 'acad_program_rubrics'
# Bí danh nghiệp vụ đã chọn cho ví dụ. Tên vật lý được tra trong DDL bên dưới.
FLAG = (NOTES, 'requires_followup')
SKILL = (RUBRICS, 'skill_score')
AVERAGE = (SCORES, 'term_average')
ALIASES = {
    FLAG: r'can luu y|can theo doi|follow up|followup',
    SKILL: r'diem (?:ky|ki) nang|skill scores?',
    AVERAGE: r'dtb mon|diem trung binh mon|secondary subject (?:term )?average',
}


def normalize(text):
    text = unicodedata.normalize('NFKD', text.replace('đ', 'd').replace('Đ', 'D'))
    text = ''.join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r'([a-z])([A-Z])', r'\1 \2', text)
    return re.sub('[^a-z0-9]+', ' ', text.casefold()).strip()


def has(text, pattern):
    return re.search(rf'\b(?:{pattern})\b', text) is not None


TIME_ONLY = (r'(?:(?:trong|cua|in|for|of) )?'
             r'(?:(?:(?:nam hoc|academic year|school year) )?20\d\d 20\d\d'
             r'|(?:hk|hoc k[yi]|term|semester) ?(?:1|2|i|ii)|(?:tuan|week) \d+)')


def valid_key(columns, table, key, target):
    """Chỉ xử lý REFERENCES nội tuyến tới khóa chính id của DDL mẫu."""
    col = columns[table][key]
    ref = col.find(exp.Reference)
    pk = columns.get(target, {}).get('id')
    return (ref is not None and isinstance(ref.this, exp.Schema)
            and ref.this.this.sql('postgres', comments=False) == target
            and [i.name for i in ref.this.expressions] == ['id']
            and pk is not None and pk.find(exp.PrimaryKeyColumnConstraint) is not None
            and col.kind == pk.kind)


def retrieve(question, *, tables=None, allowed=None, approved_match=False):
    blocked = {'status': 'blocked', 'fields': [], 'reason': 'Thiếu quyền hoặc bằng chứng về schema.'}
    unclear = {'status': 'clarify', 'fields': [], 'reason': 'Cần xác định rõ chỉ tiêu và cấp học.'}
    if allowed is not None and not allowed:
        return blocked
    if not isinstance(question, str) or not question.strip():
        return unclear
    text = normalize(question).replace('diem tb mon', 'dtb mon')
    if has(text, r'tb|diem cuoi ky|final score|diem thi|diem thai do|attitude score'
                 r'|lop|class|classroom|grade|khoi|attendance|diem danh|hoc phi|tuition|(?<!so )luong'):
        return unclear
    if has(text, r'nhan xet tuan|weekly notes?') and not has(text, ALIASES[FLAG]):
        return unclear
    if has(text, r'dtb|diem trung binh') and not (
            has(text, ALIASES[AVERAGE]) and has(text, r'thcs|thpt|trung hoc|secondary')):
        return unclear

    tables = read_tables() if tables is None else tables
    # Không dùng tên hoặc mô tả ngoài quyền làm ứng viên. Chỉ kiểm tra FK nội bộ.
    columns = {t: {c.name: c for c in items if isinstance(c, exp.ColumnDef)}
               for t, items in tables.items()}
    visible = columns.keys() if allowed is None else columns.keys() & allowed
    index = {normalize(c): (t, c) for t in visible for c in columns[t] if (t, c) in ALIASES}
    # Định danh đầy đủ phải hợp lệ ngay cả khi tên cột cũng khớp một bí danh.
    for t, c in re.findall(r'\b([a-z_]\w*)\s*\.\s*([a-z_]\w*)\b', question.replace('"', '').casefold()):
        if t not in visible or c not in columns[t]:
            return blocked
        if (t, c) not in ALIASES:
            return unclear

    selected = set()
    for part in re.split(r'\b(?:va|and|dong thoi|cung voi|hoac|or)\b', text):
        found = {pair for token, pair in index.items() if has(part, token)}
        for pair, alias in ALIASES.items():
            if has(part, alias) or has(part, normalize(pair[1])):
                if index.get(normalize(pair[1])) != pair:
                    return blocked
                found.add(pair)
        if not found and not re.fullmatch(TIME_ONLY, part.strip()):
            return unclear
        selected.update(found)
    if not selected or (AVERAGE in selected and has(text, r'tieu hoc|primary')):
        return unclear

    year = has(text, r'nam hoc|academic year|school year|20\d\d 20\d\d')
    term = has(text, r'hoc k[yi]|hk\s*(?:1|2|i|ii)|term (?:1|2|i|ii)|semester')
    if (term and selected == {FLAG}) or (has(text, r'tuan|week') and FLAG not in selected):
        return unclear
    if len(selected) > 1 and approved_match is not True:
        return blocked

    fields = {}
    for table, metric in sorted(selected):
        fields[table] = [*KEY, metric, 'week_no' if table == NOTES else 'term_id']
    if year:
        fields[YEARS] = ['id', 'label']
    if any(t not in visible or not set(names) <= columns[t].keys() for t, names in fields.items()):
        return blocked
    if year and not columns[YEARS]['label'].find(exp.UniqueColumnConstraint):
        return blocked
    for table, _ in selected:
        if len(selected) > 1:
            for key, target in zip(KEY, ('org_schools', YEARS, 'stu_profiles')):
                if not valid_key(columns, table, key, target):
                    return blocked
        elif year and not valid_key(columns, table, 'academic_year_id', YEARS):
            return blocked

    types = {f'{t}.{name}': columns[t][name].kind.sql('postgres', comments=False)
             for t, names in fields.items() for name in names}
    context = {'types': types, 'scope': 'school_id = :session_school'}
    if year:
        context['year'] = {f'{t}.academic_year_id': f'{YEARS}.id' for t, _ in sorted(selected)}
    if len(selected) > 1:
        context['match'] = list(KEY)
    return {'status': 'ok', 'fields': list(types), 'context': context,
            'reason': 'Đã chọn metadata. Chưa xác minh tham số và lịch sử dữ liệu.'}


if __name__ == '__main__':
    print(json.dumps(retrieve(' '.join(sys.argv[1:])), ensure_ascii=False, indent=2))
