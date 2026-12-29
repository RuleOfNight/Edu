"""Bound model context without changing the authorized catalog or saved conversation."""
import os
from textwrap import shorten

from backend.mcp_middleware.discovery import words
from backend.mcp_middleware.registry import VIRTUAL_TABLES


def history_window(messages, question, budget=None):
    """Keep complete exchanges. Prefer the previous turn, then related and recent ones."""
    budget = int(os.getenv('CHAT_HISTORY_CHARS', '900')) if budget is None else budget
    if not messages:
        return []
    query = words(question)
    pairs = [messages[i:i+2] for i in range(0, len(messages)-1, 2)]
    if not pairs:
        return []
    def priority(i):
        return (i == len(pairs)-1, len(query & words(pairs[i][0]['content'])), i)
    chosen = set()
    for i in sorted(range(len(pairs)), key=priority, reverse=True):
        length = sum(len(m['content']) for m in pairs[i])
        if length <= budget or not chosen:
            chosen.add(i)
            budget -= length
        if budget <= 0:
            break
    return [m for i in sorted(chosen) for m in pairs[i]]


def catalog(names, budget=None):
    """Keep every authorized name in catalog order. Only summaries have a soft budget."""
    budget = int(os.getenv('CHAT_CATALOG_CHARS', '1200')) if budget is None else budget
    labels = {}
    for name in names:
        table = VIRTUAL_TABLES.get(name)
        if table is not None:
            labels[name] = table.get('summary') or table.get('description') or ''
    if not labels:
        return 'No permitted tables.'

    def render(width=None):
        lines = []
        for name, label in labels.items():
            if width is not None:
                label = shorten(label, width=width, placeholder='…')
            lines.append(f'{name} - {label}' if label else name)
        return '\n'.join(lines)

    full = render()
    if len(full) <= budget:
        return full

    # Reserve all names first, then give each summary the same space regardless of position.
    hint = '\nUse describe_data({}) for full table summaries.'
    names_only = '\n'.join(labels)
    width = (budget - len(names_only) - len(hint)) // len(labels) - len(' - ')
    return (render(width) if width >= 16 else names_only) + hint


def source_access(scope, names):
    """Group identical access descriptions from the current principal, not the user's text."""
    grouped = {}
    for name in names:
        # Only the school adapter implements class and subject descriptors.
        if VIRTUAL_TABLES[name].get('context') != 'school':
            continue
        text = scope.describe_vtable_scope(name)
        grouped.setdefault(text, []).append(name)
    lines = []
    for text, views in grouped.items():
        if len(text) <= 350:
            lines.append(','.join(views) + ' -> ' + text)
        else:
            lines.append(','.join(views) + ' -> partial, verify with tools')
    return '\n'.join(lines)


def compact_directory(data):
    """Directory matches identify records only. Keep distinguishing attributes and scope flags."""
    result = {}
    for key, values in data.items():
        if key in ('engine', 'hierarchy_tree_rollup', 'duration_ms', 'queries_executed') or values in (None, [], {}):
            continue
        if isinstance(values, list) and all(isinstance(v, dict) for v in values):
            distinct = {k for item in values for k in item if k.endswith(('_name', '_id', '_display_tag'))
                        or k in ('curriculum_bound', 'simd_score', 'is_in_user_scope', 'match_part')}
            if distinct:
                values = [{k: val for k, val in item.items() if k in distinct} for item in values]
        if isinstance(values, dict):
            values = {k: v for k, v in values.items() if v is not None}
        if values != {}:
            result[key] = values
    return result
