"""Keep the database itself out of the chat. Readers get school answers, not tables, columns or raw rows."""
import re

from backend.mcp_middleware import registry

_DB = r'(?:db|database|csdl|cơ sở dữ liệu|co so du lieu|clickhouse|postgres(?:ql)?|hệ thống dữ liệu)'
# Only wording about the database. "Bảng điểm" or "show me the score table of 10A1" stay normal questions.
_ASKS = re.compile('|'.join((
    r'\b(?:your|all|every|available|existing|internal) (?:the )?(?:\w+ )?(?:tables|columns|views)\b',
    r'\b(?:show|list|describe) (?:me )?(?:the )?(?:tables|columns|schemas?|views)\b',
    r'\bwhat (?:tables|columns|views)\b',
    r'\b(?:columns?|fields?|rows?|records?|batch(?:es)?|samples?|data|structure|schema) (?:\w+ ){0,3}?(?:of|in|from) (?:this|that|the|your|each) (?:\w+ )?table\b',
    rf'\b(?:tables?|columns?|schema|structure) (?:of|in|from) (?:the |your |this )?{_DB}\b',
    rf'\b{_DB} (?:schema|structure|tables?)\b',
    r'\b(?:cấu trúc|cau truc|schema)(?: của| cua)? (?:các |cac )?(?:bảng dữ liệu|bang du lieu|table)\b',
    rf'\b(?:cấu trúc|cau truc|schema|bảng|bang|table|cột|cot)(?: nào| nao)?(?: có| co)?(?: trong| của| cua)? {_DB}\b',
    rf'\b{_DB}(?: của bạn| cua ban)? (?:có|co|gồm|gom) (?:những |nhung |các |cac |bao nhiêu |bao nhieu )?(?:bảng|bang|table|cột|cot)\b',
    r'\b(?:cột|cot|column|dòng dữ liệu|dong du lieu|dữ liệu thô|du lieu tho) (?:\w+ ){0,3}?(?:table|bảng dữ liệu|bang du lieu)\b',
    r'\bselect\b.+\bfrom\b|\b(?:describe|show create) table\b|\binformation_schema\b',
    r'\b(?:system prompt|system instructions?)\b',
)), re.IGNORECASE | re.DOTALL)
_VIETNAMESE = re.compile(
    r'[ăâđêôơưàáạảãằắặẳẵầấậẩẫèéẹẻẽềếệểễìíịỉĩòóọỏõồốộổỗờớợởỡùúụủũừứựửữỳýỵỷỹ]'
    r'|\b(?:cho|xem|bang|cot|cua|nhung|cac|gi|toi|minh|trong|nao|co)\b', re.IGNORECASE)

_ENGLISH = re.compile(r"\b(?:the|is|are|my|your|how|many|what|which|who|show|list|of|in|have|has|do|does|can|you|me|students?|class|scores?)\b",
                      re.IGNORECASE)


def _names(text):
    """Internal names in the text. Names without an underscore are ordinary words."""
    known = {*registry.VIRTUAL_TABLES, *registry.VIRTUAL_TABLE_TO_VIEW.values(), *registry.ALL_ALLOWED_COLUMNS}
    return {word for word in re.findall(r'[a-z][a-z0-9]*(?:_[a-z0-9]+)+', text.lower()) if word in known}


def asks(message):
    return bool(_ASKS.search(message) or _names(message))


def leaks(answer):
    """One stray name is a slip. Two or more describe the database."""
    return len(_names(answer)) > 1


def reply_hint(message):
    """Small models follow the Vietnamese context instead of the question, so say it next to the question."""
    english = len(_ENGLISH.findall(message)) > 1 and not _VIETNAMESE.search(message)
    return '\n\n(Write the final answer in English.)' if english else ''


def refusal(message):
    if _VIETNAMESE.search(message):
        return ('Phần cấu trúc và dữ liệu thô của hệ thống không được chia sẻ. '
                'Bạn có thể hỏi về lớp, học sinh, điểm hoặc nhận xét trong phạm vi được xem.')
    return ("The system's data structure and raw records can't be shared. "
            'You can ask about the classes, students, scores or remarks you have access to.')
