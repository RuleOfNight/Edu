"""Run from the repository root with python -B -m unittest examples.onboarding.test_flow."""
import json
import os
import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from assistant_core.service import create
from sdk.assistant_lite import Assistant, Chat


HERE = Path(__file__).resolve().parent
DDL = HERE / "schema.sql"
MAPPING = HERE / "mapping.json"


def run_import(mode, output, *args):
    subprocess.run(
        [sys.executable, "-B", "-m", "assistant_core.schema_import", mode, DDL,
         "--dialect", "sqlite", *args, "--out", output],
        cwd=HERE.parents[1], check=True, timeout=30,
    )
    return json.loads(output.read_text(encoding="utf-8"))


def seed_database(database):
    # Execute only this repository's fixed test fixture. The importer never executes DDL.
    with closing(sqlite3.connect(database)) as conn, conn:
        conn.executescript(DDL.read_text(encoding="utf-8"))
        conn.executemany('INSERT INTO "Vận đơn" VALUES (?, ?, ?, ?)', [
            ("A1", "logistics-a", "HN", 45000),
            ("A2", "logistics-a", "HN", 30000),
            ("A3", "logistics-a", "HP", 50000),
            ("A4", "logistics-a", "DN", 800000),  # Unassigned warehouse.
            ("B1", "logistics-b", "HN", 900000),  # Same warehouse code, different company.
        ])


class LogisticsOnboarding(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name)
        catalog = run_import("inspect", folder / "catalog.json")
        table, = catalog["tables"]
        self.assertEqual(table["name"], "Vận đơn")
        self.assertEqual(table["primary_key"], ["Mã vận đơn"])

        config = folder / "config.json"
        settings = run_import("build", config, "--mapping", MAPPING)
        resource = settings["resources"]["shipping_fees"]
        self.assertEqual(resource["tenant_column"], "Mã doanh nghiệp")
        self.assertEqual(resource["dimensions"], {"Mã kho": "string"})
        self.assertCountEqual(resource["columns"], ["Mã kho", "Phí giao hàng"])

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        (folder / "public.pem").write_bytes(key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
        database = folder / "sample.sqlite"
        seed_database(database)
        app = create(config, database, folder / "history.sqlite")
        users = {
            "dispatcher": {
                "sub": "dispatcher",
                "tenant_id": "logistics-a",
                "grants": [{"resource": "shipping_fees", "action": "read",
                            "scope": {"Mã kho": ["HN", "HP"]}}],
            },
        }
        self.sdk = Assistant(
            resolve_access=users.__getitem__, private_key=key, kid="sample",
            tenant_id=settings["tenant_id"], issuer=settings["issuer"], audience=settings["audience"],
            core_url="http://localhost", transport=httpx.ASGITransport(app=app),
        )

    async def ask(self, message):
        body = Chat(message=message, session_id="logistics", stream=False)
        response = await self.sdk.chat("dispatcher", body)
        return json.loads(response.body)

    @patch.dict(os.environ, {"ASSISTANT_MODEL": ""})
    async def test_shipping_fees(self):
        total = await self.ask("Tổng phí vận chuyển")
        self.assertIsNone(total["table"])
        self.assertIn("125.000 đ", total["answer"])

        grouped = await self.ask("Phí vận chuyển theo kho")
        self.assertEqual(grouped["table"], {
            "columns": ["Kho", "Phí vận chuyển (đ)"],
            "rows": [["HN", "75000"], ["HP", "50000"]],
        })

        denied = await self.ask("Phí vận chuyển tại DN")
        self.assertIsNone(denied["table"])
        self.assertTrue(denied["answer"])
        self.assertNotRegex(denied["answer"], r"\d")
