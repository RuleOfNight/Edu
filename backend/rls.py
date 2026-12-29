"""Provision one read-only ClickHouse principal per verified membership set."""
import hashlib
import hmac

from backend.config import CLICKHOUSE_OWNER_PASSWORD


def principal(subject, year, pairs):
    key = hashlib.sha256(subject.encode()).hexdigest()
    suffix = "_".join(f"{s}-{u}" for s, u in sorted(set(pairs)))
    return f"mcp_q_{key}_{year}_{suffix}"


def password(user):
    return hmac.new(CLICKHOUSE_OWNER_PASSWORD.encode(), b"clickhouse-rls:" + user.encode(), "sha256").hexdigest()


def provision(owner, user):
    digest = hashlib.sha256(password(user).encode()).hexdigest()
    owner.command(f"""CREATE USER OR REPLACE `{user}` IDENTIFIED WITH sha256_hash BY '{digest}'
        SETTINGS readonly=1, join_use_nulls=1, max_execution_time=5,
        max_memory_usage=268435456, max_rows_to_read=5000000,
        max_result_rows=5000, result_overflow_mode='throw'""")
    owner.command(f"GRANT mcp_query_views TO `{user}`")
