"""Exercise the validation boundary between offline DDL compilation and runtime."""
import json
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from pydantic import ValidationError

from .access import Authority, Settings, SourceSpec
from .data import Source
from .schema_import import ImportErrorDDL, build_federated
from .test_join_sources import context, settings


class FederatedConfigCases(unittest.TestCase):
    def test_source_id_and_database(self):
        for sid in ("db", "Bad", "bad-id", "bad.id", "_id", " padded ", "a" * 33):
            raw = settings().model_dump(exclude={"source"})
            raw["sources"][sid] = raw["sources"].pop("east")
            raw["resources"]["east"]["source_id"] = sid
            with self.subTest(sid=sid), self.assertRaises(ValidationError):
                Settings.model_validate(raw)
        for db in ("postgres://user@host/other", "host=other", "db;port", "db\npassword", " db"):
            with self.subTest(database=db), self.assertRaises(ValidationError):
                SourceSpec(source="postgres", database=db)
        for sid in (None, "unknown"):
            raw = settings().model_dump(exclude={"source"})
            raw["resources"]["east"]["source_id"] = sid
            with self.subTest(sid=sid), self.assertRaises(ValidationError):
                Settings.model_validate(raw)

    def test_sqlite_path(self):
        for db in (".", "..", "../sales.db", r"sub\..\sales.db", "C:other.db", r"D:\temp\other.db",
                   "/tmp/data", r"\\host\db", "data.db:alias", "data.db?mode=rw", "sales.db ",
                   "data./sales.db", "aux.db", "sales%2Fdata.db", "bad\0.db"):
            with self.subTest(database=db), self.assertRaises(ValidationError):
                SourceSpec(source="sqlite", database=db)
        with self.assertRaises(ValueError):
            Source(settings(), "fallback.db")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = Source(settings(), "fallback.db", config_dir=root)
            with self.assertRaises(sqlite3.OperationalError):
                src.check()
            self.assertEqual(list(root.iterdir()), [])
            with patch.object(Path, "resolve", autospec=True,
                              side_effect=[root, root, root.parent / "outside.db"]):
                with self.assertRaises(ValueError):
                    Source(settings(), config_dir=root)

    def test_compiled_lookup_structure(self):
        for change in ({"table": "sales"}, {"remote": ["id"]}, {"remote": ["id", "id"]},
                       {"local": ["org", "id"]}, {"schema_name": "other.db"}, {"table": "T;"},
                       {"local": ["x`", "y"]}, {"tenant_column": ""}, {"source_id": "west"}):
            raw = settings().model_dump(exclude={"source"})
            lookup = raw["resources"]["east"]["lookups"]["branch"]
            lookup["path"][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValidationError):
                Settings.model_validate(raw)
        for dialect, column in (("postgres", "ệ" * 22), ("mysql", "Công ty"), ("clickhouse", "name")):
            raw = settings().model_dump(exclude={"source"})
            raw["sources"]["east"].update(source=dialect, database="sales")
            raw["resources"]["east"]["lookups"]["branch"]["column"] = column
            with self.subTest(dialect=dialect), self.assertRaises(ValidationError):
                Settings.model_validate(raw)

    def test_compiled_source_uses_its_own_ddl_and_file(self):
        sql = '''CREATE TABLE branches (org TEXT, code INTEGER, label TEXT,
                                         UNIQUE (org, code));
                 CREATE TABLE sales (tenant_id TEXT, site TEXT, branch_id INTEGER, amount INTEGER,
                                     FOREIGN KEY (tenant_id, branch_id) REFERENCES branches (org, code));'''
        template = dict(table="sales", dimensions=["site"], metric="sum", value="amount",
                        label="Revenue", keywords=["revenue"], grain="sale",
                        lookups={"area": {"table": "branches", "column": "label"}})
        mapping = dict(issuer="test", audience="test", tenant_id="ours", keys={"test": "test.pem"},
                       sources={}, resources={})
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "files").mkdir()
            for sid, price in (("east", 25), ("west", 75)):
                ddl = root / (sid + ".sql")
                ddl.write_text(sql, encoding="utf-8")
                database = "files/" + sid + ".db"
                mapping["sources"][sid] = dict(ddl=ddl.name, source="sqlite", database=database,
                                               tenant_columns={"branches": "org"})
                mapping["resources"][sid] = dict(template, source_id=sid)
                with closing(sqlite3.connect(root / database)) as db, db:
                    db.executescript(sql)
                    db.execute("INSERT INTO branches VALUES ('ours', 42, ?)", (sid,))
                    db.execute("INSERT INTO sales VALUES ('ours', 'A', 42, ?)", (price,))
            with patch("sqlite3.connect", side_effect=AssertionError("compiler opened a database")):
                compiled = build_federated(mapping, root)
            self.assertNotIn("source", compiled)
            self.assertEqual(compiled["sources"]["east"], dict(source="sqlite", database="files/east.db"))
            cfg = Settings.model_validate_json(json.dumps(compiled))
            edge = cfg.resources["east"].lookups["area"].path[0]
            self.assertEqual(edge.local, ["tenant_id", "branch_id"])
            self.assertEqual(edge.remote, ["org", "code"])
            source = Source(cfg, config_dir=root)
            source.check()
            for sid, price in (("east", 25), ("west", 75)):
                self.assertEqual(source.read(context(sid), sid, by="area")["rows"], [[sid, price]])
            (root / "west.sql").write_text(sql.replace("amount", "cost"), encoding="utf-8")
            with self.assertRaises(ImportErrorDDL):
                build_federated(mapping, root)


