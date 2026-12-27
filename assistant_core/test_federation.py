"""Tests for merging aggregates and for the service commit boundary."""
import asyncio
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from fastapi.testclient import TestClient

from assistant_core.access import Settings
from assistant_core.data import Source
from assistant_core.federation import federation_report
from assistant_core.planner import MultiPlan, Plan
from assistant_core.service import create
from sdk.assistant_lite import Assistant


def config():
    resources = {}
    for name, label, dim in [("sales", "Doanh thu", "zone"), ("fees", "Phí vận chuyển", "region")]:
        resources[name] = dict(source_id=name, label=label, unit="đ", keywords=[label], table="facts",
                               dimensions={dim: "string", "site": "integer"}, columns=[dim, "amount"],
                               dimension_domains={dim: "area"}, dimension_labels={dim: "Khu vực"},
                               date_column="paid_at", metric="sum", value="amount", grain="invoice")
    return Settings(version=1, tenant_id="a", issuer="app", audience="core", keys={"kid": "key.pem"},
                    resources=resources, sources={name: dict(source="sqlite", database=name + ".db")
                                                  for name in resources})


def grouped():
    return [Plan(resource="sales", by="zone"), Plan(resource="fees", by="region")]


def result(rows, more=False):
    return {"rows": rows, "more": more}


class ReportCases(unittest.TestCase):
    def setUp(self):
        self.cfg = config()
        self.verify = Mock()
        self.verify.return_value.scopes.return_value = [{"site": [1]}]
        self.source = Mock()
        self.items = grouped()

    def report(self, *parts):
        self.source.read.side_effect = parts
        return federation_report(self.cfg, self.source, self.verify, self.items)

    def test_outer_join_by_domain_and_exact_keys(self):
        report = self.report(result([["B", 0], ["Z", None]]), result([["A", 3], ["B", 4], ["b", 5]]))
        self.assertEqual(report["table"], {"columns": ["Khu vực", "Doanh thu (đ)", "Phí vận chuyển (đ)"],
                         "rows": [["A", "—", "3"], ["B", "0", "4"], ["Z", "—", "—"], ["b", "—", "5"]]})
        self.assertEqual(self.verify.call_count, 3)

    def test_total_missing_value_and_no_data(self):
        for item in self.items:
            item.by = None
        self.assertEqual(self.report(result([]), result([[0]]))["table"]["rows"], [["—", "0"]])
        self.assertIsNone(self.report(result([]), result([]))["table"])
        with self.assertRaises(HTTPException):
            self.report(result([[1], [2]]), result([[3]]))

    def test_reject_bad_keys_and_truncation(self):
        for rows in [[["x", 1], ["x", 2]], [[None, 1]], [["", 1]], [[1, 3]], [["x"]], [[]]]:
            with self.subTest(rows=rows), self.assertRaises(HTTPException) as error:
                self.report(result(rows))
            self.assertEqual(error.exception.status_code, 409)
        many = [[str(i), i] for i in range(100)]
        self.assertEqual(len(self.report(result(many), result(many))["table"]["rows"]), 100)
        for parts in [(result(many, more=True),), (result(many), result([["new", 3]]))]:
            with self.assertRaises(HTTPException) as error:
                self.report(*parts)
            self.assertEqual(error.exception.status_code, 422)

    def test_incompatible_plan_never_reads(self):
        fees = self.cfg.resources["fees"]
        for obj, attr, value in [(fees, "dimension_domains", {}), (fees, "dimension_domains", {"region": "other"}),
                                 (fees, "dimensions", {"region": "integer"}), (fees, "metric", "document"),
                                 (fees, "source_id", "missing"), (self.items[1], "by", None),
                                 (self.items[1], "when", "current"), (self.items[1], "resource", "sales")]:
            with self.subTest(attr=attr, value=value), patch.object(obj, attr, value), self.assertRaises(HTTPException):
                self.report()
        self.source.read.assert_not_called()

    def test_grants_preflight_and_expiry_before_next_source(self):
        ctx = self.verify.return_value
        ctx.scopes.side_effect = lambda name: [{"site": [1]}] if name == "sales" else []
        with self.assertRaises(HTTPException) as error:
            self.report()
        self.assertEqual(error.exception.status_code, 403)
        self.source.read.assert_not_called()
        ctx.scopes.side_effect = None
        self.verify.side_effect = [ctx, ctx, HTTPException(401)]
        with self.assertRaises(HTTPException) as error:
            self.report(result([["A", 100]]))
        self.assertEqual(error.exception.status_code, 401)
        self.assertEqual(self.source.read.call_count, 1)


