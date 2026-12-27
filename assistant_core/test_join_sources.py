"""Exercise named source routing and approved many-to-one paths using real SQLite files."""
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

from .access import Context, Settings, Ticket
from .data import Source


def settings():
    branches = dict(table="Chi nhánh", tenant_column="Công ty", local=["site", "code"],
                    remote=["origin", "code"])
    areas = dict(table="areas", tenant_column="company", local=["area"], remote=["id"])
    resource = dict(table="sales", tenant_column="org", grain="invoice", label="Revenue",
                    dimensions={"site": "string", "branch": "string", "region": "string"},
                    columns=["amount", "region", "branch"], value="amount", metric="sum",
                    keywords=["sales"], lookups={"branch": dict(column="name", path=[branches]),
                                                 "region": dict(column="label", path=[branches, areas])})
    return Settings(version=1, issuer="test", tenant_id="ours", audience="test", keys={"k": "key"},
                    sources={k: dict(source="sqlite", database=k + ".db") for k in ("east", "west")},
                    resources={k: dict(resource, source_id=k) for k in ("east", "west")})


def context(resource="east", **scope):
    grants = [dict(resource=resource, action="read", scope=scope or {"site": ["A"]})]
    ticket = Ticket(ver=1, sub="manager", tenant_id="ours", iss="test", aud="test",
                    iat=1, exp=100, jti="stub", grants=grants)
    return Context(ticket, "isolated")


