"""SQLite export and 'what changed since last time' for every run."""
import http.server
import gzip
import json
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
from site_test_support import allow_local_test_servers

_proxy_allow_patch = None

def setUpModule():
    global _proxy_allow_patch
    _proxy_allow_patch = allow_local_test_servers()
    _proxy_allow_patch.start()

def tearDownModule():
    if _proxy_allow_patch is not None:
        _proxy_allow_patch.stop()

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

    def test_run_is_still_remembered_when_the_report_cannot_be_written(self):
        site_history.compare_and_record(self.db, "k", "http://x/", snapshot([("Pen", "10")]))
        text = site_history.compare_and_record(self.db, "k", "http://x/", snapshot([("Pen", "11")]), Path(self.tmp.name) / "missing" / "changes.md")
        self.assertIn("1 changed", text)
        self.assertEqual(len(site_history.list_runs(self.db, "k")), 2)

    def test_different_settings_are_not_compared_with_each_other(self):
        a = site_history.config_key("http://x/", "none", 1, "", False, False)
        b = site_history.config_key("http://x/", "none", 1, "", False, True)
        self.assertNotEqual(a, b)
        site_history.compare_and_record(self.db, a, "http://x/", snapshot([("Pen", "10")]))
        self.assertIn("First run", site_history.compare_and_record(self.db, b, "http://x/", snapshot([("Pen", "10")])))

    def test_selected_fields_are_saved_and_used_when_reviewing_history(self):
        track_fields = ["Price"]
        first = site_history.compare_and_record(
            self.db, "tracked", "http://x/", snapshot([("Pen", "10")]), track_fields=track_fields)
        second = site_history.compare_and_record(
            self.db, "tracked", "http://x/", snapshot([("Pen", "11")]), track_fields=track_fields)

        self.assertIn("First run", first)
        self.assertIn("1 changed", second)
        run = site_history.list_runs(self.db, "tracked")[0]
        changes = site_history.changes_for_run(self.db, run["id"])
        self.assertEqual(changes[0]["changed"][0]["fields"], {"Price": ("10", "11")})

    def test_page_text_diffs_are_persisted_and_retrievable(self):
        first = snapshot([("Pen", "10")])
        first["pages"] = [{
            "url": "https://shop.test/product",
            "title": "Pen",
            "description": "Blue pen",
            "headings": [(1, "Details")],
            "text": "Price is 10.",
            "links": [{"url": "https://shop.test/other"}],
        }]
        second = snapshot([("Pen", "10")])
        second["pages"] = [{
            "url": "https://shop.test/product",
            "title": "Pen",
            "description": "Blue pen",
            "headings": [(1, "Details")],
            "text": "Price is 12.",
        }]
        site_history.compare_and_record(self.db, "pages", "https://shop.test/", first)
        site_history.compare_and_record(self.db, "pages", "https://shop.test/", second)

        run = site_history.list_runs(self.db, "pages")[0]
        diffs = site_history.page_diffs_for_run(self.db, run["id"])
        self.assertEqual(len(diffs), 1)
        self.assertEqual(diffs[0]["url"], "https://shop.test/product")
        self.assertIn("\n-Price is 10.", diffs[0]["diff"])
        self.assertIn("\n+Price is 12.", diffs[0]["diff"])

    def test_page_history_is_bounded_and_omits_unneeded_links(self):
        current = snapshot([])
        current["pages"] = [
            {"url": f"https://shop.test/{index}", "text": "x" * 5000, "links": ["not saved"]}
            for index in range(site_history.MAX_HISTORY_PAGES + 1)
        ]

        saved = site_history._slim(current)
        self.assertEqual(len(saved["pages"]), site_history.MAX_HISTORY_PAGES)
        self.assertEqual(len(saved["pages"][0]["text"]), site_history.MAX_HISTORY_PAGE_TEXT)
        self.assertNotIn("links", saved["pages"][0])

    def test_page_additions_and_removals_are_reported(self):
        first = snapshot([])
        first["pages"] = [{"url": "https://shop.test/old", "text": "Old page"}]
        second = snapshot([])
        second["pages"] = [{"url": "https://shop.test/new", "text": "New page"}]
        site_history.compare_and_record(self.db, "page-set", "https://shop.test/", first)
        site_history.compare_and_record(self.db, "page-set", "https://shop.test/", second)

        run = site_history.list_runs(self.db, "page-set")[0]
        diffs = site_history.page_diffs_for_run(self.db, run["id"])
        self.assertEqual(
            {(diff["url"], diff["added"], diff["removed"]) for diff in diffs},
            {
                ("https://shop.test/new", 1, 0),
                ("https://shop.test/old", 0, 1),
            },
        )

    def test_older_history_without_page_snapshots_is_not_treated_as_empty(self):
        site_history.compare_and_record(
            self.db, "legacy-pages", "https://shop.test/", snapshot([])
        )
        with closing(sqlite3.connect(self.db)) as conn:
            run_id, raw_snapshot = conn.execute(
                "SELECT id, snapshot FROM runs WHERE key='legacy-pages'"
            ).fetchone()
            legacy_snapshot = json.loads(gzip.decompress(raw_snapshot).decode("utf-8"))
            legacy_snapshot.pop("pages")
            legacy_snapshot.pop("pages_truncated")
            conn.execute(
                "UPDATE runs SET snapshot=? WHERE id=?",
                (
                    gzip.compress(json.dumps(legacy_snapshot).encode("utf-8")),
                    run_id,
                ),
            )
            conn.commit()
        current = snapshot([])
        current["pages"] = [{"url": "https://shop.test/new", "text": "New page"}]
        site_history.compare_and_record(
            self.db, "legacy-pages", "https://shop.test/", current
        )

        run = site_history.list_runs(self.db, "legacy-pages")[0]
        self.assertEqual(site_history.page_diffs_for_run(self.db, run["id"]), [])

    def test_javascript_and_public_feed_modes_have_separate_history(self):
        base = ("http://x/", "site", 5, "", False, False)
        normal = site_history.config_key(*base)
        javascript = site_history.config_key(*base, render_js=True)
        feeds = site_history.config_key(*base, use_feeds=True)
        both = site_history.config_key(*base, render_js=True, use_feeds=True)
        self.assertEqual(len({normal, javascript, feeds, both}), 4)

        site_history.compare_and_record(self.db, normal, "http://x/", snapshot([("Pen", "10")]))
        for key in (javascript, feeds, both):
            result = site_history.compare_and_record(self.db, key, "http://x/", snapshot([("Pen", "11")]))
            self.assertIn("First run", result)
        # A repeat in the same mode still compares normally.
        result = site_history.compare_and_record(self.db, feeds, "http://x/", snapshot([("Pen", "12")]))
        self.assertIn("1 changed", result)

    def test_interaction_selectors_and_monitored_fields_separate_history_modes(self):
        base = ("http://x/", "site", 5)
        basic = site_history.config_key(*base)
        wait = site_history.config_key(*base, wait_selector="main article")
        click = site_history.config_key(*base, click_selector="button.more", click_limit=2)
        tracked = site_history.config_key(*base, track_fields=["Price"])
        self.assertEqual(len({basic, wait, click, tracked}), 4)

    def test_scroll_for_more_has_its_own_history_separate_from_a_single_shot_render(self):
        """Turning "scroll for more" on or off can change what a JavaScript-rendered page
        returns (an infinite-scroll page returns far more rows once scrolled), so a run with it
        on must not be compared against an earlier run with it off as if nothing had changed."""
        base = ("http://x/", "site", 5, "", False, False)
        without_scroll = site_history.config_key(*base, render_js=True)
        with_scroll = site_history.config_key(*base, render_js=True, scroll_for_more=True)
        self.assertNotEqual(without_scroll, with_scroll)

        site_history.compare_and_record(self.db, without_scroll, "http://x/", snapshot([("Pen", "10")]))
        result = site_history.compare_and_record(self.db, with_scroll, "http://x/", snapshot([("Pen", "10")]))
        self.assertIn("First run", result)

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


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.db = self.base / site_history.DB_NAME
        self.key = site_history.config_key("http://shop.test/", "site", 5)
        runs = ([("Pen", "10"), ("Ink", "30")], [("Pen", "12"), ("Ink", "30"), ("Cap", "5")], [("Pen", "12"), ("Cap", "5")])
        for index, rows in enumerate(runs):
            folder = self.base / f"run{index}"
            folder.mkdir()
            site_history.compare_and_record(self.db, self.key, "http://shop.test/", snapshot(rows), folder / "changes.md")
        site_history.compare_and_record(self.db, "other", "http://<b>evil</b>.test/", snapshot([("A", "1")]), self.base / "x" / "changes.md")

    def test_sites_and_runs_are_listed_newest_first_with_trend(self):
        sites = site_history.list_sites(self.db)
        self.assertEqual([s["url"] for s in sites], ["http://<b>evil</b>.test/", "http://shop.test/"])
        shop = sites[1]
        self.assertEqual((shop["runs"], shop["rows"], shop["tables"], shop["trend"]), (3, 2, 1, [2, 3, 2]))
        self.assertIn("1 gone", shop["changes"])
        runs = site_history.list_runs(self.db, self.key)
        self.assertEqual([r["rows"] for r in runs], [2, 3, 2])
        self.assertTrue(runs[0]["folder"].endswith("run2"))

    def test_changes_between_a_run_and_the_one_before(self):
        runs = site_history.list_runs(self.db, self.key)
        latest = site_history.changes_for_run(self.db, runs[0]["id"])
        self.assertEqual(len(latest[0]["removed"]), 1)             # Ink gone
        self.assertIsNone(site_history.changes_for_run(self.db, runs[-1]["id"]))   # first run
        self.assertIsNone(site_history.changes_for_run(self.db, 99999))

    def test_older_databases_are_upgraded_in_place(self):
        old = self.base / "old.sqlite"
        with closing(sqlite3.connect(old)) as conn:
            conn.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL, url TEXT NOT NULL,"
                         " taken_at TEXT NOT NULL, summary TEXT, snapshot BLOB NOT NULL)")
            import gzip, json
            conn.execute("INSERT INTO runs(key,url,taken_at,summary,snapshot) VALUES ('k','http://old/','2026-01-01T00:00:00','',?)",
                         (gzip.compress(json.dumps(snapshot([("A", "1")])).encode()),))
            conn.commit()
        self.assertEqual(site_history.list_sites(old)[0]["url"], "http://old/")
        with closing(sqlite3.connect(old)) as conn:
            self.assertIn("domain_health", {row[1] for row in conn.execute("PRAGMA table_info(runs)")})
        self.assertTrue(site_history.record_run(old, "k", "http://old/", snapshot([("A", "1"), ("B", "2")])))
        self.assertEqual(site_history.list_sites(old)[0]["rows"], 2)

    def test_forget_removes_only_that_site(self):
        self.assertEqual(site_history.forget_site(self.db, self.key), 3)
        self.assertEqual([s["key"] for s in site_history.list_sites(self.db)], ["other"])

    def test_html_overview_is_self_contained_and_escapes_everything(self):
        path = site_history.write_dashboard_html(self.db, self.base / "o.html")
        text = path.read_text(encoding="utf-8")
        self.assertIn("2 websites tracked", text.replace("<b>2</b><span>websites tracked", "2 websites tracked"))
        self.assertIn("<svg", text)
        self.assertIn("1 gone", text)
        self.assertNotIn("<b>evil</b>", text)                      # the hostile address is escaped
        self.assertIn("&lt;b&gt;evil&lt;/b&gt;", text)
        self.assertNotIn("src=", text)                             # no external resources
        self.assertNotIn("<script", text)

    def test_dashboard_shows_recent_domain_health_from_saved_runs(self):
        def health_snapshot(finding):
            current = snapshot([("Pen", "10")])
            current["tables"].append({
                "name": "Crawl diagnostics",
                "kind": "diagnostics",
                "source": "",
                "columns": ["Check", "Severity", "Page", "Finding", "Suggested next step"],
                "rows": [{
                    "Check": "Domain health",
                    "Severity": "Info",
                    "Page": "shop&cdn.test",
                    "Finding": finding,
                    "Suggested next step": "Review the scorecard.",
                }],
            })
            return current

        site_history.compare_and_record(
            self.db, "health", "http://shop.test/", health_snapshot("75% success rate"))
        site_history.compare_and_record(
            self.db, "health", "http://shop.test/", health_snapshot("90% success rate"))

        history = site_history.domain_health_history(self.db, "health")
        self.assertEqual([row["finding"] for row in history], ["90% success rate", "75% success rate"])
        page = site_history.write_dashboard_html(self.db, self.base / "health.html").read_text(encoding="utf-8")
        self.assertIn("Domain health (recent runs)", page)
        self.assertIn("90% success rate", page)
        self.assertIn("shop&amp;cdn.test", page)
        self.assertNotIn("shop&cdn.test</td>", page)

    def test_empty_history_still_makes_a_page_and_never_raises(self):
        empty = self.base / "none.sqlite"
        self.assertEqual(site_history.list_sites(empty), [])
        self.assertIn("No runs saved yet", site_history.write_dashboard_html(empty, self.base / "e.html").read_text(encoding="utf-8"))
        self.db.write_bytes(b"garbage")
        self.assertEqual(site_history.list_sites(self.db), [])
        self.assertEqual(site_history.list_runs(self.db, "x"), [])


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
