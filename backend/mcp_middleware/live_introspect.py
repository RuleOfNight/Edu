"""Read a live, grant-filtered catalog on the same connection used for SELECT."""
from __future__ import annotations

import re
import time
from collections import defaultdict

_MAX_TABLES = 1000
_MAX_ROWS = 20_000  # Columns and key members are independently bounded, never truncated.
_MAX_CHECKS = 4096

# pg_catalog exposes metadata even when a schema or one of its columns is denied.
# PostgreSQL information_schema.table_constraints also omits SELECT-only roles.
_PG_RELATIONS = """
    SELECT c.oid, n.nspname, c.relname
    FROM pg_catalog.pg_class AS c
    JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
    WHERE pg_catalog.current_database() = %s
      AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
      AND pg_catalog.left(n.nspname, 3) <> 'pg_'
      AND n.nspname <> 'information_schema'
      AND pg_catalog.has_schema_privilege(n.oid, 'USAGE')
      AND pg_catalog.has_any_column_privilege(c.oid, 'SELECT')
"""
_PG_COLUMNS = f"""
    SELECT r.nspname, r.relname, a.attname, pg_catalog.format_type(a.atttypid, a.atttypmod),
           NOT (a.attnotnull OR t.typnotnull)
    FROM ({_PG_RELATIONS}) AS r
    JOIN pg_catalog.pg_attribute AS a ON a.attrelid = r.oid
    JOIN pg_catalog.pg_type AS t ON t.oid = a.atttypid
    WHERE a.attnum > 0 AND NOT a.attisdropped
      AND pg_catalog.has_column_privilege(r.oid, a.attnum, 'SELECT')
    ORDER BY r.nspname, r.relname, a.attnum
"""
# indkey is zero-based. Include only unconditional, direct unique indexes and skip
# INCLUDE columns. FK arrays are one-based and must be paired by position.
_PG_KEYS = f"""
    WITH rel AS ({_PG_RELATIONS})
    SELECT r.nspname, r.relname, CASE WHEN i.indisprimary THEN 'p' ELSE 'u' END,
           i.indexrelid, x.pos, i.indnkeyatts, a.attname, NULL, NULL, NULL
    FROM rel AS r
    JOIN pg_catalog.pg_index AS i ON i.indrelid = r.oid
    CROSS JOIN LATERAL pg_catalog.generate_series(1, i.indnkeyatts::integer) AS x(pos)
    JOIN pg_catalog.pg_attribute AS a ON a.attrelid = r.oid AND a.attnum = i.indkey[x.pos-1]
    WHERE i.indisunique AND i.indisvalid AND i.indisready
      AND i.indpred IS NULL AND i.indexprs IS NULL
      AND pg_catalog.has_column_privilege(r.oid, a.attnum, 'SELECT')
    UNION ALL
    SELECT r.nspname, r.relname, 'f', k.oid, x.pos, pg_catalog.cardinality(k.conkey),
           a.attname, p.nspname, p.relname, b.attname
    FROM rel AS r
    JOIN pg_catalog.pg_constraint AS k ON k.conrelid = r.oid AND k.contype = 'f'
    JOIN rel AS p ON p.oid = k.confrelid
    CROSS JOIN LATERAL pg_catalog.generate_subscripts(k.conkey, 1) AS x(pos)
    JOIN pg_catalog.pg_attribute AS a ON a.attrelid = r.oid AND a.attnum = k.conkey[x.pos]
    JOIN pg_catalog.pg_attribute AS b ON b.attrelid = p.oid AND b.attnum = k.confkey[x.pos]
    WHERE pg_catalog.has_column_privilege(r.oid, a.attnum, 'SELECT')
      AND pg_catalog.has_column_privilege(p.oid, b.attnum, 'SELECT')
    ORDER BY 1, 2, 3, 4, 5
"""