class JoinCases(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cfg = settings()
        for source, price in (("east", 25), ("west", 75)):
            with closing(sqlite3.connect(self.root / (source + ".db"))) as db, db:
                db.executescript("""
                    CREATE TABLE sales(org TEXT, site TEXT, code INTEGER, amount INTEGER);
                    CREATE TABLE `Chi nhánh` (`Công ty` TEXT COLLATE NOCASE, origin TEXT, code INTEGER,
                                               area INTEGER, name TEXT);
                    CREATE TABLE areas(company TEXT, id INTEGER, label TEXT);
                    INSERT INTO areas VALUES ('ours',1,'North'),('ours',2,'South'),('other',1,'West');
                    INSERT INTO `Chi nhánh` VALUES ('ours','A',5,1,'HN'),('ours','B',5,2,'SG'),
                        ('ours','A',6,2,'CT'),('OURS','A',5,1,'wrong'),('other','A',5,2,'wrong');
                    INSERT INTO sales VALUES ('ours','A',6,10),('ours','B',5,80),('other','A',5,600);
                """)
                db.execute("INSERT INTO sales VALUES ('ours','A',5,?)", (price,))
        self.src = Source(self.cfg, "unused.db", config_dir=self.root)

    def change(self, sql):
        with closing(sqlite3.connect(self.root / "east.db")) as db, db:
            db.executescript(sql)

    def test_multisource_and_composite_keys(self):
        self.src.check()
        self.assertEqual(self.src.read(context(), "east", by="region")["rows"],
                         [["North", 25], ["South", 10]])
        self.assertEqual(self.src.read(context("west"), "west", by="branch")["rows"],
                         [["CT", 10], ["HN", 75]])
        with self.assertRaises(HTTPException) as error:
            self.src.read(context(), "west")
        self.assertEqual(error.exception.status_code, 403)

    def test_lookup_filters_grants_and_hidden_columns(self):
        allowed = context(site=["A"], region=["North"])
        self.assertEqual(self.src.read(allowed, "east", by="branch")["rows"], [["HN", 25]])
        self.assertEqual(self.src.read(allowed, "east", filters={"branch": "CT"})["rows"], [])
        self.assertEqual(self.src.read(context(region=["South"]), "east")["rows"], [[90]])
        self.assertEqual(self.src.read(context(), "east", filters={"region": "north"})["rows"], [])
        with patch("assistant_core.data.query") as query:
            for args in ({"by": "site"}, {"filters": {"site": "A"}}, {"filters": {"branch": 5}}):
                with self.assertRaises(HTTPException) as error:
                    self.src.read(allowed, "east", **args)
                self.assertEqual(error.exception.status_code, 403)
            for ctx in (context("west"), context(region=[1]), context(site=["A"], other=[1]),
                        Context(allowed.ticket.model_copy(update={"tenant_id": "other"}), "other")):
                with self.assertRaises(HTTPException) as error:
                    self.src.read(ctx, "east")
                self.assertEqual(error.exception.status_code, 403)
            query.assert_not_called()

    def test_invalid_key_is_not_hidden_by_a_filter_grant_or_group(self):
        self.change("INSERT INTO areas VALUES ('ours',1,'Duplicate')")
        self.assertEqual(self.src.read(context(), "east")["rows"], [[35]])
        self.assertEqual(self.src.read(context(site=["B"]), "east", by="region")["rows"], [["South", 80]])
        for ctx, args in ((context(), {"by": "region"}), (context(region=["South"]), {}),
                          (context(), {"filters": {"region": "South"}})):
            with self.subTest(args=args), self.assertRaises(HTTPException) as error:
                self.src.read(ctx, "east", **args)
            self.assertEqual(error.exception.status_code, 409)
        self.change("DELETE FROM areas WHERE company='ours' AND id=1")
        with self.assertRaises(HTTPException) as error:
            self.src.read(context(), "east", by="region")
        self.assertEqual(error.exception.status_code, 409)

    def test_duplicate_composite_key_precedes_group_limit(self):
        self.change("""
            WITH RECURSIVE seq(n) AS (VALUES(100) UNION ALL SELECT n+1 FROM seq WHERE n<205)
            INSERT INTO `Chi nhánh` SELECT 'ours','A',n,1,'G' || n FROM seq;
            INSERT INTO sales SELECT 'ours','A',code,1 FROM `Chi nhánh` WHERE code>=100;
            UPDATE `Chi nhánh` SET name='ZZ' WHERE origin='A' AND code=5;
        """)
        result = self.src.read(context(), "east", by="branch")
        self.assertEqual(len(result["rows"]), 100)
        self.assertTrue(result["more"])
        self.change("INSERT INTO `Chi nhánh` VALUES ('ours','A',5,1,'ZZ')")
        with self.assertRaises(HTTPException) as error:
            self.src.read(context(), "east", by="branch")
        self.assertEqual(error.exception.status_code, 409)

    def test_missing_and_null_parent_keys(self):
        self.change("DELETE FROM `Chi nhánh` WHERE `Công ty` COLLATE BINARY='ours' AND origin='A' AND code=5")
        for replacement in ("", "UPDATE sales SET code=NULL WHERE code=5"):
            self.change(replacement)
            with self.assertRaises(HTTPException) as error:
                self.src.read(context(branch=["CT"]), "east", by="region")
            self.assertEqual(error.exception.status_code, 409)

    def test_case_sensitive_group_labels(self):
        self.change("""
            ALTER TABLE areas RENAME TO original;
            CREATE TABLE areas(company TEXT, id INTEGER, label TEXT COLLATE NOCASE);
            INSERT INTO areas SELECT company, id, CASE WHEN id=2 THEN 'north' ELSE label END FROM original;
        """)
        self.assertCountEqual(self.src.read(context(), "east", by="region")["rows"],
                              [["North", 25], ["north", 10]])

    def test_missing_column_detected_during_check(self):
        self.change("ALTER TABLE areas RENAME COLUMN label TO missing")
        with self.assertRaises(sqlite3.OperationalError):
            self.src.check()


class RemoteRoutingCases(unittest.TestCase):
    def test_environment_is_selected_per_resource(self):
        cfg = settings()
        for source_id, dialect in (("east", "postgres"), ("west", "mysql")):
            cfg.sources[source_id].source = dialect
            cfg.sources[source_id].database = source_id + "_data"
        source = Source(cfg)
        drivers = {name: MagicMock() for name in ("psycopg2", "pymysql")}
        env = {"ASSISTANT_DB_HOST": "unused", "ASSISTANT_DB_PASSWORD": "unused"}
        for name, port in (("east", "5444"), ("west", "3311")):
            options = dict(HOST=name, USER=name + "_reader", PASSWORD=name + "_secret", PORT=port, TLS="0")
            env.update({"ASSISTANT_" + name.upper() + "_" + key: v for key, v in options.items()})
        with patch.dict(os.environ, env, clear=True), patch.dict(sys.modules, drivers):
            for name, module in (("east", "psycopg2"), ("west", "pymysql")):
                attempt = "North'--"
                source.read(context(name), name, by="branch", filters={"region": attempt})
                conn = drivers[module].connect
                options = conn.call_args.kwargs
                self.assertEqual(options["host"], name)
                self.assertEqual(options["password"], name + "_secret")
                self.assertEqual(options["user"], name + "_reader")
                self.assertEqual(options["port"], 5444 if name == "east" else 3311)
                self.assertEqual(options.get("dbname", options.get("database")), name + "_data")
                sql, params = conn.return_value.cursor.return_value.__enter__.return_value.execute.call_args.args
                self.assertEqual(list(params.values()), ["ours", "A", attempt])
                self.assertNotIn(attempt, sql)
                self.assertIn('"Chi nhánh"' if name == "east" else '`Chi nhánh`', sql)
                self.assertIn("LEFT JOIN", sql)
                self.assertIn("PARTITION BY", sql)
                self.assertIn("GROUP BY", sql)
                conn.return_value.close.assert_called_once()
            del os.environ["ASSISTANT_EAST_HOST"]
            with self.assertRaises(ConnectionError):
                source.read(context(), "east")
            drivers["psycopg2"].connect.assert_called_once()
