"""Provider-independent terminal function, handled locally and never sent to MCP."""
import json
import re

from .report_tables import displayable
from .verify import REVIEW, WARNING

FINISH = {
    'name': 'finish',
    'description': 'End the turn. Give a concise Vietnamese answer and the ordered result_id values to display. For requested lists select their result_id even with a partial or empty preview. table_rows is the available count. Use [] for prose only. Call alone.',
    'inputSchema': {
        'type': 'object',
        'properties': {
            'answer': {'type': 'string', 'minLength': 1},
            'tables': {'type': 'array', 'items': {'type': 'integer'}},
        },
        'required': ['answer', 'tables'],
        'additionalProperties': False,
    },
}


def finish_turn(calls, steps, usage, *, last=False, truncated=False):
    """Return None for more tools, a final tuple on success, or False for one forced repair."""
    finals = [args for name, args in calls if name == 'finish']
    if not finals and calls and not last and not truncated:
        return None
    body = finals[0] if len(finals) == len(calls) == 1 else None
    if isinstance(body, str):
        try:
            body = json.loads(body)
        except ValueError:
            body = None
    if isinstance(body, dict) and set(body) == {'answer', 'tables'} and not truncated:
        answer, ids = body['answer'], body['tables']
        if (isinstance(answer, str) and answer.strip() and not re.search(r'(?m)^ *\|? *:?-{2,}:? *\|', answer)
                and isinstance(ids, list) and len(ids) <= len(steps)
                and all(type(i) is int and 1 <= i <= len(steps) and displayable(steps[i-1]) for i in ids)
                and len(set(ids)) == len(ids)):
            answer = answer.strip()
            review = REVIEW.get()
            fault = review.check(answer) if review else None
            if fault and not usage.get('finish_retry'):
                review.fault, review.draft = fault, answer
                usage['finish_retry'] = True
                return False
            if fault:
                usage['unchecked_figure'] = True
                answer += WARNING
            usage['result_ids'] = ids
            return answer, steps, usage
    if usage.get('finish_retry'):
        usage['finish_failed'] = True
        return 'AI chưa hoàn tất phần trả lời và chọn bảng. Vui lòng thử lại.', steps, usage
    usage['finish_retry'] = True
    return False


def finish_only(number, usage):
    return number > 6 or usage.get('finish_retry', False)


def final_spec(tools, steps):
    """Constrain a forced finish or repair without resending unrelated tool definitions."""
    tool = tools[-1]
    spec = tool.get('function', tool)
    assert spec['name'] == 'finish'
    ids = [i for i, step in enumerate(steps, 1) if displayable(step)]
    description = f"{FINISH['description']} Valid result_id values: {ids}. Use each at most once. No Markdown grids."
    review = REVIEW.get()
    if review:
        description += review.note()
    updated = dict(spec, description=description)
    return [dict(tool, function=updated) if 'function' in tool else updated]
