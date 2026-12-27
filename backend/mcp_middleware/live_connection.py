"""Validated, process-local database handles. Each read opens a fresh connection."""
from __future__ import annotations

import ipaddress
import os
import re
import socket
import sqlite3
import ssl
import tempfile
import threading
import time
from collections import defaultdict
from contextlib import ExitStack, closing, contextmanager, suppress
from pathlib import Path, PureWindowsPath

from assistant_core.access import valid_identifier

_DEFAULT_ROOT = Path(__file__).resolve().parents[2] / 'data' / 'mcp_sources'
_DEMO_FILE = 'live_demo.sqlite'
_DEMO_ID = 0x4D435044
_DEMO_LOCK = threading.Lock()
_PORTS = {'postgres': 5432, 'mysql': 3306, 'clickhouse': 8123}
_INVALID = 'Thông số kết nối không hợp lệ.'
_NO_FILE = 'Chọn tên tệp SQLite hiện có trong thư mục nguồn đã cấp phép.'
_DENIED = 'Máy chủ chưa được cấp phép. Kiểm tra MCP_DB_ALLOWED_HOSTS.'
_MAX_TABLES = 1000
_MAX_COLUMNS = 20000


def _root() -> Path:
    return Path(os.getenv('MCP_SQLITE_DIR') or _DEFAULT_ROOT).resolve()


def _sqlite_path(database: str, root: Path) -> Path:
    if (not re.fullmatch(r'[\w][\w. -]{0,180}\.(?:sqlite3?|db)', database, re.I)
            or PureWindowsPath(database).is_reserved()):
        raise ValueError(_NO_FILE)
    file = root / database
    try:
        if (root == _root() and file.resolve(strict=True) == file and not file.is_symlink()
                and file.is_file() and file.stat().st_nlink == 1):
            return file
    except (OSError, RuntimeError):
        pass
    raise ValueError(_NO_FILE)


def _host(value: str, port: int) -> str:
    if not isinstance(value, str) or not 0 < len(value) <= 253 or '%' in value:
        raise ValueError(_INVALID)
    name = value.lower()
    if name == 'localhost':
        return name
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        if (not all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label)
                    for label in name.split('.')) or re.fullmatch(r'[\d.]+', name)):
            raise ValueError(_INVALID) from None
    else:
        if ip.is_loopback:
            return str(ip)
        if ip.is_unspecified or ip.is_link_local or ip.is_multicast or getattr(ip, 'ipv4_mapped', None):
            raise ValueError(_DENIED)
        name = str(ip)
    allowed = {h.strip().lower() for h in os.getenv('MCP_DB_ALLOWED_HOSTS', '').split(',')}
    endpoint = f'[{name}]:{port}' if ':' in name else f'{name}:{port}'
    if name not in allowed and endpoint not in allowed:
        raise ValueError(_DENIED)
    return name


def _address(host, port):
    """Validate before DNS and pin one numeric endpoint for the entire connection."""
    name = _host(host, port)
    if name == 'localhost':
        return '127.0.0.1'
    try:
        return str(ipaddress.ip_address(name))
    except ValueError:
        pass
    addresses = socket.getaddrinfo(name, port, type=socket.SOCK_STREAM)
    for *_, address in addresses:
        ip = ipaddress.ip_address(address[0])
        if (ip.is_loopback or ip.is_unspecified or ip.is_link_local or ip.is_multicast
                or getattr(ip, 'ipv4_mapped', None)):
            raise ValueError(_DENIED)
    return addresses[0][-1][0]


def _close(conn):
    # A transport error during cleanup must not echo credentials or mask the failure.
    with suppress(Exception):
        conn.close()


def _clickhouse_pool(host, tls):
    from urllib3 import PoolManager

    class DirectPool(PoolManager):
        def urlopen(self, method, url, **kwargs):
            kwargs['redirect'] = False
            kwargs['retries'] = False
            return super().urlopen(method, url, **kwargs)

    # Avoid ambient HTTP proxies and redirects. The IP is pinned, TLS verifies the DNS name.
    return DirectPool(cert_reqs=ssl.CERT_REQUIRED, assert_hostname=host, server_hostname=host) if tls else DirectPool()


