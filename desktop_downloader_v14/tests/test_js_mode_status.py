"""JavaScript mode must report the page's real status and final address, like normal mode does."""
import http.server
import json
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_scraper
from site_test_support import allow_local_test_servers

HTML = "<html><head><title>{t}</title></head><body><main><h1>{t}</h1><p>{w}</p></main></body></html>"


class Site(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, body=b"", ctype="text/html", headers=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.partition("?")[0]
        if path == "/robots.txt":
            return self.reply(404)
        if path == "/missing":
            return self.reply(404, b"<html><body>nothing here</body></html>")
        if path == "/forbidden":
            return self.reply(403, b"<html><body>Access denied</body></html>")
        if path == "/old":
            return self.reply(302, headers={"Location": "/new"})
        if path == "/data.json":
            return self.reply(200, json.dumps([{"a": i, "b": f"x{i}"} for i in range(5)]).encode(), "application/json")
        title = path.strip("/") or "home"
        self.reply(200, HTML.format(t=title, w="word " * 80).encode())


class JsModeStatusTests(unittest.TestCase):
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

    def setUp(self):
        self.rendered = []

        def fake_browser(url, **kw):
            self.rendered.append(url)
            return "<html><head><title>Rendered</title></head><body><main><h1>Rendered</h1><p>" + "built by script " * 20 + "</p></main></body></html>"

        patch = mock.patch.object(site_scraper, "render_with_browser", fake_browser)
        patch.start()
        self.addCleanup(patch.stop)

    def get(self, path):
        fetcher = site_scraper.Fetcher(respect_robots=False, render=True)
        self.addCleanup(fetcher.close)
        return fetcher.get(self.base + path)

    def test_a_missing_page_is_an_error_not_a_good_page(self):
        with self.assertRaises(site_scraper.ScrapeError) as caught:
            self.get("/missing")
        self.assertEqual(caught.exception.reason, "gone")
        self.assertEqual(self.rendered, [])                       # the browser never opened it

    def test_a_blocked_page_is_reported_as_blocked(self):
        with self.assertRaises(site_scraper.ScrapeError) as caught:
            self.get("/forbidden")
        self.assertEqual(caught.exception.reason, "blocked")
        self.assertEqual(self.rendered, [])

    def test_the_address_after_a_redirect_is_what_gets_rendered_and_recorded(self):
        final_url, status, content_type, text = self.get("/old")
        self.assertEqual(final_url, self.base + "/new")
        self.assertEqual(self.rendered, [self.base + "/new"])
        self.assertEqual((status, content_type), (200, "text/html"))
        self.assertIn("built by script", text)

    def test_json_is_read_directly_and_never_opened_in_the_browser(self):
        final_url, status, content_type, text = self.get("/data.json")
        self.assertEqual(content_type, "application/json")
        self.assertEqual(len(json.loads(text)), 5)
        self.assertEqual(self.rendered, [])

    def test_a_normal_page_is_rendered_once_and_normal_mode_does_not_use_the_browser(self):
        self.get("/shop")
        self.assertEqual(self.rendered, [self.base + "/shop"])
        self.rendered.clear()
        plain = site_scraper.Fetcher(respect_robots=False)
        self.addCleanup(plain.close)
        plain.get(self.base + "/shop")
        self.assertEqual(self.rendered, [])

    def test_a_whole_crawl_records_the_real_final_address_and_lists_missing_pages(self):
        site = site_scraper.scrape(self.base + "/old", render_js=True, delay=0, use_sitemap=False,
                                   fetcher=site_scraper.Fetcher(respect_robots=False, render=True))
        self.assertEqual(site.pages[0].final_url, self.base + "/new")
        with self.assertRaises(site_scraper.ScrapeError) as caught:
            site_scraper.scrape(self.base + "/missing", render_js=True, delay=0, use_sitemap=False,
                                fetcher=site_scraper.Fetcher(respect_robots=False, render=True))
        self.assertEqual(caught.exception.reason, "gone")


if __name__ == "__main__":
    unittest.main()
