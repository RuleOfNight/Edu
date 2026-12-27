import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import jwt
from fastapi import HTTPException
from fastapi.testclient import TestClient

from assistant_core.service import create
from assistant_core.access import Authority
from assistant_core.data import Source
from examples.host import resolve_access
from examples.prepare import prepare
from sdk.assistant_lite import Assistant


class CoreCases(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, ASSISTANT_MODEL="")
        env.start()
        self.addCleanup(env.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.load("retail")

    def load(self, name):
        folder = self.root / name
        cfg = prepare(folder, name)
        self.public = folder / "public"
        self.key = (folder / "private.pem").read_bytes()
        self.user = resolve_access(name)
        self.sdk = Assistant(resolve_access=lambda user:user, private_key=self.key,
                             tenant_id=cfg["tenant_id"], issuer=cfg["issuer"], audience=cfg["audience"],
                             kid="sample", core_url="http://localhost")
        self.client = TestClient(create(self.public/"config.json", self.public/"sample.sqlite", folder/"history.db"))

    def token(self, **overrides):
        original = asyncio.run(self.sdk.ticket(self.user))
        claims = jwt.decode(original, options={"verify_signature":False})
        claims.update(overrides)
        return jwt.encode(claims, self.key, algorithm="RS256", headers={"kid":"sample"})

    def ask(self, message="Doanh thu", token=None, **params):
        body = {"session_id":"shared"}
        if message is None:
            body["history"] = True
        else:
            body.update(message=message, stream=False)
        return self.client.post("/v1/chat",json={**body,**params},
                                headers={"Authorization":"Bearer "+(token or self.token())})

    def test_read_and_permissions(self):
        self.assertIn("32.000.000", self.ask().json()["answer"])
        self.assertIn("85 sản phẩm", self.ask("Tồn kho").json()["answer"])
        a = self.ask("Chính sách nghỉ phép").json()["answer"]
        self.assertIn("3 ngày", a)
        self.assertNotIn("Hải Phòng", a)
        self.assertIn("Bạn muốn",self.ask("Chi nhánh nào tốt nhất?").json()["answer"])
        self.assertEqual(self.ask("Doanh thu theo chi nhánh").json()["table"]["rows"],
                         [["HN","20000000"],["HP","12000000"]])
        self.assertIn("kỳ này",self.ask("Kỳ này").json()["answer"])

    def test_scope_pairs_and_columns(self):
        grants = [dict(resource="revenue", action="read", scope={"branch_id":[b],"team":[t]})
                  for b,t in [("HN","A"),("HP","B")]]
        token = self.token(grants=grants)
        self.assertIn("30.000.000",self.ask(token=token).json()["answer"])
        auth = Authority(self.public/"config.json")
        ctx = auth.verify("Bearer "+token,"shared")
        src = Source(auth.cfg,self.public/"sample.sqlite")
        with self.assertRaises(HTTPException):
            src.read(ctx,"revenue","team")
        self.assertEqual(src.read(ctx,"revenue",filters={"branch_id":"DN"})["rows"],[])

    def test_invalid_identity(self):
        for change in [dict(tenant_id="other"), dict(aud="wrong"),dict(iss="other"),
                       dict(exp=int(time.time())-1),dict(exp=int(time.time())+600)]:
            self.assertEqual(self.ask(token=self.token(**change)).status_code,401)
        self.assertEqual(self.ask(token="bad").status_code,401)
        self.assertEqual(self.ask(persona="admin").status_code,422)
        self.assertEqual(self.client.get("/api/bootstrap").status_code,404)

    def test_bad_grants(self):
        for scope in [{}, {"branch_id":[]}, {"branch_id":[1]}, {"other":["HN"]}]:
            grants = [dict(resource="revenue", action="read", scope=scope)]
            self.assertEqual(self.ask(token=self.token(grants=grants)).status_code,403)
        self.assertEqual(self.ask(token=self.token(grants=[])).status_code,403)
        with self.assertRaises(HTTPException):
            asyncio.run(self.sdk.ticket(None))
        with self.assertRaises(HTTPException):
            asyncio.run(self.sdk.ticket({"sub":"old","tenant_id":"retail-a","grants":[]}))

    def test_session_isolation(self):
        self.ask()
        self.assertEqual(len(self.ask(None).json()["turns"]),1)
        self.assertEqual(self.ask(None,token=self.token(sub="other")).json()["turns"],[])
        self.assertEqual(self.ask(None,session_id="new").json()["turns"],[])
        self.user["grants"][0]["scope"]["branch_id"] = ["HN"]
        self.assertEqual(self.ask(None).json()["turns"],[])
        self.assertIn("20.000.000",self.ask().json()["answer"])

    def test_same_core_education(self):
        self.load("education")
        self.assertIn("2 học sinh",self.ask("Sĩ số lớp 6A").json()["answer"])
        self.assertNotIn("Doanh thu",self.ask("Tốt nhất?").json()["answer"])
        stream = self.ask("Số học sinh theo lớp",stream=True).text
        self.assertEqual([s for s in stream.splitlines() if s.startswith("event:")],
                         ["event: start","event: delta","event: table","event: done"])

    def test_configuration(self):
        cfg = self.public/"config.json"
        config = json.loads(cfg.read_text("utf8"))
        config["resources"]["inventory"]["columns"].append("missing")
        cfg.write_text(json.dumps(config),"utf8")
        import sqlite3
        with self.assertRaises(sqlite3.OperationalError):
            create(cfg,self.public/"sample.sqlite",self.root/"history.db")
