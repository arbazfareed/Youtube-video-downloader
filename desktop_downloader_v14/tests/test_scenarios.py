"""Regression tests for bugs found by scenario testing (awkward real-world pages and inputs)."""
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

import site_batch
import site_clean
import site_custom
import site_export
import site_platforms
import site_robots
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



class OldHtmlTests(unittest.TestCase):
    def rows(self, html):
        datasets = site_scraper.parse_page(html, "http://x.test/").datasets
        return [(d.headers, d.rows) for d in datasets if d.kind == "table"]

    def test_unclosed_td_th_tr_tags_still_make_a_table(self):
        html = "<table><tr><th>Name<th>Age<tr><td>Ann<td>30<tr><td>Bob<td>41<tr><td>Cy<td>22</table><p>after</p>"
        self.assertEqual(self.rows(html), [(["Name", "Age"], [["Ann", "30"], ["Bob", "41"], ["Cy", "22"]])])

    def test_nested_table_with_unclosed_tags(self):
        html = "<table><tr><td><table><tr><th>X<th>Y<tr><td>1<td>2<tr><td>3<td>4<tr><td>5<td>6</table><td>outer</table>"
        self.assertEqual(self.rows(html), [(["X", "Y"], [["1", "2"], ["3", "4"], ["5", "6"]])])

    def test_well_formed_tables_are_untouched(self):
        html = "<table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr><tr><td>3</td><td>4</td></tr></table>"
        self.assertEqual(site_scraper.repair_table_markup(html), html)

    def test_rowspan_keeps_values_under_the_right_heading(self):
        html = ("<table><tr><th colspan=2>Group</th><th>Z</th></tr><tr><td rowspan=2>A</td><td>B</td><td>C</td></tr>"
                "<tr><td>D</td><td>E</td></tr><tr><td>F</td><td>G</td><td>H</td></tr></table>")
        self.assertEqual(self.rows(html)[0][1], [["A", "B", "C"], ["A", "D", "E"], ["F", "G", "H"]])

    def test_rowspan_and_colspan_together(self):
        html = ("<table><tr><th>K</th><th>V1</th><th>V2</th></tr><tr><td rowspan=2 colspan=2>X</td><td>1</td></tr>"
                "<tr><td>2</td></tr><tr><td>Y</td><td>3</td><td>4</td></tr></table>")
        self.assertEqual(self.rows(html)[0][1], [["X", "", "1"], ["X", "", "2"], ["Y", "3", "4"]])


class ExportSafetyTests(unittest.TestCase):
    def test_formula_payloads_are_defused_but_plain_numbers_are_not(self):
        for bad in ("-2+3+cmd|' /C calc'!A0", "+1+1", "=1+1", "@SUM(1)", "\tx", "\rx", "- foo", "+cmd|x"):
            self.assertTrue(site_export.safe_cell(bad).startswith("'"), bad)
        for fine in ("-12.5", "+3%", "-5", "1,234.50", "-", "+", "normal", "1e5", "-1e-3"):
            self.assertEqual(site_export.safe_cell(fine), fine, fine)

    def test_excel_cells_cut_at_the_limit_are_reported(self):
        ds = site_scraper.Dataset("T", "table", ["A"], [["x" * 40000], ["b"]])
        site = site_scraper.SiteData("http://x.test/", datasets=[ds])
        import tempfile
        from openpyxl import load_workbook
        with tempfile.TemporaryDirectory() as tmp:
            sheet = load_workbook(site_export.write_xlsx(site, Path(tmp) / "a.xlsx"))["Summary"]
            self.assertIn("longer than Excel allows", " ".join(str(c.value) for row in sheet.iter_rows() for c in row))


class NumberTests(unittest.TestCase):
    def test_more_price_styles(self):
        from decimal import Decimal
        cases = {"-$5.00": ("-5.00", "$"), "US$ 1,299": ("1299", "US$"), "Rs. 1,299/-": ("1299", "Rs."),
                 "$1,299.00*": ("1299.00", "$"), "−£3": ("-3", "£"), "Rs 2,500/=": ("2500", "Rs")}
        for text, (number, currency) in cases.items():
            self.assertEqual(site_clean.parse_number(text), (Decimal(number), currency), text)

    def test_no_second_currency_column_with_the_same_name(self):
        ds = site_scraper.Dataset("T", "items", ["Item", "Price", "Price currency"],
                                  [["a", "$10", "x"], ["b", "$20", "y"], ["c", "$5", ""]])
        cleaned, _ = site_clean.clean_dataset(ds)
        self.assertEqual(len({h.casefold() for h in cleaned.headers}), len(cleaned.headers))


