"""The total-download allowance of a crawl must grow with the page limit and stop cleanly."""
import http.server
import re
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

PAGES = 10
PADDING = "<!-- " + "x" * 300_000 + " -->"           # every page is about 300 KB of HTML, like a real one


class Chain(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        m = re.fullmatch(r"/p(\d+)", self.path.partition("?")[0])
        i = int(m.group(1)) if m else 0
        if self.path.startswith("/robots") or (self.path != "/" and not m) or i >= PAGES:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = (f"<html><head><title>P{i}</title></head><body><main><h1>Page {i}</h1><p>{'words ' * 60}</p>"
                f'{f"<a href=/p{i + 1}>next</a>" if i + 1 < PAGES else ""}</main>{PADDING}</body></html>').encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class CrawlLimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Chain)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}/"
        cls.patches = [mock.patch.object(site_scraper, "_validate_public_url", side_effect=lambda u: u),
                       allow_local_test_servers()]
        for patch in cls.patches:
            patch.start()

    @classmethod
    def tearDownClass(cls):
        for patch in cls.patches:
            patch.stop()
        cls.server.shutdown()
        cls.server.server_close()

    def crawl(self, **kw):
        fetcher = site_scraper.Fetcher()
        fetcher.wait = lambda s: None
        return site_scraper.scrape(self.base, follow="site", max_pages=PAGES, fetcher=fetcher, delay=0,
                                   use_sitemap=False, **kw)

    def test_allowance_never_drops_below_the_minimum_and_grows_with_the_page_limit(self):
        mb = 1024 * 1024
        self.assertEqual(site_scraper.crawl_byte_limit(10), 200 * mb)
        self.assertEqual(site_scraper.crawl_byte_limit(100), 200 * mb)
        self.assertEqual(site_scraper.crawl_byte_limit(5000), 5000 * 2 * mb)
        self.assertGreater(site_scraper.crawl_byte_limit(10000), site_scraper.crawl_byte_limit(5000))

    def test_a_big_job_of_realistic_pages_is_not_cut_short(self):
        # 10 pages of 300 KB = 3 MB, far above the 1 MB minimum, but inside 10 pages x 400 KB
        with mock.patch.object(site_scraper, "MAX_CRAWL_BYTES", 1_000_000), \
                mock.patch.object(site_scraper, "CRAWL_BYTES_PER_PAGE", 400_000):
            site = self.crawl()
        self.assertEqual(len(site.pages), PAGES)
        self.assertEqual(site.failures, [])
        self.assertFalse([n for n in site.notes if "download limit" in n])

    def test_reaching_the_allowance_stops_once_with_a_clear_note_and_no_failure_per_page(self):
        with mock.patch.object(site_scraper, "MAX_CRAWL_BYTES", 1_000_000), \
                mock.patch.object(site_scraper, "CRAWL_BYTES_PER_PAGE", 100_000):
            site = self.crawl()
        self.assertTrue(0 < len(site.pages) < PAGES)
        self.assertEqual(site.failures, [])                       # the remaining pages are waiting, not failed
        stops = [n for n in site.notes if "total download limit" in n]
        self.assertEqual(len(stops), 1)
        self.assertIn("Run it again", stops[0])
        self.assertEqual(len(site.notes), 1)

    def test_a_stopped_job_carries_on_where_it_stopped_with_nothing_lost_or_repeated(self):
        with tempfile.TemporaryDirectory() as tmp:
            checkpoint = str(Path(tmp) / "job.json")
            with mock.patch.object(site_scraper, "MAX_CRAWL_BYTES", 1_000_000), \
                    mock.patch.object(site_scraper, "CRAWL_BYTES_PER_PAGE", 100_000):
                first = self.crawl(checkpoint_path=checkpoint)
            self.assertLess(len(first.pages), PAGES)
            self.assertTrue(Path(checkpoint).exists())
            second = self.crawl(checkpoint_path=checkpoint)       # a new run has a fresh allowance
            urls = [p.final_url for p in second.pages]
            self.assertEqual(len(urls), PAGES)
            self.assertEqual(len(set(urls)), PAGES)
            self.assertFalse(Path(checkpoint).exists())

    def test_first_page_too_big_for_the_allowance_still_reports_an_error(self):
        with mock.patch.object(site_scraper, "MAX_CRAWL_BYTES", 1000), \
                mock.patch.object(site_scraper, "CRAWL_BYTES_PER_PAGE", 1):
            with self.assertRaises(site_scraper.ScrapeError) as caught:
                self.crawl()
        self.assertEqual(caught.exception.reason, "crawl_budget")


if __name__ == "__main__":
    unittest.main()