# PRIVILEGES includes effective SELECT via table grants and active roles. The
# presence of a column in this view alone can also mean INSERT or UPDATE only.
_MY_COLUMNS = """
    SELECT TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME, DATA_TYPE, IS_NULLABLE = 'YES'
    FROM information_schema.COLUMNS
    WHERE BINARY TABLE_SCHEMA = BINARY DATABASE() AND BINARY TABLE_SCHEMA = BINARY %s
      AND FIND_IN_SET('select', LOWER(PRIVILEGES)) > 0
    ORDER BY BINARY TABLE_NAME, ORDINAL_POSITION
"""
# MySQL can hide individual key members in KEY_COLUMN_USAGE. STATISTICS is
# table-scoped. Check FK width against the entire referenced index so a hidden
# trailing member cannot create a shorter, spurious relationship.
_MY_KEYS = """
    SELECT s.TABLE_SCHEMA, s.TABLE_NAME, IF(s.INDEX_NAME = 'PRIMARY', 'p', 'u'),
           s.INDEX_NAME, s.SEQ_IN_INDEX, NULL, s.COLUMN_NAME, NULL, NULL, NULL
    FROM information_schema.STATISTICS AS s
    WHERE BINARY s.TABLE_SCHEMA = BINARY DATABASE() AND BINARY s.TABLE_SCHEMA = BINARY %s
      AND s.NON_UNIQUE = 0
    UNION ALL
    SELECT k.TABLE_SCHEMA, k.TABLE_NAME, 'f', k.CONSTRAINT_NAME, k.ORDINAL_POSITION,
           (SELECT COUNT(*) FROM information_schema.STATISTICS AS ix
            WHERE BINARY ix.TABLE_SCHEMA = BINARY k.REFERENCED_TABLE_SCHEMA
              AND BINARY ix.TABLE_NAME = BINARY k.REFERENCED_TABLE_NAME
              AND ix.INDEX_NAME = rc.UNIQUE_CONSTRAINT_NAME),
           k.COLUMN_NAME, k.REFERENCED_TABLE_SCHEMA, k.REFERENCED_TABLE_NAME, k.REFERENCED_COLUMN_NAME
    FROM information_schema.KEY_COLUMN_USAGE AS k
    JOIN information_schema.REFERENTIAL_CONSTRAINTS AS rc
      ON BINARY rc.CONSTRAINT_SCHEMA = BINARY k.TABLE_SCHEMA
     AND BINARY rc.TABLE_NAME = BINARY k.TABLE_NAME AND rc.CONSTRAINT_NAME = k.CONSTRAINT_NAME
    WHERE BINARY k.TABLE_SCHEMA = BINARY DATABASE()
      AND BINARY k.REFERENCED_TABLE_SCHEMA = BINARY k.TABLE_SCHEMA
    ORDER BY 1, 2, 3, 4, 5
"""
_CH_COLUMNS = """
    SELECT database, table, name, left(type, 512)
    FROM system.columns
    WHERE database = {db:String} AND database = currentDatabase()
    ORDER BY table, position
"""


def _kind(dtype):
    base = dtype.split('(', 1)[0].strip().lower()
    if dtype.endswith('[]'):
        return 'other'
    if re.fullmatch(r'(?:tiny|small|medium|big)?int(?:eger)?|u?int(?:8|16|32|64|128|256)', base):
        return 'integer'
    if re.fullmatch(r'decimal(?:32|64|128|256)?|numeric|float(?:32|64)?|double(?: precision)?|real', base):
        return 'number'
    if base in {'date', 'date32', 'datetime', 'datetime64', 'timestamp', 'time', 'year'} or base.startswith(('timestamp ', 'time ')):
        return 'date'
    if base in {'char', 'varchar', 'character', 'character varying', 'uuid', 'string', 'fixedstring',
                'text', 'tinytext', 'mediumtext', 'longtext', 'enum', 'enum8', 'enum16'}:
        return 'string'
    return 'other'


def _check_size(rows):
    if len(rows) > _MAX_ROWS:
        raise ValueError('Quá nhiều cột hoặc thành phần khóa. Hãy giới hạn quyền đọc của tài khoản.')
    return rows


def _query(cursor, sql, database):
    cursor.execute(sql + f' LIMIT {_MAX_ROWS + 1}', (database,))
    return _check_size(cursor.fetchall())


def _quoted(identifier):
    if not identifier or len(identifier) > 256 or any(ord(c) < 32 for c in identifier):
        raise ValueError('Tên định danh ClickHouse không hợp lệ.')
    return '`' + identifier.replace('\\', '\\\\').replace('`', '\\`') + '`'


