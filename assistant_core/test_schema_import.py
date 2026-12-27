import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from assistant_core.access import Settings
from assistant_core.schema_import import ImportErrorDDL, build_config, draft_mapping, inspect_schema, main


DDL = '''
-- hidden-secret-in-comment
CREATE TABLE "Đơn hàng" (
    id INTEGER PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    "Chi nhánh" INTEGER NOT NULL,
    "Khu vực" TEXT,
    "Ngày bán" TEXT,
    "Số tiền" NUMERIC(14, 2),
    hidden TEXT DEFAULT 'hidden-secret-in-default',
    UNIQUE(tenant_id, "Chi nhánh", id)
);
INSERT INTO "Đơn hàng" (hidden) VALUES ('hidden-secret-in-row');
'''


def approved(catalog):
    mapping = draft_mapping(catalog)
    mapping.update(tenant_id="tenant", issuer="host", audience="core")
    mapping["resources"]["resource_1"].update(metric="sum", value="Số tiền", grain="mỗi đơn hàng",
        dimensions=["Chi nhánh", "Khu vực"], dimension_labels={"Chi nhánh": "Cơ sở"}, date_column="Ngày bán")
    return mapping


class SchemaCases(unittest.TestCase):
    def setUp(self):
        self.catalog = inspect_schema(DDL, "sqlite")

    def test_sqlite_catalog_has_no_data(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unexpected DB access")):
            catalog = inspect_schema(DDL, "sqlite")
        table = catalog["tables"][0]
        self.assertEqual(table["name"], "Đơn hàng")
        self.assertEqual(table["primary_key"], ["id"])
        self.assertEqual(table["unique_keys"], [["tenant_id", "Chi nhánh", "id"]])
        self.assertFalse(table["columns"][1]["nullable"])
        self.assertTrue(table["columns"][3]["nullable"])
        self.assertNotIn("hidden-secret", json.dumps(catalog))
        self.assertNotIn("hidden-secret", json.dumps(draft_mapping(catalog)))

    def test_pg_dump_guards(self):
        sql = "-- Dump\r\n\\restrict ABC123\r\nCREATE TABLE public.orders (id INT);\r\n\\unrestrict ABC123\r\n"
        table = inspect_schema(sql, "postgres")["tables"][0]
        self.assertEqual((table["schema_name"], table["name"]), ("public", "orders"))
        self.assertNotIn("ABC123", json.dumps(table))

    def test_cli_utf8_pipe(self):
        proc = subprocess.run([sys.executable, "-m", "assistant_core.schema_import", "--help"],
                              capture_output=True, env={**os.environ, "PYTHONIOENCODING": "cp1252"})
        self.assertEqual(proc.returncode, 0)
        self.assertIn("ngoại tuyến", proc.stdout.decode("utf-8"))

    def test_postgres_constraints(self):
        sql = '''CREATE TABLE kho."Chi tiết" (
                id BIGSERIAL, branch INT REFERENCES kho.Branches(id),
                tenant_id VARCHAR(22) NOT NULL, code TEXT UNIQUE,
                FOREIGN KEY (branch, tenant_id) REFERENCES kho.map (id, tenant_id));
            ALTER TABLE ONLY kho."Chi tiết" ADD CONSTRAINT foo PRIMARY KEY (id, tenant_id);
            ALTER TABLE kho."Chi tiết" ADD CONSTRAINT uq UNIQUE (tenant_id, code);
            ALTER TABLE kho."Chi tiết" ADD CONSTRAINT fk FOREIGN KEY (code) REFERENCES ref(code);'''
        table = inspect_schema(sql, "postgres")["tables"][0]
        self.assertEqual((table["schema_name"], table["name"]), ("kho", "Chi tiết"))
        self.assertEqual(table["primary_key"], ["id", "tenant_id"])
        self.assertEqual(table["unique_keys"], [["code"], ["tenant_id", "code"]])
        self.assertEqual(table["foreign_keys"][0], {"columns": ["branch"], "schema_name": "kho",
                                                    "table": "branches", "references": ["id"]})
        self.assertEqual(table["foreign_keys"][1]["references"], ["id", "tenant_id"])
        self.assertEqual(table["foreign_keys"][2]["table"], "ref")

    def test_mysql_keys_and_enum_redaction(self):
        sql = '''CREATE TABLE `sales` (`id` INT UNSIGNED NOT NULL PRIMARY KEY,
                 `Mã đơn` VARCHAR(64), `state` ENUM('hidden-secret', 'other'),
                 UNIQUE KEY `uq` (`Mã đơn`)) COMMENT='hidden-secret';'''
        catalog = inspect_schema(sql, "mysql")
        self.assertNotIn("hidden-secret", json.dumps(catalog))
        table = catalog["tables"][0]
        self.assertEqual(table["unique_keys"], [["Mã đơn"]])
        self.assertEqual(table["columns"][0]["kind"], "integer")

    def test_clickhouse_types(self):
        sql = '''CREATE TABLE db.sales (id UInt64, tenant_id LowCardinality(String),
                 amount Nullable(Decimal(12, 2)), d DateTime64(3, 'UTC'))
                 ENGINE = MergeTree PRIMARY KEY (id, tenant_id) ORDER BY (id, tenant_id);'''
        table = inspect_schema(sql, "clickhouse")["tables"][0]
        self.assertEqual(table["primary_key"], ["id", "tenant_id"])
        self.assertEqual([c["kind"] for c in table["columns"]], ["integer", "string", "number", "date"])
        self.assertEqual([c["nullable"] for c in table["columns"]], [False, False, True, False])

    def test_mapping_limits_output_and_infers_dimensions(self):
        mapping = approved(self.catalog)
        config = Settings.model_validate(build_config(self.catalog, mapping))
        res = config.resources["resource_1"]
        self.assertEqual(res.columns, ["Số tiền", "Chi nhánh", "Khu vực"])
        self.assertEqual(res.dimensions, {"Chi nhánh": "integer", "Khu vực": "string"})
        self.assertEqual(res.tenant_column, "tenant_id")
        item = mapping["resources"]["resource_1"]
        item["columns"] = ["Số tiền", "Khu vực"]
        del item["tenant_column"]
        hidden = build_config(self.catalog, mapping)["resources"]["resource_1"]
        self.assertEqual(hidden["tenant_column"], "tenant_id")
        self.assertNotIn("Chi nhánh", hidden["columns"])
        self.assertIn("Chi nhánh", hidden["dimensions"])

    def test_bad_mapping(self):
        for change in [{"value": "does_not_exist"}, {"metric": "x"}, {"schema_name": "x"},
                       {"table": "missing"}, {"dimensions": ["Số tiền"]}, {"value": "Khu vực"},
                       {"tenant_column": "Chi nhánh"}, {"date_column": "id"}, {"metric": "document"},
                       {"columns": ["hidden", "Số tiền"]}, {"dimensions": ["bad"]},
                       {"dimension_labels": {"wrong": "label"}}, {"columns": ["Khu vực"]}]:
            mapping = approved(self.catalog)
            mapping["resources"]["resource_1"].update(change)
            with self.subTest(change=change), self.assertRaises(ImportErrorDDL):
                build_config(self.catalog, mapping)
        with self.assertRaises(ImportErrorDDL):
            build_config(self.catalog, draft_mapping(self.catalog))
        mapping = approved(self.catalog)
        mapping["resources"]["bad.id"] = mapping["resources"].pop("resource_1")
        with self.assertRaises(ImportErrorDDL):
            build_config(self.catalog, mapping)

    def test_bad_ddl(self):
        for sql in ["", "SELECT * FROM t", "CREATE TABLE t (", "CREATE TABLE t(id int, id text)",
                    "CREATE TABLE t(x int, PRIMARY KEY(bad))", "CREATE TABLE t AS SELECT 1 AS x"]:
            with self.subTest(sql=sql), self.assertRaises(ImportErrorDDL):
                inspect_schema(sql, "sqlite")

    def test_cli_end_to_end_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            ddl, mapping, config = [folder / filename for filename in ("in.sql", "map.json", "config.json")]
            ddl.write_text(DDL, encoding="utf-8-sig")
            args = [str(ddl), "--dialect", "sqlite", "--out"]
            with redirect_stderr(io.StringIO()):
                main(["draft", *args, str(mapping)])
                self.assertEqual(json.loads(mapping.read_text(encoding="utf-8")), draft_mapping(self.catalog))
                with self.assertRaises(SystemExit):
                    main(["build", *args, str(config), "--mapping", str(mapping)])
                self.assertFalse(config.exists())
                mapping.write_text(json.dumps(approved(self.catalog)), encoding="utf-8")
                main(["build", *args, str(config), "--mapping", str(mapping)])
                before = config.read_bytes()
                self.assertEqual(Settings.model_validate_json(before).tenant_id, "tenant")
                with self.assertRaises(SystemExit):
                    main(["inspect", *args, str(config)])
                self.assertEqual(config.read_bytes(), before)

    def test_cli_error_redaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            ddl = folder / "bad.sql"
            ddl.write_text("CREATE TABLE x (bad text DEFAULT 'hidden-secret", encoding="utf-8")
            args = [sys.executable, "-m", "assistant_core.schema_import", "inspect", str(ddl),
                    "--dialect", "postgres", "--out", str(folder / "catalog.json")]
            proc = subprocess.run(args, capture_output=True)
            self.assertEqual(proc.returncode, 2)
            self.assertNotIn(b"hidden-secret", proc.stderr)
            self.assertNotIn(b"Traceback", proc.stderr)


if __name__ == "__main__":
    unittest.main()
