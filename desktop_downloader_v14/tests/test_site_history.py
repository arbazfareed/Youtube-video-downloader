"""SQLite export and 'what changed since last time' for every run."""
import http.server
import sqlite3
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_batch
import site_clean
import site_export
import site_history
import site_scraper
import site_sqlite
from site_scraper import Dataset

STATE = {"rows": [("Pen", "$10.00"), ("Ink", "$30.00")]}


def page_html():
    body = "".join(f"<tr><td>{n}</td><td>{p}</td></tr>" for n, p in STATE["rows"])
    return f"<html><body><table><tr><th>Item</th><th>Price</th></tr>{body}</table></body></html>".encode()


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = page_html()
        self.send_response(200 if self.path != "/robots.txt" else 404)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class SqliteExportTests(unittest.TestCase):
    def make(self):
        site = site_scraper.SiteData("http://x.test/", fetched_at="2026-12-02T10:00:00")
        site.datasets = [
            Dataset("Products & prices", "items", ["Title", "Price", "Added", "select"],
                    [["Pen", "$1,249.50", "March 5, 2024", "a"], ["Ink", "$30", "April 1, 2024", "b"]]),
            Dataset("Products & prices", "table", ["Title"], [["x'; DROP TABLE _site;--"]]),
        ]
        site_clean.clean_site(site)
        return site

    def test_real_columns_real_numbers_and_safe_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = site_sqlite.write_sqlite(self.make(), Path(tmp) / "a.sqlite")
            conn = sqlite3.connect(path)
            tables = [r[0] for r in conn.execute("SELECT sql_name FROM _tables ORDER BY rowid")]
            self.assertEqual(tables, ["products_prices", "products_prices_2"])
            cols = [r[1] for r in conn.execute('PRAGMA table_info("products_prices")')]
            self.assertEqual(cols, ["title", "price", "added", "col_select", "price_currency"])
            self.assertEqual(conn.execute("SELECT typeof(price), price FROM products_prices ORDER BY rowid").fetchall(),
                             [("real", 1249.5), ("real", 30.0)])
            self.assertEqual(conn.execute("SELECT added FROM products_prices ORDER BY rowid").fetchone()[0], "2024-03-05")
            self.assertEqual(conn.execute("SELECT original_name FROM _columns WHERE sql_column='col_select'").fetchone()[0], "select")
            # hostile cell text is data, not SQL
            self.assertEqual(conn.execute("SELECT title FROM products_prices_2").fetchone()[0], "x'; DROP TABLE _site;--")
            self.assertEqual(conn.execute("SELECT value FROM _site WHERE key='address'").fetchone()[0], "http://x.test/")
            conn.close()

    def test_available_as_a_normal_format(self):
        self.assertIn("sqlite", site_export.FORMATS)
        with tempfile.TemporaryDirectory() as tmp:
            folder, files = site_export.export_site(self.make(), Path(tmp), ("sqlite",))
            self.assertEqual([f.suffix for f in files], [".sqlite"])

    def test_empty_cells_are_null(self):
        site = site_scraper.SiteData("http://x.test/", datasets=[Dataset("T", "table", ["A", "B"], [["1", ""], ["2", "z"]])])
        with tempfile.TemporaryDirectory() as tmp:
            conn = sqlite3.connect(site_sqlite.write_sqlite(site, Path(tmp) / "a.sqlite"))
            self.assertEqual(conn.execute("SELECT b FROM t ORDER BY rowid").fetchall(), [(None,), ("z",)])
            conn.close()


def snapshot(rows):
    return {"address": "x", "read_on": "t", "summary": "s", "tables": [
        {"name": "T", "kind": "table", "source": "", "columns": ["Item", "Price"],
         "rows": [{"Item": i, "Price": p} for i, p in rows]}]}


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / site_history.DB_NAME

    def test_first_run_then_changes(self):
        report = Path(self.tmp.name) / "changes.md"
        first = site_history.compare_and_record(self.db, "k", "http://x/", snapshot([("Pen", "10"), ("Ink", "30")]), report)
        self.assertIn("First run", first)
        self.assertFalse(report.exists())
        second = site_history.compare_and_record(self.db, "k", "http://x/", snapshot([("Pen", "12"), ("Cap", "5")]), report)
        self.assertIn("1 new, 1 gone, 1 changed", second)
        text = report.read_text(encoding="utf-8")
        self.assertIn("Pen", text)
        self.assertIn("Cap", text)

    def test_different_settings_are_not_compared_with_each_other(self):
        a = site_history.config_key("http://x/", "none", 1, "", False, False)
        b = site_history.config_key("http://x/", "none", 1, "", False, True)
        self.assertNotEqual(a, b)
        site_history.compare_and_record(self.db, a, "http://x/", snapshot([("Pen", "10")]))
        self.assertIn("First run", site_history.compare_and_record(self.db, b, "http://x/", snapshot([("Pen", "10")])))

    def test_only_the_newest_runs_are_kept(self):
        for i in range(site_history.KEEP_RUNS + 5):
            site_history.record_run(self.db, "k", "http://x/", snapshot([("Pen", str(i))]))
        with closing(sqlite3.connect(self.db)) as conn:
            count = conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
        self.assertEqual(count, site_history.KEEP_RUNS)
        self.assertEqual(site_history.last_run(self.db, "k")[0]["tables"][0]["rows"][0]["Price"], str(site_history.KEEP_RUNS + 4))

    def test_an_unwritable_or_corrupt_history_never_breaks_a_scrape(self):
        self.db.write_bytes(b"this is not a database")
        text = site_history.compare_and_record(self.db, "k", "http://x/", snapshot([("Pen", "10")]))
        self.assertIsInstance(text, str)
        blocked = Path(self.tmp.name) / "file.txt"
        blocked.write_text("x")
        self.assertIsInstance(site_history.compare_and_record(blocked / "sub" / "h.sqlite", "k", "u", snapshot([])), str)


class RealRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}/"
        cls.patch = mock.patch.object(site_scraper, "_validate_public_url", side_effect=lambda u: u)
        cls.patch.start()

    @classmethod
    def tearDownClass(cls):
        cls.patch.stop()
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        STATE["rows"] = [("Pen", "$10.00"), ("Ink", "$30.00")]

    def test_batch_reports_changes_on_the_second_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            db = base / site_history.DB_NAME
            first = site_batch.run_batch([self.url], base / "b1", formats=("json",), gap=0, history_db=db, clean=True)
            self.assertIn("First run", first[0].changes)
            STATE["rows"] = [("Pen", "$12.00"), ("Cap", "$5.00")]
            second = site_batch.run_batch([self.url], base / "b2", formats=("json",), gap=0, history_db=db, clean=True)
            self.assertIn("1 new, 1 gone, 1 changed", second[0].changes)
            self.assertTrue((Path(second[0].folder) / "changes.md").is_file())
            files = site_batch.write_summary(second, base / "b2")
            self.assertIn("1 new", (base / "b2" / "batch-summary.md").read_text(encoding="utf-8"))
            self.assertTrue(files)

    def test_unchanged_site_says_no_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / site_history.DB_NAME
            site_batch.run_batch([self.url], Path(tmp) / "a", formats=("json",), gap=0, history_db=db)
            again = site_batch.run_batch([self.url], Path(tmp) / "b", formats=("json",), gap=0, history_db=db)
            self.assertIn("No changes", again[0].changes)


if __name__ == "__main__":
    unittest.main()