def _clickhouse(conn, database):
    # SHOW COLUMNS is distinct from SELECT. CHECK GRANT evaluates current roles,
    # including partial revokes, without reading even one application row.
    settings = {'readonly': 1, 'max_execution_time': 10, 'result_overflow_mode': 'throw',
                'max_result_rows': _MAX_ROWS + 1}
    rows = conn.query(_CH_COLUMNS + f' LIMIT {_MAX_ROWS + 1}', parameters={'db': database},
                      settings=settings).result_rows
    by_table = defaultdict(list)
    for schema, table, name, dtype in _check_size(rows):
        if schema == database:
            by_table[table].append((name, dtype))
    if not by_table:
        return
    if len(by_table) > _MAX_TABLES:
        raise ValueError('Quá nhiều bảng trong cơ sở dữ liệu.')
    db = _quoted(database)
    checks = 0
    deadline = time.monotonic() + 10

    def granted(suffix):
        nonlocal checks
        checks += 1
        if checks > _MAX_CHECKS or time.monotonic() > deadline:
            raise ValueError('Quá nhiều quyền cột cần kiểm tra trong ClickHouse.')
        value = conn.command('CHECK GRANT SELECT' + suffix, settings={'readonly': 1})
        if value not in (0, 1, '0', '1'):
            raise ValueError('Không xác minh được quyền SELECT của ClickHouse.')
        return value in (1, '1')

    whole_db = granted(f' ON {db}.*')
    for table, columns in by_table.items():
        target = f' ON {db}.{_quoted(table)}'
        whole_table = whole_db or granted(target)
        for name, dtype in columns:
            if not whole_table and not granted(f'({_quoted(name)}){target}'):
                continue
            nullable = False
            while dtype.startswith(('LowCardinality(', 'Nullable(')) and dtype.endswith(')'):
                nullable |= dtype.startswith('Nullable(')
                dtype = dtype.split('(', 1)[1][:-1]
            # Enum labels, nested field names and time zones may contain arbitrary text.
            if not re.fullmatch(r'[a-zA-Z0-9]+(?:\([0-9, ]+\))?', dtype):
                dtype = dtype.split('(', 1)[0]
            yield database, table, name, dtype, nullable


def _build(columns, keys):
    tables, visible = {}, defaultdict(set)
    for schema, name, column, dtype, nullable in columns:
        key = schema, name
        if key not in tables:
            if len(tables) >= _MAX_TABLES:
                raise ValueError('Quá nhiều bảng trong cơ sở dữ liệu.')
            tables[key] = dict(schema_name=schema, name=name, columns=[], primary_key=[],
                               unique_keys=[], foreign_keys=[])
        if column in visible[key]:
            raise ValueError('Trùng tên cột trong dữ liệu cấu trúc.')
        visible[key].add(column)
        tables[key]['columns'].append(dict(name=column, type=dtype, kind=_kind(dtype), nullable=bool(nullable)))

    groups = defaultdict(list)
    for schema, name, kind, key_id, pos, width, col, dest_schema, dest_name, ref in keys:
        if (schema, name) in tables:
            groups[(schema, name), kind, key_id].append((pos, width, col, (dest_schema, dest_name), ref))
    for (key, kind, _), members in groups.items():
        table = tables[key]
        members.sort(key=lambda v: v[0])
        size = len(members)
        if any(pos != i or (width != size and (kind == 'f' or width is not None))
               for i, (pos, width, *_) in enumerate(members, 1)):
            continue
        local = [m[2] for m in members]
        if not visible[key].issuperset(local):
            continue
        if kind == 'p':
            table['primary_key'] = local
        elif kind == 'u':
            table['unique_keys'].append(local)
        elif kind == 'f':
            dest = members[0][3]
            remote = [m[4] for m in members]
            if dest in tables and all(m[3] == dest for m in members) and visible[dest].issuperset(remote):
                table['foreign_keys'].append(dict(schema_name=dest[0], table=dest[1], columns=local,
                                                   references=remote))
    return list(tables.values())


def inspect_remote(dialect: str, conn, database: str) -> dict:
    """Inspect only the current principal. The caller owns the connection and error redaction."""
    if not isinstance(database, str) or not database or '\x00' in database:
        raise ValueError('Cần tên cơ sở dữ liệu hợp lệ.')
    if dialect == 'postgresql':
        dialect = 'postgres'
    if dialect == 'clickhouse':
        if database.casefold() in {'system', 'information_schema'}:
            raise ValueError('Không thể dùng cơ sở dữ liệu hệ thống.')
        tables = _build(_clickhouse(conn, database), [])
    elif dialect in ('mysql', 'postgres'):
        if dialect == 'mysql' and database.casefold() in {'mysql', 'sys', 'information_schema', 'performance_schema'}:
            raise ValueError('Không thể dùng cơ sở dữ liệu hệ thống.')
        cols, keys = (_PG_COLUMNS, _PG_KEYS) if dialect == 'postgres' else (_MY_COLUMNS, _MY_KEYS)
        with conn.cursor() as cursor:
            rows = _query(cursor, cols, database)
            if dialect == 'mysql' and any(row[0] != database for row in rows):
                raise ValueError('Nguồn dữ liệu không khớp với cơ sở dữ liệu đã chọn.')
            tables = _build(rows, _query(cursor, keys, database) if rows else [])
    else:
        raise ValueError('Không hỗ trợ nguồn dữ liệu này.')
    return {'dialect': dialect, 'tables': tables}
