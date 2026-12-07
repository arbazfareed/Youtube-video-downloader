"""JavaScript (browser) mode: the safe-network proxy and a real headless browser."""
import http.server
import json
import socket
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_render_proxy
import site_scraper


def talk(port, payload: bytes, read_timeout=5.0) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=read_timeout) as sock:
        sock.sendall(payload)
        sock.settimeout(read_timeout)
        data = b""
        try:
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                data += chunk
        except socket.timeout:
            pass
        return data


class ProxyRuleTests(unittest.TestCase):
    def setUp(self):
        self.proxy = site_render_proxy.SafeProxy(deadline_seconds=20)
        self.port = self.proxy.start()
        self.addCleanup(self.proxy.stop)

    def test_private_and_special_addresses_are_never_allowed(self):
        for address in ("127.0.0.1", "10.1.2.3", "192.168.0.9", "172.16.5.5", "169.254.169.254", "0.0.0.0", "::1",
                        "fe80::1", "fc00::1", "::ffff:127.0.0.1", "::ffff:10.0.0.1", "100.64.0.1", "224.0.0.1"):
            self.assertFalse(site_render_proxy.is_allowed(address, 80), address)
        for address in ("8.8.8.8", "93.184.216.34", "2606:4700:4700::1111"):
            self.assertTrue(site_render_proxy.is_allowed(address, 443), address)
        self.assertFalse(site_render_proxy.is_allowed("not-an-ip", 80))

    def test_connect_to_a_private_address_is_refused_and_recorded(self):
        for target in (b"127.0.0.1:9", b"169.254.169.254:80", b"[::1]:80", b"10.0.0.1:443", b"localhost:80"):
            reply = talk(self.port, b"CONNECT " + target + b" HTTP/1.1\r\nHost: x\r\n\r\n")
            self.assertIn(b"403", reply.split(b"\r\n")[0], target)
        self.assertEqual(len(self.proxy.blocked), 5)

    def test_plain_http_to_a_private_address_is_refused(self):
        reply = talk(self.port, b"GET http://192.168.1.1/admin HTTP/1.1\r\nHost: 192.168.1.1\r\n\r\n")
        self.assertIn(b"403", reply.split(b"\r\n")[0])

    def test_a_name_that_changes_its_answer_cannot_reach_the_private_network(self):
        rebinding = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 80))]
        mixed = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80)),
                 (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 80))]
        real = socket.getaddrinfo
        for answer in (rebinding, mixed):
            def lookup(host, *args, _answer=answer, **kwargs):
                return _answer if host == "rebind.test" else real(host, *args, **kwargs)     # only the fake name is faked

            with mock.patch("site_render_proxy.socket.getaddrinfo", side_effect=lookup):
                reply = talk(self.port, b"CONNECT rebind.test:80 HTTP/1.1\r\nHost: x\r\n\r\n")
            self.assertIn(b"403", reply.split(b"\r\n")[0])

    def test_the_checked_address_is_the_one_connected_to(self):
        class Echo(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                body = b"hello " + self.path.encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Echo)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        with mock.patch.object(site_render_proxy, "is_allowed", lambda a, p: a == "127.0.0.1" and p == port):
            reply = talk(self.port, f"GET http://127.0.0.1:{port}/x?y=1 HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                                    "Proxy-Connection: keep-alive\r\n\r\n".encode())
            self.assertIn(b"hello /x?y=1", reply)
            tunnel = talk(self.port, f"CONNECT 127.0.0.1:{port} HTTP/1.1\r\nHost: x\r\n\r\n".encode(), read_timeout=1.0)
            self.assertIn(b"200 Connection Established", tunnel)
        self.assertEqual(self.proxy.blocked, [])

    def test_allowed_public_destination_connection_failure_returns_502_not_403(self):
        record = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))
        upstream = mock.Mock()
        upstream.connect.side_effect = ConnectionRefusedError("connection refused")
        with mock.patch.object(site_render_proxy.socket, "getaddrinfo", return_value=[record]), \
             mock.patch.object(site_render_proxy, "is_allowed", return_value=True), \
             mock.patch.object(site_render_proxy.socket, "socket", return_value=upstream):
            with self.assertRaises(site_render_proxy._UpstreamConnectError):
                self.proxy._connect("public.example", 80)
        upstream.close.assert_called_once()

    def test_upstream_connection_failure_is_not_recorded_as_a_security_block(self):
        with mock.patch.object(self.proxy, "_connect",
                               side_effect=site_render_proxy._UpstreamConnectError("connection refused")):
            reply = talk(self.port, b"GET http://public.example/ HTTP/1.1\r\nHost: public.example\r\n\r\n")
        self.assertIn(b"502 Bad Gateway", reply.split(b"\r\n")[0])
        self.assertEqual(self.proxy.blocked, [])

    def test_garbage_and_https_without_connect_are_rejected_without_crashing(self):
        for payload in (b"\x00\x01garbage\r\n\r\n", b"GET https://example.com/ HTTP/1.1\r\n\r\n", b"CONNECT nonsense HTTP/1.1\r\n\r\n"):
            talk(self.port, payload, read_timeout=1.0)
        reply = talk(self.port, b"CONNECT 127.0.0.1:9 HTTP/1.1\r\n\r\n")
        self.assertIn(b"403", reply)                    # still alive and still refusing


APP = """<html><head><title>Shop</title></head><body><h1>Shop</h1><div id="out">loading…</div><script>
fetch('/api/items').then(r => r.json()).then(items => {
  let t = '<table><tr><th>Item</th><th>Price</th></tr>';
  items.forEach(i => { t += '<tr><td>' + i.n + '</td><td>' + i.p + '</td></tr>'; });
  document.getElementById('out').innerHTML = t + '</table>';
});
</script></body></html>"""


