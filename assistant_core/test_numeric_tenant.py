"""Integer tenant isolation across the DDL compiler, signed identity and SQL boundary."""
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError

from .access import Context, Settings, Ticket
from .data import Source
from .schema_import import ImportErrorDDL, build_config, build_federated, inspect_schema

DDL = """
CREATE TABLE rooms(school_id INT, id INT PRIMARY KEY, name TEXT);
CREATE TABLE pupils(school_id INT, room_id INT REFERENCES rooms(id), status INT, id INT);
"""


def context(tenant="1"):
    return Context(Ticket(ver=1, sub="manager", tenant_id=tenant, iss="host", aud="core",
                          iat=1, exp=100, jti="stub", grants=[dict(resource="students", action="read",
                          scope={"status": [2]})]), "isolated")


class NumericTenantCases(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ddl = self.root / "school.sql"
        self.ddl.write_text(DDL, encoding="utf-8")
        self.source = dict(source="sqlite", ddl="school.sql", database="school.db", tenant_columns={"rooms": "school_id"})
        self.item = dict(source_id="sis", table="pupils", tenant_column="school_id", dimensions=["status"],
                         lookups={"room": dict(table="rooms", column="name")}, value="id", metric="count",
                         grain="student", label="Students", keywords=["students"])
        self.mapping = dict(issuer="host", tenant_id="1", audience="core", keys={"k": "key.pem"},
                            sources={"sis": self.source}, resources={"students": self.item})

    def compile(self):
        return Settings.model_validate(build_federated(self.mapping, self.root))

    def execute(self, sql):
        with closing(sqlite3.connect(self.root / "school.db")) as db, db:
            db.executescript(sql)

    def test_identity_is_canonical_string_bound_as_int64(self):
        for invalid in (1, True, " 1", "1 ", "1x", "01", "+1", "-0", "１", "1.0", "1e0", str(2**63), str(-(2**63)-1)):
            self.mapping["tenant_id"] = invalid
            with self.subTest(tenant=invalid), self.assertRaises(ImportErrorDDL):
                self.compile()
        for value in (0, 1, 2**63 - 1, -(2**63)):
            self.mapping["tenant_id"] = str(value)
            cfg = self.compile()
            self.assertEqual(cfg.tenant_id, str(value))
            res = cfg.resources["students"]
            self.assertEqual(res.tenant_value(cfg.tenant_id), value)
            self.assertEqual(res.tenant_type, "integer")
            self.assertEqual(res.lookups["room"].path[0].tenant_type, "integer")

    def test_legacy_text_and_single_source(self):
        self.item.pop("source_id")
        self.item.pop("lookups")
        del self.mapping["sources"]
        raw = build_config(inspect_schema(DDL, "sqlite"), self.mapping)
        self.assertEqual(raw["resources"]["students"]["tenant_type"], "integer")
        self.mapping["tenant_id"] = "01"
        raw = build_config(inspect_schema(DDL.replace("school_id INT", "school_id TEXT"), "sqlite"), self.mapping)
        self.assertNotIn("tenant_type", raw["resources"]["students"])
        cfg = Settings.model_validate(raw)
        self.assertEqual(cfg.resources["students"].tenant_value(cfg.tenant_id), "01")
        self.item["tenant_type"] = "string"
        with self.assertRaises(ImportErrorDDL):
            build_config(inspect_schema(DDL, "sqlite"), self.mapping)

    def test_tenant_mismatch_rejected_even_when_fk_omits_tenant(self):
        for name, kind in (("group_id", "INT"), ("school_id", "TEXT"), ("school_id", "REAL")):
            self.source["tenant_columns"]["rooms"] = name
            self.ddl.write_text(DDL.replace("school_id INT", f"{name} {kind}", 1), encoding="utf-8")
            with self.subTest(name=name, kind=kind), self.assertRaises(ImportErrorDDL):
                self.compile()
        self.ddl.write_text(DDL, encoding="utf-8")
        raw = build_federated(self.mapping, self.root)
        raw["resources"]["students"]["lookups"]["room"]["path"][0]["tenant_type"] = "string"
        with self.assertRaises(ValidationError):
            Settings.model_validate(raw)

    def test_incompatible_tenant_references_override_matching_column_names(self):
        tables = "CREATE TABLE schools(id INT PRIMARY KEY); CREATE TABLE groups(id INT PRIMARY KEY);"
        ddl = DDL.replace("school_id INT", "school_id INT REFERENCES schools(id)")
        self.ddl.write_text(tables + ddl.replace("REFERENCES schools", "REFERENCES groups", 1), encoding="utf-8")
        with self.assertRaises(ImportErrorDDL):
            self.compile()

    def test_sqlite_scopes_both_sides_even_with_key_reuse_and_drift(self):
        src = Source(self.compile(), config_dir=self.root)
        # Simulate drift from the declared unique parent PK and integer storage.
        self.execute(DDL.replace(" PRIMARY KEY", "").replace("school_id INT", "school_id") + """
            INSERT INTO rooms VALUES (1,5,'A'), (2,5,'B'), ('01',5,'C'), ('1x',5,'D'), ('1',5,'E');
            INSERT INTO pupils VALUES (1,5,2,1), (2,5,2,2), (1,5,3,3), ('01',5,2,4), ('1x',5,2,5), ('1',5,2,6);
        """)
        src.check()
        self.assertEqual(src.read(context(), "students")["rows"], [[1]])
        self.assertEqual(src.read(context(), "students", by="room")["rows"], [["A", 1]])
        for tenant in ("2", "01", "1x"):
            with self.subTest(tenant=tenant), self.assertRaises(HTTPException) as error:
                src.read(context(tenant), "students", by="room")
            self.assertEqual(error.exception.status_code, 403)
        self.execute("DELETE FROM rooms WHERE typeof(school_id) = 'integer' AND school_id = 1")
        with self.assertRaises(HTTPException) as error:
            src.read(context(), "students", by="room")
        self.assertEqual(error.exception.status_code, 409)

    def test_postgres_school_ddl_and_typed_bind_on_fact_and_parent(self):
        ddl = Path(__file__).resolve().parents[1] / "db" / "postgres_oltp_schema.sql"
        if not ddl.is_file():
            # The standalone SDK archive omits the demo database schema.
            ddl = self.ddl
            ddl.write_text("""
                CREATE TABLE org_schools(id INT PRIMARY KEY);
                CREATE TABLE acad_classrooms(id INT PRIMARY KEY, school_id INT REFERENCES org_schools(id), name TEXT);
                CREATE TABLE stu_profiles(id BIGINT PRIMARY KEY, school_id INT REFERENCES org_schools(id),
                    homeroom_classroom_id INT REFERENCES acad_classrooms(id), enrollment_status SMALLINT);
            """, encoding="utf-8")
        self.mapping["tenant_id"] = "101"
        self.source.update(source="postgres", ddl=ddl.name, database="school",
                           tenant_columns={"acad_classrooms": "school_id"})
        self.item.update(table="stu_profiles", dimensions=["enrollment_status"],
                         lookups={"room": dict(table="acad_classrooms", column="name")})
        cfg = Settings.model_validate(build_federated(self.mapping, ddl.parent))
        ctx = context("101")
        ctx.ticket.grants[0].scope = {"enrollment_status": [2]}
        with patch("assistant_core.data.query", return_value=[]) as run:
            Source(cfg).read(ctx, "students", by="room")
        _, _, sql, params = run.call_args.args
        self.assertEqual(params, {"p0": 101, "p1": 2})
        self.assertIn('fact."school_id" = %(p0)s', sql)
        self.assertIn('p."school_id" = %(p0)s', sql)
        self.assertNotIn('= 101', sql)

    def test_mysql_compares_binary_representations_to_prevent_numeric_coercion(self):
        self.source.update(source="mysql", database="school")
        with patch("assistant_core.data.query", return_value=[]) as run:
            Source(self.compile()).read(context(), "students", by="room")
        _, _, sql, params = run.call_args.args
        self.assertEqual(params["p0"], 1)
        for alias in ("p", "fact"):
            self.assertIn(f"CAST({alias}.`school_id` AS BINARY) = CAST(%(p0)s AS BINARY)", sql)


if __name__ == "__main__":
    unittest.main()
