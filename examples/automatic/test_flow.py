"""Run with python -B -m unittest -v examples.automatic.test_flow. No external model needed."""
import json
import os
import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException

from assistant_core.service import create
from sdk.assistant_lite import Assistant, Chat


HERE = Path(__file__).resolve().parent
DDL = HERE / "schema.sql"
QUESTION = "Dùng chi phí gộp hay chi phí ròng?"


def mock_completion():
    """Only the fake model knows the proposed metrics. The CLI receives the DDL alone."""
    def option(title, value, unit, keyword):
        return {"title": title, "resource": {
            "source_id": "plant", "table": "production_runs", "tenant_column": "org",
            "dimensions": ["factory_id"], "dimension_labels": {"factory": "Nhà máy"},
            "lookups": {"factory": {"table": "factories", "column": "factory_name"}},
            "metric": "sum", "value": value, "unit": unit, "date_column": "completed_on",
            "label": title, "keywords": [keyword], "grain": "Mỗi đợt sản xuất",
        }}

    proposal = {
        "tenant_columns": {"plant": {"production_runs": "org", "factories": "org"}},
        "proposals": [
            {"id": "production", "question": "", "options": [
                option("Sản lượng thực tế", "actual_units", "sản phẩm", "sản lượng"),
            ]},
            {"id": "cost", "question": QUESTION, "options": [
                option("Chi phí gộp", "gross_cost_vnd", "VND", "chi phí"),
                option("Chi phí ròng", "net_cost_vnd", "VND", "chi phí"),
            ]},
        ],
    }
    message = {"role": "assistant", "content": json.dumps(proposal, ensure_ascii=False)}
    return {"choices": [{"index": 0, "message": message, "finish_reason": "stop"}]}


