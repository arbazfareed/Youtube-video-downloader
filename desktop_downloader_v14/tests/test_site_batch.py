"""Scraping many websites in one job."""
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_batch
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
from site_scraper import RobotsDisallowed, ScrapeError

PAGE = """<html><head><title>Shop</title></head><body><main><h1>Shop</h1>
<div class="grid"><div class="card"><h3><a href="/p/1">Alpha</a></h3><span class="price">$10.00</span></div>
<div class="card"><h3><a href="/p/2">Beta</a></h3><span class="price">$20.00</span></div>
<div class="card"><h3><a href="/p/3">Gamma</a></h3><span class="price">$30.00</span></div></div></main></body></html>"""


def fake_site(url):
    page = site_scraper.parse_page(PAGE, url)
    site = site_scraper.SiteData(url, pages=[page], datasets=list(page.datasets))
    return site


class ParseListTests(unittest.TestCase):
    def test_lines_commas_bare_domains_comments_and_duplicates(self):
        urls, problems = site_batch.parse_site_list(
            "# sites\nexample.com, https://www.example.com/\nhttps://shop.test/a  https://news.test/x;https://news.test/x?utm_source=t\n")
        self.assertEqual(urls, ["https://example.com", "https://shop.test/a", "https://news.test/x"])
        self.assertEqual(problems, [])

    def test_bad_entries_are_reported_not_silently_dropped(self):
        urls, problems = site_batch.parse_site_list("ftp://x.test\nhello\nhttps://ok.test")
        self.assertEqual(urls, ["https://ok.test"])
        self.assertEqual(len(problems), 2)

    def test_site_limit(self):
        text = "\n".join(f"https://site{i}.test" for i in range(site_batch.MAX_BATCH_SITES + 3))
        urls, problems = site_batch.parse_site_list(text)
        self.assertEqual(len(urls), site_batch.MAX_BATCH_SITES)
        self.assertEqual(len(problems), 3)
        self.assertEqual(site_batch.parse_site_list(""), ([], []))


class RunBatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)

    def run_batch(self, urls, scrape_fn, **kwargs):
        kwargs.setdefault("gap", 0)
        kwargs.setdefault("formats", ("json",))
        return site_batch.run_batch(urls, self.folder, scrape_fn=scrape_fn, **kwargs)

    def test_one_failing_site_does_not_stop_the_others(self):
        def scrape(url, **kw):
            if "bad" in url:
                raise ScrapeError("The site is blocking automated readers.", "blocked")
            if "boom" in url:
                raise RuntimeError("unexpected")
            return fake_site(url)

        results = self.run_batch(["https://a.test", "https://bad.test", "https://boom.test", "https://c.test"], scrape)
        self.assertEqual([r.status for r in results], ["ok", "failed", "failed", "ok"])
        self.assertIn("blocking", results[1].message)
        self.assertIn("RuntimeError", results[2].message)
        self.assertTrue(all(Path(r.folder).is_dir() for r in results if r.status == "ok"))
        self.assertEqual((results[0].pages, results[0].rows), (1, 3))
        self.assertIn("2 of 4 sites saved, 2 failed", site_batch.describe(results))

    def test_different_sites_run_in_parallel_but_one_site_is_never_hammered(self):
        active, peak = {}, {}
        lock = threading.Lock()
        first_a_active = threading.Event()
        b_started = threading.Event()
        observed_overlap = []

        def scrape(url, **kw):
            host = url.split("/")[2]
            with lock:
                active[host] = active.get(host, 0) + 1
                peak[host] = max(peak.get(host, 0), active[host])

            if host == "a.test" and url.endswith("/1"):
                first_a_active.set()
                if not b_started.wait(5):
                    raise AssertionError("different host never started while a.test was active")
            elif host == "b.test":
                observed_overlap.append(first_a_active.is_set())
                b_started.set()

            with lock:
                active[host] -= 1
            return fake_site(url)

        self.run_batch(
            ["https://a.test/1", "https://a.test/2", "https://b.test/1", "https://c.test/1"],
            scrape, workers=3)
        self.assertEqual(peak["a.test"], 1)  # same host: never concurrent
        self.assertEqual(observed_overlap, [True])  # different hosts: concurrent

    def test_cancel_stops_what_has_not_started(self):
        stop = threading.Event()

        def scrape(url, **kw):
            stop.set()
            return fake_site(url)

        results = self.run_batch(["https://a.test", "https://b.test", "https://c.test"], scrape, workers=1, cancelled=stop.is_set)
        self.assertEqual([r.status for r in results], ["ok", "cancelled", "cancelled"])

    def test_custom_rules_are_passed_to_every_site(self):
        got = []

        def scrape(url, **kw):
            got.append((kw.get("rules"), kw.get("rules_only")))
            return fake_site(url)

        self.run_batch(["https://a.test", "https://b.test"], scrape, rules=["R"], rules_only=True)
        self.assertEqual(got, [(["R"], True)] * 2)

    def test_clean_flag_reaches_the_scraper(self):
        got = []
        self.run_batch(["https://a.test"], lambda url, **kw: got.append(kw.get("clean")) or fake_site(url), clean=True)
        self.run_batch(["https://b.test"], lambda url, **kw: got.append(kw.get("clean")) or fake_site(url))
        self.assertEqual(got, [True, None])

    def test_feed_flag_reaches_the_scraper(self):
        got = []
        self.run_batch(["https://a.test"], lambda url, **kw: got.append(kw.get("use_feeds")) or fake_site(url), use_feeds=True)
        self.assertEqual(got, [True])

    def test_robots_refusal_is_skipped_and_reported(self):
        def scrape(url, **kw):
            raise RobotsDisallowed(url)

        results = self.run_batch(["https://a.test"], scrape)
        self.assertEqual(results[0].status, "skipped")
        self.assertIn("robots.txt", results[0].message)

    def test_empty_page_is_a_failure_with_a_reason(self):
        def scrape(url, **kw):
            return site_scraper.SiteData(url, pages=[site_scraper.PageData(url=url)], notes=["No readable data was found on this page."])

        self.assertEqual(self.run_batch(["https://a.test"], scrape)[0].status, "failed")

    def test_progress_updates_arrive_and_summary_files_are_written(self):
        seen = []

        def scrape(url, **kw):
            kw["progress"]("Reading page 1")
            return fake_site(url)

        results = self.run_batch(["https://a.test", "https://b.test"], scrape, on_update=lambda r: seen.append((r.host, r.status)))
        self.assertIn(("a.test", "running"), seen)
        self.assertIn(("b.test", "ok"), seen)
        files = site_batch.write_summary(results, self.folder)
        self.assertEqual(sorted(f.suffix for f in files), [".csv", ".md", ".xlsx"])
        from openpyxl import load_workbook
        sheet = load_workbook(self.folder / "batch-summary.xlsx")["Sites"]
        self.assertEqual(sheet.max_row, 3)
        self.assertEqual(sheet["B2"].value, "ok")
        self.assertIn("2 of 2 sites saved", (self.folder / "batch-summary.md").read_text(encoding="utf-8"))

    def test_formula_like_error_text_cannot_reach_a_spreadsheet_as_a_formula(self):
        def scrape(url, **kw):
            raise ScrapeError("=HYPERLINK(\"http://evil\")", "failed")

        results = self.run_batch(["https://a.test"], scrape)
        site_batch.write_summary(results, self.folder)
        from openpyxl import load_workbook
        value = load_workbook(self.folder / "batch-summary.xlsx")["Sites"]["H2"].value
        self.assertTrue(value.startswith("'="))


class RealScrapeBatchTests(unittest.TestCase):
    """A real batch against two local sites, through the real scraper and exporter."""

    @classmethod
    def setUpClass(cls):
        import http.server

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path.startswith("/bad"):
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body = PAGE.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        cls.servers = []
        for _ in range(2):
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            cls.servers.append(server)
        cls._patch = mock.patch.object(site_scraper, "_validate_public_url", side_effect=lambda url: url)
        cls._patch.start()

    @classmethod
    def tearDownClass(cls):
        cls._patch.stop()
        for server in cls.servers:
            server.shutdown()
            server.server_close()

    def test_two_sites_one_missing_page(self):
        a, b = (f"http://127.0.0.1:{s.server_address[1]}" for s in self.servers)
        with tempfile.TemporaryDirectory() as tmp:
            base = site_batch.batch_folder(Path(tmp))
            results = site_batch.run_batch([a + "/", b + "/bad"], base, formats=("xlsx", "json"), gap=0)
            self.assertEqual([r.status for r in results], ["ok", "failed"])
            self.assertIn("not found", results[1].message)
            self.assertTrue((Path(results[0].folder) / "127-0-0-1.xlsx").is_file())
            site_batch.write_summary(results, base)
            self.assertTrue((base / "batch-summary.xlsx").is_file())


if __name__ == "__main__":
    unittest.main()