class LiveConnection:
    """A private source held by the owning browser session, never a tool argument."""

    __slots__ = ('dialect', 'database', '_root', '_host', '_port', '_user', '_password', '_tls')

    def __init__(self, dialect, database, *, root=None, host=None, port=None, user=None, password=None, tls=False):
        self.dialect, self.database, self._root = dialect, database, root
        self._host, self._port = host, port
        self._user, self._password, self._tls = user, password, tls

    @property
    def label(self):
        return self.database

    def _open(self, stack):
        if self.dialect == 'sqlite':
            path = _sqlite_path(self.database, self._root)
            conn = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2)
            stack.callback(_close, conn)
            _protect_sqlite(conn)
            return conn
        ip = _address(self._host, self._port)
        if self.dialect == 'postgres':
            import psycopg2
            conn = psycopg2.connect(host=self._host, hostaddr=ip, port=self._port,
                                    user=self._user, password=self._password, dbname=self.database,
                                    passfile=os.devnull, sslmode='verify-full' if self._tls else 'disable',
                                    connect_timeout=5, options='-c statement_timeout=10000 -c lock_timeout=3000')
            stack.callback(_close, conn)
            conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
        elif self.dialect == 'mysql':
            import pymysql
            conn = pymysql.connect(host=self._host, port=self._port, database=self.database,
                                   user=self._user, password=self._password, connect_timeout=5,
                                   read_timeout=12, write_timeout=5, charset='utf8mb4', local_infile=False,
                                   defer_connect=True, ssl_disabled=not self._tls,
                                   ssl=ssl.create_default_context() if self._tls else None)
            stack.callback(_close, conn)
            sock = socket.create_connection((ip, self._port), timeout=5)
            stack.callback(_close, sock)
            conn.connect(sock=sock)
            with conn.cursor() as cursor:
                cursor.execute('SET SESSION MAX_EXECUTION_TIME = 10000')
                cursor.execute('START TRANSACTION READ ONLY')
        else:
            import clickhouse_connect
            pool = _clickhouse_pool(self._host, self._tls)
            stack.callback(pool.clear)
            conn = clickhouse_connect.get_client(
                host=ip, port=self._port, database=self.database, username=self._user,
                password=self._password, secure=self._tls, verify=True, pool_mgr=pool,
                server_host_name=self._host if self._tls else None, connect_timeout=5,
                send_receive_timeout=12, query_retries=0, autogenerate_session_id=False,
                settings={'readonly': 1, 'max_execution_time': 10})
            stack.callback(_close, conn)
        return conn

    @contextmanager
    def connection(self):
        with ExitStack() as stack:
            try:
                conn = self._open(stack)
            except ImportError:
                raise RuntimeError('Máy chủ thiếu trình điều khiển cơ sở dữ liệu.') from None
            except Exception:
                raise RuntimeError('Không mở được nguồn dữ liệu. Kiểm tra kết nối và quyền đọc.') from None
            yield conn

    def inspect(self, conn):
        try:
            if self.dialect == 'sqlite':
                return _inspect_sqlite(conn)
            from .live_introspect import inspect_remote
            return inspect_remote(self.dialect, conn, self.database)
        except Exception:
            raise RuntimeError('Không đọc được cấu trúc nguồn. Kiểm tra quyền đọc và giới hạn schema.') from None

    def catalog(self):
        with self.connection() as conn:
            return self.inspect(conn)


def connect_source(spec: dict) -> LiveConnection:
    """Validate only explicit connection fields. Never accept a URL, DSN, or driver options."""
    if type(spec) is not dict or not isinstance(spec.get('dialect'), str):
        raise ValueError(_INVALID)
    dialect, database = spec['dialect'], spec.get('database')
    if not isinstance(database, str) or not 0 < len(database) <= 200 or database.strip() != database:
        raise ValueError(_INVALID)
    if dialect == 'sqlite':
        if spec.keys() != {'dialect', 'database'}:
            raise ValueError(_INVALID)
        root = _root()
        _sqlite_path(database, root)
        return LiveConnection(dialect, database, root=root)
    if dialect not in _PORTS or spec.keys() - {'dialect', 'database', 'host', 'port', 'user', 'password', 'tls'}:
        raise ValueError(_INVALID)
    user, password = spec.get('user'), spec.get('password', '')
    tls = spec.get('tls', False)
    port = spec.get('port', 8443 if dialect == 'clickhouse' and tls else _PORTS[dialect])
    if (type(tls) is not bool or type(port) is not int or not 1 <= port <= 65535
            or not valid_identifier(database.replace('-', '_'))
            or not isinstance(user, str) or not re.fullmatch(r'[\w@.+-]{1,128}', user)
            or not isinstance(password, str) or len(password) > 4096 or '\x00' in password):
        raise ValueError(_INVALID)
    host = _host(spec.get('host'), port)
    return LiveConnection(dialect, database, host=host, port=port, user=user, password=password, tls=tls)


def _plain_tables(conn):
    names = []
    for schema, name, relation, *_ in conn.execute('PRAGMA main.table_list'):
        if schema == 'main' and relation == 'table' and not name.lower().startswith('sqlite_'):
            if len(names) >= _MAX_TABLES:
                raise ValueError('Nguồn có quá nhiều bảng.')
            names.append(name)
    return sorted(names)


def _protect_sqlite(conn):
    if sqlite3.sqlite_version_info < (3, 37):
        raise RuntimeError('Cần SQLite 3.37 trở lên.')
    conn.execute('PRAGMA query_only=ON')
    conn.execute('PRAGMA trusted_schema=OFF')
    deadline = time.monotonic() + 10
    conn.set_progress_handler(lambda: time.monotonic() >= deadline, 5000)
    # Bind the type checks, metadata and subsequent query to the same snapshot.
    conn.execute('BEGIN')
    allowed = set(_plain_tables(conn))

    def authorize(action, first, second, database, context):
        if context is not None:
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ and database in (None, 'main') and first in allowed:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_FUNCTION and second in {
                'count', 'sum', 'avg', 'min', 'max', 'round', 'coalesce', 'typeof', 'substr', 'like', 'lower', 'upper', 'date'}:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_PRAGMA:
            if first in {'table_list', 'table_xinfo', 'index_list', 'index_info', 'foreign_key_list'}:
                return sqlite3.SQLITE_OK
            if second is None and first in {'application_id', 'query_only', 'trusted_schema'}:
                return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    conn.set_authorizer(authorize)