class PastedListTests(unittest.TestCase):
    def test_links_pasted_with_punctuation(self):
        urls, problems = site_batch.parse_site_list(
            "(https://a.test)\nhttps://b.test.\n<https://c.test>\n\"https://d.test\"\nsee https://e.test/x, then https://f.test/y.")
        self.assertEqual(urls, ["https://a.test", "https://b.test", "https://c.test", "https://d.test",
                                "https://e.test/x", "https://f.test/y"])
        self.assertEqual(len(problems), 2)                              # only the words "see" and "then"

    def test_commas_inside_an_address_are_kept(self):
        self.assertEqual(site_batch.parse_site_list("https://a.test/items?ids=1,2,3")[0], ["https://a.test/items?ids=1,2,3"])
        self.assertEqual(site_batch.parse_site_list("a.test,b.test")[0], ["https://a.test", "https://b.test"])

    def test_international_domain_names(self):
        self.assertEqual(site_batch.parse_site_list("bücher.de")[0], ["https://xn--bcher-kva.de"])


class RuleMessageTests(unittest.TestCase):
    def test_naming_twice_and_missing_attribute_are_explained(self):
        with self.assertRaises(site_custom.RuleError) as caught:
            site_custom.parse_rules("table: X\nitems: li\nTable: b")
        self.assertIn("call it something else", str(caught.exception))
        for text in ("T: a @", "T: @"):
            with self.assertRaises(site_custom.RuleError) as caught:
                site_custom.parse_rules(text)
            self.assertIn("name an attribute after @", str(caught.exception))


class FeedRobustnessTests(unittest.TestCase):
    class Fake:
        def __init__(self, payload):
            self.payload = payload

        def get(self, url):
            return url, 200, "application/json", self.payload

        def wait(self, seconds):
            pass

        def pause_for(self, url, delay):
            return delay

    def read(self, platform, payload):
        return site_platforms.read_feed(self.Fake(json.dumps(payload) if not isinstance(payload, str) else payload),
                                        platform, "http://x.test/", 0)

    def test_records_that_are_not_objects_never_crash(self):
        for platform, payload in (("shopify", {"products": [1, "x", None]}), ("woocommerce", ["x", 1]),
                                  ("wordpress", [1, None]), ("shopify", "<html>nope</html>")):
            tables, notes = self.read(platform, payload)
            self.assertEqual(tables, [])

    def test_null_fields_become_empty_text(self):
        tables, _ = self.read("shopify", {"products": [{"title": None, "vendor": None, "variants": None, "images": None, "tags": None}]})
        self.assertEqual(tables[0].rows[0][0], "")
        self.assertNotIn(None, tables[0].rows[0])


class RobotsTests(unittest.TestCase):
    UA = "SmartDownloader"

    def ok(self, robots, path):
        return site_robots.Robots(robots).allowed(self.UA, "http://x.test" + path)

    def test_wildcards_and_end_anchor(self):
        text = "User-agent: *\nDisallow: /*/x$\nDisallow: /*?sort=\nDisallow: /*.pdf$\n"
        self.assertFalse(self.ok(text, "/private/x"))
        self.assertTrue(self.ok(text, "/private/xy"))
        self.assertFalse(self.ok(text, "/list?sort=price"))
        self.assertFalse(self.ok(text, "/files/a.pdf"))
        self.assertTrue(self.ok(text, "/files/a.pdf.html"))

    def test_longest_rule_wins_and_allow_wins_a_tie(self):
        text = "User-agent: *\nDisallow: /private\nAllow: /private/x\n"
        self.assertTrue(self.ok(text, "/private/x"))
        self.assertFalse(self.ok(text, "/private/y"))
        tie = "User-agent: *\nDisallow: /a\nAllow: /a\n"
        self.assertTrue(self.ok(tie, "/a"))

    def test_specific_group_replaces_the_star_group(self):
        text = "User-agent: *\nDisallow: /\n\nUser-agent: SmartDownloader\nAllow: /\n"
        self.assertTrue(self.ok(text, "/anything"))
        other = "User-agent: Googlebot\nDisallow: /\n"
        self.assertTrue(self.ok(other, "/anything"))

    def test_bom_crlf_comments_and_stacked_agents(self):
        text = "﻿User-agent: Foo\r\nUser-agent: *   # everyone\r\nDisallow: /private # secret\r\n"
        self.assertFalse(self.ok(text, "/private/x"))
        self.assertTrue(self.ok(text, "/public"))

    def test_robots_txt_itself_is_always_readable_and_empty_disallow_allows_all(self):
        self.assertTrue(self.ok("User-agent: *\nDisallow: /\n", "/robots.txt"))
        self.assertTrue(self.ok("User-agent: *\nDisallow:\n", "/x"))

    def test_crawl_delay_per_group(self):
        r = site_robots.Robots("User-agent: *\nCrawl-delay: 5\n\nUser-agent: SmartDownloader\nCrawl-delay: 2\n")
        self.assertEqual(r.crawl_delay(self.UA), 2.0)
        self.assertEqual(site_robots.Robots("User-agent: *\nCrawl-delay: 5\n").crawl_delay(self.UA), 5.0)
        self.assertIsNone(site_robots.Robots("User-agent: *\nDisallow:\n").crawl_delay(self.UA))

    def test_huge_robots_is_fast_and_repeated_rules_collapse(self):
        import time
        text = "User-agent: *\nDisallow: /nothing\n" * 50000
        started = time.monotonic()
        robots = site_robots.Robots(text)
        for i in range(200):
            robots.allowed(self.UA, f"http://x.test/p{i}")
        self.assertLess(time.monotonic() - started, 30.0)      # generous: only guards against a runaway slowdown


