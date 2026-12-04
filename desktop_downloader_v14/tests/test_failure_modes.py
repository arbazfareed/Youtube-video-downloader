"""How the scraper behaves when a website misbehaves: throttling, drops, loops, slow or broken replies."""
import socket
import socketserver
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_scraper
from site_test_support import allow_local_test_servers

PAGE = b"<html><head><title>ok</title></head><body><p>hello</p></body></html>"
_patch = None


def setUpModule():
    global _patch
    _patch = allow_local_test_servers()
    _patch.start()


def tearDownModule():
    _patch.stop()


def reply(status, body=b"", headers=None):
    head = [f"HTTP/1.1 {status}", f"Content-Length: {len(body)}", "Connection: close"]
    head += [f"{k}: {v}" for k, v in (headers or {}).items()]
    return ("\r\n".join(head) + "\r\n\r\n").encode() + body


class Site:
    """A raw-socket server; ``script(path, hit_number, conn)`` writes whatever it likes (or nothing)."""

    def __init__(self, script):
        self.hits = {}
        self.stop = threading.Event()
        site = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                conn = self.request
                conn.settimeout(10)
                data = b""
                try:
                    while b"\r\n\r\n" not in data:
                        chunk = conn.recv(4096)
                        if not chunk:
                            return
                        data += chunk
                    path = data.split(b" ", 2)[1].decode()
                    site.hits[path] = site.hits.get(path, 0) + 1
                    script(path, site.hits[path], conn, site)
                except OSError:
                    pass

        class Server(socketserver.ThreadingTCPServer):
            daemon_threads = True
            allow_reuse_address = True

        self.server = Server(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.stop.set()
        self.server.shutdown()
        self.server.server_close()


class FailureModeCase(unittest.TestCase):
    validate_addresses = False      # local test sites are on loopback; the safe-address check has its own tests

    def setUp(self):
        if not self.validate_addresses:
            patch = mock.patch.object(site_scraper, "_validate_public_url", side_effect=lambda u: u)
            patch.start()
            self.addCleanup(patch.stop)

    def serve(self, script):
        site = Site(script)
        self.addCleanup(site.close)
        return site

    def fetcher(self, **kwargs):
        fetcher = site_scraper.Fetcher(respect_robots=False, **kwargs)
        self.addCleanup(fetcher.close)
        self.waits = []
        fetcher.wait = lambda seconds: self.waits.append(round(seconds, 2))   # do not really sleep
        return fetcher


class ThrottlingTests(FailureModeCase):
    def test_429_with_retry_after_waits_that_long_then_succeeds(self):
        def script(path, n, conn, site):
            conn.sendall(reply("429 Too Many Requests", headers={"Retry-After": "2"}) if n == 1 else reply("200 OK", PAGE, {"Content-Type": "text/html"}))
        site = self.serve(script)
        fetcher = self.fetcher()
        _url, status, _type, text = fetcher.get(site.url + "/a")
        self.assertEqual(status, 200)
        self.assertIn("hello", text)
        self.assertEqual(self.waits, [2.0])
        self.assertEqual(fetcher.throttled, 1)

    def test_retry_after_is_capped_and_accepts_dates(self):
        def make(value):
            response = mock.Mock(headers={"Retry-After": value})
            return site_scraper.Fetcher._retry_after(response, 0.5)
        self.assertEqual(make("9999"), 30.0)
        self.assertEqual(make("-5"), 0.0)
        self.assertEqual(make("Wed, 21 Oct 2015 07:28:00 GMT"), 0.0)       # a date in the past
        self.assertEqual(make("garbage"), 0.5)                             # unreadable: fall back to our own delay
        self.assertEqual(make(""), 0.5)

    def test_503_that_never_recovers_gives_up_after_the_attempt_limit(self):
        site = self.serve(lambda p, n, c, s: c.sendall(reply("503 Service Unavailable", headers={"Retry-After": "1"})))
        fetcher = self.fetcher()
        with self.assertRaises(site_scraper.ScrapeError):
            fetcher.get(site.url + "/a")
        self.assertEqual(site.hits["/a"], site_scraper.MAX_FETCH_ATTEMPTS)

    def test_a_one_off_500_is_retried(self):
        site = self.serve(lambda p, n, c, s: c.sendall(reply("500 Oops") if n == 1 else reply("200 OK", PAGE, {"Content-Type": "text/html"})))
        fetcher = self.fetcher()
        self.assertEqual(fetcher.get(site.url + "/a")[1], 200)
        self.assertEqual(site.hits["/a"], 2)

    def test_404_is_not_retried(self):
        site = self.serve(lambda p, n, c, s: c.sendall(reply("404 Not Found", b"no")))
        fetcher = self.fetcher()
        with self.assertRaises(site_scraper.ScrapeError):
            fetcher.get(site.url + "/a")
        self.assertEqual(site.hits["/a"], 1)


class BrokenConnectionTests(FailureModeCase):
    def test_connection_closed_without_an_answer_is_retried_then_reported(self):
        site = self.serve(lambda p, n, c, s: None)
        fetcher = self.fetcher()
        with self.assertRaises(site_scraper.ScrapeError):
            fetcher.get(site.url + "/a")
        self.assertEqual(site.hits["/a"], site_scraper.MAX_FETCH_ATTEMPTS)

    def test_refused_connection_is_reported_not_hung(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        fetcher = self.fetcher()
        started = time.monotonic()
        with self.assertRaises(site_scraper.ScrapeError):
            fetcher.get(f"http://127.0.0.1:{port}/a")
        self.assertLess(time.monotonic() - started, 20)

    def test_connection_dropped_part_way_through_the_body(self):
        def script(path, n, conn, site):
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: 5000\r\nConnection: close\r\n\r\n<html><body>cut off")
        site = self.serve(script)
        fetcher = self.fetcher()
        with self.assertRaises(site_scraper.ScrapeError):
            fetcher.get(site.url + "/a")

    def test_bad_gzip_is_a_clear_error(self):
        site = self.serve(lambda p, n, c, s: c.sendall(reply("200 OK", b"this is not gzip data", {"Content-Type": "text/html", "Content-Encoding": "gzip"})))
        fetcher = self.fetcher()
        with self.assertRaises(site_scraper.ScrapeError):
            fetcher.get(site.url + "/a")

    def test_unresolvable_host_is_a_network_error_not_a_safety_block(self):
        # Other tests import yt-dlp, which temporarily swaps urllib3's internal address regex for a wrapper; if that
        # wrapper is still in place when this test runs, urllib3 cannot parse any host name.  Use the real regex.
        import urllib3.util.url as url_module
        real_regex = getattr(url_module._PERCENT_RE, "re", url_module._PERCENT_RE)
        patch = mock.patch.object(url_module, "_PERCENT_RE", real_regex)
        patch.start()
        self.addCleanup(patch.stop)
        fetcher = self.fetcher()
        with self.assertRaises(site_scraper.ScrapeError) as caught:
            fetcher.get("http://no-such-host.invalid/")
        self.assertNotIn("private", str(caught.exception).lower())
        self.assertNotIn("blocked", str(caught.exception).lower())


class RedirectAndSlownessTests(FailureModeCase):
    def test_redirect_loop_stops(self):
        def script(path, n, conn, site):
            other = "/b" if path == "/a" else "/a"
            conn.sendall(reply("302 Found", headers={"Location": site.url + other}))
        site = self.serve(script)
        fetcher = self.fetcher()
        with self.assertRaises(site_scraper.ScrapeError):
            fetcher.get(site.url + "/a")
        self.assertLess(sum(site.hits.values()), 200)

    def test_a_server_dripping_bytes_is_cut_off_at_the_page_time_limit(self):
        def script(path, n, conn, site):
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n\r\n<html>")
            while not site.stop.is_set():
                conn.sendall(b"x")
                time.sleep(0.05)
        site = self.serve(script)
        fetcher = self.fetcher()
        started = time.monotonic()
        with mock.patch.object(site_scraper, "MAX_PAGE_SECONDS", 1.0):
            with self.assertRaises(site_scraper.ScrapeError) as caught:
                fetcher.get(site.url + "/a")
        self.assertLess(time.monotonic() - started, 15)
        self.assertIn("too slowly", str(caught.exception))

    def test_robots_txt_dripped_forever_means_do_not_crawl(self):
        def script(path, n, conn, site):
            if path == "/robots.txt":
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nConnection: close\r\n\r\nUser-agent: *\n")
                while not site.stop.is_set():
                    conn.sendall(b"#")
                    time.sleep(0.05)
            else:
                conn.sendall(reply("200 OK", PAGE, {"Content-Type": "text/html"}))
        site = self.serve(script)
        fetcher = site_scraper.Fetcher(respect_robots=True)
        self.addCleanup(fetcher.close)
        started = time.monotonic()
        with mock.patch.object(site_scraper, "MAX_ROBOTS_SECONDS", 1.0):
            allowed = fetcher.allowed(site.url + "/a")
        self.assertFalse(allowed)
        self.assertLess(time.monotonic() - started, 15)

    def test_huge_robots_txt_is_read_only_up_to_the_limit(self):
        import site_robots
        body = b"User-agent: *\nAllow: /\n" + b"# padding\n" * 400000        # about 4 MB
        def script(path, n, conn, site):
            conn.sendall(reply("200 OK", body, {"Content-Type": "text/plain"}) if path == "/robots.txt"
                         else reply("200 OK", PAGE, {"Content-Type": "text/html"}))
        site = self.serve(script)
        fetcher = site_scraper.Fetcher(respect_robots=True)
        self.addCleanup(fetcher.close)
        self.assertTrue(fetcher.allowed(site.url + "/a"))
        self.assertLessEqual(len(body), 10 * site_robots.MAX_BYTES)


if __name__ == "__main__":
    unittest.main()
