"""Current-turn, post-policy results. The model chooses the display order."""
from __future__ import annotations

import json
from typing import Any




def displayable(step: dict[str, Any]) -> bool:
    data = step.get('structured')
    if (step.get('is_error') or step.get('_suppress_ui_table') or not isinstance(data, dict)
            or data.get('suppress_ui_table') or data.get('zero_row_reason')
            or data.get('status', 'OK') != 'OK' or (step.get('arguments') or {}).get('show_table') is False):
        return False
    if step.get('display_table'):
        return True
    return isinstance(data.get('rows'), list) and bool(data['rows'])


def display_tables(steps, selected):
    """IDs are one-based positions, never supplied by a database row or a previous turn."""
    tables = []
    for index in selected:
        step = steps[index - 1]
        if not displayable(step):
            raise ValueError('Unavailable result')
        if step.get('display_table'):
            table = step['display_table']
        else:
            data = step['structured']
            args = step.get('arguments') or {}
            table = {k: data[k] for k in (
                'rows', 'scope_notice', 'compiled_sql_clickhouse', 'db_user', 'engine_mode',
                'spotlight_tag', 'injection_alerts', 'dlp_alerts', 'branch_split',
            ) if k in data}
            table.update(
                tool_name=step['tool_name'],
                explanation=data.get('explanation') or args.get('explanation', ''),
                column_labels=data.get('column_labels') or args.get('column_labels', {}),
                columns=data.get('columns') or list(data['rows'][0]),
                row_count=len(data['rows']),
            )
        tables.append(dict(table, result_id=index))
    return tables


def preview_payload(step, payload, *, limit=None, max_chars=3200):
    """Fit short results as a whole. Never promote UI-only values into model input."""
    rows = payload['rows']
    total = len((step.get('structured') or {}).get('rows') or rows)
    if limit is None:
        # Preserve a small sample for large queries, including wide text fields.
        budget = min(640, max_chars)
        size = 2
        for row in rows:
            size += len(json.dumps(row, ensure_ascii=False, separators=(',', ':'))) + 1
            if size > budget:
                break
        limit = len(rows) if size <= budget else 3
    upstream_partial = bool(payload.get('preview_truncated'))
    count = min(len(rows), limit)
    if displayable(step):
        payload['result_id'] = step['step']
        payload['table_rows'] = total
    while True:
        payload['rows'] = rows[:count]
        partial = upstream_partial or count < total or count < len(rows)
        if partial:
            payload['preview_truncated'] = True
            if 'result_id' in payload:
                payload['display_hint'] = f"finish.tables=[{step['step']}] displays all {total} returned rows even if preview is empty."
        else:
            payload.pop('preview_truncated', None)
        text = json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
        if len(text) <= max_chars or not count:
            step['preview_count'] = count
            return text
        count -= 1