PAGE = "<html><head><title>T</title></head><body><main><h1>Page</h1><p>Some words here for the page.</p></main></body></html>"


class H(http.server.BaseHTTPRequestHandler):
    robots_status, robots_body = 404, b""

    def log_message(self, *a):
        pass

    def send(self, body, ctype="text/html; charset=utf-8", status=200, headers=None):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.partition("?")[0]
        if path == "/robots.txt":
            return self.send(H.robots_body, "text/plain", H.robots_status)
        if path == "/meta":
            return self.send('<html><head><meta http-equiv="refresh" content="0; url=/real"></head><body>Redirecting…</body></html>')
        if path == "/real":
            return self.send(PAGE.replace("<h1>Page</h1>", "<h1>Real page</h1>"))
        if path == "/meta-real":
            return self.send(PAGE.replace("<head>", '<head><meta http-equiv="refresh" content="300; url=/real">').replace("words here", "words " * 120))
        if path == "/503":
            return self.send("later", "text/plain", 503, {"Retry-After": "0"})
        if path == "/cp1252":
            body = "<html><head><title>Café</title></head><body><table><tr><th>Item</th><th>Price</th></tr>" \
                   "<tr><td>crème</td><td>1</td></tr><tr><td>thé</td><td>2</td></tr><tr><td>café</td><td>3</td></tr></table></body></html>"
            return self.send(body.encode("cp1252"), "text/html")
        self.send(PAGE.replace("</main>", '<a href="/private/x">p</a><a href="/public/y">q</a></main>'))


class LiveBehaviourTests(unittest.TestCase):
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
        H.robots_status, H.robots_body = 404, b""

    def scrape(self, path, **kw):
        fetcher = site_scraper.Fetcher()
        fetcher.wait = lambda s: None
        return site_scraper.scrape(self.base + path, fetcher=fetcher, delay=0, use_sitemap=False, **kw)

    def test_meta_refresh_stub_is_followed_but_a_real_page_is_not(self):
        self.assertEqual(self.scrape("/meta").pages[0].title, "T")
        self.assertIn("Real page", self.scrape("/meta").pages[0].text)
        self.assertNotIn("Real page", self.scrape("/meta-real").pages[0].text)

    def test_503_is_called_unavailable_not_blocked(self):
        with self.assertRaises(site_scraper.ScrapeError) as caught:
            self.scrape("/503")
        self.assertIn("temporarily unavailable", str(caught.exception))
        self.assertNotEqual(caught.exception.reason, "blocked")

    def test_undeclared_windows_1252_pages_are_read_correctly(self):
        site = self.scrape("/cp1252")
        self.assertEqual(site.datasets[0].rows[0], ["crème", "1"])
        self.assertEqual(site.pages[0].title, "Café")

    def test_robots_wildcards_and_bom_are_obeyed_in_a_crawl(self):
        H.robots_status = 200
        H.robots_body = "﻿User-agent: *\r\nDisallow: /*/x$\r\n".encode("utf-8")
        site = self.scrape("/", follow="site", max_pages=5)
        urls = [p.final_url.replace(self.base, "") for p in site.pages]
        self.assertIn("/public/y", urls)
        self.assertNotIn("/private/x", urls)

    def test_unreachable_robots_gets_an_honest_message(self):
        H.robots_status, H.robots_body = 503, b"x"
        with self.assertRaises(site_scraper.RobotsDisallowed) as caught:
            self.scrape("/")
        self.assertIn("could not be loaded", str(caught.exception))


