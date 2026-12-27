import io
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from assistant_core.dialect import detect, normalize_dialect
from assistant_core.schema_import import ImportErrorDDL, inspect_schema


ROOT = Path(__file__).resolve().parents[1]
COMMON = "CREATE TABLE orders(id INT, amount INT)"


class DialectCases(unittest.TestCase):
    def test_supported_aliases_only(self):
        for alias in ("postgres", " PostgreSQL ", "PGSQL"):
            self.assertEqual(normalize_dialect(alias), "postgres")
        for name in ("SQLite", "MySQL", "ClickHouse"):
            self.assertEqual(normalize_dialect(name), name.lower())
        for bad in (None, "", "generic", "secret-driver", "mysql://secret@host"):
            with self.assertRaises(ImportErrorDDL) as error:
                normalize_dialect(bad)
            self.assertNotIn("secret", str(error.exception))

    def test_real_examples(self):
        def fixture(relative, fallback):
            path = ROOT / relative
            return path.read_text("utf-8-sig") if path.is_file() else fallback

        postgres = fixture("db/postgres_oltp_schema.sql", """
            CREATE TABLE public.org_groups(id BIGSERIAL PRIMARY KEY, created_at TIMESTAMPTZ);
        """)
        ch = fixture("clickhouse/init_clickhouse.sql", """
            CREATE TABLE dim_org_entities(group_id UInt32, school_name LowCardinality(String))
            ENGINE = MergeTree ORDER BY group_id;
        """)
        # The full bootstrap script includes unsupported ALTER TABLE ADD INDEX.
        for sql, expected in ((postgres, "postgres"), (ch.split("ALTER TABLE", 1)[0], "clickhouse")):
            result = detect(sql)
            self.assertEqual(result.resolved, expected)
            self.assertEqual(result.catalog, inspect_schema(sql, expected))
        example = fixture("examples/automatic/schema.sql", """
            CREATE TABLE factories(id INT PRIMARY KEY);
            CREATE TABLE runs(id INT, factory_id INT REFERENCES factories(id));
        """)
        draft = detect(example)
        self.assertEqual(draft.catalog["dialect"], "generic")
        self.assertTrue(draft.catalog["tables"][1]["foreign_keys"])

    def test_distinctive_syntax(self):
        cases = {
            "postgres": [
                "-- dump\r\n\\restrict ABC123\r\n" + COMMON + ";\r\n\\unrestrict ABC123\r\n",
                "SET standard_conforming_strings = on; " + COMMON,
                "CREATE TABLE orders(id BIGSERIAL PRIMARY KEY)",
                "CREATE TABLE public.orders(id SERIAL PRIMARY KEY)",
                "CREATE TABLE orders(t TIMESTAMPTZ)",
                "CREATE TABLE orders(t TEXT DEFAULT 'secret'::text)",
            ],
            "mysql": [
                "SET @OLD_CHARACTER_SET_CLIENT=@@CHARACTER_SET_CLIENT; " + COMMON,
                COMMON + " ENGINE=InnoDB",
                "CREATE TABLE `orders` (`id` INT AUTO_INCREMENT PRIMARY KEY)",
            ],
            "sqlite": [
                "PRAGMA foreign_keys=on; " + COMMON,
                "CREATE TABLE orders(id INTEGER PRIMARY KEY AUTOINCREMENT)",
                "CREATE TABLE orders(id INTEGER PRIMARY KEY) WITHOUT ROWID",
            ],
            "clickhouse": [
                COMMON + " ENGINE = ReplacingMergeTree() ORDER BY id",
                "CREATE TABLE orders(id UInt64)",
                "CREATE TABLE orders(id Nullable(Int32))",
            ],
        }
        for expected, examples in cases.items():
            for sql in examples:
                with self.subTest(sql=sql):
                    result = detect(sql)
                    self.assertEqual(result.resolved, expected)
                    self.assertEqual(result.candidates, (expected,))
                    self.assertEqual(result.catalog, inspect_schema(sql, expected))
                    self.assertNotIn("secret", result.reason)

    def test_common_syntax_is_not_a_driver(self):
        with patch("socket.socket", side_effect=AssertionError("unexpected network")), \
                patch("sqlite3.connect", side_effect=AssertionError("unexpected database")):
            result = detect(COMMON)
        self.assertIsNone(result.resolved)
        self.assertEqual(set(result.candidates), {"sqlite", "postgres", "mysql"})
        self.assertEqual(result.catalog["dialect"], "generic")
        self.assertTrue(result.catalog["tables"][0]["columns"][0]["nullable"])
        self.assertFalse(detect(COMMON, "clickhouse").catalog["tables"][0]["columns"][0]["nullable"])

    def test_aliases_resolve_ambiguity(self):
        sql = "CREATE TABLE SecretOrders(Amount INT)"
        result = detect(sql)
        self.assertIsNone(result.resolved)
        self.assertIsNone(result.catalog)
        self.assertTrue({"postgres", "sqlite", "mysql"} <= set(result.candidates))
        self.assertNotIn("secret", result.reason.lower())
        self.assertEqual(detect(sql, "pgsql").catalog["tables"][0]["name"], "secretorders")
        self.assertEqual(detect(sql, "sqlite").catalog["tables"][0]["name"], "SecretOrders")
        self.assertIsNone(detect("CREATE TABLE orders(id SERIAL PRIMARY KEY)").catalog)
        self.assertEqual(detect("CREATE TABLE orders(id SERIAL, t TIMESTAMP DEFAULT NOW()) ENGINE=InnoDB").resolved, "mysql")
        self.assertIsNone(detect("CREATE TABLE orders(id INT, CONSTRAINT auto_increment UNIQUE(id))").resolved)
        self.assertIsNone(detect("CREATE TABLE orders(id INT, amount REAL)").catalog)

    def test_ignore_comments_identifiers_defaults_and_inserts(self):
        sql = '''-- PostgreSQL database dump, PRAGMA user_version = 5
        /* ENGINE=InnoDB, id UInt64, ::, TIMESTAMPTZ, CREATE TABLE t(id BIGSERIAL); */
        CREATE TABLE "AUTOINCREMENT" ("AUTO_INCREMENT" INT,
            "TIMESTAMPTZ" TEXT DEFAULT 'secret''; CREATE TABLE t(id BIGSERIAL);');
        INSERT INTO t SELECT 5::int;
        INSERT INTO t VALUES ('PRAGMA foreign_keys=off;');'''
        draft = detect(sql)
        self.assertIsNone(draft.resolved)
        self.assertEqual(draft.catalog["dialect"], "generic")
        self.assertNotIn("secret", str(draft))
        for quoted in ("`AUTO_INCREMENT`", "[TIMESTAMPTZ]"):
            self.assertIsNone(detect(f"CREATE TABLE orders({quoted} INT)").resolved)
        self.assertIsNone(detect("CREATE TABLE orders(t TEXT DEFAULT $tag$::; PRAGMA x; $tag$)").resolved)

    def test_reject_conflicts_and_bad_input_without_echo(self):
        postgres = "CREATE TABLE secret(id BIGSERIAL)"
        for sql, hint, message in ((postgres, "mysql", "xung đột"),
                                   ("PRAGMA user_version=0; " + postgres, None, "xung đột"),
                                   (postgres + " ENGINE=InnoDB", "postgres", "xung đột"),
                                   ("CREATE TABLE t (t TEXT DEFAULT 'secret", None, "DDL"),
                                   ("INSERT INTO t VALUES ('secret');", None, "DDL"),
                                   (COMMON, "secret", "hỗ trợ")):
            output = io.StringIO()
            with redirect_stderr(output), self.assertRaisesRegex(ImportErrorDDL, message) as caught:
                detect(sql, hint)
            self.assertNotIn("secret", str(caught.exception) + output.getvalue())


if __name__ == "__main__":
    unittest.main()
