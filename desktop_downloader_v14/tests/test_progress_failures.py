"""Progress, pause/stop, failed-page records and the one automatic retry."""
import http.server
import json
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

import site_export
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



class Handler(http.server.BaseHTTPRequestHandler):
    hits: dict = {}
    flaky_ok_on = 2          # /flaky fails until this many tries

    def log_message(self, *a):
        pass

    def send(self, code, body=b"", ctype="text/html"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.partition("?")[0]
        Handler.hits[path] = Handler.hits.get(path, 0) + 1
        if path == "/robots.txt":
            return self.send(404)
        if path == "/gone":
            return self.send(404)
        if path == "/broken":
            return self.send(500, b"boom")
        if path == "/flaky" and Handler.hits[path] < Handler.flaky_ok_on:
            return self.send(500, b"boom")
        if path == "/":
            links = "".join(f'<a href="{p}">{p}</a>' for p in ("/a", "/b", "/flaky", "/broken", "/gone"))
        else:
            links = ""
        self.send(200, f"<html><head><title>{path}</title></head><body><main><h1>Page {path}</h1><p>{'words ' * 60}</p>{links}</main></body></html>".encode())


class ProgressFailureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.patch = mock.patch.object(site_scraper, "_validate_public_url", side_effect=lambda u: u)
        cls.patch.start()

    @classmethod
    def tearDownClass(cls):
        cls.patch.stop()
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        Handler.hits = {}
        Handler.flaky_ok_on = 2

    def crawl(self, **kw):
        fetcher = site_scraper.Fetcher()
        fetcher.wait = lambda s: None
        return site_scraper.scrape(self.base + "/", follow="site", max_pages=20, fetcher=fetcher, delay=0,
                                   use_sitemap=False, **kw)

    def test_failed_pages_are_listed_with_reasons(self):
        site = self.crawl()
        failed = {f["url"].replace(self.base, ""): f["reason"] for f in site.failures}
        self.assertEqual(failed, {"/broken": "http", "/gone": "gone"})
        self.assertIn("2 pages could not be read", site.summary())

    def test_a_passing_error_is_tried_again_and_recovered(self):
        site = self.crawl()
        urls = [p.final_url.replace(self.base, "") for p in site.pages]
        self.assertIn("/flaky", urls)
        self.assertNotIn("/flaky", [f["url"].replace(self.base, "") for f in site.failures])
        self.assertEqual(Handler.hits["/flaky"], 2)
        self.assertGreaterEqual(Handler.hits["/broken"], 4)   # the normal tries, then a whole second round, then reported
        self.assertEqual(Handler.hits["/gone"], 1)             # a missing page is not retried

    def test_live_counts_are_published(self):
        stats = {}
        self.crawl(stats=stats)
        self.assertEqual(stats["failed"], 2)
        self.assertEqual(stats["waiting"], 0)
        self.assertEqual(stats["read"], 4)                    # start page, /a, /b, /flaky

    def test_pause_holds_the_crawl_until_resumed(self):
        gate = {"paused": True}
        done = []

        def run():
            done.append(self.crawl(paused=lambda: gate["paused"]))

        worker = threading.Thread(target=run)
        worker.start()
        time.sleep(0.8)
        self.assertEqual(done, [])                             # still waiting
        gate["paused"] = False
        worker.join(10)
        self.assertEqual(len(done), 1)
        self.assertEqual(len(done[0].pages), 4)

    def test_stop_while_paused_still_ends_the_crawl(self):
        flags = {"paused": True, "stop": False}
        result = []
        worker = threading.Thread(target=lambda: result.append(
            self.crawl(paused=lambda: flags["paused"], cancelled=lambda: flags["stop"])))
        worker.start()
        time.sleep(0.5)
        flags["stop"] = True
        worker.join(10)
        self.assertFalse(worker.is_alive())

    def test_failures_appear_in_every_export_and_survive_a_resume(self):
        site = self.crawl()
        data = site_export.site_to_dict(site)
        self.assertEqual(len(data["failed_pages"]), 2)
        with tempfile.TemporaryDirectory() as tmp:
            folder, files = site_export.export_site(site, Path(tmp), ["xlsx", "csv", "md", "json"])
            names = [f.name for f in files] + [p.name for p in folder.rglob("*")]
            self.assertIn("failed-pages.csv", names)
            self.assertIn("Pages that could not be read", next(folder.glob("*.md")).read_text(encoding="utf-8"))
            from openpyxl import load_workbook
            self.assertIn("Failed pages", load_workbook(next(folder.glob("*.xlsx"))).sheetnames)
            ck = Path(tmp) / "x.ckpt"
            payload = site_scraper._checkpoint_payload(site, __import__("collections").deque(), set(), {})
            self.assertEqual(len(payload["failures"]), 2)
            json.dumps(payload)

    def test_the_first_page_failing_still_raises_a_clear_error(self):
        with self.assertRaises(site_scraper.ScrapeError):
            site_scraper.scrape(self.base + "/broken", fetcher=site_scraper.Fetcher(), delay=0, use_sitemap=False)


if __name__ == "__main__":
    unittest.main()
