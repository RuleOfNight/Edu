"""Run with python -B -m unittest examples.federated.test_flow from the repository root."""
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
QUESTION = "Doanh thu và phí vận chuyển theo khu vực"
GRANTS = [
    {"resource": "sales", "action": "read", "scope": {"store_code": ["HN", "DN"]}},
    {"resource": "freight", "action": "read", "scope": {"hub_id": [10, 20]}},
]


def prepare(folder):
    """Create two databases and public.pem in a fresh folder. Return (config_path, private_key)."""
    folder = Path(folder).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    config = folder / "config.json"
    subprocess.run([
        sys.executable, "-B", "-m", "assistant_core.schema_import", "federate",
        "--mapping", HERE / "mapping.json", "--out", config,
    ], cwd=HERE.parents[1], check=True, timeout=30)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with (folder / "public.pem").open("xb") as out:
        out.write(key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))

    # Only the bundled SQLite fixtures are executed here. The importer reads DDL as text.
    with closing(sqlite3.connect(folder / "shop.sqlite")) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript((HERE / "shop.sql").read_text(encoding="utf-8"))
        db.executemany("INSERT INTO stores VALUES (?, ?, ?)", [
            ("retail-a", "HN", "Bắc"), ("retail-a", "DN", "Trung"),
            ("retail-a", "CT", "Tây"), ("retail-b", "HN", "Đông"),
        ])
        db.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?)", [
            ("retail-a", 1, "HN", 120000, "2025-03-01"),
            ("retail-a", 2, "HN", 180000, "2025-03-02"),
            ("retail-a", 3, "DN", 90000, "2025-03-03"),
            ("retail-a", 4, "CT", 850000, "2025-03-04"),
            ("retail-b", 1, "HN", 930000, "2025-03-05"),
        ])
    with closing(sqlite3.connect(folder / "ops.sqlite")) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript((HERE / "ops.sql").read_text(encoding="utf-8"))
        db.executemany("INSERT INTO hubs VALUES (?, ?, ?)", [
            ("retail-a", 10, "Bắc"), ("retail-a", 20, "Nam"),
            ("retail-a", 30, "Tây"), ("retail-b", 10, "Đông"),
        ])
        db.executemany("INSERT INTO parcels VALUES (?, ?, ?, ?, ?)", [
            ("retail-a", 1, 10, 22000, "2025-03-01"),
            ("retail-a", 2, 10, 28000, "2025-03-02"),
            ("retail-a", 3, 20, 16000, "2025-03-03"),
            ("retail-a", 4, 30, 710000, "2025-03-04"),  # Unassigned hub.
            ("retail-b", 1, 10, 990000, "2025-03-05"),  # Same hub ID, different tenant.
        ])
    return config, key


class FederatedFlow(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        temp = TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.config, cls.key = prepare(temp.name)

    def setUp(self):
        settings = json.loads(self.config.read_text(encoding="utf-8"))
        app = create(self.config, history=self.config.parent / f"{self._testMethodName}.sqlite")
        users = {
            "manager": {"sub": "manager", "tenant_id": "retail-a", "grants": GRANTS},
            "cashier": {"sub": "cashier", "tenant_id": "retail-a", "grants": GRANTS[:1]},
        }
        self.sdk = Assistant(
            resolve_access=users.__getitem__, private_key=self.key, kid="sample",
            tenant_id=settings["tenant_id"], issuer=settings["issuer"], audience=settings["audience"],
            core_url="http://localhost", transport=httpx.ASGITransport(app=app),
        )

    async def ask(self, user="manager"):
        request = Chat(message=QUESTION, session_id="retail", stream=False)
        response = await self.sdk.chat(user, request)
        return json.loads(response.body)

    def check_report(self, report):
        # Two orders and two parcels in the North must be aggregated before merging.
        # West is outside both grants. East uses the same IDs in a different tenant.
        self.assertEqual(report["table"], {
            "columns": ["Khu vực", "Doanh thu (đ)", "Phí vận chuyển (đ)"],
            "rows": [["Bắc", "300000", "50000"], ["Nam", "—", "16000"], ["Trung", "90000", "—"]],
        })

    @patch.dict(os.environ, {"ASSISTANT_MODEL": ""})
    async def test_offline_report(self):
        with patch("httpx.post") as post:
            self.check_report(await self.ask())
            post.assert_not_called()

    @patch.dict(os.environ, {"ASSISTANT_MODEL": "sample-model", "ASSISTANT_LLM_KEY": "sample-key",
                             "ASSISTANT_LLM_URL": "https://model.invalid/v1/chat/completions"})
    async def test_model_report(self):
        plan = {"items": [
            {"resource": "sales", "by": "zone", "when": "all", "filters": {}},
            {"resource": "freight", "by": "zone", "when": "all", "filters": {}},
        ], "clarify": ""}
        reply = httpx.Response(
            200, request=httpx.Request("POST", os.environ["ASSISTANT_LLM_URL"]),
            json={"choices": [{"message": {"content": json.dumps(plan)}}]},
        )
        with patch("httpx.post", return_value=reply) as post:
            self.check_report(await self.ask())
            post.assert_called_once()
            self.assertEqual(post.call_args.kwargs["json"]["messages"][-1]["content"], QUESTION)

    @patch.dict(os.environ, {"ASSISTANT_MODEL": ""})
    async def test_missing_freight_grant(self):
        self.check_report(await self.ask())
        denied = await self.ask("cashier")
        self.assertIsNone(denied["table"])
        self.assertTrue(denied["answer"])
        self.assertNotRegex(denied["answer"], r"\d")
