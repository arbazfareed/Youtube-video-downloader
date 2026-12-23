"""Polite large crawls: robots Crawl-delay, back-off, scaled budgets, cheap checkpoints."""
import http.server
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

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


COUNT = 25
STATE = {"robots": "", "throttle_first": False, "hits": {}}


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/robots.txt":
            body = STATE["robots"].encode()
            self.send_response(200 if body else 404)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        n = int(self.path.strip("/").split("/")[-1] or 0) if self.path.strip("/").isdigit() else 0
        STATE["hits"][self.path] = STATE["hits"].get(self.path, 0) + 1
        if STATE["throttle_first"] and n == 1 and STATE["hits"][self.path] == 1:
            self.send_response(429)
            self.send_header("Retry-After", "0")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        nxt = f'<a href="/{n + 1}">next page</a>' if n < COUNT else ""
        body = f"<html><head><title>P{n}</title></head><body><main><h1>Page {n}</h1><p>Some text {n}</p>{nxt}</main></body></html>".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class CrawlEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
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
        STATE.update(robots="", throttle_first=False, hits={})

    def crawl(self, pages=4, delay=0.1, **kw):
        pauses = []
        fetcher = site_scraper.Fetcher(respect_robots=kw.pop("respect_robots", True))
        fetcher.wait = lambda seconds: pauses.append(round(seconds, 2))
        site = site_scraper.scrape(self.base + "/1", follow="site", max_pages=pages, delay=delay,
                                   fetcher=fetcher, use_sitemap=False, **kw)
        return site, pauses

    def test_robots_crawl_delay_is_obeyed_and_explained(self):
        STATE["robots"] = "User-agent: *\nCrawl-delay: 4\n"
        site, pauses = self.crawl()
        self.assertEqual(len(site.pages), 4)
        self.assertTrue(pauses and all(p >= 4 for p in pauses), pauses)
        self.assertTrue(any("Slowed down" in n for n in site.notes))

    def test_crawl_delay_is_ignored_only_when_robots_is_switched_off(self):
        STATE["robots"] = "User-agent: *\nCrawl-delay: 4\n"
        _site, pauses = self.crawl(respect_robots=False)
        self.assertTrue(all(p < 1 for p in pauses), pauses)

    def test_absurd_crawl_delay_is_capped(self):
        STATE["robots"] = "User-agent: *\nCrawl-delay: 99999\n"
        _site, pauses = self.crawl(pages=2)
        self.assertLessEqual(max(pauses), site_scraper.MAX_ROBOTS_CRAWL_DELAY)

    def test_backs_off_after_the_site_says_slow_down(self):
        STATE["throttle_first"] = True
        site, pauses = self.crawl(pages=4)
        self.assertEqual(len(site.pages), 4)                     # the retry worked
        self.assertTrue(any(p >= 1.1 for p in pauses), pauses)   # base 0.1 + 1 s per throttle
        self.assertTrue(any("Slowed down" in n for n in site.notes))

    def test_normal_site_keeps_the_normal_delay(self):
        with mock.patch.object(site_scraper.random, "uniform", return_value=0.0):
            site, pauses = self.crawl()
        self.assertTrue(all(abs(p - 0.1) < 0.01 for p in pauses), pauses)
        self.assertFalse(any("Slowed down" in n for n in site.notes))

    def test_big_crawls_get_a_bigger_time_budget_and_page_limit(self):
        self.assertGreaterEqual(site_scraper.MAX_SITE_PAGES, 1000)
        self.assertGreater(site_scraper.MAX_SITE_PAGES * site_scraper.CRAWL_SECONDS_PER_PAGE, site_scraper.MAX_CRAWL_SECONDS)

    def test_checkpoint_is_not_rewritten_after_every_page_but_resume_still_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "cp.json")
            writes = []
            real = site_scraper._write_checkpoint
            with mock.patch.object(site_scraper, "_write_checkpoint", side_effect=lambda *a: (writes.append(len(a[1].pages)), real(*a))[1]):
                stop = {"at": 14}
                fetcher = site_scraper.Fetcher()
                fetcher.wait = lambda s: None
                site = site_scraper.scrape(
                    self.base + "/1", follow="site", max_pages=20, delay=0, fetcher=fetcher, use_sitemap=False,
                    checkpoint_path=path, cancelled=lambda: len(writes) > 0 and fetcher.bytes_read > 0 and len(STATE["hits"]) >= stop["at"])
            self.assertTrue(10 <= len(site.pages) < 20, len(site.pages))   # really stopped part-way
            self.assertLess(len(writes), 8, writes)               # 14 pages, not 14 writes
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            self.assertTrue(data)                                  # cancelled run left a checkpoint
            resumed = site_scraper.scrape(
                self.base + "/1", follow="site", max_pages=20, delay=0, use_sitemap=False, checkpoint_path=path,
                fetcher=_quick())
            urls = [p.final_url or p.url for p in resumed.pages]
            self.assertEqual(len(urls), len(set(urls)))            # nothing read twice
            self.assertEqual(len(urls), 20)
            self.assertTrue(all(c <= 2 for c in STATE['hits'].values()), STATE['hits'])   # re-read at most the un-checkpointed tail


def _quick():
    fetcher = site_scraper.Fetcher()
    fetcher.wait = lambda s: None
    return fetcher


if __name__ == "__main__":
    unittest.main()