class ScaleTests(unittest.TestCase):
    def test_many_sites_finishing_together_never_share_a_folder(self):
        import tempfile
        from concurrent.futures import ThreadPoolExecutor
        with tempfile.TemporaryDirectory() as tmp:
            def one(i):
                ds = site_scraper.Dataset("T", "table", ["A"], [[str(i)]])
                site = site_scraper.SiteData("http://127.0.0.1:1/", datasets=[ds])
                return site_export.export_site(site, Path(tmp), ["json"])[0]
            with ThreadPoolExecutor(16) as pool:
                folders = list(pool.map(one, range(60)))
            self.assertEqual(len({str(f) for f in folders}), 60)

    def test_page_limit_allows_big_sites(self):
        self.assertGreaterEqual(site_scraper.MAX_SITE_PAGES, 5000)

    def test_resumed_job_drops_the_old_cancelled_note_and_keeps_every_page(self):
        import tempfile
        calls = {"n": 0}
        def cancel():
            calls["n"] += 1
            return calls["n"] > 3
        with mock.patch.object(site_scraper, "_validate_public_url", side_effect=lambda u: u):
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), ChainHandler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                base = f"http://127.0.0.1:{server.server_address[1]}/"
                with tempfile.TemporaryDirectory() as tmp:
                    ck = str(Path(tmp) / "job.ckpt")
                    first = site_scraper.scrape(base, follow="site", max_pages=12, fetcher=site_scraper.Fetcher(),
                                                delay=0, use_sitemap=False, cancelled=cancel, checkpoint_path=ck)
                    self.assertLess(len(first.pages), 12)
                    second = site_scraper.scrape(base, follow="site", max_pages=12, fetcher=site_scraper.Fetcher(),
                                                 delay=0, use_sitemap=False, checkpoint_path=ck)
                    urls = [p.final_url for p in second.pages]
                    self.assertEqual(len(urls), 12)
                    self.assertEqual(len(set(urls)), 12)
                    self.assertFalse([n for n in second.notes if "cancelled" in n])
            finally:
                server.shutdown()
                server.server_close()


class ChainHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        import re
        m = re.fullmatch(r"/p(\d+)", self.path.partition("?")[0])
        i = int(m.group(1)) if m else 0
        if self.path.startswith("/robots") or (self.path != "/" and not m) or i >= 12:
            self.send_response(404); self.send_header("Content-Length", "0"); self.end_headers(); return
        body = (f"<html><head><title>P{i}</title></head><body><main><h1>Page {i}</h1><p>{'words ' * 60}</p>"
                f'<a href="/p{i + 1}">next</a></main></body></html>').encode()
        self.send_response(200); self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)


if __name__ == "__main__":
    unittest.main()


class RobotsNetworkFailurePolicyTests(unittest.TestCase):
    def test_robots_transport_failures_fail_closed_and_are_cached(self):
        failures = (
            site_scraper.requests.exceptions.Timeout("robots timeout"),
            site_scraper.requests.exceptions.ConnectionError("robots connection failed"),
        )
        for failure in failures:
            with self.subTest(failure=type(failure).__name__):
                fetcher = site_scraper.Fetcher(respect_robots=True)
                self.addCleanup(fetcher.close)
                with mock.patch.object(fetcher, "_get_with_retries", side_effect=failure):
                    self.assertFalse(fetcher.allowed("https://example.test/private"))
                    self.assertIs(fetcher._robots["https://example.test"], False)
                    # A second URL on the same origin must not retry and then
                    # accidentally interpret the unavailable robots file as absent.
                    self.assertFalse(fetcher.allowed("https://example.test/another"))
                    with mock.patch.object(site_scraper, "_validate_public_url", side_effect=lambda url: url):
                        with self.assertRaises(site_scraper.RobotsDisallowed) as caught:
                            fetcher._get("https://example.test/private")
                    self.assertTrue(caught.exception.unreachable)

