"""Federated plans are checked against logical metadata and synthetic grants."""
import json
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from assistant_core.access import Context, Grant, Resource
from assistant_core.planner import MAX_CATALOG_CHARS, MultiPlan, Plan, choose_many


class MultiPlannerTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, ASSISTANT_MODEL="", ASSISTANT_LLM_URL="https://example.invalid/plan",
                         ASSISTANT_LLM_KEY="mock-key")
        env.start()
        self.addCleanup(env.stop)
        post = patch("assistant_core.planner.httpx.post")
        self.post = post.start()
        self.addCleanup(post.stop)
        path = Path(__file__).resolve().parents[1] / "examples/federated/mapping.json"
        mapping = json.loads(path.read_text(encoding="utf-8"))
        self.cfg = SimpleNamespace(sources=mapping["sources"], resources={})
        self.ctx = Context(SimpleNamespace(grants=[]), "empty")
        for name, spec in mapping["resources"].items():
            spec.pop("lookups")
            spec["dimensions"] = {"zone": "string", "private_field": "string"}
            spec["columns"] = ["zone", spec["value"]]
            self.cfg.resources[name] = Resource(**spec)
            self.grant(name)

    def grant(self, name):
        self.ctx.ticket.grants.append(Grant(resource=name, action="read", scope={"zone": ["KV1", "KV2"]}))

    def ask(self, message, previous=None):
        return choose_many(self.cfg, self.ctx, message, previous)

    def denied(self, message, previous=None):
        result = self.ask(message, previous)
        self.assertTrue(result.clarify)
        self.assertEqual(result.items, [])

    def respond(self, items, clarify=""):
        os.environ["ASSISTANT_MODEL"] = "test"
        reply = self.post.return_value.raise_for_status.return_value
        reply.json.return_value = {"choices": [{"message": {"content": json.dumps({"items": items, "clarify": clarify})}}]}

    def test_local_phrases(self):
        for text, group, period in (
            ("Doanh thu và phí vận chuyển theo khu vực", "zone", "all"),
            ("Tong doanh thu va phi van chuyen", None, "all"),
            ("Tổng tiền bán hàng và phí giao vận kỳ trước", None, "previous"),
            ("Show sales and freight by region this period", "zone", "current"),
        ):
            with self.subTest(text=text):
                self.assertEqual(self.ask(text), MultiPlan(items=[Plan(resource=r, by=group, when=period)
                                                                  for r in ("sales", "freight")]))
        self.assertEqual(self.ask("Doanh thu").items, [Plan(resource="sales")])
        self.post.assert_not_called()

    def test_invalid_and_unauthorized_requests(self):
        for text in ("Cho tôi tiền theo nhóm", "Doanh thu và thuế", "sales or freight", "sales and freight KV9",
                     "sales and freight by private_field", "sales and freight this period last period",
                     "sales KV1 and freight", "sales and freight except KV1", "sales and sales"):
            with self.subTest(text=text):
                self.denied(text)
        self.cfg.resources["sales"].keywords.append("phí giao vận")
        self.denied("phí giao vận")
        self.ctx.ticket.grants.pop()
        self.denied("Doanh thu và phí vận chuyển")
        self.post.assert_not_called()

    def test_capacity_and_order(self):
        for n in range(5):
            name = f"metric_{n}"
            self.cfg.resources[name] = self.cfg.resources["sales"].model_copy(update={"keywords": [name], "label": name})
            self.grant(name)
        names = list(reversed(self.cfg.resources))
        self.assertEqual([p.resource for p in self.ask(", ".join(names[:6])).items], names[:6])
        self.denied(", ".join(names))

    def test_followup_and_grant_recheck(self):
        first = self.ask("sales and freight KV1 by region")
        self.assertEqual([p.filters for p in first.items], [{"zone": "KV1"}] * 2)
        after = self.ask("Còn kỳ trước?", first.model_dump())
        self.assertEqual(after.items, [p.model_copy(update={"when": "previous"}) for p in first.items])
        self.ctx.ticket.grants[1].scope["zone"] = ["KV2"]
        self.denied("kỳ này", first.model_dump())
        self.denied("kỳ này", {"items": [None]})
        self.denied("sales and freight KV1")

    def test_one_model_request_with_only_requested_logical_metadata(self):
        self.cfg.resources["hidden"] = self.cfg.resources["sales"].model_copy(update={"label": "secret"})
        question = "Doanh thu và phí vận chuyển theo khu vực"
        items = [dict(resource=name, by="zone", filters={}, when="all") for name in ("sales", "freight")]
        self.respond(items)
        self.assertEqual(self.ask(question), MultiPlan(items=items))
        self.post.assert_called_once()
        messages = self.post.call_args.kwargs["json"]["messages"]
        self.assertEqual(messages[1], {"role": "user", "content": question})
        prompt = messages[0]["content"]
        self.assertEqual(list(json.loads(prompt[prompt.index("{"):])["catalog"]), ["sales", "freight"])
        for word in ("hidden", "secret", "private_field", "KV1", "orders", "parcels", "shop.sqlite", "paid_at"):
            self.assertNotIn(word, prompt)

    def test_model_cannot_omit_or_invent_any_condition(self):
        question = "sales and freight KV1 by region this period"
        sales, freight = [dict(resource=name, filters={"zone": "KV1"}, by="zone", when="current")
                          for name in ("sales", "freight")]
        for items in ([sales], [sales, sales], [sales, dict(freight, resource="hidden")],
                      [sales, dict(freight, filters={})], [sales, dict(freight, by=None)],
                      [sales, dict(freight, when="all")], [sales, dict(freight, sql="SELECT")],
                      [sales, dict(freight, filters={"zone": "KV2"})]):
            with self.subTest(items=items):
                self.respond(items)
                self.denied(question)
        self.respond([], "cần thêm thông tin")
        self.denied(question)
        self.post.side_effect = httpx.ReadTimeout("timeout")
        self.denied(question)
        self.post.reset_mock()
        self.cfg.resources["sales"].grain = "a" * MAX_CATALOG_CHARS
        self.denied(question)
        self.post.assert_not_called()

    def test_model_can_resolve_each_clause_of_a_paraphrase(self):
        question = "So sánh số tiền hàng thu về với cước vận chuyển theo khu vực"
        self.denied(question)
        sales, freight = [dict(resource=r, by="zone") for r in ("sales", "freight")]
        self.respond([sales, freight])
        self.assertEqual(self.ask(question).items, [Plan(**sales), Plan(**freight)])
        self.post.assert_called_once()
        self.assertEqual(self.ask("So sánh doanh thu với cước vận chuyển theo khu vực").items,
                         [Plan(**sales), Plan(**freight)])
        self.denied("So sánh số tiền hàng thu về với cước vận chuyển miền Bắc theo khu vực")
        self.respond([sales])
        self.denied(question)
        self.respond([freight, sales])
        self.denied(question)
        self.respond([sales, freight])
        self.denied(question + " kỳ này")
        self.denied(question + " KV1")
        self.post.reset_mock()
        self.denied("Cho tôi tiền theo nhóm")
        self.denied("So sánh số tiền hàng thu về với chi phí lạ theo khu vực")
        self.denied(question + " KV9")
        self.ctx.ticket.grants.pop()
        self.denied(question)
        self.post.assert_not_called()

    def test_group_requires_matching_approved_domain(self):
        for domains in ({}, {"zone": "other"}):
            self.cfg.resources["freight"].dimension_domains = domains
            self.denied("sales and freight by zone")
            self.assertEqual(self.ask("freight by zone").items, [Plan(resource="freight", by="zone")])