class MainSite(http.server.BaseHTTPRequestHandler):
    secret_port = 0

    def log_message(self, *a):
        pass

    def reply(self, body, ctype="text/html"):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.partition("?")[0]
        if path == "/robots.txt":
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path == "/api/items":
            return self.reply(json.dumps([{"n": f"Item {i}", "p": f"${i}.50"} for i in range(1, 6)]), "application/json")
        if path == "/app":
            return self.reply(APP)
        if path == "/evil":
            secret = f"http://127.0.0.1:{MainSite.secret_port}"
            return self.reply(APP.replace("</script>", f"""
fetch('{secret}/secret').catch(() => {{}});
new Image().src = '{secret}/pixel';
var f = document.createElement('iframe'); f.src = '{secret}/frame'; document.body.appendChild(f);
var s = document.createElement('script'); s.src = '{secret}/evil.js'; document.head.appendChild(s);
</script>"""))
        self.reply("<html><body><h1>plain</h1></body></html>")


class SecretSite(http.server.BaseHTTPRequestHandler):
    hits: list = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        SecretSite.hits.append(self.path)
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", "6")
        self.end_headers()
        self.wfile.write(b"secret")


@unittest.skipUnless(site_scraper.find_browser(), "no Edge/Chrome on this computer")
class BrowserModeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.main = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MainSite)
        cls.secret = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SecretSite)
        for server in (cls.main, cls.secret):
            threading.Thread(target=server.serve_forever, daemon=True).start()
        cls.main_port = cls.main.server_address[1]
        MainSite.secret_port = cls.secret.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.main_port}"
        cls.patches = [
            mock.patch.object(site_scraper, "_validate_public_url", side_effect=lambda u: u),
            # the test site lives on this computer: allow that one port, and nothing else, through the proxy
            mock.patch.object(site_render_proxy, "is_allowed", lambda a, p: a == "127.0.0.1" and p == cls.main_port),
        ]
        for patch in cls.patches:
            patch.start()

    @classmethod
    def tearDownClass(cls):
        for patch in cls.patches:
            patch.stop()
        for server in (cls.main, cls.secret):
            server.shutdown()
            server.server_close()

    def setUp(self):
        SecretSite.hits = []

    def scrape(self, path, **kw):
        fetcher = site_scraper.Fetcher(render=True)
        fetcher.wait = lambda s: None
        return site_scraper.scrape(self.base + path, fetcher=fetcher, delay=0, use_sitemap=False, render_js=True, **kw)

    def test_content_built_by_javascript_is_read(self):
        plain = site_scraper.scrape(self.base + "/app")
        self.assertFalse([d for d in plain.datasets if d.kind == "table" and len(d.rows) >= 5])
        site = self.scrape("/app")
        table = next(d for d in site.datasets if d.kind == "table")
        self.assertEqual(table.headers, ["Item", "Price"])
        self.assertEqual(len(table.rows), 5)
        self.assertEqual(table.rows[0], ["Item 1", "$1.50"])

    def test_a_page_cannot_make_the_browser_touch_the_private_network(self):
        site = self.scrape("/evil")
        self.assertEqual(len(next(d for d in site.datasets if d.kind == "table").rows), 5)    # the page still works
        self.assertEqual(SecretSite.hits, [], "the private service was reached!")
        self.assertTrue(any("refused" in n and "private" in n for n in site.notes), site.notes)

    def test_cancelling_stops_the_browser_quickly(self):
        started = time.monotonic()
        with self.assertRaises(site_scraper.ScrapeError) as caught:
            site_scraper.render_with_browser(self.base + "/app", cancelled=lambda: True)
        self.assertEqual(caught.exception.reason, "cancelled")
        self.assertLess(time.monotonic() - started, 10)

    def test_robots_txt_is_still_respected_in_browser_mode(self):
        class Blocking(MainSite):
            def do_GET(self):
                if self.path.startswith("/robots.txt"):
                    return self.reply("User-agent: *\nDisallow: /\n", "text/plain")
                MainSite.do_GET(self)

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Blocking)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        with mock.patch.object(site_render_proxy, "is_allowed", lambda a, p: a == "127.0.0.1" and p == port):
            with self.assertRaises(site_scraper.RobotsDisallowed):
                fetcher = site_scraper.Fetcher(render=True)
                site_scraper.scrape(f"http://127.0.0.1:{port}/app", fetcher=fetcher, delay=0, render_js=True)


class NoBrowserTests(unittest.TestCase):
    def test_pre_cancelled_browser_request_stops_before_browser_discovery(self):
        with mock.patch("site_scraper.find_browser", side_effect=AssertionError("browser discovery should not run")):
            with self.assertRaises(site_scraper.ScrapeError) as ctx:
                site_scraper.render_with_browser("https://example.com/", cancelled=lambda: True)
        self.assertEqual(ctx.exception.reason, "cancelled")

    def test_missing_browser_is_explained(self):
        with mock.patch("site_scraper.find_browser", return_value=None):
            with self.assertRaises(site_scraper.ScrapeError) as ctx:
                site_scraper.render_with_browser("http://x.test/")
        self.assertEqual(ctx.exception.reason, "no_browser")

    def test_private_start_address_is_refused_before_any_browser_starts(self):
        with mock.patch("site_scraper.find_browser", return_value="/bin/true"):
            with self.assertRaises(site_scraper.ScrapeError) as ctx:
                site_scraper.render_with_browser("http://127.0.0.1/")
        self.assertEqual(ctx.exception.reason, "unsafe_url")


if __name__ == "__main__":
    unittest.main()
