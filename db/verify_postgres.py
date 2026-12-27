"""Quick verification script for Sao Khuê Edu 29-table Aiven PostgreSQL OLTP database."""
from __future__ import annotations

import os
from pathlib import Path
import psycopg2
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")
POSTGRES_OLTP_URL = os.getenv("POSTGRES_OLTP_URL", "").strip()


def main() -> None:
    if not POSTGRES_OLTP_URL:
        raise RuntimeError("Set POSTGRES_OLTP_URL before connecting to PostgreSQL.")
    conn = psycopg2.connect(POSTGRES_OLTP_URL)
    conn.set_session(readonly=True, autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public' ORDER BY table_name"
            )
            tables = [r[0] for r in cur.fetchall()]
            print(f"Found {len(tables)} public tables on Aiven PostgreSQL:")
            for t in tables:
                cur.execute(f"SELECT COUNT(*) FROM {t}")
                print(f"  - {t:30s}: {cur.fetchone()[0]:5d} rows")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
