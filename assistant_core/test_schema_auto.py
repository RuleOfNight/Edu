"""Exercise the file-only CLI from portable DDL through driver-specific validation."""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from .schema_import import ImportErrorDDL, _mapped_resource, build_config, build_federated, main


COMMON = "CREATE TABLE sales (tenant_id TEXT, region TEXT, amount INTEGER, billed TEXT);"
MYSQL = """CREATE TABLE sales (id INT AUTO_INCREMENT PRIMARY KEY, tenant_id VARCHAR(32),
           region VARCHAR(32), amount INT, billed TEXT) ENGINE=InnoDB;"""
RESOURCE = dict(table="sales", label="Sales", grain="sale", metric="sum", value="amount",
                keywords=["sales"], dimensions=["region"])
MAPPING = dict(tenant_id="t1", keys={"k": "k.pem"}, issuer="test", audience="core",
               resources={"sales": RESOURCE})


class AutoSchemaCases(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.ddl = self.folder / "tables.sql"
        self.counter = 0

    def invoke(self, action, sql=COMMON, *, mapping=None, dialect=None, fails=False):
        self.ddl.write_text(sql, encoding="utf-8-sig")
        self.counter += 1
        out = self.folder / f"result{self.counter}.json"
        args = [action, str(self.ddl), "--out", str(out)]
        if mapping is not None:
            path = self.folder / "mapping.json"
            path.write_text(json.dumps(mapping), encoding="utf-8")
            args.extend(["--mapping", str(path)])
        if dialect:
            args.extend(["--dialect", dialect])
        with redirect_stderr(io.StringIO()) as errors:
            if fails:
                with self.assertRaises(SystemExit) as error:
                    main(args)
                self.assertEqual(error.exception.code, 2)
                self.assertFalse(out.exists())
                return errors.getvalue()
            main(args)
        return json.loads(out.read_text(encoding="utf-8"))

    def test_portable_ddl_can_be_reviewed_without_a_driver(self):
        sql = COMMON + " INSERT INTO sales(amount) VALUES ('private-value');"
        with patch("sqlite3.connect", side_effect=AssertionError("opened database")):
            catalog = self.invoke("inspect", sql)
            draft = self.invoke("draft", sql)
        self.assertEqual(catalog["dialect"], "generic")
        self.assertEqual(draft["resources"]["resource_1"]["table"], "sales")
        self.assertNotIn("source", draft)
        self.assertNotIn("private-value", json.dumps([catalog, draft]))

    def test_conflicting_parses_request_a_choice_only_when_needed(self):
        sql = COMMON.replace("sales", "Sales")
        for cmd in ("inspect", "draft"):
            self.assertIn("--dialect", self.invoke(cmd, sql, fails=True))
        selected = self.invoke("build", sql, mapping={**MAPPING, "source": "postgres"})
        self.assertEqual(selected["source"], "postgres")
        self.assertEqual(self.invoke("inspect", sql, dialect="sqlite")["tables"][0]["name"], "Sales")
        self.assertEqual(self.invoke("inspect", sql, dialect="postgresql")["tables"][0]["name"], "sales")

    def test_build_resolves_from_ddl_or_mapping_and_refuses_conflicts(self):
        self.assertEqual(self.invoke("build", MYSQL, mapping=MAPPING)["source"], "mysql")
        self.assertEqual(self.invoke("draft", MYSQL)["source"], "mysql")
        self.invoke("build", MYSQL, mapping={**MAPPING, "source": "postgres"}, fails=True)
        self.assertEqual(self.invoke("build", mapping=MAPPING, dialect="mysql")["source"], "mysql")
        self.assertIn("source", self.invoke("build", mapping=MAPPING, fails=True))
        for driver in ("postgres", "generic", [], None):
            with self.subTest(driver=driver):
                self.invoke("build", mapping={**MAPPING, "source": driver}, dialect="sqlite", fails=True)

    def test_deferred_iso_dates_are_checked_again_at_compile_time(self):
        catalog = self.invoke("inspect")
        fields = {(None, "sales"): catalog["tables"][0]}
        resource = {**RESOURCE, "date_column": "billed"}
        mapping = {**MAPPING, "resources": {"sales": resource}}
        self.assertEqual(_mapped_resource(resource, fields, "generic")["date_column"], "billed")
        with self.assertRaises(ImportErrorDDL):
            build_config(catalog, mapping)
        self.invoke("build", mapping={**mapping, "source": "postgres"}, fails=True)
        self.assertEqual(self.invoke("build", mapping={**mapping, "source": "sqlite"})["source"], "sqlite")

    def test_federate_resolves_each_source_independently(self):
        self.ddl.write_text(COMMON, encoding="utf-8")
        (self.folder / "external.sql").write_text(MYSQL, encoding="utf-8")
        sources = {"east": {"ddl": self.ddl.name, "database": "local.sqlite"},
                   "west": {"ddl": "external.sql", "database": "billing"}}
        resources = {sid: {**RESOURCE, "source_id": sid} for sid in sources}
        mapping = {**MAPPING, "resources": resources, "sources": sources}
        with patch.dict(os.environ, {"ASSISTANT_EAST_DIALECT": "", "ASSISTANT_WEST_DIALECT": ""}):
            result = build_federated(mapping, self.folder)
            self.assertEqual(result["sources"]["east"], {"source": "sqlite", "database": "local.sqlite"})
            self.assertEqual(result["sources"]["west"], {"source": "mysql", "database": "billing"})
            sources["east"]["database"] = "sales"
            with self.assertRaisesRegex(ImportErrorDDL, r"sources\.east\.source"):
                build_federated(mapping, self.folder)
            sources["east"]["database"] = "postgres://private:user@host/sales"
            with self.assertRaises(ImportErrorDDL) as error:
                build_federated(mapping, self.folder)
            self.assertNotIn("private", str(error.exception))
