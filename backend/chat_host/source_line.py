"""One short line under an answer: where its figures come from. No SQL, no internal names."""
from __future__ import annotations


def _some(note, key, one, many):
    names, total = note.get(key) or [], note.get(key + '_total', 0)
    if not names or not total:
        return None
    if total > 3 or len(names) > 3:
        return f'{total} {many}'
    return ' '.join(filter(None, [one, ', '.join(map(str, names))]))


def _time(note):
    terms, years = note.get('terms') or [], note.get('years') or []
    parts = []
    if terms:
        parts.append('học kỳ ' + ' và '.join(map(str, terms)))
    if years:
        parts.append('năm học ' + ', '.join(years))
    return ', '.join(parts) or None


def describe(note):
    parts = [note['title']]
    if note.get('row_total') == 0:
        return f"{note['title']} · không có dòng nào khớp điều kiện"
    parts += [_time(note), _some(note, 'schools', '', 'cơ sở'), _some(note, 'classes', 'lớp', 'lớp'),
              _some(note, 'subjects', 'môn', 'môn')]
    if note.get('students_total'):
        parts.append(f"{note['students_total']} học sinh")
    return ' · '.join(p for p in parts if p)


def source_line(steps):
    """Everything the answer could have used, or None when no figures were looked up."""
    lines, formulas, updated = [], [], None
    for step in steps:
        data = step.get('structured')
        if step.get('tool_name') != 'query_data' or step.get('is_error') or not isinstance(data, dict):
            continue
        source = data.get('source')
        if not source or data.get('status') == 'ACCESS_DENIED':
            continue
        updated = source.get('updated_at') or updated
        lines += [x for x in dict.fromkeys(map(describe, source['notes'])) if x not in lines]
        formulas += [f for f in source.get('formulas', []) if f not in formulas]
    return dict(lines=lines, formulas=formulas, updated_at=updated) if lines else None
