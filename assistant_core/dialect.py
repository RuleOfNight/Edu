"""Detect a DDL dialect offline. A generic catalog never selects a database driver."""
import re
from dataclasses import dataclass
from itertools import groupby

from sqlglot.dialects.postgres import Postgres
from sqlglot.tokens import TokenType

from .relations import ImportErrorDDL


@dataclass(frozen=True)
class Detection:
    catalog: dict | None
    candidates: tuple[str, ...]
    reason: str
    resolved: str | None


def normalize_dialect(value: str) -> str:
    name = value.strip().lower() if isinstance(value, str) else ""
    if name in ("postgresql", "pgsql"):
        return "postgres"
    if name in ("postgres", "sqlite", "mysql", "clickhouse"):
        return name
    raise ImportErrorDDL("Chỉ hỗ trợ PostgreSQL, MySQL, SQLite và ClickHouse.")


class _Scanner(Postgres.Tokenizer):
    """Lex the union of common quoting styles, including dollar-quoted strings."""
    IDENTIFIERS = ['"', '`', ('[', ']')]
    STRING_ESCAPES = ["'", "\\"]
    COMMENTS = ["--", "#", ("/*", "*/")]
    COMMANDS = set()


# Patterns see space-separated tokens. A column type must follow a column name.
_COLUMN = r"[(,] [^ (),]+ "
_TABLE = re.compile(r"^(?:CREATE (?:OR REPLACE )?(?:(?:TEMP|TEMPORARY|UNLOGGED) )?|ALTER )TABLE ")
_TYPES = {
    "postgres": re.compile(_COLUMN + r"(?:BIGSERIAL|SMALLSERIAL|TIMESTAMPTZ|JSONB|BYTEA)\b"),
    "clickhouse": re.compile(_COLUMN + r"(?:UINT(?:8|16|32|64|128|256)\b|(?:NULLABLE|LOWCARDINALITY|DATETIME64) \()"),
}


def _signals(statement: str) -> set[str]:
    found = set()
    # pg_dump guards precede the first statement without a semicolon.
    if re.match(r"^\\ (?:UN)?RESTRICT \w+", statement):
        found.add("postgres")
        statement = statement.split(" ", 3)[-1]
    if statement.startswith("PRAGMA "):
        found.add("sqlite")
    if re.match(r"^(?:SET (?:STANDARD_CONFORMING_STRINGS|STATEMENT_TIMEOUT|PG_CATALOG|SEARCH_PATH) |SELECT PG_CATALOG \. SET_CONFIG |ALTER TABLE ONLY |CREATE EXTENSION )", statement):
        found.add("postgres")
    if re.match(r"^(?:SET @ OLD_\w+ = @@|LOCK TABLES )", statement):
        found.add("mysql")
    if not _TABLE.match(statement):
        return found
    for name, rule in _TYPES.items():
        if rule.search(statement):
            found.add(name)
    # MySQL also accepts SERIAL. Require corroboration before choosing PostgreSQL.
    if " :: " in statement or (re.search(_COLUMN + r"SERIAL\b", statement) and
            re.search(r"\bPUBLIC \. |\b(?:UUID|GEN_RANDOM_UUID \()", statement)):
        found.add("postgres")
    if re.search(r"\bENGINE (?:= )?\w*MERGETREE\b", statement):
        found.add("clickhouse")
    if re.search(r"\bENGINE (?:= )?(?:INNODB|MYISAM)\b|\bAUTO_INCREMENT = |(?:\b(?:(?:BIG|MEDIUM|SMALL|TINY)?INT|INTEGER|UNSIGNED|NULL|KEY|ZEROFILL)|\)) AUTO_INCREMENT\b", statement):
        found.add("mysql")
    if re.search(r"\) WITHOUT ROWID\b|\b(?:INT|INTEGER|KEY|ASC|DESC|ABORT|FAIL|IGNORE|REPLACE|ROLLBACK) AUTOINCREMENT\b", statement):
        found.add("sqlite")
    return found


def _evidence(sql: str) -> set[str]:
    try:
        tokens = _Scanner().tokenize(sql)
    except Exception:
        raise ImportErrorDDL("Không đọc được DDL. Kiểm tra dấu nháy và chú thích.") from None
    found = set()
    for separator, group in groupby(tokens, key=lambda t: t.token_type == TokenType.SEMICOLON):
        if separator:
            continue
        first = next(group)
        if first.token_type == TokenType.INSERT:
            continue
        words = [first, *group]
        statement = " ".join("?" if t.token_type == TokenType.IDENTIFIER or t.token_type.name.endswith("STRING")
                             else t.text.upper() for t in words)
        found.update(_signals(statement))
    return found


def detect(sql: str, hint: str | None = None) -> Detection:
    """Use explicit evidence first, otherwise compare the imported table metadata."""
    from .schema_import import DIALECTS, inspect_schema

    if not isinstance(sql, str) or not sql.strip():
        raise ImportErrorDDL("Cần file DDL chứa CREATE TABLE.")
    selected = normalize_dialect(hint) if hint is not None else None
    evidence = _evidence(sql)
    if len(evidence) > 1:
        raise ImportErrorDDL("DDL có dấu hiệu xung đột giữa nhiều hệ. Hãy tách file theo hệ cơ sở dữ liệu.")
    if selected and evidence and selected not in evidence:
        raise ImportErrorDDL("Hệ đã chọn xung đột với cú pháp DDL. Kiểm tra cấu hình nguồn và file DDL.")
    if selected or evidence:
        name = selected or next(iter(evidence))
        reason = "Đã dùng hệ cơ sở dữ liệu được chỉ định." if selected else "Đã nhận diện hệ từ cú pháp DDL."
        return Detection(inspect_schema(sql, name), (name,), reason, name)

    catalogs = {}
    for name in DIALECTS:
        try:
            catalogs[name] = inspect_schema(sql, name)
        except ImportErrorDDL:
            continue
    if not catalogs:
        raise ImportErrorDDL("Không đọc được khai báo bảng. Hãy kiểm tra cú pháp và xuất DDL schema-only.")

    # ClickHouse assumes non-null columns and rewrites ordinary SQL type names.
    # Without ClickHouse evidence these defaults should not block an ANSI draft.
    ordinary = [catalog for name, catalog in catalogs.items() if name != "clickhouse"]
    tables = (ordinary or [catalogs["clickhouse"]])[0]["tables"]
    if any(catalog["tables"] != tables for catalog in ordinary):
        return Detection(None, tuple(catalogs),
                         "Các hệ hiểu khác nhau về tên bảng/cột, kiểu dữ liệu, NULL hoặc khóa. "
                         "Hãy chọn hệ đã xuất DDL.", None)
    compatible = tuple(name for name, catalog in catalogs.items() if catalog["tables"] == tables)
    return Detection({"dialect": "generic", "tables": tables}, compatible,
                     "Đã đọc cấu trúc chung. Cần xác nhận hệ trước khi kết nối.", None)