class ScopeColumnCases(unittest.TestCase):
    def setUp(self):
        raw = settings().model_dump(exclude={"source"})
        resource = raw["resources"]["east"]
        resource["dimensions"]["code"] = "integer"
        resource["columns"].append("code")
        resource["scope_columns"] = ["site", "code"]
        self.cfg = Settings.model_validate(raw)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_scope_columns_must_be_distinct_physical_dimensions(self):
        raw = self.cfg.model_dump(exclude={"source"})
        for required in (["site", "site"], ["missing"], ["branch"], ["amount"]):
            raw["resources"]["east"]["scope_columns"] = required
            with self.subTest(required=required), self.assertRaises(ValidationError):
                Settings.model_validate(raw)

    def test_every_grant_requires_all_scope_columns(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        (self.root / "key").write_bytes(key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
        path = self.root / "config.json"
        path.write_text(self.cfg.model_dump_json(exclude={"source"}), encoding="utf-8")
        auth = Authority(path)
        source = Source(auth.cfg, config_dir=self.root)

        def verify(ctx):
            now = int(time.time())
            claims = ctx.ticket.model_dump()
            claims.update(iat=now, exp=now + 60, jti=str(uuid4()))
            token = jwt.encode(claims, key, algorithm="RS256", headers={"kid": "k"})
            return auth.verify("Bearer " + token, "session")

        complete = context(site=["A"], code=[5])
        self.assertEqual(verify(complete).scopes("east"), complete.scopes("east"))
        mixed = context(site=["A"], code=[5])
        mixed.ticket.grants.extend(context(code=[6]).ticket.grants)
        for ctx in (context(site=["A"]), mixed):
            with self.subTest(scopes=ctx.scopes("east")):
                with self.assertRaises(HTTPException) as error:
                    verify(ctx)
                self.assertEqual(error.exception.status_code, 403)
                with patch("assistant_core.data.query") as query:
                    with self.assertRaises(HTTPException) as error:
                        source.read(ctx, "east", filters={"code": 5})
                    self.assertEqual(error.exception.status_code, 403)
                    query.assert_not_called()

    def test_one_filter_only_narrows_complete_grants(self):
        with closing(sqlite3.connect(self.root / "east.db")) as db, db:
            db.executescript("""
                CREATE TABLE sales(org TEXT, site TEXT, code INTEGER, amount INTEGER);
                INSERT INTO sales VALUES ('ours','A',5,10),('ours','B',6,20),
                    ('ours','B',5,40),('ours','A',6,80),('ours','A',7,160),('other','A',5,320);
            """)
        source = Source(self.cfg, config_dir=self.root)
        ctx = context(site=["A"], code=[5])
        ctx.ticket.grants.extend(context(site=["B"], code=[6]).ticket.grants)
        self.assertEqual(source.read(ctx, "east")["rows"], [[30]])
        for code, expected in ((5, [[10]]), (6, [[20]]), (7, [])):
            with self.subTest(code=code):
                self.assertEqual(source.read(ctx, "east", filters={"code": code})["rows"], expected)
        for filters in ({"site": "A"}, {"code": "5"}, {"code": True}, {"amount": 10}):
            with self.subTest(filters=filters), self.assertRaises(HTTPException) as error:
                source.read(ctx, "east", filters=filters)
            self.assertEqual(error.exception.status_code, 403)
