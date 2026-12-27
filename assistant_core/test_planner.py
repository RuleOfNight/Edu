"""Planner regression tests use synthetic grants and a local mock, never a provider."""
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from assistant_core.access import Context, Grant, Resource
from assistant_core.planner import MAX_CATALOG_CHARS, MAX_RESOURCES, Plan, choose


class PlannerCases(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, ASSISTANT_MODEL="", ASSISTANT_LLM_URL="https://example.invalid/plan",
                         ASSISTANT_LLM_KEY="fake-token")
        env.start()
        self.addCleanup(env.stop)
        post = patch("assistant_core.planner.httpx.post")
        self.post = post.start()
        self.addCleanup(post.stop)
        self.resource = Resource(
            table="private_table", value="private_value", tenant_column="private_owner", metric="sum",
            schema_name="private_db", columns=["zone_id", "line", "private_value"], label="Điện tiêu thụ",
            grain="Một bản ghi", unit="kWh", date_column="private_date", keywords=["điện năng", "power usage"],
            dimensions={"zone_id": "string", "line": "integer", "private_field": "string"},
            dimension_labels={"zone_id": "Khu vực", "line": "Dây chuyền", "private_field": "private_label"})
        self.cfg = SimpleNamespace(resources={"power": self.resource})
        self.ctx = Context(SimpleNamespace(grants=[]), "test")
        self.grant("power", zone_id=["KV1", "KV2"], line=[7, 8], private_field=["private_code"])

    def grant(self, name, **scope):
        self.ctx.ticket.grants.append(Grant(resource=name, action="read", scope=scope))

    def ask(self, message, previous=None):
        return choose(self.cfg, self.ctx, message, previous)

    def respond(self, **plan):
        os.environ["ASSISTANT_MODEL"] = "test-only"
        result = self.post.return_value.raise_for_status.return_value
        result.json.return_value = {"choices": [{"message": {"content": json.dumps(plan)}}]}

    def payload(self):
        messages = self.post.call_args.kwargs["json"]["messages"]
        prompt = messages[0]["content"]
        return json.loads(prompt[prompt.index("{"):])

    def test_phrases_and_configured_dimensions(self):
        for question in ("Điện tiêu thụ theo từng khu vực", "dien nang theo ma khu vuc", "Power usage by zone_id"):
            with self.subTest(question=question):
                self.assertEqual(self.ask(question), Plan(resource="power", by="zone_id"))
        self.assertEqual(self.ask("Dien nang tai ma khu vuc KV1 theo day chuyen ky truoc"),
                         Plan(resource="power", by="line", filters={"zone_id": "KV1"}, when="previous"))
        self.assertEqual(self.ask("Điện năng dây chuyền 7"), Plan(resource="power", filters={"line": 7}))
        self.assertTrue(self.ask("superpower").clarify)
        self.assertTrue(self.ask("Điện năng theo private_field").clarify)
        self.post.assert_not_called()

    def test_exact_queries_are_local_even_with_model_enabled(self):
        self.respond(resource="incorrect")
        self.assertEqual(self.ask("Điện năng"), Plan(resource="power"))
        self.assertEqual(self.ask("Điện năng khu vực KV1 theo dây chuyền kỳ này"),
                         Plan(resource="power", by="line", filters={"zone_id": "KV1"}, when="current"))
        for text in ("Điện năng khu vực KV9", "Điện năng theo private_field", "Điện năng và số lỗi khác"):
            self.assertTrue(self.ask(text).clarify)
        self.post.assert_not_called()

    def test_authorized_shortlist_and_payload(self):
        for i in range(120):
            name = f"other_{i}"
            self.cfg.resources[name] = self.resource.model_copy(update={"label": f"Khác {i}", "keywords": [f"extra {i}"]})
            self.grant(name, zone_id=["private_grant"])
        self.cfg.resources["private_denied"] = self.resource.model_copy(update={"label": "private_metric"})
        self.respond(resource="power", by="zone_id")
        previous = {"resource": "private_denied", "filters": {"zone_id": "private_grant"}}
        self.assertEqual(self.ask("Bạn giúp tính điện năng theo khu vực", previous), Plan(resource="power", by="zone_id"))
        self.post.assert_called_once()
        payload = self.payload()
        self.assertEqual(list(payload["catalog"]), ["power"])
        self.assertEqual(payload["catalog"]["power"]["dimension_labels"], {"line": "Dây chuyền", "zone_id": "Khu vực"})
        self.assertNotIn("private_", json.dumps(payload))
        self.assertNotIn("KV1", json.dumps(payload))
        self.assertNotIn("fake-token", json.dumps(payload))

    def test_shared_alias_and_separate_metrics_never_truncated(self):
        self.respond(resource="power")
        for i in range(MAX_RESOURCES + 3):
            name = f"other_{i}"
            self.cfg.resources[name] = self.resource.model_copy(update={"label": f"Sản lượng {i}"})
            self.grant(name, zone_id=["KV1"])
        for message in ("điện năng", "Điện tiêu thụ và sản lượng 1", "Điện tiêu thụ, sản lượng 1"):
            self.assertTrue(self.ask(message).clarify)
        self.post.assert_not_called()

    def test_partial_overlap_and_cutoff(self):
        self.respond(resource="power")
        for i in range(MAX_RESOURCES + 3):
            name = f"other_{i}"
            self.cfg.resources[name] = self.resource.model_copy(update={"label": f"Điện xưởng {i}", "keywords": [name]})
            self.grant(name, zone_id=["KV1"])
        self.assertTrue(self.ask("Điện").clarify)
        self.post.assert_not_called()
        self.assertEqual(self.ask("Điện đã tiêu hết").resource, "power")
        self.assertEqual(list(self.payload()["catalog"]), ["power"])

    def test_oversized_catalog_and_no_evidence(self):
        self.respond(resource="power")
        self.resource.grain = "a" * MAX_CATALOG_CHARS
        for message in ("Bạn giúp tính điện năng", "không liên quan"):
            self.assertTrue(self.ask(message).clarify)
        self.post.assert_not_called()

    def test_cannot_change_conditions(self):
        self.respond(resource="power")
        for text in ("Dien nang theo khu vuc", "Điện năng kỳ trước", "Điện năng dây chuyền 7",
                     "Điện năng khu vực KV1 và KV2", "Điện năng kỳ này và kỳ trước",
                     "Điện năng theo khu vực theo dây chuyền", "Điện năng khu vực KV9",
                     "Điện năng theo private_field", "Điện năng và số lỗi khác"):
            with self.subTest(text=text):
                self.assertTrue(self.ask("Bạn giúp tính " + text).clarify)
        for output in ({"by": "private_field"}, {"filters": {"zone_id": "KV9"}}, {"filters": {"line": "7"}}):
            self.respond(resource="power", **output)
            self.assertTrue(self.ask("Bạn giúp tính điện năng").clarify)
        self.cfg.resources["other"] = self.resource.model_copy(update={"label": "Nước", "keywords": ["water"]})
        self.grant("other", zone_id=["KV1"])
        self.respond(resource="other")
        self.assertTrue(self.ask("Bạn giúp tính điện năng").clarify)

    def test_unknown_code_and_conflicting_aggregation(self):
        self.respond(resource="power")
        self.assertEqual(self.ask("Tổng điện năng"), Plan(resource="power"))
        for text in ("Điện năng ABC", "Điện năng trừ KV1", "Điện năng trung bình"):
            self.assertTrue(self.ask(text).clarify)
        self.resource.metric = "avg"
        self.assertEqual(self.ask("Điện năng trung bình"), Plan(resource="power"))
        self.assertTrue(self.ask("Tổng điện năng").clarify)
        self.post.assert_not_called()

    def test_followup_rechecks_grants(self):
        self.respond(resource="power")
        previous = Plan(resource="power", filters={"line": 7}, by="zone_id").model_dump()
        plan = self.ask("Còn kỳ trước?", previous)
        self.assertEqual(plan, Plan(resource="power", filters={"line": 7}, by="zone_id", when="previous"))
        self.ctx.ticket.grants.clear()
        self.grant("power", zone_id=["KV1"], line=[8])
        self.assertTrue(self.ask("Kỳ này", previous).clarify)
        self.assertTrue(self.ask("Kỳ này", {"resource": "gone"}).clarify)
        self.post.assert_not_called()

    def test_same_code_in_two_dimensions_requires_label(self):
        self.ctx.ticket.grants.clear()
        self.grant("power", zone_id=["7"], line=[7])
        self.grant("power", zone_id=["8"], line=[8])
        self.assertTrue(self.ask("Điện năng 7").clarify)
        self.assertEqual(self.ask("Điện năng khu vực 7").filters, {"zone_id": "7"})
        self.assertTrue(self.ask("Điện năng khu vực 7 dây chuyền 8").clarify)
