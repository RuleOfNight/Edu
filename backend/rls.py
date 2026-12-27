"""ClickHouse principals for the demo. Provision only configured identities at startup."""
from dataclasses import asdict
from itertools import combinations
import hashlib
import hmac
import json
from pathlib import Path

from backend.config import DEMO_PERSONAS, CLICKHOUSE_OWNER_PASSWORD


def principal(subject, year, pairs):
    key = hashlib.sha256(subject.encode()).hexdigest()
    suffix = "_".join(f"{s}-{u}" for s, u in sorted(set(pairs)))
    return f"mcp_q_{key}_{year}_{suffix}"


def password(user):
    return hmac.new(CLICKHOUSE_OWNER_PASSWORD.encode(), b"clickhouse-rls:" + user.encode(), "sha256").hexdigest()


def provision(owner):
    for persona in DEMO_PERSONAS:
        if not persona.is_active:
            continue
        # The demo has at most four schools. A subset must never inherit the others.
        for n in range(1, len(persona.memberships) + 1):
            for subset in combinations(persona.memberships, n):
                user = principal(persona.sso_subject, persona.school_year_id, subset)
                digest = hashlib.sha256(password(user).encode()).hexdigest()
                owner.command(f"""CREATE USER OR REPLACE `{user}` IDENTIFIED WITH sha256_hash BY '{digest}'
                    SETTINGS readonly=1, join_use_nulls=1, max_execution_time=5,
                    max_memory_usage=268435456, max_rows_to_read=5000000,
                    max_result_rows=5000, result_overflow_mode='throw'""")
                owner.command(f"GRANT mcp_query_views TO `{user}`")


def seed_demo(owner):
    from backend.mcp_middleware.auth_header import DemoPermissionSeed
    profiles = json.loads(Path(__file__).with_name("demo_permissions.json").read_text("utf8"))
    rows = []
    for p in DEMO_PERSONAS:
        if not p.is_active:
            continue
        grants = DemoPermissionSeed.model_validate(profiles[p.username]).expand(p.school_year_id, p.memberships)
        for grant in grants:
            row = asdict(grant)
            del row["identity_key"]
            rows.append(dict(sso_subject=p.sso_subject, school_year_id=p.school_year_id, **row))
    if rows:
        owner.insert("ai_core.permission", [list(row.values()) for row in rows], column_names=list(rows[0]))