def _pragma(conn, operation, name):
    # PRAGMA accepts no bound identifier. Only fixed operations with quoted string literals are used.
    quoted = name.replace("'", "''")
    return conn.execute(f"PRAGMA main.{operation}('{quoted}')")


def _sqlite_type(declared):
    dtype = declared.upper().strip()
    if not re.fullmatch(r'[A-Z][A-Z0-9 ]{0,48}(?:\(\s*\d+\s*(?:,\s*\d+\s*)?\))?', dtype):
        return 'UNKNOWN', 'other'
    base = dtype.partition('(')[0].strip()
    if 'INT' in base:
        kind = 'integer'
    elif any(x in base for x in ('CHAR', 'CLOB', 'TEXT')) or base in ('UUID', 'STRING'):
        kind = 'string'
    elif any(x in base for x in ('REAL', 'FLOA', 'DOUB', 'DECIMAL', 'NUMERIC', 'NUMBER')):
        kind = 'number'
    elif base in ('DATE', 'TIME', 'DATETIME', 'TIMESTAMP'):
        kind = 'date'
    else:
        kind = 'other'
    return dtype, kind


def _lookup(names):
    # SQLite NOCASE folds only ASCII characters, even for quoted Unicode identifiers.
    return {name.translate(_ASCII_LOWER): name for name in names}


_ASCII_LOWER = str.maketrans('ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')


def _inspect_sqlite(conn):
    tables, columns = {}, {}
    total = 0
    for name in _plain_tables(conn):
        fields, pk = [], []
        for _, col, declared, required, _, position, hidden in _pragma(conn, 'table_xinfo', name):
            if hidden:
                continue
            dtype, kind = _sqlite_type(declared)
            fields.append(dict(name=col, type=dtype, kind=kind, nullable=not (required or position)))
            if position:
                pk.append((position, col))
        if not fields:
            continue
        total += len(fields)
        if total > _MAX_COLUMNS:
            raise ValueError('Nguồn có quá nhiều cột.')
        columns[name] = _lookup(f['name'] for f in fields)
        unique = []
        for _, index, distinct, origin, partial in _pragma(conn, 'index_list', name):
            if distinct and not partial and origin != 'pk':
                key = [r[2] for r in _pragma(conn, 'index_info', index)]
                if key and all(col in columns[name].values() for col in key) and key not in unique:
                    unique.append(key)
        tables[name] = dict(name=name, schema_name=None, columns=fields,
                            primary_key=[col for _, col in sorted(pk)], unique_keys=sorted(unique), foreign_keys=[])
    by_name = _lookup(tables)
    for name, table in tables.items():
        groups = defaultdict(list)
        for fk_id, seq, target, local, remote, *_ in _pragma(conn, 'foreign_key_list', name):
            groups[fk_id].append((seq, target, local, remote))
        for rows in groups.values():
            rows.sort()
            parent = by_name.get(rows[0][1].translate(_ASCII_LOWER))
            if parent is None:
                continue
            left = [columns[name].get(r[2].translate(_ASCII_LOWER)) for r in rows]
            right = ([columns[parent].get((r[3] or '').translate(_ASCII_LOWER)) for r in rows]
                     if rows[0][3] is not None else tables[parent]['primary_key'].copy())
            if len(left) == len(right) and all(left) and all(right):
                table['foreign_keys'].append(dict(columns=left, schema_name=None, table=parent, references=right))
    return dict(dialect='sqlite', tables=list(tables.values()))


def demo_source() -> LiveConnection:
    """Publish a complete synthetic file once. Later schema and data changes survive."""
    root = _root()
    target = root / _DEMO_FILE
    with _DEMO_LOCK:
        if not target.exists():
            root.mkdir(parents=True, exist_ok=True)
            fd, temp = tempfile.mkstemp(dir=root, suffix='.tmp')
            os.close(fd)
            try:
                with closing(sqlite3.connect(temp)) as conn:
                    conn.execute(f'PRAGMA application_id={_DEMO_ID}')
                    sql = Path(__file__).resolve().parents[2] / 'examples' / 'mcp_schema' / 'live_demo' / 'seed.sql'
                    conn.executescript(sql.read_text(encoding='utf-8-sig'))
                # Atomic create without replacing a file seeded by another process.
                with suppress(FileExistsError):
                    os.link(temp, target)
            finally:
                Path(temp).unlink(missing_ok=True)
        source = connect_source({'dialect': 'sqlite', 'database': _DEMO_FILE})
        with source.connection() as conn:
            if conn.execute('PRAGMA application_id').fetchone()[0] != _DEMO_ID:
                raise ValueError('Tên tệp mẫu đã được sử dụng bởi một nguồn khác.')
        return source
