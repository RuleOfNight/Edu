import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from assistant_core.service import create
from examples.host import resolve_access
from examples.prepare import prepare
from sdk.assistant_lite import Assistant


CHAT = {"session_id": "shared", "message": "Doanh thu", "stream": False}
HISTORY = {"session_id": "shared", "history": True}
URL = "/api/assistant/chat"
WIDGET = Path(__file__).resolve().parents[1] / "widget"


class MountCases(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, ASSISTANT_MODEL="")
        env.start()
        self.addCleanup(env.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        cfg = prepare(self.root, "retail")
        public = self.root / "public"
        core = create(public / "config.json", public / "sample.sqlite", self.root / "history.db")
        self.access = resolve_access("retail")
        self.sdk = Assistant(resolve_access=lambda user: self.access, kid="sample",
                             private_key=(self.root / "private.pem").read_bytes(),
                             tenant_id=cfg["tenant_id"], issuer=cfg["issuer"], audience=cfg["audience"],
                             core_url="http://localhost", transport=httpx.ASGITransport(app=core))
        self.app = FastAPI()

        def current_user(request: Request):
            if request.cookies.get("session") == "valid":
                return "retail"

        async def verify_request(request: Request, user=Depends(current_user)):
            if user and request.headers.get("x-csrf-token") != "expected":
                raise HTTPException(403)

        self.sdk.mount(self.app, current_user=current_user, verify_request=verify_request)
        self.client = TestClient(self.app, cookies={"session": "valid"}, headers={"X-CSRF-Token": "expected"})
        self.addCleanup(self.client.close)

    def test_json_stream_and_history(self):
        result = self.client.post(URL, json=CHAT)
        self.assertEqual(result.status_code, 200)
        self.assertIn("32.000.000", result.json()["answer"])
        self.assertEqual(result.headers["cache-control"], "no-store")
        stream = self.client.post(URL, json={**CHAT, "message": "Doanh thu theo chi nhánh", "stream": True})
        self.assertTrue(stream.headers["content-type"].startswith("text/event-stream"))
        self.assertEqual(stream.headers["x-accel-buffering"], "no")
        self.assertEqual([line for line in stream.text.splitlines() if line.startswith("event:")],
                         ["event: start", "event: delta", "event: table", "event: done"])
        data = self.client.post(URL, json=HISTORY).json()
        self.assertEqual(data["context"], result.json()["context"])
        self.assertEqual(len(data["turns"]), 2)
        self.assertEqual(data["turns"][1]["table"]["rows"], [["HN", "20000000"], ["HP", "12000000"]])
        self.access["grants"][0]["scope"]["branch_id"] = ["HN"]
        self.assertEqual(self.client.post(URL, json=HISTORY).json()["turns"], [])
        self.assertIn("20.000.000", self.client.post(URL, json=CHAT).json()["answer"])

    def test_auth_csrf_permissions_and_identity(self):
        for body in (CHAT, HISTORY):
            with self.subTest(body=body):
                with TestClient(self.app) as anonymous:
                    self.assertEqual(anonymous.post(URL, json=body).status_code, 401)
                self.assertEqual(self.client.post(URL, json=body, headers={"X-CSRF-Token": "bad"}).status_code, 403)
                for field in ("tenant_id", "sub", "grants", "user"):
                    self.assertEqual(self.client.post(URL, json={**body, field: "admin"}).status_code, 422)
        self.assertEqual(self.client.post(URL, json=HISTORY).json()["turns"], [])
        self.access["grants"] = []
        for body in (CHAT, HISTORY):
            self.assertEqual(self.client.post(URL, json=body).status_code, 403)

    def test_custom_endpoint_and_assets(self):
        self.assertEqual(self.client.get("/widget/v1/assistant.js").status_code, 404)
        assets = self.root / "widget"
        shutil.copytree(WIDGET, assets)
        (assets / "secret.txt").write_text("private", encoding="utf-8")
        app = FastAPI()

        def verify(request: Request):
            return request.headers.get("x-csrf-token") == "expected"

        self.sdk.mount(app, current_user=lambda: "retail", verify_request=verify,
                       endpoint="/custom/chat", widget_dir=assets)
        with TestClient(app) as client:
            self.assertEqual(client.post(URL, json=CHAT).status_code, 404)
            self.assertEqual(client.post("/custom/chat", json=CHAT).status_code, 403)
            self.assertEqual(client.post("/custom/chat", json=CHAT, headers={"X-CSRF-Token": "expected"}).status_code, 200)
            for filename, mime in (("assistant.js", "text/javascript"), ("index.html", "text/html"),
                                   ("chat.js", "text/javascript"), ("chat.css", "text/css")):
                response = client.get("/widget/v1/" + filename)
                self.assertEqual(response.content, (assets / filename).read_bytes())
                self.assertTrue(response.headers["content-type"].startswith(mime))
            for name in ("secret.txt", "private.pem", "%2e%2e%2fprivate.pem", "..%5cprivate.pem"):
                self.assertEqual(client.get("/widget/v1/" + name).status_code, 404)

    def test_mount_checks_configuration_before_adding_routes(self):
        app = FastAPI()
        with self.assertRaises(TypeError):
            self.sdk.mount(app, current_user=lambda: "retail", verify_request=None)
        with self.assertRaises(FileNotFoundError):
            self.sdk.mount(app, current_user=lambda: "retail", verify_request=lambda: True, widget_dir=self.root)
        with TestClient(app) as client:
            self.assertEqual(client.post(URL, json=CHAT).status_code, 404)
