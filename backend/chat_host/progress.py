"""Public activity summaries derived from tool calls and verified outcomes."""


import json
import re


def intent(fragment):
    """Read only a complete first explanation field, never SQL or unfinished text."""
    match = re.match(r'^\s*\{\s*"explanation"\s*:\s*', fragment)
    if not match:
        return None
    try:
        value, _ = json.JSONDecoder().raw_decode(fragment, match.end())
    except ValueError:
        return None
    if isinstance(value, str) and value.strip():
        return dict(step_id='model', label=' '.join(value.split()), status='running')


def title(tool, args):
    text = ' '.join(str(args.get('explanation') or '').split())
    if text:
        return text
    if tool == 'describe_data':
        topic = args.get('query') or ', '.join(map(str, args.get('tables') or args.get('definitions') or []))
        return f'Tra mô tả về {topic}' if topic else 'Xem danh mục dữ liệu được phép đọc'
    if tool == 'find_entities':
        terms = args.get('queries') or [args.get('keyword') or '']
        return 'Đối chiếu tên ' + ', '.join(map(str, terms))
    return {
        'get_my_scope': 'Kiểm tra phạm vi dữ liệu',
        'query_data': 'Tra cứu số liệu',
        'search_documents': 'Tra cứu tài liệu nội bộ',
        'search_knowledge_rag': 'Tra cứu văn bản liên quan',
    }.get(tool, 'Tra cứu dữ liệu')


def outcome(tool, args, response, elapsed):
    err = response.get('error') or {}
    source = (response.get('result') or {}).get('structuredContent') or {}
    state = 'done'
    if err:
        info = err.get('data') or {}
        rule = (info.get('details') or {}).get('rule')
        state = 'error'
        if rule == 'NO_SELECT_STAR':
            detail = 'Đã chặn trước khi chạy. Cần liệt kê từng cột thay vì chọn tất cả bằng dấu *.'
        elif info.get('http_status') in (401, 403):
            detail = 'Tài khoản chưa có quyền thực hiện yêu cầu này.'
            state = 'blocked'
        elif info.get('blocked_stage') == 'STEP_2_AST_FIREWALL':
            detail = 'Câu truy vấn không hợp lệ. Chưa chạy trên dữ liệu.'
        else:
            detail = 'Tra cứu gặp lỗi. Chưa có kết quả để kết luận.'
    elif source.get('status') == 'ACCESS_DENIED':
        state = 'blocked'
        detail = 'Bộ lọc vượt phạm vi được cấp. Chưa thể kết luận dữ liệu trống.'
    elif tool == 'describe_data':
        n, k = len(source.get('tables', {})), len(source.get('definitions', {}))
        parts = ([f'{n} nguồn'] if n else []) + ([f'{k} quy ước'] if k else [])
        detail = 'Tìm thấy ' + ' và '.join(parts) if parts else 'Không tìm thấy mô tả phù hợp'
    elif tool == 'search_documents':
        n = len(source.get('hits', []))
        detail = f'Tìm thấy {n} đoạn tài liệu' if n else 'Không tìm thấy đoạn tài liệu phù hợp'
    elif tool == 'query_data':
        n = source.get('row_count', 0)
        detail = f'Trả về {n} dòng' if n else 'Không có dòng nào khớp trong phạm vi được xem'
    else:
        detail = ''
    return dict(label=title(tool, args), detail=detail, status=state, ms=elapsed)
