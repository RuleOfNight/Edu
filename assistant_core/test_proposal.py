import json
import os
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import httpx

from . import proposal
from .relations import ImportErrorDDL
from .schema_import import inspect_schema


EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "federated"


def _reply(data, finish="stop"):
    text = data if isinstance(data, str) else json.dumps(data)
    return httpx.Response(200, request=httpx.Request("POST", "https://model.invalid"),
                          json={"choices": [{"finish_reason": finish, "message": {"content": text}}]})


def _model(sid, table, metric="sales"):
    resource = {"source_id": sid, "table": table, "tenant_column": "org", "dimensions": ["store_code"],
                "value": "amount", "metric": "sum", "unit": "", "label": "Tổng tiền", "keywords": ["tiền bán"],
                "grain": "Mỗi đơn hàng"}
    return {"proposals": [{"id": metric, "question": "", "options": [{"title": "Tổng tiền", "resource": resource}]}],
            "tenant_columns": {sid: {table: "org"}}}


class ProposalTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, ASSISTANT_MODEL="small-test", ASSISTANT_LLM_KEY="private-llm-key",
                         ASSISTANT_LLM_URL="https://model.invalid/v1/chat/completions")
        env.start()
        self.addCleanup(env.stop)
        mocked = patch("assistant_core.proposal.httpx.post")
        self.post = mocked.start()
        self.addCleanup(mocked.stop)
        self.data = _model("shop", "orders")
        self.catalogs = {"shop": inspect_schema((EXAMPLES / "shop.sql").read_text(encoding="utf-8"), "sqlite")}

    def test_typed_metadata_and_fk_only(self):
        ddl = (EXAMPLES / "shop.sql").read_text(encoding="utf-8") + """
            -- hidden-comment
            CREATE TABLE credentials (email TEXT UNIQUE, api_key TEXT DEFAULT 'private-default',
                                      password TEXT, org TEXT NOT NULL);
            INSERT INTO credentials VALUES ('private@example.com', 'key', 'private-row', 'private-tenant');
        """
        self.catalogs["shop"] = inspect_schema(ddl, "sqlite")
        self.catalogs["shop"]["database"] = "hidden.sqlite"
        self.catalogs["shop"]["tables"][0]["columns"][0]["secret"] = "private-column"
        self.catalogs["ops"] = inspect_schema((EXAMPLES / "ops.sql").read_text(encoding="utf-8"), "sqlite")
        mapping = json.loads((EXAMPLES / "mapping.json").read_text(encoding="utf-8"))
        data = {"proposals": [], "tenant_columns": {}}
        for name, item in mapping["resources"].items():
            item.pop("dimension_domains")
            sid = item["source_id"]
            data["tenant_columns"][sid] = {**mapping["sources"][sid]["tenant_columns"], item["table"]: "org"}
            data["proposals"].append({"id": name, "question": "", "options": [{"title": item["label"], "resource": item}]})
        self.post.return_value = _reply(data)
        self.assertEqual(proposal.propose(self.catalogs), data)
        self.post.assert_called_once()
        args = self.post.call_args.kwargs
        self.assertEqual(args["headers"]["Authorization"], "Bearer private-llm-key")
        payload = args["json"]
        self.assertEqual(payload["model"], "small-test")
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        self.assertEqual(payload["max_tokens"], proposal.MAX_OUTPUT_TOKENS)
        for value in ("hidden-comment", "hidden.sqlite", "private-", "private@", "CREATE TABLE",
                      "INSERT INTO", "password", "email", "api_key"):
            self.assertNotIn(value, json.dumps(payload))
        prompt, message = payload["messages"]
        self.assertIn("gross/net", prompt["content"])
        packet = json.loads(message["content"])
        self.assertEqual(set(packet), {"shop", "ops"})
        tables = packet["shop"]["tables"]
        self.assertEqual(set(tables), {"stores", "orders", "credentials"})
        self.assertIn(["amount", "INT", "integer", False], tables["orders"]["columns"])
        self.assertEqual(tables["orders"]["fk"], [[["org", "store_code"], "stores", ["org", "code"]]])
        self.assertEqual(tables["stores"]["pk"], ["org", "code"])
        self.assertEqual(tables["credentials"]["unique"], [[tables["credentials"]["columns"][0][0]]])

    def test_ambiguous_measure_and_date(self):
        ddl = """CREATE TABLE retail.orders (org TEXT NOT NULL, store_code TEXT NOT NULL,
            gross NUMERIC, net NUMERIC, created_at DATE, paid_at DATE)"""
        item = self.data["proposals"][0]
        item["question"] = "Dùng doanh thu gộp theo ngày đặt hay thực thu theo ngày thanh toán?"
        item["options"].append(deepcopy(item["options"][0]))
        for option, name, date in zip(item["options"], ["gross", "net"], ["created_at", "paid_at"]):
            option["title"] = name
            option["resource"].update(schema_name="retail", date_column=date, value=name)
        self.data["tenant_columns"]["shop"] = {"retail.orders": "org"}
        self.post.return_value = _reply(self.data)
        self.assertEqual(proposal.propose({"shop": inspect_schema(ddl, "postgres")}), self.data)

    def test_untrusted_model_fields(self):
        for changes in ({"metric": "document"}, {"metric": "sum", "value": "id"}, {"value": "invented"},
                        {"source_id": "other"}, {"filters": {"status": "paid"}}, {"table": "hidden"},
                        {"sql": "SELECT private-row"}, {"dimension_domains": {"store_code": "store"}},
                        {"lookups": {"zone": {"table": "stores", "column": "zone", "via": [["store_code"]]}}},
                        {"lookups": {"zone": {"table": "stores", "column": "zone", "path": []}}}):
            with self.subTest(changes=changes):
                data = deepcopy(self.data)
                data["proposals"][0]["options"][0]["resource"].update(changes)
                self.post.return_value = _reply(data)
                with self.assertRaises(ImportErrorDDL) as caught:
                    proposal.propose(self.catalogs)
                self.assertNotIn("private-row", str(caught.exception))

    def test_reject_bad_envelope_duplicate_keys_and_partial_answers(self):
        for response in (_reply("not json"), _reply("{}"), _reply({"proposals": [], "tenant_columns": {}}),
                         _reply('{"tenant_columns":{},"proposals":[],"proposals":[]}'), _reply(self.data, "length"),
                         _reply("X" * (proposal.MAX_OUTPUT_CHARS + 1)), _reply({**self.data, "sql": "private-text"}),
                         httpx.Response(200, request=httpx.Request("POST", "https://model.invalid"), json={"choices": []})):
            with self.subTest(response=response):
                self.post.return_value = response
                with self.assertRaises(ImportErrorDDL) as caught:
                    proposal.propose(self.catalogs)
                self.assertNotIn("private-text", str(caught.exception))

    def test_endpoint_and_redacted_http_errors(self):
        for url in ("http://model.invalid", "http://localhost:1234@model.invalid", "https://u:key@model.invalid", ""):
            with patch.dict(os.environ, ASSISTANT_LLM_URL=url), self.assertRaises(ImportErrorDDL):
                proposal.propose(self.catalogs)
        with patch.dict(os.environ, ASSISTANT_LLM_KEY=""), self.assertRaises(ImportErrorDDL):
            proposal.propose(self.catalogs)
        self.post.assert_not_called()
        self.post.side_effect = httpx.ConnectError("private-llm-key private-text")
        with patch.dict(os.environ, ASSISTANT_LLM_URL="http://127.0.0.1:8080/v1/chat/completions"):
            with self.assertRaises(ImportErrorDDL) as caught:
                proposal.propose(self.catalogs)
            self.assertNotIn("private-", str(caught.exception))
        self.post.assert_called_once()

    def test_multiple_batches_keep_fk_groups_and_reject_duplicate_ids(self):
        ddl = (EXAMPLES / "shop.sql").read_text(encoding="utf-8")
        ddl += "CREATE TABLE other (org TEXT, store_code TEXT, amount INTEGER)"
        catalogs = {"shop": inspect_schema(ddl, "sqlite")}
        limit = len(proposal._json(proposal._batches(self.catalogs)[0]))
        with patch.object(proposal, "MAX_CATALOG_CHARS", limit):
            other = _model("shop", "other", "other_sales")
            self.post.side_effect = [_reply(self.data), _reply(other)]
            result = proposal.propose(catalogs)
            self.assertEqual(result["tenant_columns"], {"shop": {"orders": "org", "other": "org"}})
            self.assertEqual([p["id"] for p in result["proposals"]], ["sales", "other_sales"])
            batches = [json.loads(call.kwargs["json"]["messages"][1]["content"]) for call in self.post.call_args_list]
            self.assertEqual([set(b["shop"]["tables"]) for b in batches], [{"orders", "stores"}, {"other"}])
            self.post.side_effect = [_reply(self.data), _reply(_model("shop", "other"))]
            with self.assertRaises(ImportErrorDDL):
                proposal.propose(catalogs)
            self.post.side_effect = [_reply(other)]
            with self.assertRaises(ImportErrorDDL):
                proposal.propose(catalogs)

    def test_flat_tenants_are_scoped_to_entire_request(self):
        flat = {**self.data, "tenant_columns": {"orders": "org"}}
        self.post.return_value = _reply(flat)
        self.assertEqual(proposal.propose(self.catalogs), self.data)
        limit = len(proposal._json(proposal._batches(self.catalogs)[0]))
        catalogs = {**self.catalogs, "east": self.catalogs["shop"]}
        for size in (limit, proposal.MAX_CATALOG_CHARS):
            with self.subTest(size=size), patch.object(proposal, "MAX_CATALOG_CHARS", size):
                self.post.reset_mock()
                with self.assertRaises(ImportErrorDDL):
                    proposal.propose(catalogs)
                self.post.assert_called_once()
        for invalid in ({"missing": "org"}, {"orders": "org", "shop": {"stores": "org"}}, {"orders": 42}):
            self.post.return_value = _reply({**flat, "tenant_columns": invalid})
            with self.subTest(invalid=invalid), self.assertRaises(ImportErrorDDL):
                proposal.propose(self.catalogs)

    def test_lookup_alias_is_not_a_physical_dimension(self):
        ddl = """CREATE TABLE acad_classrooms (school_id INTEGER, id INT PRIMARY KEY, name TEXT);
            CREATE TABLE marks (school_id INTEGER, academic_year_id INT, classroom_id INT, score NUMERIC,
                FOREIGN KEY (classroom_id) REFERENCES acad_classrooms(id))"""
        data = _model("main", "marks", "scores")
        data["tenant_columns"] = {"marks": "school_id", "acad_classrooms": "school_id"}
        item = data["proposals"][0]["options"][0]["resource"]
        item.update(tenant_column="school_id", value="score", metric="avg", dimensions=["academic_year_id", "classroom"],
                    dimension_labels={"classroom": "Lớp"}, lookups={"classroom": {"table": "acad_classrooms", "column": "name"}})
        self.post.return_value = _reply(data)
        catalogs = {"main": inspect_schema(ddl, "postgres")}
        result = proposal.propose(catalogs)
        self.assertEqual(result["tenant_columns"], {"main": data["tenant_columns"]})
        self.assertEqual(result["proposals"][0]["options"][0]["resource"], {**item, "dimensions": ["academic_year_id"]})
        self.assertIn("AVG", proposal.validate_proposals(catalogs, result)["proposals"][0]["question"])

    def test_lookup_collision_preserves_real_ids_and_separates_labels(self):
        groups = [("subject", "name", "Môn học"), ("academic_year", "label", "Năm học"),
                  ("classroom", "name", "Lớp"), ("program", "name", "Chương trình")]
        ddl = "".join(f"CREATE TABLE {key}s (org TEXT, id INT PRIMARY KEY, {field} TEXT);"
                      for key, field, _ in groups)
        ddl += "CREATE TABLE marks (org TEXT, score NUMERIC, " + ", ".join(
            f"{key}_id INT REFERENCES {key}s(id)" for key, _, _ in groups) + ")"
        data = _model("main", "marks", "scores")
        data["tenant_columns"]["main"].update({key + "s": "org" for key, _, _ in groups})
        item = data["proposals"][0]["options"][0]["resource"]
        dims = [key + "_id" for key, _, _ in groups]
        item.update(value="score", metric="avg", dimensions=dims,
                    dimension_labels={key + "_id": label for key, _, label in groups},
                    lookups={key + "_id": {"table": key + "s", "column": field} for key, field, _ in groups})
        self.post.return_value = _reply(data)
        result = proposal.propose({"main": inspect_schema(ddl, "postgres")})
        resource = result["proposals"][0]["options"][0]["resource"]
        self.assertEqual(resource["dimensions"], dims)
        self.assertEqual(list(resource["lookups"]), ["subject_name", "academic_year_label", "classroom_name", "program_name"])
        for key, field, label in groups:
            name, code = key + "_" + field, key + "_id"
            self.assertEqual(resource["lookups"][name], item["lookups"][code])
            self.assertEqual(resource["dimension_labels"][name], label)
            self.assertEqual(resource["dimension_labels"][code], "Mã " + label.lower())

    def test_lookup_alias_never_overwrites_existing_columns_or_labels(self):
        ddl = """CREATE TABLE stores (org TEXT, id INT PRIMARY KEY, name TEXT);
            CREATE TABLE orders (org TEXT, store_id INT REFERENCES stores(id), store_name TEXT, amount INT)"""
        catalogs = {"shop": inspect_schema(ddl, "postgres")}
        self.data["tenant_columns"]["shop"]["stores"] = "org"
        item = self.data["proposals"][0]["options"][0]["resource"]
        item.update(dimensions=["store_id", "store_name"], dimension_labels={"store_id": "Mã cửa hàng", "store_name": "Tên gốc"},
                    lookups={"store_id": {"table": "stores", "column": "name"}})
        self.post.return_value = _reply(self.data)
        resource = proposal.propose(catalogs)["proposals"][0]["options"][0]["resource"]
        self.assertEqual(resource["lookups"], {"store_name_2": item["lookups"]["store_id"]})
        self.assertEqual(resource["dimension_labels"], {**item["dimension_labels"], "store_name_2": "Cửa hàng"})
        for dims in (["store_name"], ["store_id", "store_id"], ["store_id", "invented"]):
            item["dimensions"] = dims
            self.post.return_value = _reply(self.data)
            with self.subTest(dimensions=dims), self.assertRaises(ImportErrorDDL):
                proposal.propose(catalogs)

    def test_reject_oversized_catalog_before_posting(self):
        first = inspect_schema("CREATE TABLE single(id INTEGER)", "sqlite")
        catalogs = {"first": first, **self.catalogs}
        size = len(proposal._json(proposal._batches(self.catalogs)[0]))
        with patch.object(proposal, "MAX_CATALOG_CHARS", size - 1), self.assertRaisesRegex(ImportErrorDDL, "FK"):
            proposal.propose(catalogs)
        with patch.object(proposal, "MAX_CATALOG_CHARS", size), patch.object(proposal, "MAX_BATCHES", 1):
            with self.assertRaisesRegex(ImportErrorDDL, "giới hạn"):
                proposal.propose(catalogs)
        self.post.assert_not_called()

    def test_typed_date_normalizes_only_period_and_its_label(self):
        ddl = """CREATE TABLE factories (org TEXT, id INT, factory_name TEXT, PRIMARY KEY(org, id));
                 CREATE TABLE orders (org TEXT, factory_id INT, amount NUMERIC, completed_on DATE,
                    FOREIGN KEY (org, factory_id) REFERENCES factories(org, id))"""
        catalogs = {"shop": inspect_schema(ddl, "postgres")}
        self.data["tenant_columns"]["shop"]["factories"] = "org"
        item = self.data["proposals"][0]["options"][0]["resource"]
        for group, lookup in [(True, True), (True, False), (False, True)]:
            item.update(date_column="completed_on", dimensions=["factory_id"] if group else [],
                        dimension_labels={"factory_id": "Mã nhà máy"} if group else {}, lookups={})
            if lookup:
                item["lookups"]["factory_name"] = {"table": "factories", "column": "factory_name"}
                item["dimension_labels"]["factory_name"] = "Tên nhà máy"
            expected = deepcopy(self.data)
            item["dimensions"].append("completed_on")
            item["dimension_labels"]["completed_on"] = "Ngày hoàn thành"
            self.post.return_value = _reply(self.data)
            self.assertEqual(proposal.propose(catalogs), expected)

    def test_keep_other_dimensions_subject_to_validation(self):
        ddl = "CREATE TABLE orders(org TEXT, store_code TEXT, amount NUMERIC, paid_at DATE, created_at DATE)"
        item = self.data["proposals"][0]["options"][0]["resource"]
        for dims in [["paid_at"], ["store_code", "paid_at", "missing"], ["store_code", "paid_at", "created_at"],
                     ["store_code", "created_at"], ["org", "store_code", "paid_at"]]:
            with self.subTest(dims=dims), self.assertRaises(ImportErrorDDL):
                item.update(date_column="paid_at", dimensions=dims)
                self.post.return_value = _reply(self.data)
                proposal.propose({"shop": inspect_schema(ddl, "postgres")})
        item.update(date_column="paid_at", dimensions=["store_code", "paid_at"])
        self.post.return_value = _reply(self.data)
        self.assertEqual(proposal.propose(self.catalogs), self.data)  # SQLite TEXT is not a typed date.
