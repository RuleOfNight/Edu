"""Real SQLite queries and isolated checks of the three server drivers."""
import os
import sqlite3
import ssl
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import HTTPException
from pydantic import ValidationError

from .access import Context, Settings, Ticket
from .data import Source, period


def settings(source="sqlite", metric="sum", **overrides):
    res = dict(table="Dòng hàng", schema_name="main", tenant_column="Mã doanh nghiệp",
               dimensions={"Chi nhánh": "string", "Nhóm": "integer"},
               dimension_labels={"Chi nhánh": "Cơ sở"}, columns=["Chi nhánh", "Giá bán"],
               metric=metric, value="Giá bán", label="Giá", grain="Mỗi dòng",
               keywords=["giá"], date_column="Ngày bán")
    res.update(overrides)
    return Settings(version=1, source=source, tenant_id="DN1", issuer="test", audience="test",
                    keys={"k": "public.pem"}, resources={"sales": res})


def context(tenant="DN1", scopes=None):
    if scopes is None:
        scopes = [{"Chi nhánh": ["HN"], "Nhóm": [1]}, {"Chi nhánh": ["HP"], "Nhóm": [2]}]
    grants = [dict(resource="sales", action="read", scope=scope) for scope in scopes]
    ticket = Ticket(ver=1, sub="manager", tenant_id=tenant, iss="test", aud="test",
                    iat=1, exp=100, jti="stub", grants=grants)
    return Context(ticket, "isolated")


