"""The real download engine against awkward links (served from localhost)."""
import gzip
import http.server
import tempfile
import threading
import time
import unittest
from pathlib import Path

import download_engine

VIDEO = (b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + bytes(range(256)) * 400)
PAGES = {
    "/page": b'<html><head><title>t</title></head><body><video src="/v.mp4"></video></body></html>',
    "/ld": b'<script type="application/ld+json">{"@type":"VideoObject","contentUrl":"/v.mp4"}</script>',
    "/frame": b'<iframe src="/page"></iframe>',
    "/empty": b"<html><body>nothing here</body></html>",
}


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def reply(self, code, body, ctype, extra=()):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for key, value in extra:
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    do_HEAD = do_GET = lambda self: self.route()

    def route(self):
        path = self.path.split("?")[0]
        if path in PAGES:
            return self.reply(200, PAGES[path], "text/html")
        if path in ("/v.mp4", "/getvideo.php"):
            return self.reply(200, VIDEO, "video/mp4")
        if path == "/loop":
            return self.reply(302, b"", "text/plain", (("Location", "/loop"),))
        if path == "/gzip.mp4":
            return self.reply(200, gzip.compress(VIDEO), "video/mp4", (("Content-Encoding", "gzip"),))
        self.reply(404, b"no", "text/plain")


class HardLinkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def fetch(self, path, source="auto"):
        with tempfile.TemporaryDirectory() as folder:
            result = download_engine.download_url(
                self.base + path, Path(folder), source, "video", "best", "single video",
                threading.Event(), lambda *a: None,
                retry_policy=download_engine.RetryPolicy(attempts=2, base_delay=0, max_delay=0))
            saved = Path(result)
            self.assertTrue(saved.is_file(), result)
            return saved.read_bytes()

    def test_redirect_loop_fails_at_once_not_after_ten_retries(self):
        started = time.time()
        with self.assertRaises(RuntimeError) as raised:
            self.fetch("/loop", "direct file")
        self.assertIn("loop", str(raised.exception))
        self.assertLess(time.time() - started, 5)

    def test_video_served_from_a_php_address(self):
        self.assertEqual(self.fetch("/getvideo.php"), VIDEO)

    def test_server_that_compresses_the_video_anyway(self):
        self.assertEqual(self.fetch("/gzip.mp4"), VIDEO)

    def test_video_tag_json_ld_and_iframe_pages(self):
        for path in ("/page", "/ld", "/frame"):
            self.assertEqual(self.fetch(path), VIDEO, path)

    def test_page_without_video_says_so(self):
        with self.assertRaises(RuntimeError) as raised:
            self.fetch("/empty")
        self.assertIn("No video was found", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
