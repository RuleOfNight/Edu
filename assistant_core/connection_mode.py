"""Read a driver name from local configuration without opening a data source."""
import os
import re

from .dialect import normalize_dialect
from .relations import ImportErrorDDL


_SCHEME = re.compile(
    r'(postgresql|postgres|mysql|sqlite3?|clickhouse)(?:\+[a-z0-9_]+)?://(?=\S)', re.I | re.ASCII)


def connection_hint(profile: dict | None, sid: str) -> str | None:
    """Return only a canonical driver hint. Never keep DSNs or infer drivers from ports."""
    if not isinstance(sid, str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,31}', sid) or sid == 'db':
        raise ImportErrorDDL('Mã nguồn không hợp lệ.')
    if profile is None:
        profile = {}
    if not isinstance(profile, dict) or not isinstance(profile.get('sources', {}), dict):
        raise ImportErrorDDL('Cấu hình kết nối cần là đối tượng JSON hợp lệ.')
    spec = profile.get('sources', {}).get(sid, {})
    if sid == 'main' and 'sources' not in profile:
        spec = profile
    if not isinstance(spec, dict):
        raise ImportErrorDDL('Cấu hình nguồn cần là đối tượng JSON hợp lệ.')
    if 'source' in spec:
        return normalize_dialect(spec['source'])

    # Extract only the scheme. A malformed URI must never put credentials into diagnostics.
    schemes = set()
    for key in ('dsn', 'url', 'database'):
        value = spec.get(key)
        match = _SCHEME.match(value) if isinstance(value, str) else None
        if match:
            schemes.add('sqlite' if match[1].lower() == 'sqlite3' else normalize_dialect(match[1]))
    if len(schemes) > 1:
        raise ImportErrorDDL('Các địa chỉ kết nối khai báo loại nguồn mâu thuẫn.')
    if schemes:
        return schemes.pop()

    value = os.getenv(f'ASSISTANT_{sid.upper()}_DIALECT')
    if not value and sid == 'main':
        value = os.getenv('ASSISTANT_DB_DIALECT')
    if value:
        return normalize_dialect(value)
    database = spec.get('database')
    if (isinstance(database, str) and '://' not in database
            and database.lower().endswith(('.sqlite', '.sqlite3'))):
        return 'sqlite'
    return None
