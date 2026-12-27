"""Bound model context without changing the authorized catalog or saved conversation."""
import os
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


def catalog(names, budget=None, *, matches=None):
    """Bound the entire block, including separators. Keep ranked fields before other keys."""
    budget = int(os.getenv('CHAT_CATALOG_CHARS', '1200')) if budget is None else budget
    if budget <= 0:
        return ''
    names = dict.fromkeys(name for name in names if name in VIRTUAL_TABLES)
    if not names:
        return 'No permitted tables.'[:budget]
    if matches is not None:
        names = [name for name in matches if name in names]
        if not names:
            return 'No schema match. List authorized sources with describe_data.'[:budget]

    lines, signatures = [], {}
    for i, name in enumerate(names):
        table = VIRTUAL_TABLES[name]
        columns = table['columns']
        label = table.get('summary') or table.get('description', '')
        if matches is None:
            keys = tuple(columns)
            fields = '=' + signatures[keys] if keys in signatures else ','.join(keys)
            line = f'{name} ({label}): {fields}'
            if len(line) <= budget:
                signatures.setdefault(keys, name)
            else:
                line = name
        else:
            # Reserve space for other facets even if the first table is extremely wide.
            room = (budget + 1) // (len(names) - i) - 1
            focus = [k for k in matches[name] if k in columns]
            keys = [k for k in columns if k.endswith('_id')]
            line = name
            for key in dict.fromkeys([*(focus[:4] or list(columns)[:3]), *keys]):
                addition = (': ' if line == name else ',') + key
                if len(line) + len(addition) <= room:
                    line += addition
            if not focus and label and len(line) + len(label) + 3 <= room:
                line += f' ({label})'
        if len(line) <= budget:
            lines.append(line)
            budget -= len(line) + 1
    return '\n'.join(lines) or 'Use describe_data.'[:budget]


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
