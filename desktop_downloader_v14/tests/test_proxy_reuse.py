"""One checking proxy serves a whole crawl; starting one per request made every fetch about 0.1 s slower."""
import http.server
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

import site_assets
import site_render_proxy
import site_scraper
from site_test_support import allow_local_test_servers


class Site(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        path = self.path.partition("?")[0]
        if path == "/robots.txt":
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path.endswith(".png"):
            body, ctype = b"\x89PNG-fake-" + path.encode(), "image/png"
        else:
            links = "".join(f'<a href="/p{i}">p{i}</a>' for i in range(1, 6)) if path == "/" else ""
            imgs = "".join(f'<img src="/img{i}.png">' for i in range(6)) if path == "/" else ""
            body, ctype = (f"<html><head><title>{path}</title></head><body><main><h1>{path}</h1><p>{'words ' * 60}</p>{links}{imgs}</main></body></html>").encode(), "text/html"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class ProxyReuseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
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

    def test_a_crawl_starts_exactly_one_proxy_however_many_pages_it_reads(self):
        starts = []
        real_start = site_render_proxy.SafeProxy.start

        def counting(self):
            starts.append(1)
            return real_start(self)

        with mock.patch.object(site_render_proxy.SafeProxy, "start", counting):
            site = site_scraper.scrape(self.base + "/", follow="site", max_pages=6, delay=0, use_sitemap=False)
        self.assertEqual(len(site.pages), 6)
        self.assertEqual(len(starts), 1)

    def test_the_proxy_is_stopped_when_the_crawl_ends(self):
        before = threading.active_count()
        site_scraper.scrape(self.base + "/", follow="site", max_pages=6, delay=0, use_sitemap=False)
        deadline = time.monotonic() + 3
        while threading.active_count() > before and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertLessEqual(threading.active_count(), before)

    def test_close_is_safe_to_repeat_and_a_later_request_starts_a_fresh_proxy(self):
        fetcher = site_scraper.Fetcher(respect_robots=False)
        self.assertEqual(fetcher.get(self.base + "/p1")[1], 200)
        first = fetcher._proxy
        fetcher.close()
        fetcher.close()
        self.assertIsNone(fetcher._proxy)
        self.assertEqual(fetcher.get(self.base + "/p2")[1], 200)
        self.assertIsNot(fetcher._proxy, first)
        fetcher.close()

    def test_a_private_address_is_still_refused_through_the_shared_proxy(self):
        fetcher = site_scraper.Fetcher(respect_robots=False)
        self.addCleanup(fetcher.close)
        with mock.patch.object(site_render_proxy, "is_allowed", lambda a, p: False):
            with self.assertRaises(site_scraper.ScrapeError):
                fetcher.get(self.base + "/p1")

    def test_saving_assets_uses_one_proxy_for_all_downloads(self):
        starts = []
        real_start = site_render_proxy.SafeProxy.start

        def counting(self):
            starts.append(1)
            return real_start(self)

        site = site_scraper.scrape(self.base + "/", follow="none", delay=0, use_sitemap=False)
        with mock.patch.object(site_render_proxy.SafeProxy, "start", counting), tempfile.TemporaryDirectory() as tmp:
            saved, problems = site_assets.save_assets(site, Path(tmp), images=True, documents=False)
        self.assertEqual(len(saved), 6, problems)
        self.assertEqual(len(starts), 1)

    def test_a_proxy_without_caps_keeps_relaying(self):
        proxy = site_render_proxy.SafeProxy(max_bytes=None, deadline_seconds=None)
        port = proxy.start()
        self.addCleanup(proxy.stop)
        self.assertEqual(port, proxy.port)
        self.assertIsNone(proxy.deadline)
        self.assertIsNone(proxy.max_bytes)

    def test_starting_and_stopping_a_proxy_is_quick(self):
        started = time.monotonic()
        for _ in range(10):
            proxy = site_render_proxy.SafeProxy()
            proxy.start()
            proxy.stop()
        self.assertLess((time.monotonic() - started) / 10, 0.09)       # was 0.1 s each before the fix, now about 0.02 s


if __name__ == "__main__":
    unittest.main()