class ServiceCases(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, ASSISTANT_MODEL="")
        env.start()
        self.addCleanup(env.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        cfg = config()
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        (folder / "key.pem").write_bytes(key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
        private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption())
        (folder / "config.json").write_text(cfg.model_dump_json(), encoding="utf-8")
        sdk = Assistant(resolve_access=lambda user: user, private_key=private, tenant_id="a", issuer="app",
                        audience="core", kid="kid", core_url="http://localhost")
        grants = [dict(resource=name, action="read", scope={"site": [1]}) for name in cfg.resources]
        token = asyncio.run(sdk.ticket(dict(sub="reader", tenant_id="a", grants=grants)))
        for item, rows in zip(grouped(), [[("A", 1), ("A", 4), ("B", 5)], [("A", 10), ("C", 0)]]):
            with closing(sqlite3.connect(folder / (item.resource + ".db"))) as db, db:
                db.execute(f"CREATE TABLE facts(tenant_id TEXT, site INTEGER, {item.by} TEXT, amount INTEGER, paid_at TEXT)")
                db.executemany("INSERT INTO facts VALUES ('a', 1, ?, ?, '2024-01-01')", rows)
                db.execute("INSERT INTO facts VALUES ('b', 1, 'A', 234, NULL), ('a', 2, 'A', 901, NULL)")
        self.client = TestClient(create(folder / "config.json", history=folder / "history.db"),
                                 headers={"Authorization": "Bearer " + token})
        self.addCleanup(self.client.close)

    def post(self, message="Doanh thu và phí vận chuyển theo khu vực", stream=False):
        body = {"history": True} if message is None else {"message": message, "stream": stream}
        return self.client.post("/v1/chat", json={"session_id": "abc", **body})

    def test_both_sources_history_and_stream(self):
        expected = [["A", "5", "10"], ["B", "5", "—"], ["C", "—", "0"]]
        self.assertEqual(self.post().json()["table"]["rows"], expected)
        stream = self.post(stream=True).text
        self.assertIn("event: done", stream)
        table = json.loads(stream.split("event: table\ndata: ")[1].splitlines()[0])
        self.assertEqual(table["rows"], expected)
        turns = self.post(None).json()["turns"]
        self.assertEqual(len(turns), 2)
        self.assertEqual(turns[1]["table"], table)
        self.assertNotIn("plan", turns[0])
        self.assertEqual(self.post("Doanh thu và phí vận chuyển").json()["table"]["rows"], [["10", "10"]])
        self.assertIn("10 đ", self.post("Doanh thu").json()["answer"])

    def test_followup_keeps_both_measures_and_group(self):
        initial = self.post().json()["table"]
        with patch("assistant_core.data.period", return_value=(date(2024, 1, 1), date(2024, 2, 1))) as period:
            followup = self.post("Còn kỳ trước").json()
        self.assertEqual(period.call_count, 2)
        self.assertTrue(all(call.args[1] for call in period.call_args_list))
        self.assertIn("kỳ trước", followup["answer"])
        self.assertEqual(followup["table"], initial)

    def test_failed_second_read_no_partial_output_or_history(self):
        with patch("assistant_core.service.choose_many", return_value=MultiPlan(items=grouped())), \
                patch.object(Source, "read", side_effect=[result([["A", 47]]), OSError("private"),
                                                         result([["A", 47]]), OSError("private")]):
            response = self.post()
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("private", response.text)
            stream = self.post(stream=True).text
            self.assertEqual([line for line in stream.splitlines() if line.startswith("event:")],
                             ["event: start", "event: error"])
        self.assertEqual(self.post(None).json()["turns"], [])
