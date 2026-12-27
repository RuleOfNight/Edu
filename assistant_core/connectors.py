"""Each query owns a short-lived connection. Driver imports are source-specific."""
import os
import sqlite3
import ssl
from contextlib import closing
from pathlib import Path


def _secure(key):
    value = os.getenv(key, "1")
    if value not in ("0", "1"):
        raise ValueError(f"{key} must be 0 or 1")
    return value == "1"


def _remote(source, database, sql, params, source_id):
    ch = source == "clickhouse"
    prefix = "ASSISTANT_" + source_id.upper() if source_id else ("CH" if ch else "ASSISTANT_DB")
    ca = os.getenv((prefix if source_id else "ASSISTANT_DB") + "_CA") or None
    tls = _secure(prefix + "_TLS")
    port = os.getenv(prefix + "_PORT")
    options = dict(host=os.environ[prefix + "_HOST"], password=os.environ[prefix + "_PASSWORD"],
                   connect_timeout=5)
    user = os.environ[prefix + "_USER"]
    if ch:
        import clickhouse_connect
        if source_id and port:
            options["port"] = int(port)
        with closing(clickhouse_connect.get_client(
                **options, database=database, username=user, secure=tls, verify=True, ca_cert=ca,
                send_receive_timeout=30)) as client:
            return client.query(sql, parameters=params, settings={
                "max_execution_time": 20, "max_result_rows": 101,
                "result_overflow_mode": "throw", "readonly": 1,
            }).result_rows

    options.update(user=user, port=int(port or (5432 if source == "postgres" else 3306)))
    if source == "postgres":
        import psycopg2
        if tls and ca:
            options["sslrootcert"] = ca
        with closing(psycopg2.connect(**options, dbname=database,
                                      sslmode="verify-full" if tls else "disable",
                                      options="-c statement_timeout=20000")) as conn:
            conn.set_session(readonly=True)
            with conn.cursor() as cursor:
                cursor.execute(sql, params)
                return cursor.fetchall()
    if source == "mysql":
        import pymysql
        with closing(pymysql.connect(**options, database=database, charset="utf8mb4",
                                     read_timeout=30, write_timeout=30, ssl_disabled=not tls,
                                     ssl=ssl.create_default_context(cafile=ca) if tls else None)) as conn:
            with conn.cursor() as cursor:
                cursor.execute("SET SESSION MAX_EXECUTION_TIME = 20000")
                cursor.execute("START TRANSACTION READ ONLY")
                cursor.execute(sql, params)
                return cursor.fetchall()
    raise ValueError("Unknown source")


def query(source, database, sql, params, *, source_id=None):
    if source == "sqlite":
        uri = Path(database).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            conn.execute("PRAGMA query_only=ON")
            return conn.execute(sql, params).fetchall()
    try:
        return _remote(source, database, sql, params, source_id)
    except Exception:
        # A driver exception may include credentials, the query, or data from a server.
        raise ConnectionError(f"Cannot query {source} data source") from None
