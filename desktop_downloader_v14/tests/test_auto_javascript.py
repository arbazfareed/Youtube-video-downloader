"""A page that is an empty JavaScript shell is read through the browser automatically (no hidden tick box needed)."""
import http.server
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

SHELL = (b"<html><head><title>App</title><script src=a.js></script><script src=b.js></script><script src=c.js></script>"
         b"</head><body><div id='root'></div></body></html>")
BUILT = ("<html><head><title>Products</title></head><body><table><tr><th>Item</th><th>Price</th></tr>"
         "<tr><td>Pen</td><td>10</td></tr><tr><td>Ink</td><td>30</td></tr><tr><td>Cap</td><td>5</td></tr></table></body></html>")
REAL = ("<html><head><title>Plain</title></head><body><main><p>" + "ordinary words " * 60 + "</p></main></body></html>").encode()


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        path = self.path.partition("?")[0]
        body = b"" if path == "/robots.txt" else (REAL if path == "/plain" else SHELL)
        self.send_response(404 if path == "/robots.txt" else 200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class AutoJavascriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.patches = [mock.patch.object(site_scraper, "_validate_public_url", side_effect=lambda u: u), allow_local_test_servers()]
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
            return BUILT

        for patch in (mock.patch.object(site_scraper, "render_with_browser", fake_browser),
                      mock.patch.object(site_scraper, "find_browser", lambda: "fake-chrome")):
            patch.start()
            self.addCleanup(patch.stop)

    def scrape(self, path, **kw):
        return site_scraper.scrape(self.base + path, follow="none", delay=0, respect_robots=False, **kw)

    def test_an_empty_javascript_page_is_read_through_the_browser_without_asking(self):
        site = self.scrape("/app")
        tables = [d for d in site.datasets if d.kind == "table"]
        self.assertEqual(len(tables), 1)
        self.assertEqual(tables[0].rows, [["Pen", "10"], ["Ink", "30"], ["Cap", "5"]])
        self.assertEqual(self.rendered, [self.base + "/app"])
        self.assertTrue(any("read through your browser automatically" in n for p in site.pages for n in p.notes))
        self.assertFalse(any("Tick" in n for p in site.pages for n in p.notes))

    def test_a_normal_page_never_opens_the_browser(self):
        site = self.scrape("/plain")
        self.assertEqual(self.rendered, [])
        self.assertTrue(site.pages)

    def test_without_a_browser_the_old_advice_is_kept(self):
        with mock.patch.object(site_scraper, "find_browser", lambda: None):
            site = self.scrape("/app")
        self.assertEqual(self.rendered, [])
        self.assertTrue(any("Tick" in n for p in site.pages for n in p.notes))

    def test_the_browser_is_tried_only_once_per_crawl(self):
        with mock.patch.object(site_scraper, "render_with_browser", lambda url, **kw: self.rendered.append(url) or SHELL.decode()):
            self.scrape("/app")
        self.assertEqual(len(self.rendered), 1)


if __name__ == "__main__":
    unittest.main()
