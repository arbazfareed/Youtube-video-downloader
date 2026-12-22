"""JavaScript (browser) mode: scrolling for "infinite scroll" content.

Before this, render_with_browser loaded a page exactly once (--dump-dom) and could never see
content that only appears after the page itself is scrolled further down - the common pattern
used by social feeds, product listings and the like. These tests run a real local page, through
a real headless browser, that only reveals its later items once it is actually scrolled.
"""
import http.server
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_render_proxy
import site_scraper

TOTAL_ITEMS = 50
ITEMS_PER_SCROLL = 10

INFINITE_SCROLL_PAGE = f"""<!doctype html>
<html><body>
<style>.item {{ height: 80px; border-bottom: 1px solid #ccc; }}</style>
<div id="list"></div>
<script>
var loaded = 0;
var total = {TOTAL_ITEMS};
var perBatch = {ITEMS_PER_SCROLL};
function loadMore() {{
  if (loaded >= total) return;
  var list = document.getElementById('list');
  var end = Math.min(loaded + perBatch, total);
  for (; loaded < end; loaded++) {{
    var div = document.createElement('div');
    div.className = 'item';
    div.textContent = 'Item ' + (loaded + 1);
    list.appendChild(div);
  }}
}}
function checkScroll() {{
  if (window.innerHeight + window.scrollY >= document.body.offsetHeight - 20) {{
    loadMore();
  }}
}}
loadMore();
window.addEventListener('scroll', checkScroll);
setInterval(checkScroll, 50);
</script>
</body></html>"""

BUTTON_PAGE = """<!doctype html><html><body>
<main id="items"><p class="item">Item 1</p></main>
<button id="load" type="button" aria-label="Load more">Load more</button>
<script>
let itemCount = 1;
document.querySelector("#load").addEventListener("click", () => {
  document.querySelector("#items").insertAdjacentHTML("beforeend", `<p class="item">Item ${++itemCount}</p>`);
  if (itemCount === 3) document.querySelector("#load").disabled = true;
});
</script></body></html>"""

FORM_BUTTON_PAGE = BUTTON_PAGE.replace(
    '<button id="load" type="button" aria-label="Load more">Load more</button>',
    '<form><button id="load" type="button" aria-label="Load more">Load more</button></form>')
HIDDEN_BUTTON_PAGE = BUTTON_PAGE.replace(
    '<button id="load" type="button" aria-label="Load more">',
    '<button id="load" type="button" aria-label="Load more" style="display:none">')


class InfiniteScrollSite(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        path = self.path.partition("?")[0]
        if path == "/robots.txt":
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        data = (FORM_BUTTON_PAGE if path == "/form" else
                HIDDEN_BUTTON_PAGE if path == "/hidden" else
                BUTTON_PAGE if path == "/button" else INFINITE_SCROLL_PAGE).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@unittest.skipUnless(site_scraper.find_browser(), "no Edge/Chrome on this computer")
class ScrollRenderingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), InfiniteScrollSite)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.port = cls.server.server_address[1]
        cls.url = f"http://127.0.0.1:{cls.port}/"
        cls.patches = [
            mock.patch.object(site_scraper, "_validate_public_url", side_effect=lambda u: u),
            mock.patch.object(site_render_proxy, "is_allowed", lambda a, p: a == "127.0.0.1" and p == cls.port),
        ]
        for patch in cls.patches:
            patch.start()

    @classmethod
    def tearDownClass(cls):
        for patch in cls.patches:
            patch.stop()
        cls.server.shutdown()
        cls.server.server_close()

    def test_without_scrolling_only_the_first_batch_of_items_is_seen(self):
        html = site_scraper.render_with_browser(self.url, wait_ms=3000)
        self.assertEqual(html.count('class="item"'), ITEMS_PER_SCROLL)
        self.assertIn("Item 1", html)
        self.assertNotIn(f"Item {TOTAL_ITEMS}", html)

    def test_scrolling_reveals_every_item_the_page_only_loads_on_scroll(self):
        html = site_scraper.render_with_browser(self.url, wait_ms=3000, scroll_rounds=TOTAL_ITEMS // ITEMS_PER_SCROLL + 2)
        self.assertEqual(html.count('class="item"'), TOTAL_ITEMS)
        self.assertIn("Item 1", html)
        self.assertIn(f"Item {TOTAL_ITEMS}", html)

    def test_scraper_scroll_for_more_option_picks_up_all_items(self):
        fetcher = site_scraper.Fetcher(render=True, scroll=True)
        site = site_scraper.scrape(self.url, fetcher=fetcher, delay=0, use_sitemap=False, render_js=True, scroll_for_more=True)
        rows = next(d for d in site.datasets if d.kind == "items").rows
        self.assertEqual(len(rows), TOTAL_ITEMS)
        self.assertIn([f"Item {TOTAL_ITEMS}"], rows)

    def test_without_the_scroll_option_the_scraper_still_only_sees_the_first_batch(self):
        fetcher = site_scraper.Fetcher(render=True, scroll=False)
        site = site_scraper.scrape(self.url, fetcher=fetcher, delay=0, use_sitemap=False, render_js=True, scroll_for_more=False)
        rows = next(d for d in site.datasets if d.kind == "items").rows
        self.assertEqual(len(rows), ITEMS_PER_SCROLL)
        self.assertNotIn([f"Item {TOTAL_ITEMS}"], rows)

    def test_wait_selector_and_bounded_load_more_clicks_reveal_more_content(self):
        from bs4 import BeautifulSoup
        html = site_scraper.render_with_browser(
            self.url + "button", wait_ms=1000, wait_selector="#items .item",
            click_selector="#load", click_limit=2)

        self.assertEqual(len(BeautifulSoup(html, "html.parser").select("#items .item")), 3)
        self.assertIn("Item 3", html)

    def test_scrape_passes_profile_actions_into_javascript_rendering(self):
        site = site_scraper.scrape(
            self.url + "button", delay=0, use_sitemap=False, render_js=True,
            wait_selector="#items .item", click_selector="#load", click_limit=2)

        self.assertIn("Item 3", site.pages[0].text)

    def test_load_more_action_skips_buttons_inside_forms_or_hidden_from_view(self):
        from bs4 import BeautifulSoup
        for path in ("form", "hidden"):
            with self.subTest(path=path):
                notes = []
                html = site_scraper.render_with_browser(
                    self.url + path, wait_ms=1000, click_selector="#load", click_limit=1, action_notes=notes)
                self.assertEqual(len(BeautifulSoup(html, "html.parser").select("#items .item")), 1)
                self.assertTrue(any("No enabled, non-form button" in note for note in notes))

    def test_cancelling_during_a_scroll_stops_the_browser_quickly(self):
        import time
        calls = {"n": 0}

        def cancelled() -> bool:
            calls["n"] += 1
            return calls["n"] > 3   # let the browser actually start, then cancel a few checks in

        started = time.monotonic()
        with self.assertRaises(site_scraper.ScrapeError) as caught:
            site_scraper.render_with_browser(self.url, wait_ms=3000, scroll_rounds=10, cancelled=cancelled)
        self.assertEqual(caught.exception.reason, "cancelled")
        self.assertLess(time.monotonic() - started, 15)


if __name__ == "__main__":
    unittest.main()