@contextmanager
def model_server():
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.path, self.headers.get("Authorization"), body))
            payload = json.dumps(mock_completion(), ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1/chat/completions", calls
        finally:
            server.shutdown()
            worker.join()


def seed_database(folder):
    # Only this test executes the fixed schema fixture, after the CLI has finished.
    with closing(sqlite3.connect(folder / "plant.sqlite")) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(DDL.read_text(encoding="utf-8"))
        db.executemany("INSERT INTO factories VALUES (?, ?, ?)", [
            ("works-a", 10, "An Phú"), ("works-a", 20, "Bình Minh"),
            ("works-a", 30, "Ngoài quyền"), ("works-b", 10, "Khác công ty"),
        ])
        db.executemany("INSERT INTO production_runs VALUES (?, ?, ?, ?, ?, ?, ?)", [
            ("works-a", 1, 10, "2025-04-01", 30, 120000, 100000),
            ("works-a", 2, 10, "2025-04-02", 20, 90000, 75000),
            ("works-a", 3, 20, "2025-04-03", 40, 200000, 180000),
            ("works-a", 4, 30, "2025-04-04", 800, 880000, 800000),
            ("works-b", 1, 10, "2025-04-05", 900, 990000, 900000),
        ])


class AutomaticOnboarding(unittest.IsolatedAsyncioTestCase):
    def onboard(self, folder):
        config = folder / "config.json"
        analyze = ["analyze", "--schema", f"plant=sqlite={DDL}"]
        build = ["build", "--profile", HERE / "profile.json", "--out", config]

        def cli(*args, expected=0):
            result = subprocess.run(
                [sys.executable, "-B", "-m", "assistant_core.onboard", *args, "--state", folder / "state"],
                cwd=HERE.parents[1], capture_output=True, encoding="utf-8", timeout=30,
                env={**os.environ, "ASSISTANT_MODEL": "local-test", "ASSISTANT_LLM_KEY": "test-only",
                     "ASSISTANT_LLM_URL": url, "NO_PROXY": "127.0.0.1"},
            )
            self.assertEqual(result.returncode, expected, result.stderr)
            return result.stderr if expected else result.stdout

        with model_server() as (url, calls):
            first = cli(*analyze)
            self.assertIn(QUESTION, first)
            self.assertIn("gross_cost_vnd", first)
            self.assertIn("net_cost_vnd", first)
            self.assertIn("cost", cli(*build, expected=2))
            self.assertFalse(config.exists())
            cli("answer", "--choose", "cost=2")
            cached = cli(*analyze)
            self.assertNotIn(QUESTION, cached)
            self.assertIn("net_cost_vnd", cached)
            cli(*build)

        self.assertEqual(len(calls), 1)
        path, auth, body = calls[0]
        self.assertEqual((path, auth, body["model"]), ("/v1/chat/completions", "Bearer test-only", "local-test"))
        metadata = json.loads(body["messages"][-1]["content"])
        runs = metadata["plant"]["tables"]["production_runs"]
        self.assertEqual(runs["fk"], [[["org", "factory_id"], "factories", ["org", "factory_id"]]])
        self.assertNotIn("works-a", json.dumps(body))
        self.assertNotIn("CREATE TABLE", json.dumps(body))
        self.assertFalse((folder / "plant.sqlite").exists())
        return config

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        config = self.onboard(folder)
        settings = json.loads(config.read_text(encoding="utf-8"))
        resources = settings["resources"]
        self.assertEqual(resources["production"]["value"], "actual_units")
        self.assertEqual(resources["cost"]["value"], "net_cost_vnd")
        self.assertNotIn("gross_cost_vnd", resources["cost"]["columns"])
        for resource in resources.values():
            self.assertEqual(resource["scope_columns"], ["factory_id"])
            step, = resource["lookups"]["factory"]["path"]
            self.assertEqual(step, {"table": "factories", "tenant_column": "org",
                                    "local": ["org", "factory_id"], "remote": ["org", "factory_id"]})

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        (folder / "public.pem").write_bytes(key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
        seed_database(folder)
        app = create(config, history=folder / "history.sqlite")

        def resolve(user):
            allowed, scope = {
                "manager": (["production", "cost"], {"factory_id": [10, 20]}),
                "operator": (["production"], {"factory_id": [10]}),
                "bad-grant": (["production"], {"factory": ["An Phú"]}),
            }[user]
            grants = [{"resource": name, "action": "read", "scope": scope} for name in allowed]
            return {"sub": user, "tenant_id": "works-a", "grants": grants}

        self.sdk = Assistant(
            resolve_access=resolve, private_key=key, kid="sample",
            tenant_id=settings["tenant_id"], issuer=settings["issuer"], audience=settings["audience"],
            core_url="http://localhost", transport=httpx.ASGITransport(app=app),
        )

    async def ask(self, message, user="manager"):
        request = Chat(message=message, session_id="manufacturing", stream=False)
        response = await self.sdk.chat(user, request)
        return json.loads(response.body)

    @patch.dict(os.environ, {"ASSISTANT_MODEL": ""})
    async def test_schema_to_authorized_report(self):
        report = await self.ask("Sản lượng và chi phí theo nhà máy")
        self.assertEqual(report["table"], {
            "columns": ["Nhà máy", "Sản lượng thực tế (sản phẩm)", "Chi phí ròng (VND)"],
            "rows": [["An Phú", "50", "175000"], ["Bình Minh", "40", "180000"]],
        })
        total = await self.ask("Tổng chi phí")
        self.assertIn("355.000 VND", total["answer"])
        for message, user in [("Sản lượng tại 30", "manager"), ("Chi phí theo nhà máy", "operator")]:
            denied = await self.ask(message, user)
            self.assertIsNone(denied["table"])
            self.assertTrue(denied["answer"])
            self.assertNotRegex(denied["answer"], r"\d|Ngoài quyền|Khác công ty")

        # A display name alone cannot stand in for the required physical factory ID.
        with self.assertRaises(HTTPException) as denied:
            await self.ask("production", "bad-grant")
        self.assertEqual(denied.exception.status_code, 403)