class SQLiteCases(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "Dữ liệu.sqlite"
        start, end = period(settings())
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TABLE `Dòng hàng` (`Mã doanh nghiệp` TEXT COLLATE NOCASE,
                         `Chi nhánh` TEXT COLLATE NOCASE, `Nhóm` INTEGER, `Giá bán` INTEGER,
                         `Ngày bán` TEXT)""")
            db.executemany("INSERT INTO `Dòng hàng` VALUES (?, ?, ?, ?, ?)", [
                ("DN1", "HN", 1, 10, start.isoformat()), ("DN1", "HN", 1, 10, start.isoformat()),
                ("DN1", "HP", 2, 40, end.isoformat()), ("DN1", "HP", 2, None, start.isoformat()),
                ("DN1", "HN", 2, 101, None), ("DN1", "HP", 1, 102, None),
                ("dn1", "HN", 1, 103, None), ("DN1", "hp", 2, 104, None),
                ("DN2", "HN", 1, 105, None), ("DN2", "HP", 2, 106, None)])
        self.source = Source(settings(), self.path)

    def test_metrics_and_permissions(self):
        self.source.check()
        for metric, value in {"sum": 60, "avg": 20, "min": 10, "max": 40,
                              "count": 3, "count_distinct": 2}.items():
            with self.subTest(metric=metric):
                src = Source(settings(metric=metric), self.path)
                self.assertEqual(src.read(context(), "sales")["rows"], [[value]])
        grouped = self.source.read(context(), "sales", by="Chi nhánh", filters={"Chi nhánh": "HP"})
        self.assertEqual(grouped, {"columns": ["Chi nhánh", "Giá"], "rows": [["HP", 40]], "more": False})
        self.assertEqual(self.source.read(context(), "sales", when="current")["rows"], [[20]])
        self.assertEqual(self.source.read(context(), "sales", filters={"Chi nhánh": "' OR 1=1"})["rows"], [])

    def test_forbidden_fields_and_tenants(self):
        for ctx in (context("DN2"), context(scopes=[]), context(scopes=[{"unknown": [1]}]),
                    context(scopes=[{"Nhóm": ["1"]}]), context(scopes=[{"Nhóm": []}])):
            with self.assertRaises(HTTPException) as error:
                self.source.read(ctx, "sales")
            self.assertEqual(error.exception.status_code, 403)
        for args in (dict(by="Nhóm"), dict(by=["Chi nhánh"]), dict(filters={"Nhóm": 1}),
                     dict(filters={"Chi nhánh": 1}), dict(by="Chi nhánh;")):
            with self.assertRaises(HTTPException):
                self.source.read(context(), "sales", **args)
        with self.assertRaises(sqlite3.OperationalError):
            self.source.run("DELETE FROM `Dòng hàng`", {})
        for field in ("date_column", "tenant_column"):
            with self.assertRaises(sqlite3.OperationalError):
                Source(settings(**{field: "Thiếu"}), self.path).check()

    def test_limit_and_document(self):
        src = Source(settings(metric="document"), self.path)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany("INSERT INTO `Dòng hàng` VALUES ('DN1', 'HN', 1, ?, NULL)",
                           [(v,) for v in range(105)])
        result = src.read(context(), "sales")
        self.assertEqual(len(result["rows"]), 100)
        self.assertTrue(result["more"])
        with self.assertRaises(HTTPException):
            src.read(context(), "sales", by="Chi nhánh")


class DialectCases(unittest.TestCase):
    def test_invalid_mapping(self):
        for changes in ({"table": "T;SELECT"}, {"schema_name": "a.b"}, {"tenant_column": ""},
                        {"value": "Không công khai"}, {"date_column": "abc--"}, {"table": "a`b"},
                        {"dimension_labels": {"unknown": "?"}}, {"dimensions": {'x"': "string"}}):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                settings(**changes)
        cfg = settings().model_dump()
        cfg["resources"]["doanh thu"] = cfg["resources"].pop("sales")
        with self.assertRaises(ValidationError):
            Settings.model_validate(cfg)
        with self.assertRaises(ValidationError):
            settings("postgres", table="ệ" * 22)

    def test_binding(self):
        for source in ("mysql", "postgres", "clickhouse"):
            src = Source(settings(source, schema_name="Bán hàng"), "example")
            attempt = "X' OR 1=1 --"
            with self.subTest(source=source), patch.object(src, "run", return_value=[]) as run:
                src.check()
                src.read(context(), "sales", by="Chi nhánh", filters={"Chi nhánh": attempt})
                sql, params = run.call_args.args
                q = '"' if source == "postgres" else "`"
                self.assertIn(f"FROM {q}Bán hàng{q}.{q}Dòng hàng{q}", sql)
                self.assertIn(f"{q}Mã doanh nghiệp{q}", sql)
                self.assertIn(f"GROUP BY {q}Chi nhánh{q}", sql)
                self.assertIn(" OR ", sql)
                self.assertNotIn(attempt, sql)
                self.assertEqual(list(params.values()), ["DN1", "HN", 1, "HP", 2, attempt])
                self.assertIn("{p2:Int64}" if source == "clickhouse" else "%(p2)s", sql)
                if source == "mysql":
                    self.assertIn("CAST(`Mã doanh nghiệp` AS BINARY)", sql)

    def test_drivers(self):
        env = dict(ASSISTANT_DB="db", ASSISTANT_DB_HOST="host", ASSISTANT_DB_PORT="",
                   ASSISTANT_DB_USER="user", ASSISTANT_DB_PASSWORD="pass-test",
                   CH_HOST="host", CH_USER="user", CH_PASSWORD="pass-test")
        for source, module in (("mysql", "pymysql"), ("postgres", "psycopg2"),
                               ("clickhouse", "clickhouse_connect")):
            driver = MagicMock()
            with self.subTest(source=source), patch.dict(sys.modules, {module: driver}), \
                    patch.dict(os.environ, env, clear=True):
                src = Source(settings(source))
                src.check()
                if source == "clickhouse":
                    options = driver.get_client.call_args.kwargs
                    self.assertTrue(options["secure"] and options["verify"])
                    client = driver.get_client.return_value
                    self.assertEqual(client.query.call_args.kwargs["settings"]["readonly"], 1)
                    client.close.assert_called_once()
                    continue
                options = driver.connect.call_args.kwargs
                conn = driver.connect.return_value
                cursor = conn.cursor.return_value.__enter__.return_value
                conn.close.assert_called_once()
                if source == "postgres":
                    self.assertEqual(options["port"], 5432)
                    self.assertEqual(options["sslmode"], "verify-full")
                    conn.set_session.assert_called_once_with(readonly=True)
                else:
                    self.assertEqual(options["port"], 3306)
                    self.assertEqual(options["ssl"].verify_mode, ssl.CERT_REQUIRED)
                    self.assertTrue(options["ssl"].check_hostname)
                    cursor.execute.assert_any_call("START TRANSACTION READ ONLY")

    def test_private_ca_and_connection_errors(self):
        env = dict(ASSISTANT_DB="db", ASSISTANT_DB_HOST="host", ASSISTANT_DB_PORT="5440",
                   ASSISTANT_DB_USER="user", ASSISTANT_DB_PASSWORD="sample-secret",
                   ASSISTANT_DB_CA="root.crt", CH_HOST="host", CH_USER="user", CH_PASSWORD="test")
        pg, mysql, ch = MagicMock(), MagicMock(), MagicMock()
        drivers = {"psycopg2": pg, "pymysql": mysql, "clickhouse_connect": ch}
        with patch.dict(os.environ, env, clear=True), patch.dict(sys.modules, drivers):
            Source(settings("clickhouse")).check()
            self.assertEqual(ch.get_client.call_args.kwargs["ca_cert"], "root.crt")
            with patch.object(ssl, "create_default_context") as ssl_ctx:
                Source(settings("mysql")).check()
                ssl_ctx.assert_called_once_with(cafile="root.crt")
            src = Source(settings("postgres"))
            src.check()
            self.assertEqual(pg.connect.call_args.kwargs["sslrootcert"], "root.crt")
            self.assertEqual(pg.connect.call_args.kwargs["port"], 5440)
            pg.connect.side_effect = RuntimeError("sample-secret")
            with self.assertRaises(ConnectionError) as error:
                src.check()
            self.assertNotIn("sample-secret", str(error.exception))
            pg.connect.reset_mock()
            os.environ["ASSISTANT_DB_TLS"] = "invalid"
            with self.assertRaises(ConnectionError):
                src.check()
            pg.connect.assert_not_called()
