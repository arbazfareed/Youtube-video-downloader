"""Website data scraper: parsing, following pages, robots.txt and the export files."""
import csv
import http.server
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_export
import site_render_proxy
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

from site_scraper import RobotsDisallowed, ScrapeError

SHOP = """<!doctype html><html lang="en"><head><title>Demo Shop – Laptops</title>
<meta name="description" content="Laptops for sale"><meta property="og:image" content="/img/og.png">
<script type="application/ld+json">{"@type":"ItemList","itemListElement":[
 {"@type":"ListItem","item":{"@type":"Product","name":"Alpha 14","offers":{"price":"799.00"}}},
 {"@type":"ListItem","item":{"@type":"Product","name":"Beta 15","offers":{"price":"999.00"}}}]}</script></head>
<body><header><nav><ul><li><a href="/">Home</a></li><li><a href="/shop">Shop</a></li><li><a href="/about">About</a></li></ul></nav></header>
<main><h1>Laptops</h1><p>Browse our range of laptops with free shipping on every order over $500 anywhere in the country.</p>
<div class="grid" id="products">
<div class="card product"><a href="/p/1"><img src="/img/1.jpg" alt="Alpha"></a><h3 class="product-title"><a href="/p/1">Alpha 14</a></h3><span class="price">$799.00</span><div class="rating" aria-label="4.5 out of 5">★★★★½</div><span class="brand">Acme</span></div>
<div class="card product"><a href="/p/2"><img src="/img/2.jpg" alt="Beta"></a><h3 class="product-title"><a href="/p/2">Beta 15</a></h3><span class="price">$999.00</span><span class="brand">Bolt</span></div>
<div class="card product"><a href="/p/3"><img src="/img/3.jpg" alt="Gamma"></a><h3 class="product-title"><a href="/p/3">Gamma 13</a></h3><span class="price">$1,249.50</span><span class="brand">Acme</span></div>
<div class="card product"><a href="/p/4"><img src="/img/4.jpg" alt="Delta"></a><h3 class="product-title"><a href="/p/4">Delta 17</a></h3><span class="price">$1,499.00</span><span class="brand">Corex</span></div>
</div>
<table><caption>Specs</caption><thead><tr><th>Model</th><th>RAM</th><th>Disk</th></tr></thead>
<tbody><tr><td>Alpha 14</td><td>16 GB</td><td>512 GB</td></tr><tr><td>Beta 15</td><td>16 GB</td><td>1 TB</td></tr></tbody></table>
<a rel="next" href="/page2">Next</a><a href="/docs/price-list.pdf">Price list</a>
<p>Questions? <a href="mailto:sales@demo.example">sales@demo.example</a> <a href="tel:+1555010">call</a></p>
</main><footer><ul><li><a href="/terms">Terms</a></li><li><a href="/privacy">Privacy</a></li><li><a href="/jobs">Jobs</a></li></ul></footer></body></html>"""

PAGE2 = SHOP.replace("Alpha 14", "Epsilon 11").replace("Beta 15", "Zeta 12").replace("Gamma 13", "Eta 10") \
    .replace("Delta 17", "Theta 9").replace('<a rel="next" href="/page2">Next</a>', "").replace("/p/", "/q/")

ARTICLE = """<html><head><title>How tides work</title><meta property="og:type" content="article"></head><body>
<nav><a href="/">Home</a></nav><article><h1>How tides work</h1>
<p>Tides are caused by the gravitational pull of the moon and the sun on the oceans of the Earth, which bulge toward them.</p>
<p>Because the Earth rotates, most coasts see two high tides and two low tides in a little over a day, with spring tides at new and full moon.</p>
</article><footer>© Example</footer></body></html>"""

JS_ONLY = """<html><head><title>App</title><script src="a.js"></script><script src="b.js"></script><script src="c.js"></script></head>
<body><div id="root"></div></body></html>"""

NEXT_DATA = """<html><head><title>Listings</title></head><body><div id="__next"></div>
<script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{"jobs":[
 {"id":1,"title":"Engineer","city":"Lahore","salary":100},{"id":2,"title":"Designer","city":"Karachi","salary":90},
 {"id":3,"title":"Analyst","city":"Multan","salary":80},{"id":4,"title":"Writer","city":"Quetta","salary":70}]}}}</script></body></html>"""

BLOCKED = "<html><head><title>Just a moment...</title></head><body>Checking if you are a human. Enable JavaScript and cookies to continue</body></html>"

PEOPLE = """<html><head><title>Team</title></head><body><main><ul class="team">
<li class="member"><h4>Ada Lovelace</h4><span class="role">Mathematician</span><a href="mailto:ada@x.example">mail</a></li>
<li class="member"><h4>Grace Hopper</h4><span class="role">Admiral</span></li>
<li class="member"><h4>Alan Turing</h4><span class="role">Cryptanalyst</span></li></ul></main></body></html>"""

JS_LIST = """<html><head><title>JS Shop</title></head><body><div id=root>loading</div><script>
setTimeout(()=>{let h='<ul class=list>';for(let i=1;i<=5;i++)h+='<li class=item><h3><a href=/p/'+i+'>Widget '+i+'</a></h3><span class=price>$'+(i*10)+'.00</span></li>';
document.getElementById('root').innerHTML=h+'</ul>'},300)</script></body></html>"""

ROUTES = {
    "/jslist": ("text/html", JS_LIST),
    "/img/1.jpg": ("image/jpeg", "JPEGDATA1"), "/img/2.jpg": ("image/jpeg", "JPEGDATA2"),
    "/img/og.png": ("image/png", "PNGDATA"), "/docs/price-list.pdf": ("application/pdf", "%PDF-1.4 list"),
    "/shop": ("text/html; charset=utf-8", SHOP), "/page2": ("text/html; charset=utf-8", PAGE2),
    "/article": ("text/html", ARTICLE), "/js": ("text/html", JS_ONLY), "/next": ("text/html", NEXT_DATA),
    "/blocked": ("text/html", BLOCKED), "/team": ("text/html", PEOPLE),
    "/api/items": ("application/json", json.dumps([{"id": i, "name": f"n{i}", "tags": ["a", "b"]} for i in range(5)])),
    "/data.csv": ("text/csv", "name;score\nann;3\nbob;5\n"),
    "/private/secret": ("text/html", "<html><body><p>secret</p></body></html>"),
    "/robots.txt": ("text/plain", "User-agent: *\nDisallow: /private/\n"),
}


ETAG_PAGE_BODY = ("<html><head><title>Home</title></head><body><main><h1>Home</h1>"
                  "<p>" + ("Unchanging page content. " * 10) + "</p></main></body></html>")
ETAG_PAGE_VALUE = '"sched-etag-v1"'          # fixed ETag for /etag-page: this page never changes
ETAG_REQUESTS_SEEN: list = []                # the If-None-Match header (or None) of each /etag-page request


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/etag-page":
            # The one route that answers like a real conditional-request-aware server: a
            # repeat request carrying the ETag it gave out last time gets a 304 instead of
            # the page again, so a test can prove a later crawl actually sent it back.
            ETAG_REQUESTS_SEEN.append(self.headers.get("If-None-Match"))
            if self.headers.get("If-None-Match") == ETAG_PAGE_VALUE:
                self.send_response(304)
                self.send_header("ETag", ETAG_PAGE_VALUE)
                self.end_headers()
                return
            body = ETAG_PAGE_BODY.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("ETag", ETAG_PAGE_VALUE)
            self.end_headers()
            self.wfile.write(body)
            return
        route = ROUTES.get(self.path.split("?")[0])
        if self.path == "/pdf":
            route = ("application/pdf", "%PDF-1.4")
        if route is None:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = route[1].encode("utf-8")
        self.send_response(403 if self.path == "/blocked" else 200)
        self.send_header("Content-Type", route[0])
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class ParsePageTests(unittest.TestCase):
    def test_supported_markdown_inputs_are_classified_as_document_links(self):
        page = site_scraper.parse_page(
            """<html><body><main>
            <a href="/data.json">JSON</a><a href="/records.tsv">TSV</a>
            <a href="/page.html">HTML</a><a href="/backup.tar.gz">Archive</a>
            </main></body></html>""",
            "http://x.test/",
        )

        self.assertEqual(
            {link["url"]: link["category"] for link in page.links},
            {
                "http://x.test/data.json": "document",
                "http://x.test/records.tsv": "document",
                "http://x.test/page.html": "document",
                "http://x.test/backup.tar.gz": "document",
            },
        )

    def test_shop_page_gives_cards_table_structured_data_and_details(self):
        page = site_scraper.parse_page(SHOP, "http://x.test/shop")
        self.assertEqual(page.title, "Demo Shop – Laptops")
        self.assertEqual(page.language, "en")
        self.assertEqual(page.description, "Laptops for sale")
        self.assertEqual(page.next_url, "http://x.test/page2")
        self.assertEqual(page.contacts["emails"], ["sales@demo.example"])
        kinds = {d.kind: d for d in page.datasets}
        items = kinds["items"]
        self.assertEqual(len(items.rows), 4)
        row = dict(zip(items.headers, items.rows[0]))
        self.assertEqual((row["title"], row["price"], row["brand"]), ("Alpha 14", "$799.00", "Acme"))
        self.assertEqual(row["link"], "http://x.test/p/1")
        self.assertEqual(row["image"], "http://x.test/img/1.jpg")
        self.assertEqual(row["rating"], "4.5 out of 5")
        self.assertNotIn("★", row.get("description", ""))
        table = kinds["table"]
        self.assertEqual((table.name, table.headers), ("Specs", ["Model", "RAM", "Disk"]))
        self.assertEqual(table.rows[1], ["Beta 15", "16 GB", "1 TB"])
        self.assertEqual([r[1] for r in kinds["structured"].rows], ["Alpha 14", "Beta 15"])
        self.assertIn("http://x.test/img/og.png", [i["url"] for i in page.images])

    def test_book_cards_keep_full_titles_and_do_not_mistake_price_color_for_color(self):
        cards = "".join(
            f'<li><article class="product_pod"><h3><a href="/book/{index}" '
            f'title="The complete title for book {index}">The complete title...</a></h3>'
            f'<p class="price_color">£{index + 10}.77</p>'
            f'{"<p class=price-color>Blue</p>" if index == 0 else ""}'
            f'<p class="instock availability">In stock</p></article></li>'
            for index in range(3)
        )
        page = site_scraper.parse_page(f"<html><body><main><ul>{cards}</ul></main></body></html>", "http://x.test/")
        items = next(dataset for dataset in page.datasets if dataset.kind == "items")
        first = dict(zip(items.headers, items.rows[0]))
        self.assertEqual(first["title"], "The complete title for book 0")
        self.assertEqual(first["price"], "£10.77")
        self.assertEqual(first["color"], "Blue")
        self.assertEqual(dict(zip(items.headers, items.rows[1]))["color"], "")
        self.assertEqual(first["stock"], "In stock")
        self.assertNotIn("description", first)
        self.assertIn("color", items.headers)

    def test_key_value_tables_have_semantic_field_and_value_columns(self):
        html = """<html><body><table><tbody>
        <tr><th>UPC</th><td>a897fe39b1053632</td></tr>
        <tr><th>Product Type</th><td>Books</td></tr>
        <tr><th>Price (excl. tax)</th><td>£51.77</td></tr>
        </tbody></table></body></html>"""
        page = site_scraper.parse_page(html, "http://x.test/book")
        table = next(dataset for dataset in page.datasets if dataset.kind == "table")
        self.assertEqual(table.headers, ["Field", "Value"])
        self.assertEqual(table.rows, [
            ["UPC", "a897fe39b1053632"],
            ["Product Type", "Books"],
            ["Price (excl. tax)", "£51.77"],
        ])

    def test_key_value_table_detection_recognizes_bold_and_classed_labels(self):
        html = """<html><body><table class="spec-sheet">
        <tr><td class="spec-label">Processor</td><td>8-core</td></tr>
        <tr><td><strong>Memory</strong></td><td>16 GB</td></tr>
        </table><table class="team">
        <tr><td><strong>Ada Lovelace</strong></td><td>Mathematician</td></tr>
        <tr><td><strong>Grace Hopper</strong></td><td>Admiral</td></tr>
        </table></body></html>"""

        page = site_scraper.parse_page(html, "http://x.test/device")
        tables = [table for table in page.datasets if table.kind == "table"]

        self.assertEqual(len(tables), 2)
        self.assertEqual(tables[0].headers, ["Field", "Value"])
        self.assertEqual(tables[0].rows, [["Processor", "8-core"], ["Memory", "16 GB"]])
        self.assertNotEqual(tables[1].headers, ["Field", "Value"])

    def test_menus_and_footers_are_not_reported_as_data(self):
        page = site_scraper.parse_page(SHOP, "http://x.test/shop")
        for dataset in page.datasets:
            joined = " ".join(" ".join(r) for r in dataset.rows)
            self.assertNotIn("Privacy", joined)
            self.assertNotIn("Terms", joined)

    def test_article_text_without_menus(self):
        page = site_scraper.parse_page(ARTICLE, "http://x.test/article")
        self.assertIn("gravitational pull", page.text)
        self.assertNotIn("Home", page.text)
        self.assertNotIn("Example", page.text)
        self.assertEqual(page.headings, [(1, "How tides work")])

    def test_text_inside_generic_content_blocks_is_extracted(self):
        html = """<html><body><header>Site header</header><main><h1>Research</h1>
        <div class="content"><div>The study followed participants for twelve months and reported clear outcomes.</div>
        <section><span>Researchers published the complete results after reviewing the collected data.</span></section></div>
        </main><footer>Copyright footer</footer></body></html>"""
        page = site_scraper.parse_page(html, "http://x.test/research")
        self.assertIn("followed participants for twelve months", page.text)
        self.assertIn("published the complete results", page.text)
        self.assertNotIn("Site header", page.text)
        self.assertNotIn("Copyright footer", page.text)

    def test_lazy_responsive_and_structured_images_are_found_once(self):
        html = """<html><head><meta name="twitter:image" content="/social.png"></head><body>
        <picture><source type="image/webp" srcset="/small.webp 320w, /large.webp 1200w">
        <img src="/placeholder.gif" alt="Product photo"></picture>
        <img src="/placeholder.jpg" data-src="/lazy.jpg" alt="Lazy image">
        <script type="application/ld+json">{"@type":"Product","image":{"@type":"ImageObject","url":"/schema.jpg"}}</script>
        </body></html>"""
        page = site_scraper.parse_page(html, "http://x.test/product")
        images = {image["url"]: image for image in page.images}
        self.assertEqual(set(images), {
            "http://x.test/social.png", "http://x.test/large.webp",
            "http://x.test/lazy.jpg", "http://x.test/schema.jpg",
        })
        self.assertEqual(images["http://x.test/large.webp"]["alt"], "Product photo")
        self.assertEqual(images["http://x.test/lazy.jpg"]["alt"], "Lazy image")

        cards = "".join(
            f'<div class="product-card"><h3><a href="/item/{number}">Item {number}</a></h3>'
            f'<picture><source srcset="/item-{number}-small.webp 320w, /item-{number}-large.webp 1200w">'
            f'<img src="/item-{number}-placeholder.jpg"></picture></div>'
            for number in range(1, 4)
        )
        item_page = site_scraper.parse_page(f"<html><body><main>{cards}</main></body></html>", "http://x.test/shop")
        items = next(dataset for dataset in item_page.datasets if dataset.kind == "items")
        self.assertEqual(dict(zip(items.headers, items.rows[0]))["image"], "http://x.test/item-1-large.webp")

    def test_image_discovery_handles_lazy_responsive_sources_and_backgrounds(self):
        html = """<html><body><main>
        <picture>
          <source type="image/webp" srcset="/small.webp 320w, /medium.webp 640w">
          <source type="image/avif" data-srcset="/large.avif 1600w">
          <img src="/placeholder.gif" data-src="/original.jpg" alt="Responsive item">
        </picture>
        <img src="/tiny.jpg" data-zoom-image="/zoom.jpg" alt="Zoom image">
        <img srcset="data:image/svg+xml,%3Csvg%3E 3x, /real.webp 1x" src="/fallback.webp">
        <div data-background-image="/lazy-background.webp"></div>
        <div data-bgset="/background-small.webp 320w, /background-large.webp 1600w"></div>
        <div style="background-image: url('/inline-background.webp')"></div>
        </main></body></html>"""

        page = site_scraper.parse_page(html, "https://x.test/catalog")
        images = {image["url"]: image for image in page.images}

        self.assertIn("https://x.test/large.avif", images)
        self.assertNotIn("https://x.test/medium.webp", images)
        self.assertEqual(images["https://x.test/large.avif"]["alt"], "Responsive item")
        self.assertIn("https://x.test/zoom.jpg", images)
        self.assertIn("https://x.test/real.webp", images)
        self.assertNotIn("https://x.test/%3Csvg%3E", images)
        self.assertIn("https://x.test/lazy-background.webp", images)
        self.assertIn("https://x.test/background-large.webp", images)
        self.assertNotIn("https://x.test/background-small.webp", images)
        self.assertIn("https://x.test/inline-background.webp", images)

    def test_plain_list_of_people(self):
        page = site_scraper.parse_page(PEOPLE, "http://x.test/team")
        items = [d for d in page.datasets if d.kind == "items"][0]
        self.assertEqual(items.headers[0], "title")
        self.assertEqual([r[0] for r in items.rows], ["Ada Lovelace", "Grace Hopper", "Alan Turing"])
        self.assertIn("Mathematician", " ".join(items.rows[0]))
        people = {entity["name"]: entity for entity in page.entities if entity["type"] == "Person"}
        self.assertEqual(people["Ada Lovelace"]["role"], "Mathematician")
        self.assertEqual(people["Ada Lovelace"]["source"], "Repeated item list")

    def test_data_embedded_as_json_becomes_a_table(self):
        page = site_scraper.parse_page(NEXT_DATA, "http://x.test/next")
        dataset = [d for d in page.datasets if d.kind == "embedded"][0]
        self.assertEqual(len(dataset.rows), 4)
        self.assertIn("city", dataset.headers)
        self.assertEqual(page.notes, [])

    def test_javascript_only_page_is_explained(self):
        page = site_scraper.parse_page(JS_ONLY, "http://x.test/js")
        self.assertTrue(any("JavaScript" in n for n in page.notes))

    def test_soft_404_page_is_flagged_and_its_datasets_dropped(self):
        html = (
            "<html><head><title>404 - Page Not Found</title></head><body>"
            "<p>Sorry, we could not find that page. It may have moved.</p>"
            "<table><tr><th>A</th></tr><tr><td>1</td></tr></table>"
            "</body></html>"
        )
        page = site_scraper.parse_page(html, "http://x.test/missing")
        self.assertEqual(page.soft_failure, "soft_404")
        self.assertEqual(page.datasets, [])
        self.assertTrue(any("page not found" in n.lower() for n in page.notes))

    def test_an_ordinary_page_has_no_soft_failure(self):
        page = site_scraper.parse_page(SHOP, "http://x.test/shop")
        self.assertEqual(page.soft_failure, "")

    def test_login_wall_with_little_text_is_not_mistaken_for_an_empty_shell(self):
        page = site_scraper.parse_page(
            '<html><body><form><input type="password"></form></body></html>', "http://x.test/")
        self.assertEqual(page.soft_failure, "")
        self.assertTrue(any("sign in" in n for n in page.notes))

    def test_a_table_only_page_with_no_narrative_text_is_not_an_empty_shell(self):
        html = ("<html><body><table><tr><th>Item</th><th>Price</th></tr>"
                "<tr><td>Pen</td><td>$5</td></tr></table></body></html>")
        page = site_scraper.parse_page(html, "http://x.test/data")
        self.assertEqual(page.soft_failure, "")
        self.assertEqual(len(page.datasets), 1)

    def test_login_wall_is_noted(self):
        page = site_scraper.parse_page('<html><body><form><input type="password"></form></body></html>', "http://x.test/")
        self.assertTrue(any("sign in" in n for n in page.notes))

    def test_form_only_page_exports_field_schema_without_submitted_values(self):
        html = """
        <html><body><form aria-label="Job application">
          <label for="first">First name</label>
          <input id="first" name="first_name" placeholder="Your first name"
                 required value="private-submitted-value">
          <label for="role">Position</label>
          <select id="role" name="position">
            <option value="" selected>Choose a position</option>
            <option value="engineer">Software Engineer</option>
          </select>
          <button type="submit">Submit</button>
        </form></body></html>
        """

        page = site_scraper.parse_page(html, "https://x.test/apply")

        forms = [dataset for dataset in page.datasets if dataset.kind == "forms"]
        self.assertEqual(len(forms), 1)
        self.assertEqual(forms[0].headers, [
            "Form", "Field", "Name", "Type", "Required", "Placeholder", "Options",
        ])
        self.assertEqual(forms[0].rows, [
            ["Job application", "First name", "first_name", "text", "Yes",
             "Your first name", ""],
            ["Job application", "Position", "position", "select", "No", "",
             "Software Engineer"],
        ])
        self.assertNotIn("private-submitted-value", str(forms[0].rows))
        self.assertFalse(any("No readable data" in note for note in page.notes))

    def test_password_form_is_not_exported_as_a_public_form_schema(self):
        page = site_scraper.parse_page(
            '<html><body><form><label>Email <input type="email"></label>'
            '<input type="password"></form></body></html>',
            "https://x.test/login",
        )

        self.assertFalse(any(dataset.kind == "forms" for dataset in page.datasets))
        self.assertTrue(any("sign in" in note.casefold() for note in page.notes))

    def test_form_schema_is_included_in_json_and_markdown_exports(self):
        page = site_scraper.parse_page(
            '<html><body><form aria-label="Application">'
            '<label for="role">Position</label><select id="role" name="position">'
            '<option value="engineer">Software Engineer</option></select></form></body></html>',
            "https://x.test/apply",
        )
        forms = [dataset for dataset in page.datasets if dataset.kind == "forms"]
        site = site_scraper.SiteData(
            "https://x.test/apply", pages=[page], datasets=forms,
        )

        exported = site_export.site_to_dict(site)
        form_table = next(table for table in exported["tables"] if table["kind"] == "forms")
        self.assertEqual(form_table["rows"][0]["Field"], "Position")
        self.assertEqual(form_table["rows"][0]["Options"], "Software Engineer")
        with tempfile.TemporaryDirectory() as tmp:
            markdown_path = Path(tmp) / "apply.md"
            site_export.write_markdown(site, markdown_path)
            markdown = markdown_path.read_text(encoding="utf-8")
        self.assertIn("| Form | Field | Name | Type | Required | Placeholder | Options |", markdown)
        self.assertIn("Software Engineer", markdown)


class NetworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from unittest import mock
        cls._url_validation_patch = mock.patch.object(site_scraper, "_validate_public_url", side_effect=lambda url: url)
        cls._url_validation_patch.start()
        cls._proxy_allow_patch = mock.patch.object(site_render_proxy, "is_allowed", return_value=True)
        cls._proxy_allow_patch.start()
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls._url_validation_patch.stop()
        cls._proxy_allow_patch.stop()

    def test_single_page(self):
        site = site_scraper.scrape(self.base + "/shop")
        self.assertEqual(len(site.pages), 1)
        self.assertIn("1 page", site.summary())

    def test_follows_next_links_and_merges_tables(self):
        site = site_scraper.scrape(self.base + "/shop", follow="next", max_pages=5, delay=0)
        self.assertEqual(len(site.pages), 2)
        items = [d for d in site.datasets if d.kind == "items"][0]
        self.assertEqual(len(items.rows), 8)
        self.assertEqual(items.headers[-1], "Source page")
        self.assertEqual(site.datasets[0].kind, "pages")

    def test_interrupted_crawl_resumes_without_refetching_completed_pages(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            checkpoint = str(Path(tmp) / "crawl.json")
            fetched = []
            original_get = site_scraper.Fetcher.get

            def record_get(fetcher, url):
                fetched.append(url)
                return original_get(fetcher, url)

            with mock.patch.object(site_scraper.Fetcher, "get", record_get), \
                 mock.patch.object(site_scraper.Fetcher, "wait",
                                   side_effect=ScrapeError("cancelled", "cancelled")):
                partial = site_scraper.scrape(
                    self.base + "/shop", follow="next", max_pages=5, delay=0,
                    checkpoint_path=checkpoint)
            self.assertEqual(len(partial.pages), 1)
            self.assertTrue(Path(checkpoint).is_file())
            self.assertEqual(fetched, [self.base + "/shop"])

            fetched.clear()
            with mock.patch.object(site_scraper.Fetcher, "get", record_get):
                resumed = site_scraper.scrape(
                    self.base + "/shop", follow="next", max_pages=5, delay=0,
                    checkpoint_path=checkpoint)
            self.assertEqual(len(resumed.pages), 2)
            self.assertEqual(fetched, [self.base + "/page2"])
            self.assertFalse(Path(checkpoint).exists())

    def test_refused_or_failed_first_page_leaves_no_checkpoint_and_can_be_retried(self):
        with tempfile.TemporaryDirectory() as tmp:
            checkpoint = Path(tmp) / "ck" / "crawl.json"
            with self.assertRaises(RobotsDisallowed):
                site_scraper.scrape(self.base + "/private/secret", checkpoint_path=str(checkpoint))
            self.assertFalse(checkpoint.exists())
            self.assertFalse(checkpoint.parent.exists())          # nothing created in the user's folder
            site = site_scraper.scrape(self.base + "/private/secret", respect_robots=False,
                                       checkpoint_path=str(checkpoint))
            self.assertIn("secret", site.pages[0].text)

    def test_page_interrupted_mid_fetch_is_fetched_again_on_resume(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            checkpoint = str(Path(tmp) / "crawl.json")
            original_get = site_scraper.Fetcher.get
            calls = []

            def get(fetcher, url):
                calls.append(url)
                if url.endswith("/page2"):
                    raise ScrapeError("cancelled", "cancelled")
                return original_get(fetcher, url)

            with mock.patch.object(site_scraper.Fetcher, "get", get):
                part = site_scraper.scrape(self.base + "/shop", follow="next", max_pages=5, delay=0,
                                           checkpoint_path=checkpoint)
            self.assertEqual(len(part.pages), 1)
            calls.clear()
            with mock.patch.object(site_scraper.Fetcher, "get", lambda f, u: calls.append(u) or original_get(f, u)):
                done = site_scraper.scrape(self.base + "/shop", follow="next", max_pages=5, delay=0,
                                           checkpoint_path=checkpoint)
            self.assertEqual(calls, [self.base + "/page2"])        # the interrupted page was not skipped
            self.assertEqual(len(done.pages), 2)

    def test_checkpoint_is_rejected_when_crawl_settings_or_headers_change(self):
        from collections import deque

        url = self.base + "/shop"
        with tempfile.TemporaryDirectory() as tmp:
            checkpoint = str(Path(tmp) / "crawl.json")
            original_fetcher = site_scraper.Fetcher(
                headers={"X-Crawl-Token": "private-original-token"}, respect_robots=True)
            original_config = site_scraper._checkpoint_config(
                follow="site", max_pages=10, render_js=False, fetcher=original_fetcher,
                use_sitemap=True, use_feeds=False, rules=None, rules_only=False)
            site_scraper._write_checkpoint(
                checkpoint, site_scraper.SiteData(url), deque([url]), set(), original_config)

            # The checkpoint remains resumable with the exact same effective settings.
            self.assertIsNotNone(site_scraper._load_checkpoint(checkpoint, url, original_config))
            saved_text = Path(checkpoint).read_text(encoding="utf-8")
            self.assertNotIn("private-original-token", saved_text)

            changed_cases = [
                ("robots policy", site_scraper._checkpoint_config(
                    follow="site", max_pages=10, render_js=False,
                    fetcher=site_scraper.Fetcher(
                        headers={"X-Crawl-Token": "private-original-token"}, respect_robots=False),
                    use_sitemap=True, use_feeds=False, rules=None, rules_only=False)),
                ("sitemap discovery", site_scraper._checkpoint_config(
                    follow="site", max_pages=10, render_js=False, fetcher=original_fetcher,
                    use_sitemap=False, use_feeds=False, rules=None, rules_only=False)),
                ("feed discovery", site_scraper._checkpoint_config(
                    follow="site", max_pages=10, render_js=False, fetcher=original_fetcher,
                    use_sitemap=True, use_feeds=True, rules=None, rules_only=False)),
                ("request headers", site_scraper._checkpoint_config(
                    follow="site", max_pages=10, render_js=False,
                    fetcher=site_scraper.Fetcher(
                        headers={"X-Crawl-Token": "private-new-token"}, respect_robots=True),
                    use_sitemap=True, use_feeds=False, rules=None, rules_only=False)),
                ("rules-only mode", site_scraper._checkpoint_config(
                    follow="site", max_pages=10, render_js=False, fetcher=original_fetcher,
                    use_sitemap=True, use_feeds=False, rules=None, rules_only=True)),
                ("scroll for more", site_scraper._checkpoint_config(
                    follow="site", max_pages=10, render_js=False, fetcher=original_fetcher,
                    use_sitemap=True, use_feeds=False, rules=None, rules_only=False, scroll_for_more=True)),
            ]
            for label, changed_config in changed_cases:
                with self.subTest(setting=label):
                    self.assertIsNone(site_scraper._load_checkpoint(checkpoint, url, changed_config))

    def test_invalid_checkpoint_is_ignored_safely(self):
        with tempfile.TemporaryDirectory() as tmp:
            checkpoint = Path(tmp) / "bad.json"
            checkpoint.write_text("{not valid json", encoding="utf-8")
            site = site_scraper.scrape(
                self.base + "/shop", checkpoint_path=str(checkpoint))
            self.assertEqual(len(site.pages), 1)

    def test_crawls_same_site_and_respects_the_page_limit(self):
        site = site_scraper.scrape(self.base + "/shop", follow="site", max_pages=3, delay=0)
        self.assertLessEqual(len(site.pages), 3)
        self.assertTrue(all(p.final_url.startswith(self.base) for p in site.pages))

    def test_robots_txt_is_respected_unless_overridden(self):
        with self.assertRaises(RobotsDisallowed):
            site_scraper.scrape(self.base + "/private/secret")
        site = site_scraper.scrape(self.base + "/private/secret", respect_robots=False)
        self.assertIn("secret", site.pages[0].text)

    def test_bot_wall_is_reported_not_bypassed(self):
        with self.assertRaises(ScrapeError) as ctx:
            site_scraper.scrape(self.base + "/blocked")
        self.assertEqual(ctx.exception.reason, "blocked")
        self.assertIn("does not get around", str(ctx.exception))

    def test_missing_page_and_bad_links_and_files(self):
        with self.assertRaises(ScrapeError) as ctx:
            site_scraper.scrape(self.base + "/nothing-here")
        self.assertEqual(ctx.exception.reason, "gone")
        with self.assertRaises(ScrapeError) as ctx:
            site_scraper.scrape("not a link")
        self.assertEqual(ctx.exception.reason, "invalid")
        with self.assertRaises(ScrapeError) as ctx:
            site_scraper.scrape(self.base + "/pdf")
        self.assertEqual(ctx.exception.reason, "not_page")
        with self.assertRaises(ScrapeError) as ctx:
            site_scraper.scrape("http://127.0.0.1:9/")
        self.assertEqual(ctx.exception.reason, "network")

    def test_upstream_gateway_failure_is_classified_as_network(self):
        from unittest import mock
        from unittest.mock import Mock
        fetcher = site_scraper.Fetcher(respect_robots=False)
        response = Mock()
        response.status_code = 502
        response.headers = {"Content-Type": "text/plain"}
        response.encoding = "utf-8"
        response.url = "https://example.test/"
        response.iter_content.return_value = iter(())
        with mock.patch.object(site_scraper, "_validate_public_url", side_effect=lambda url: url), \
             mock.patch.object(fetcher, "allowed", return_value=True), \
             mock.patch.object(fetcher, "_get_with_retries", return_value=response):
            with self.assertRaises(ScrapeError) as caught:
                fetcher.get("https://example.test/")
        self.assertEqual(caught.exception.reason, "network")
        response.close.assert_called_once()

    def test_proxy_upstream_failure_during_robots_check_is_network_error(self):
        from unittest import mock
        from unittest.mock import Mock

        fetcher = site_scraper.Fetcher()
        response = Mock()
        response.status_code = 502
        response.headers = {"X-SafeProxy-Error": "upstream-connect"}
        response.close = Mock()
        with (
            mock.patch.object(site_scraper, "_validate_public_url", side_effect=lambda url: url),
            mock.patch.object(fetcher, "_get_with_retries", return_value=response),
        ):
            with self.assertRaises(ScrapeError) as caught:
                fetcher.get("https://example.test/")
        self.assertEqual(caught.exception.reason, "network")
        response.close.assert_called_once()

    def test_real_origin_robots_server_error_remains_fail_closed(self):
        from unittest import mock
        from unittest.mock import Mock

        fetcher = site_scraper.Fetcher()
        response = Mock()
        response.status_code = 503
        response.headers = {"Content-Type": "text/plain"}
        with mock.patch.object(fetcher, "_get_with_retries", return_value=response):
            self.assertFalse(fetcher.allowed("https://example.test/"))
        self.assertIs(fetcher._robots["https://example.test"], False)

    def test_throttle_retries_record_domain_health_and_honor_retry_after_cooldown(self):
        from unittest import mock
        from unittest.mock import Mock

        fetcher = site_scraper.Fetcher(respect_robots=False)
        fetcher.wait = lambda _seconds: None
        response = Mock()
        response.status_code = 429
        response.headers = {"Retry-After": "8"}
        with (
            mock.patch.object(site_scraper, "safe_get", return_value=response) as request,
            mock.patch.object(fetcher, "_fetch_proxy", return_value=None),
        ):
            fetcher._get_with_retries("https://example.test/data")

        self.assertEqual(request.call_count, site_scraper.MAX_FETCH_ATTEMPTS)
        self.assertGreaterEqual(fetcher.pause_for("https://example.test/next", 0), 8)
        health = fetcher.health_summary("https://example.test/")
        self.assertEqual((health["requests"], health["successes"], health["failures"]), (3, 0, 3))
        self.assertEqual((health["retries"], health["blocks"]), (2, 3))
        response.close.assert_called()

    def test_health_scorecards_keep_origins_separate(self):
        from unittest import mock
        from unittest.mock import Mock

        fetcher = site_scraper.Fetcher(respect_robots=False)
        success = Mock(status_code=200)
        restricted = Mock(status_code=403)
        with (
            mock.patch.object(site_scraper, "safe_get", side_effect=[success, restricted]),
            mock.patch.object(fetcher, "_fetch_proxy", return_value=None),
        ):
            fetcher._get_with_retries("https://one.example/")
            fetcher._get_with_retries("https://two.example/")

        first = fetcher.health_summary("https://one.example/")
        second = fetcher.health_summary("https://two.example/")
        self.assertEqual((first["requests"], first["success_rate"], first["blocks"]), (1, 1.0, 0))
        self.assertEqual((second["requests"], second["success_rate"], second["blocks"]), (1, 0.0, 1))

    def test_request_jitter_is_bounded_and_added_to_configured_delay(self):
        from unittest import mock

        fetcher = site_scraper.Fetcher(respect_robots=False)
        with mock.patch.object(site_scraper.random, "uniform", return_value=0.2):
            self.assertEqual(fetcher.pause_for("https://example.test/", 1.0), 1.2)

    def test_low_payload_throughput_adds_a_bounded_adaptive_pause(self):
        from unittest import mock

        fetcher = site_scraper.Fetcher(respect_robots=False)
        origin = "https://example.test"
        fetcher._domain_last_transfer_rates[origin] = site_scraper.ADAPTIVE_BANDWIDTH_FLOOR / 2
        with mock.patch.object(site_scraper.random, "uniform", return_value=0.0):
            self.assertEqual(fetcher.pause_for(origin + "/", 0), 1.0)
            fetcher._domain_last_transfer_rates[origin] = 1
            self.assertEqual(fetcher.pause_for(origin + "/", 0), site_scraper.MAX_ADAPTIVE_BANDWIDTH_PAUSE)
            fetcher._domain_last_transfer_rates[origin] = site_scraper.ADAPTIVE_BANDWIDTH_FLOOR
            self.assertEqual(fetcher.pause_for(origin + "/", 0), 0)

    def test_json_and_csv_links_become_tables(self):
        site = site_scraper.scrape(self.base + "/api/items")
        table = site.datasets[0]
        self.assertEqual(len(table.rows), 5)
        self.assertIn("tags", table.headers)
        site = site_scraper.scrape(self.base + "/data.csv")
        self.assertEqual(site.datasets[0].headers, ["name", "score"])
        self.assertEqual(site.datasets[0].rows, [["ann", "3"], ["bob", "5"]])

    def test_images_and_documents_can_be_saved_too(self):
        import site_assets
        site = site_scraper.scrape(self.base + "/shop")
        with tempfile.TemporaryDirectory() as tmp:
            saved, problems = site_assets.save_assets(site, Path(tmp), images=True, documents=True)
            names = sorted(p.name.split("-", 1)[1] for p in saved)
            self.assertIn("price-list.pdf", names)
            self.assertIn("1.jpg", names)
            self.assertTrue((Path(tmp) / "images").is_dir() and (Path(tmp) / "files").is_dir())
            self.assertEqual((Path(tmp) / "files" / next(n for n in (p.name for p in saved) if n.endswith(".pdf"))).read_bytes()[:4], b"%PDF")
            # /img/3.jpg and /img/4.jpg do not exist on the test site: reported, not fatal
            self.assertTrue(any("HTTP 404" in p for p in problems))
            only_docs, _ = site_assets.save_assets(site, Path(tmp) / "b", images=False, documents=True)
            self.assertEqual([p.suffix for p in only_docs], [".pdf"])

    def test_export_writes_every_format(self):
        site = site_scraper.scrape(self.base + "/shop", follow="next", max_pages=2, delay=0)
        coverage = next(dataset for dataset in site.datasets if dataset.kind == "audit")
        diagnostics = next(dataset for dataset in site.datasets if dataset.kind == "diagnostics")
        self.assertEqual(diagnostics.name, "Crawl diagnostics")
        outcomes = {row[2]: row for row in coverage.rows}
        self.assertEqual(outcomes[self.base + "/page2"][4], "Fetched")
        self.assertEqual(outcomes[self.base + "/p/1"][4], "Not attempted")
        with tempfile.TemporaryDirectory() as tmp:
            folder, files = site_export.export_site(
                site, Path(tmp), ("xlsx", "csv", "json", "md", "docx", "sqlite"),
            )
            names = {f.name for f in files}
            self.assertIn("127-0-0-1.xlsx", names)
            self.assertIn("127-0-0-1.docx", names)
            self.assertIn("127-0-0-1.sqlite", names)
            self.assertTrue(any(n.endswith("-items-1-products.csv") or "items" in n for n in names))
            data = json.loads((folder / "127-0-0-1.json").read_text(encoding="utf-8"))
            self.assertEqual(len(data["pages"]), 2)
            items = [t for t in data["tables"] if t["kind"] == "items"][0]
            self.assertEqual(items["rows"][0]["title"], "Alpha 14")
            markdown = (folder / "127-0-0-1.md").read_text(encoding="utf-8")
            self.assertIn("| title |", markdown)
            self.assertIn("Alpha 14", markdown)
            csv_file = next((folder / "csv").glob("*items*.csv"))
            with csv_file.open(encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.reader(handle))
            self.assertEqual(rows[0][0], "title")
            self.assertEqual(len(rows), 9)
            from openpyxl import load_workbook
            workbook = load_workbook(folder / "127-0-0-1.xlsx")
            self.assertIn("Summary", workbook.sheetnames)
            self.assertIn("Links", workbook.sheetnames)
            self.assertIn("Pages", workbook.sheetnames)
            self.assertIn("Page details", workbook.sheetnames)
            self.assertIn("Headings", workbook.sheetnames)
            self.assertIn("Text blocks", workbook.sheetnames)
            self.assertIn("Crawl coverage", workbook.sheetnames)
            self.assertIn("Crawl diagnostics", workbook.sheetnames)
            sheet = workbook[[n for n in workbook.sheetnames if n.startswith("Items")][0]]
            self.assertEqual(sheet.max_row, 9)
            self.assertEqual(sheet["A2"].value, "Alpha 14")
            self.assertEqual(sheet.freeze_panes, "A2")
            from docx import Document
            word_document = Document(folder / "127-0-0-1.docx")
            word_text = " ".join(paragraph.text for paragraph in word_document.paragraphs)
            word_cells = " ".join(
                cell.text for table in word_document.tables for row in table.rows for cell in row.cells
            )
            self.assertIn("Laptops", word_text)
            self.assertIn("Alpha 14", word_cells)
            page_csv = next((folder / "csv").glob("*pages.csv"))
            with page_csv.open(encoding="utf-8-sig", newline="") as handle:
                page_rows = list(csv.reader(handle))
            self.assertEqual(page_rows[0], [
                "URL", "HTTP status", "Title", "Description", "Language", "Main heading",
                "Words", "Tables found", "Soft failure", "Notes",
            ])
            self.assertEqual(len(page_rows), 3)
            detail_csv = next((folder / "csv").glob("*page-details.csv"))
            with detail_csv.open(encoding="utf-8-sig", newline="") as handle:
                detail_rows = list(csv.reader(handle))
            self.assertEqual(detail_rows[0], ["Page", "Field", "Value"])
            self.assertTrue(any(row[1] == "description" for row in detail_rows[1:]))
            headings_csv = next((folder / "csv").glob("*headings.csv"))
            with headings_csv.open(encoding="utf-8-sig", newline="") as handle:
                headings_rows = list(csv.reader(handle))
            self.assertEqual(headings_rows[0], ["Page", "Position", "Level", "Heading"])
            self.assertTrue(any(row[3] == "Laptops" for row in headings_rows[1:]))
            text_csv = next((folder / "csv").glob("*text-blocks.csv"))
            with text_csv.open(encoding="utf-8-sig", newline="") as handle:
                text_rows = list(csv.reader(handle))
            self.assertIn("Laptops", " ".join(cell for row in text_rows for cell in row))
            self.assertIn("## Page details", markdown)
            self.assertIn("## Images", (folder / "127-0-0-1.md").read_text(encoding="utf-8"))
            import sqlite3
            db = sqlite3.connect(folder / "127-0-0-1.sqlite")
            try:
                tables = {row[0] for row in db.execute('SELECT name FROM "_tables"')}
            finally:
                db.close()
            self.assertTrue({"Pages", "Page details", "Headings", "Text blocks", "Links", "Images"} <= tables)
            second_folder, _ = site_export.export_site(site, Path(tmp), ("json",))
            self.assertNotEqual(folder, second_folder)


FIXTURES = BASE_DIR / "tests" / "fixtures_sites"


class PlatformLayoutTests(unittest.TestCase):
    """Markup patterns used by common platforms (written from their public themes)."""

    def parse(self, name):
        return site_scraper.parse_page((FIXTURES / name).read_text(encoding="utf-8"), "https://x.test/shop")

    def only_items(self, page):
        found = [d for d in page.datasets if d.kind == "items"]
        self.assertEqual(len(found), 1, [d.name for d in page.datasets])
        return found[0], lambda row, col: row[found[0].headers.index(col)]

    def test_woocommerce_products(self):
        page = self.parse("woocommerce.html")
        items, get = self.only_items(page)
        self.assertEqual(len(items.rows), 6)
        first = items.rows[0]
        self.assertEqual((get(first, "title"), get(first, "price")), ("Shoe model 1", "$41.00"))
        self.assertEqual(get(first, "rating"), "Rated 4.1 out of 5")
        self.assertNotIn("Add to cart", " ".join(first))
        self.assertEqual(page.next_url, "https://x.test/shop/page/2/")

    def test_shopify_collection_with_protocol_relative_images(self):
        page = self.parse("shopify.html")
        items, get = self.only_items(page)
        self.assertEqual(len(items.rows), 8)
        first = items.rows[0]
        self.assertEqual(get(first, "price"), "Rs. 1600.00")
        self.assertEqual(get(first, "link"), "https://x.test/products/tee-1")
        self.assertTrue(get(first, "image").startswith("https://cdn.shop.test/files/tee-1.jpg"))
        self.assertEqual(page.next_url, "https://x.test/collections/tees?page=2")

    def test_wordpress_blog_posts_ignore_sidebar_and_menu(self):
        page = self.parse("wordpress.html")
        items, get = self.only_items(page)
        self.assertEqual(len(items.rows), 5)
        first = items.rows[0]
        self.assertEqual(get(first, "title"), "Story number 1: what happened")
        self.assertEqual(get(first, "author"), "Sam")
        self.assertTrue(get(first, "date").startswith("2026-11-11"))
        self.assertTrue(get(first, "description").startswith("Summary of story 1"))

    def test_hacker_news_style_table_layout(self):
        page = self.parse("hn.html")
        self.assertEqual([d.kind for d in page.datasets], ["items"])      # not a junk "Column 1..3" table
        items, get = self.only_items(page)
        self.assertEqual(len(items.rows), 7)
        first = items.rows[0]
        self.assertIn("Show HN: Project 1", get(first, "title"))
        self.assertEqual(get(first, "link"), "https://site1.test/post")
        self.assertEqual(get(first, "score"), "101 points")

    def test_wikipedia_table_keeps_its_headers(self):
        page = self.parse("wikipedia.html")
        table = [d for d in page.datasets if d.kind == "table"][0]
        self.assertEqual(table.headers, ["Rank", "City", "Country", "Population"])
        self.assertEqual(len(table.rows), 3)
        self.assertIn("largest cities in the world", page.text)

    def test_price_not_confused_by_numbers_in_titles(self):
        import re
        match = site_scraper._PRICE.search("Tee 1 Rs. 1600.00")
        self.assertEqual(match.group(0), "Rs. 1600.00")
        self.assertEqual(site_scraper._PRICE.search("Pack of 3 USD 12").group(0), "USD 12")
        self.assertEqual(site_scraper._PRICE.search("12.50 EUR").group(0), "12.50 EUR")


class LoadMoreDataUrlTests(unittest.TestCase):
    """A "Load more" control is usually a <button>, not a link - the next batch's address is
    stashed in a data-* attribute for its own JavaScript to read, so it can be followed directly
    without running the page's script."""

    def parse(self, html):
        return site_scraper.parse_page(html, "https://x.test/listing")

    def test_follows_a_load_more_buttons_data_url(self):
        html = (
            '<html><body><main><ul class="items"><li><a href="/p/1">Widget 1</a></li></ul>'
            '<button class="load-more" data-url="/api/listing?page=2">Load more</button>'
            '</main></body></html>'
        )
        page = self.parse(html)
        self.assertEqual(page.next_url, "https://x.test/api/listing?page=2")

    def test_recognises_other_common_data_attribute_names(self):
        html = (
            '<html><body><main><p>listing</p>'
            '<button data-next-url="/listing/page-2.json">More</button>'
            '</main></body></html>'
        )
        page = self.parse(html)
        self.assertEqual(page.next_url, "https://x.test/listing/page-2.json")

    def test_an_anchor_without_a_real_href_also_works(self):
        html = (
            '<html><body><main><p>listing</p>'
            '<a href="#" data-ajax-url="/listing?offset=20">Load more</a>'
            '</main></body></html>'
        )
        page = self.parse(html)
        self.assertEqual(page.next_url, "https://x.test/listing?offset=20")

    def test_a_real_href_still_wins_over_a_data_attribute(self):
        html = (
            '<html><body><main><p>listing</p>'
            '<a href="/listing?page=2" data-ajax-url="/wrong">Load more</a>'
            '</main></body></html>'
        )
        page = self.parse(html)
        self.assertEqual(page.next_url, "https://x.test/listing?page=2")

    def test_a_button_with_unrelated_text_is_ignored(self):
        html = (
            '<html><body><main><p>listing</p>'
            '<button data-url="/do-not-follow">Add to cart</button>'
            '</main></body></html>'
        )
        page = self.parse(html)
        self.assertEqual(page.next_url, "")


class NumberedPaginationTests(unittest.TestCase):
    """Sites that show page numbers (1 2 3 ...) with no "next"/">" text and no rel="next" at all -
    only the current page is marked, usually with a "current"/"active" class."""

    def parse(self, html):
        return site_scraper.parse_page(html, "https://x.test/listing")

    def test_follows_a_numbered_pager_with_no_next_text(self):
        html = (
            '<html><body><main><ul class="products"><li><a href="/p/1">Widget 1</a></li></ul>'
            '<nav class="pagination"><span class="page-item current">1</span>'
            '<a class="page-item" href="/listing?page=2">2</a>'
            '<a class="page-item" href="/listing?page=3">3</a></nav></main></body></html>'
        )
        page = self.parse(html)
        self.assertEqual(page.next_url, "https://x.test/listing?page=2")

    def test_picks_the_page_right_after_the_current_one_not_the_last(self):
        html = (
            '<html><body><main><p>listing</p>'
            '<ul class="pager">'
            '<li><a href="?page=1">1</a></li>'
            '<li><span class="active">2</span></li>'
            '<li><a href="?page=3">3</a></li>'
            '<li><a href="?page=4">4</a></li>'
            '</ul></main></body></html>'
        )
        page = self.parse(html)
        self.assertEqual(page.next_url, "https://x.test/listing?page=3")

    def test_falls_back_to_the_smallest_linked_number_when_nothing_is_marked_current(self):
        """Page 1 is often plain text with no class of its own when you're already on it."""
        html = (
            '<html><body><main><p>listing</p>'
            '<div class="pagination-wrap"><span>1</span>'
            '<a href="?page=2">2</a><a href="?page=3">3</a></div>'
            '</main></body></html>'
        )
        page = self.parse(html)
        self.assertEqual(page.next_url, "https://x.test/listing?page=2")

    def test_ignores_numbers_outside_a_pagination_looking_container(self):
        """A price, a product count or a year must never be mistaken for a page link."""
        html = (
            '<html><body><main><ul class="products">'
            '<li><a href="/p/1">Widget</a><span>$19</span></li>'
            '<li><a href="/p/2">Gadget</a><span>$25</span></li>'
            '</ul></main></body></html>'
        )
        page = self.parse(html)
        self.assertEqual(page.next_url, "")

    def test_rel_next_and_next_text_still_win_over_the_numbered_fallback(self):
        html = (
            '<html><head><link rel="next" href="/listing?page=7"></head><body><main><p>listing</p>'
            '<nav class="pagination"><span class="current">1</span>'
            '<a href="?page=2">2</a></nav></main></body></html>'
        )
        page = self.parse(html)
        self.assertEqual(page.next_url, "https://x.test/listing?page=7")


class DiscoveryUnitTests(unittest.TestCase):
    def test_urls_are_normalised_and_tracking_removed(self):
        import site_discovery as d
        self.assertEqual(d.normalize_url("HTTPS://Example.com:443/a//b/?utm_source=x&b=2&a=1#top"),
                         "https://example.com/a/b?a=1&b=2")
        self.assertEqual(d.site_key("http://www.example.com/a/"), d.site_key("https://example.com/a?fbclid=1"))
        self.assertEqual(d.normalize_url("https://example.com/index.html"), "https://example.com/")
        self.assertNotEqual(d.site_key("https://example.com/p?page=2"), d.site_key("https://example.com/p?page=3"))

    def test_pages_not_worth_reading_are_recognised(self):
        import site_discovery as d
        for noisy in ("https://x.test/shop?sort=price", "https://x.test/cart", "https://x.test/my-account/orders",
                      "https://x.test/a/b/a/b/a/b", "https://x.test/p?a=1&b=2&c=3&d=4", "https://x.test/wp-admin/x",
                      "https://x.test/list?orderby=date"):
            self.assertTrue(d.is_noise_url(noisy), noisy)
        for fine in ("https://x.test/products/shoe-1", "https://x.test/blog/2026/post", "https://x.test/p?page=2"):
            self.assertFalse(d.is_noise_url(fine), fine)

    def test_sitemap_parsing(self):
        import site_discovery as d
        urlset = '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://e.com/a</loc></url><url><loc> https://e.com/b </loc></url></urlset>'
        index = '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><sitemap><loc>https://e.com/s1.xml</loc></sitemap></sitemapindex>'
        self.assertEqual(d.parse_sitemap(urlset), (["https://e.com/a", "https://e.com/b"], []))
        self.assertEqual(d.parse_sitemap(index), ([], ["https://e.com/s1.xml"]))
        self.assertEqual(d.parse_sitemap("<html>not xml"), ([], []))
        self.assertEqual(d.robots_sitemaps("User-agent: *\nSitemap: https://e.com/x.xml\nsitemap:https://e.com/y.xml"),
                         ["https://e.com/x.xml", "https://e.com/y.xml"])

    def test_sitemap_index_is_followed_and_foreign_hosts_ignored(self):
        import site_discovery as d
        files = {
            "https://e.com/robots.txt": "Sitemap: https://e.com/index.xml",
            "https://e.com/index.xml": '<sitemapindex><sitemap><loc>https://e.com/s1.xml</loc></sitemap><sitemap><loc>https://evil.test/s2.xml</loc></sitemap></sitemapindex>',
            "https://e.com/s1.xml": '<urlset><url><loc>https://e.com/a</loc></url><url><loc>https://other.test/z</loc></url></urlset>',
        }

        def fetch(url):
            if url not in files:
                raise ScrapeError("missing", "gone")
            return files[url]

        urls, notes = d.discover_sitemap_urls(fetch, "https://e.com/", lambda a, b: a.split("/")[2] == b.split("/")[2])
        self.assertEqual(urls, ["https://e.com/a"])
        self.assertIn("1 pages", notes[0])
        self.assertEqual(d.discover_sitemap_urls(lambda u: (_ for _ in ()).throw(ScrapeError("x", "gone")),
                                                 "https://e.com/", lambda a, b: True), ([], []))


class SiteCrawlDiscoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.requested = []
        owner = cls

        def page(title, links="", canonical=""):
            head = f'<link rel="canonical" href="{canonical}">' if canonical else ""
            return f"<html><head><title>{title}</title>{head}</head><body><main><h1>{title}</h1><p>{title} text that is long enough to matter for the reader of this page.</p>{links}</main></body></html>"

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                base = f"http://127.0.0.1:{owner.server.server_address[1]}"
                path = self.path
                owner.requested.append(path)
                bare = path.split("?")[0]
                if bare == "/priority":
                    links = (
                        '<a href="/help">Help</a>'
                        '<a href="/tags/weekly">Tags</a>'
                        '<a href="/terms">Terms</a>'
                        '<a href="/blog/how-to-choose">Guide article</a>'
                        '<a href="/products/widget-1">Product details</a>'
                        '<a href="/data/specifications">Specs table</a>'
                        '<a rel="next" href="/catalog?page=2">Next page</a>'
                        '<a href="/search?q=widgets">Search</a>'
                    )
                    body, kind = page("Priority", links), "text/html"
                elif bare == "/":
                    links = "".join(f'<a href="{h}">link</a>' for h in (
                        "/a?utm_source=news", "/a", "/a/", "/b?sort=price", "/cart", "/c", "/dupe",
                        "/trap/x/trap/x/trap/x", f"{base}/c#section"))
                    body, kind = page("Home", links), "text/html"
                elif bare == "/robots.txt":
                    body, kind = f"User-agent: *\nSitemap: {base}/map2.xml\n", "text/plain"
                elif bare == "/sitemap.xml":
                    body = f'<urlset><url><loc>{base}/d</loc></url><url><loc>{base}/a</loc></url><url><loc>{base}/e?utm_medium=x</loc></url></urlset>'
                    kind = "application/xml"
                elif bare == "/map2.xml":
                    body, kind = f'<urlset><url><loc>{base}/f</loc></url></urlset>', "application/xml"
                elif bare in {
                    "/a", "/a/", "/b", "/c", "/d", "/e", "/f", "/cart", "/help", "/tags/weekly",
                    "/terms", "/blog/how-to-choose", "/products/widget-1", "/data/specifications",
                    "/catalog", "/search",
                }:
                    body, kind = page("Page " + bare.strip("/")), "text/html"
                elif bare == "/dupe":
                    body, kind = page("Page a again", canonical=f"{base}/a"), "text/html"
                else:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                data = body.encode()
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        from unittest import mock
        cls._url_validation_patch = mock.patch.object(site_scraper, "_validate_public_url", side_effect=lambda url: url)
        cls._url_validation_patch.start()
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls._url_validation_patch.stop()

    def crawl(self, **kwargs):
        self.requested.clear()
        site = site_scraper.scrape(self.base + "/", follow="site", max_pages=30, delay=0, **kwargs)
        return site, [p.split("?")[0].rstrip("/") or "/" for p in self.requested if not p.startswith(("/robots", "/sitemap", "/map2"))]

    def test_duplicates_filters_and_traps_are_not_fetched(self):
        site, fetched = self.crawl()
        titles = sorted(p.title for p in site.pages)
        self.assertEqual(fetched.count("/a"), 1)                     # /a, /a/, /a?utm_source=... are one page
        self.assertEqual(fetched.count("/c"), 1)                     # /c#section is /c
        self.assertNotIn("/b", fetched)                              # sorted view
        self.assertNotIn("/cart", fetched)
        self.assertFalse(any("trap" in f for f in fetched))
        self.assertNotIn("Page a again", titles)                     # canonical duplicate dropped
        self.assertTrue(any("duplicate" in n for n in site.notes))

    def test_sitemap_pages_are_found_even_when_nothing_links_to_them(self):
        site, fetched = self.crawl()
        for wanted in ("/d", "/e", "/f"):                            # /f comes from the Sitemap: line in robots.txt
            self.assertIn(wanted, fetched)
        self.assertTrue(any("sitemap" in n for n in site.notes))
        self.assertFalse(any("utm_" in p for p in self.requested))   # tracking parameters are never sent

    def test_sitemap_can_be_turned_off(self):
        _, fetched = self.crawl(use_sitemap=False)
        self.assertNotIn("/d", fetched)
        self.assertNotIn("/f", fetched)

    def test_site_frontier_fetches_content_and_pagination_before_utility_links(self):
        self.requested.clear()
        site_scraper.scrape(
            self.base + "/priority", follow="site", max_pages=8, delay=0, use_sitemap=False,
        )

        fetched = [
            path.split("?")[0]
            for path in self.requested
            if path not in {"/robots.txt", "/sitemap.xml", "/map2.xml"}
        ]
        high_value = {
            "/catalog", "/products/widget-1", "/blog/how-to-choose", "/data/specifications",
        }
        low_value = {"/help", "/tags/weekly", "/terms"}
        positions = {path: fetched.index(path) for path in high_value | low_value}

        self.assertTrue(high_value.issubset(positions))
        self.assertTrue(low_value.issubset(positions))
        self.assertLess(max(positions[path] for path in high_value), min(positions[path] for path in low_value))
        self.assertNotIn("/search", fetched)

    def test_link_relevance_scores_prioritize_content_and_pagination(self):
        score = site_scraper.crawl_link_relevance

        self.assertGreater(score("https://example.test/products/shoe"), score("https://example.test/tags/shoes"))
        self.assertGreater(score("https://example.test/catalog?page=2", "Next page", is_next=True),
                           score("https://example.test/help", "Help"))
        self.assertGreater(score("https://example.test/articles/story"), score("https://example.test/terms"))

    def test_frontier_upgrades_a_queued_url_when_it_is_rediscovered_as_relevant(self):
        frontier = site_scraper.CrawlFrontier()
        frontier.add("https://example.test/help", 1)
        frontier.add("https://example.test/target", 2)
        frontier.raise_priority("https://example.test/help", 10)

        self.assertEqual(frontier.popleft(), "https://example.test/help")
        self.assertEqual(frontier.popleft(), "https://example.test/target")
        self.assertFalse(frontier)

    def test_checkpoint_restores_frontier_scores_and_fifo_ties(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "crawl.json")
            start = "https://example.test/"
            frontier = site_scraper.CrawlFrontier()
            frontier.add("https://example.test/help", 1)
            frontier.add("https://example.test/products/shoe", 10)
            frontier.add("https://example.test/articles/story", 10)
            site_scraper._write_checkpoint(
                path, site_scraper.SiteData(start, pages=[site_scraper.PageData(start)]),
                frontier, set(), {},
            )

            restored = site_scraper._load_checkpoint(path, start, {})

            self.assertIsNotNone(restored)
            self.assertEqual(
                list(restored[1]),
                ["https://example.test/products/shoe", "https://example.test/articles/story",
                 "https://example.test/help"],
            )

    def test_old_string_queue_checkpoints_still_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "crawl.json"
            start = "https://example.test/"
            site_scraper._write_checkpoint(
                str(path), site_scraper.SiteData(start), ["https://example.test/help",
                                                          "https://example.test/products/shoe"],
                set(), {},
            )
            payload = json.loads(path.read_text(encoding="utf-8"))
            payload.pop("frontier_scores")
            path.write_text(json.dumps(payload), encoding="utf-8")

            restored = site_scraper._load_checkpoint(str(path), start, {})

            self.assertIsNotNone(restored)
            self.assertEqual(restored[1].popleft(), "https://example.test/products/shoe")


class ConditionalRequestTests(unittest.TestCase):
    """ETag / Last-Modified conditional requests: a repeat crawl should be able to send back the
    validators a page answered with last time and, when the server confirms nothing changed
    (304 Not Modified), reuse the previous run's page instead of re-reading and re-parsing it."""

    @classmethod
    def setUpClass(cls):
        cls.requests_seen = []
        cls.etag = '"etag-v1"'
        cls.last_modified = "Wed, 21 Oct 2015 07:28:00 GMT"
        cls.body = ("<html><head><title>Home</title></head><body><main><h1>Home</h1>"
                    "<p>" + ("Some stable page content. " * 10) + "</p></main></body></html>")
        owner = cls

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                owner.requests_seen.append({
                    "path": self.path,
                    "if_none_match": self.headers.get("If-None-Match"),
                    "if_modified_since": self.headers.get("If-Modified-Since"),
                })
                if self.path == "/robots.txt":
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if self.headers.get("If-None-Match") == owner.etag:
                    self.send_response(304)
                    self.send_header("ETag", owner.etag)
                    self.end_headers()
                    return
                data = owner.body.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("ETag", owner.etag)
                self.send_header("Last-Modified", owner.last_modified)
                self.end_headers()
                self.wfile.write(data)

        from unittest import mock
        cls._url_validation_patch = mock.patch.object(site_scraper, "_validate_public_url", side_effect=lambda url: url)
        cls._url_validation_patch.start()
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls._url_validation_patch.stop()

    def test_a_fresh_fetch_captures_the_validators_for_next_time(self):
        self.requests_seen.clear()
        site = site_scraper.scrape(self.base + "/", delay=0)
        self.assertEqual(len(site.pages), 1)
        page_request = next(r for r in self.requests_seen if r["path"] == "/")
        self.assertIsNone(page_request["if_none_match"])            # nothing known yet, so nothing was sent
        page_url = site.pages[0].final_url
        self.assertEqual(site.conditional.get(page_url), {"etag": self.etag, "last_modified": self.last_modified})
        self.assertFalse(site.pages[0].not_modified)

    def test_known_validators_are_sent_and_a_304_reuses_the_previous_page(self):
        first = site_scraper.scrape(self.base + "/", delay=0)
        previous_pages = {page.final_url: page for page in first.pages}

        self.requests_seen.clear()
        second = site_scraper.scrape(self.base + "/", delay=0,
                                      conditional=first.conditional, previous_pages=previous_pages)

        page_request = next(r for r in self.requests_seen if r["path"] == "/")
        self.assertEqual(page_request["if_none_match"], self.etag)
        self.assertEqual(len(second.pages), 1)
        self.assertTrue(second.pages[0].not_modified)
        self.assertEqual(second.pages[0].title, "Home")             # reused content, not an empty 304 body
        # the still-good validators are carried forward for the run after this one too
        self.assertEqual(second.conditional.get(second.pages[0].final_url),
                         {"etag": self.etag, "last_modified": self.last_modified})

    def test_a_304_with_no_previous_page_to_reuse_is_a_recorded_failure_not_a_crash(self):
        first = site_scraper.scrape(self.base + "/", delay=0)

        second = site_scraper.scrape(self.base + "/", delay=0, conditional=first.conditional)

        self.assertEqual(len(second.pages), 0)
        self.assertTrue(any(f["reason"] == "not_modified_uncached" for f in second.failures))


class ConditionalCacheTests(unittest.TestCase):
    """``save_conditional_cache``/``load_conditional_cache``: the on-disk file a scheduled
    re-check uses to carry ETag/Last-Modified validators and page content from one run to
    the next, separate run of ``scrape()`` (unlike the mid-crawl resume checkpoint)."""

    def _site(self, conditional):
        page = site_scraper.PageData(
            url="https://example.test/", final_url="https://example.test/", status=200,
            title="Home", text="Hello there.", headings=[(1, "Home")])
        site = site_scraper.SiteData("https://example.test/", pages=[page])
        site.conditional = conditional
        return site

    def test_round_trip_preserves_validators_and_page_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "cache.json")
            site = self._site({"https://example.test/": {"etag": '"v1"', "last_modified": "Mon, 01 Jan 2024 00:00:00 GMT"}})
            site_scraper.save_conditional_cache(path, site)
            conditional, previous_pages = site_scraper.load_conditional_cache(path)
            self.assertEqual(conditional, {"https://example.test/": {"etag": '"v1"', "last_modified": "Mon, 01 Jan 2024 00:00:00 GMT"}})
            self.assertEqual(set(previous_pages), {"https://example.test/"})
            restored = previous_pages["https://example.test/"]
            self.assertEqual(restored.title, "Home")
            self.assertEqual(restored.text, "Hello there.")
            self.assertEqual(restored.headings, [(1, "Home")])

    def test_nothing_is_written_when_the_run_captured_no_validators(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "cache.json")
            site_scraper.save_conditional_cache(path, self._site({}))
            self.assertFalse(Path(path).exists())

    def test_loading_a_missing_file_is_empty_not_an_error(self):
        conditional, previous_pages = site_scraper.load_conditional_cache(
            str(Path(tempfile.mkdtemp()) / "does-not-exist.json"))
        self.assertEqual(conditional, {})
        self.assertEqual(previous_pages, {})

    def test_loading_a_corrupt_or_wrong_version_file_is_empty_not_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cache.json"
            path.write_text("{not json", encoding="utf-8")
            self.assertEqual(site_scraper.load_conditional_cache(str(path)), ({}, {}))
            path.write_text(json.dumps({"version": 2, "conditional": {"x": {}}}), encoding="utf-8")
            self.assertEqual(site_scraper.load_conditional_cache(str(path)), ({}, {}))


class TranslationTests(unittest.TestCase):
    def test_website_data_screens_are_translated_in_every_language(self):
        from localization import LANGUAGES, translate
        for text in ("Website data", "Get data", "How much to read", "Repeat", "Run now", "Scheduled…",
                     "Try a small sample first (no repeats or history comparisons)",
                     "Maximum sample pages (10-25):",
                     "Stop repeating", "Website data saved", "Open the folder now?", "Also save the images",
                     "Many websites…", "History…", "Website history", "Open overview page", "Forget this website", "Use public feeds (RSS/Atom, Shopify, WooCommerce, WordPress)", "SQLite database (.sqlite)", "Clean the data (tidy spaces, real numbers and dates, merge repeated rows)", "Custom rules…", "Test on this page", "Use these rules", "Confidence", "Insert example", "Load from a file…", "Getting website data", "Open folder", "Saved", "Failed"):
            for language in LANGUAGES:
                if language != "English":
                    self.assertNotEqual(translate(text, language), text, (text, language))


class ExportSafetyTests(unittest.TestCase):
    def test_formula_like_text_is_defused_but_numbers_are_kept(self):
        self.assertEqual(site_export.safe_cell("=HYPERLINK(\"http://evil\")"), "'=HYPERLINK(\"http://evil\")")
        self.assertEqual(site_export.safe_cell("@SUM(A1)"), "'@SUM(A1)")
        self.assertEqual(site_export.safe_cell("-5"), "-5")
        self.assertEqual(site_export.safe_cell("+92 300 1234567"), "+92 300 1234567")
        self.assertEqual(site_export.safe_cell("-cmd|' /C calc'!A0"), "'-cmd|' /C calc'!A0")
        self.assertEqual(site_export.safe_cell(None), "")

    def test_no_formats_chosen_is_an_error(self):
        with self.assertRaises(ValueError):
            site_export.export_site(site_scraper.SiteData("http://x.test/"), Path("."), ())

    def test_sheet_names_are_legal_and_unique(self):
        used = set()
        a = site_export._sheet_name("Items: [1]/very long name that goes past thirty one characters", used)
        b = site_export._sheet_name("Items: [1]/very long name that goes past thirty one characters", used)
        self.assertLessEqual(len(a), 31)
        self.assertNotEqual(a.casefold(), b.casefold())
        self.assertNotRegex(a, r"[\[\]\*\?/\\:]")


class AppFlowTests(unittest.TestCase):
    """The paste-a-link flow in the real window (dialogs are answered automatically)."""

    @classmethod
    def setUpClass(cls):
        from unittest import mock
        cls._url_validation_patch = mock.patch.object(site_scraper, "_validate_public_url", side_effect=lambda url: url)
        cls._url_validation_patch.start()
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls._url_validation_patch.stop()

    def setUp(self):
        import os
        import tkinter as tk
        try:
            probe = tk.Tk()
            probe.destroy()
        except tk.TclError:
            self.skipTest("no display")
        from unittest import mock
        app_data = tempfile.TemporaryDirectory()
        self.addCleanup(app_data.cleanup)
        app_data_patch = mock.patch.dict(
            os.environ,
            {
                "APPDATA": app_data.name,
                "LOCALAPPDATA": app_data.name,
                "XDG_DATA_HOME": app_data.name,
            },
        )
        app_data_patch.start()
        self.addCleanup(app_data_patch.stop)
        import app as appmod
        self.tk = tk
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self._close)
        self.app = appmod.DownloaderApp(self.root)
        from unittest import mock
        self.popups = []
        for name, answer in (("showerror", "ok"), ("showinfo", "ok"), ("showwarning", "ok"), ("askyesno", False)):
            patcher = mock.patch(f"tkinter.messagebox.{name}", side_effect=lambda *a, _n=name, _r=answer, **k: self.popups.append((_n, a)) or _r)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.out = Path(tempfile.mkdtemp())
        self.app.destination.set(str(self.out))

    def _close(self):
        try:
            for after_id in self.root.tk.call("after", "info"):
                self.root.tk.call("after", "cancel", after_id)
            self.root.destroy()
        except self.tk.TclError:
            pass

    def _pump(self, seconds):
        import time
        end = time.time() + seconds
        while time.time() < end:
            self.root.update()
            time.sleep(0.02)

    def _pump_until(self, predicate, timeout=15, message="background scraper task did not finish"):
        import time
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.root.update()
            if predicate():
                return
            time.sleep(0.02)
        self.root.update()
        self.assertTrue(predicate(), message)

    def test_website_data_is_a_choice_and_the_sidebar_button_selects_it(self):
        self.app._select_website_data_mode()
        self.assertEqual(self.app.mode.get(), "Website data")

    def test_pasted_link_ends_in_files_in_the_chosen_folder(self):
        from unittest import mock
        shown = []
        settings = {"url": self.base + "/shop", "folder": self.out, "formats": ["xlsx", "md"],
                    "follow": "none", "max_pages": 1, "respect_robots": True}
        with mock.patch("app_site.messagebox.askyesno", side_effect=lambda *a, **k: shown.append(a) or False), \
                mock.patch("app_site.messagebox.showerror", side_effect=lambda *a, **k: shown.append(a)):
            self.app._run_site_scrape(settings)
            # Wait for the real completion callback, not an arbitrary sleep. On Windows,
            # the scraper/export worker can take longer than four seconds under CI load.
            self._pump_until(
                lambda: bool(shown), timeout=30,
                message="scraper did not report success or failure to the UI")
        folders = [p for p in self.out.iterdir() if p.is_dir()]
        self.assertEqual(len(folders), 1, shown)
        self.assertEqual(sorted(p.suffix for p in folders[0].iterdir()), [".md", ".xlsx"])
        self.assertIn("Open the folder", shown[-1][1])

    def test_preview_lets_the_user_choose_which_tables_are_saved(self):
        from unittest import mock
        seen = {}

        def fake_dialog(site, on_done):
            seen["names"] = [d.name for d in site.datasets]
            on_done([d for d in site.datasets if d.kind == "table"])

        settings = {"url": self.base + "/shop", "folder": self.out, "formats": ["json"], "follow": "none",
                    "max_pages": 1, "respect_robots": True, "preview": True}
        with mock.patch("app_site.messagebox.askyesno", return_value=False), \
                mock.patch.object(self.app, "_site_preview_dialog", side_effect=fake_dialog):
            self.app._run_site_scrape(settings)
            self._pump(5)
        self.assertGreaterEqual(len(seen["names"]), 3)
        saved = json.loads(next(self.out.glob("*/*.json")).read_text(encoding="utf-8"))
        self.assertEqual([t["kind"] for t in saved["tables"]], ["table"])

    def test_cancelling_the_preview_saves_nothing(self):
        from unittest import mock
        settings = {"url": self.base + "/shop", "folder": self.out, "formats": ["json"], "follow": "none",
                    "max_pages": 1, "respect_robots": True, "preview": True}
        with mock.patch.object(self.app, "_site_preview_dialog", side_effect=lambda site, on_done: on_done(None)):
            self.app._run_site_scrape(settings)
            self._pump(3)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_preview_window_builds_and_returns_the_selection(self):
        site = site_scraper.scrape(self.base + "/shop")
        got = []
        self.app._site_preview_dialog(site, got.append)
        dialog = [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]
        self._pump(0.3)
        save = [w for f in dialog.winfo_children() if f.winfo_class() == "TFrame" for w in f.winfo_children()
                if "Save" in str(w.cget("text"))][0]
        save.invoke()
        self.assertEqual(len(got), 1)
        self.assertEqual(len(got[0]), len(site.datasets))

    def test_progress_window_shows_counts_and_pause_stop_work(self):
        import threading
        cancel, pause = threading.Event(), threading.Event()
        stats = {"read": 3, "limit": 10, "waiting": 7, "failed": 1}
        state = {"message": "Reading page 4"}
        watcher = self.app._site_progress_window(cancel, pause, stats, state)
        watcher["update"]()
        self._pump(0.2)
        window = watcher["window"]

        def find(root, text):
            for child in root.winfo_children():
                if child.winfo_class() in {"TButton", "Button"} and str(child.cget("text")) == text:
                    return child
                found = find(child, text)
                if found:
                    return found

        shown = [window.tk.globalgetvar(str(w.cget("textvariable"))) for w in window.winfo_children()
                 if w.winfo_class() == "TLabel" and str(w.cget("textvariable"))]
        self.assertTrue(any("3 pages read" in t and "7 waiting" in t and "1 could not be read" in t for t in shown), shown)
        find(window, "Pause").invoke()
        self.assertTrue(pause.is_set())
        find(window, "Resume").invoke()
        self.assertFalse(pause.is_set())
        find(window, "Pause").invoke()
        find(window, "Stop").invoke()
        self.assertTrue(cancel.is_set())
        self.assertFalse(pause.is_set())                      # stopping releases a pause
        watcher["close"]()
        self.assertFalse(window.winfo_exists())

    def test_robots_refusal_is_respected_and_never_offers_to_override(self):
        from unittest import mock
        settings = {"url": self.base + "/private/secret", "folder": self.out, "formats": ["json"],
                    "follow": "none", "max_pages": 1, "respect_robots": True}
        with mock.patch("app_site.messagebox.askyesno") as asked, mock.patch("app_site.messagebox.showinfo") as told:
            self.app._run_site_scrape(settings)
            self._pump(4)
        asked.assert_not_called()
        self.assertIn("asks not to be read", told.call_args[0][0])
        self.assertEqual(list(self.out.iterdir()), [])

    def test_a_blocked_site_shows_a_plain_message(self):
        from unittest import mock
        settings = {"url": self.base + "/blocked", "folder": self.out, "formats": ["json"],
                    "follow": "none", "max_pages": 1, "respect_robots": True}
        with mock.patch("app_site.messagebox.showerror") as shown:
            self.app._run_site_scrape(settings)
            self._pump(3)
        self.assertIn("blocking automated readers", shown.call_args[0][1])
        self.assertEqual(list(self.out.iterdir()), [])

    def test_several_pasted_links_or_an_empty_box_open_the_many_websites_window(self):
        from unittest import mock
        with mock.patch.object(self.app, "_site_batch_dialog") as many, mock.patch.object(self.app, "_site_options_dialog") as one:
            self.app._start_site_scrape("a.test/x, b.test/y")
            self.app._start_site_scrape("")
            self.app._start_site_scrape("c.test/z")
        self.assertEqual(many.call_args_list[0][0][0], "https://a.test/x\nhttps://b.test/y")
        self.assertEqual(many.call_count, 2)
        self.assertEqual(one.call_count, 1)

    def test_many_websites_window_builds_and_starts_the_batch(self):
        from unittest import mock
        started = []
        self.app._site_batch_dialog("https://a.test/1\nhttps://b.test/2", self.out)
        dialog = [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]
        self._pump(0.3)

        def walk(widget):
            yield widget
            for child in widget.winfo_children():
                yield from walk(child)

        self.assertEqual([w for w in walk(dialog) if w.winfo_class() == "TCheckbutton" and "robots" in str(w.cget("text")).lower()], [])
        go = [w for w in walk(dialog) if w.winfo_class() == "TButton" and str(w.cget("text")) == "Get data"][0]
        with mock.patch.object(self.app, "_run_site_batch", side_effect=started.append):
            go.invoke()
        self.assertEqual(started[0]["urls"], ["https://a.test/1", "https://b.test/2"])
        self.assertEqual(started[0]["formats"], ["xlsx", "json"])
        self.assertTrue(started[0]["respect_robots"])

    def test_batch_run_shows_each_site_and_writes_a_summary(self):
        from unittest import mock
        settings = {"urls": [self.base + "/shop", self.base + "/blocked"], "folder": self.out, "formats": ["json"],
                    "follow": "none", "max_pages": 1, "workers": 2, "respect_robots": True,
                    "images": False, "documents": False}
        # Capture the actual worker Future and wait for it directly. This tests the
        # worker's completion contract instead of guessing how long Windows CI needs.
        submitted = []
        original_submit = self.app.executor.submit

        def capture_submit(function, *args, **kwargs):
            future = original_submit(function, *args, **kwargs)
            submitted.append(future)
            return future

        with mock.patch("site_batch.time.sleep", lambda *_: None), \
                mock.patch.object(self.app.executor, "submit", side_effect=capture_submit):
            self.app._run_site_batch(settings)
            self.assertEqual(len(submitted), 1, "batch worker was not submitted")
            submitted[0].result(timeout=30)  # propagates worker exceptions to this test
        self._pump(1)  # process the UI completion callback after the worker has finished
        folders = [p for p in self.out.iterdir() if p.name.startswith("website-batch-")]
        self.assertEqual(len(folders), 1)
        self.assertTrue((folders[0] / "batch-summary.xlsx").is_file())
        self.assertTrue((folders[0] / "batch-summary.md").is_file())
        tree = self.app._site_batch_tree
        statuses = [tree.item(i, "values")[1] for i in tree.get_children()]
        self.assertEqual(statuses, ["Saved", "Failed"])
    def test_an_unfinished_batch_can_be_continued_from_the_window(self):
        from unittest import mock
        import site_batch
        settings = {"urls": [self.base + "/shop", self.base + "/blocked"], "folder": self.out, "formats": ["json"],
                    "follow": "none", "max_pages": 1, "workers": 2, "respect_robots": True,
                    "images": False, "documents": False}
        def finish_batch(folder_count):
            """Pump the window until the newest batch has really finished (a slow computer needs longer than a fixed wait)."""
            for _ in range(80):
                self._pump(0.5)
                found = sorted(p for p in self.out.iterdir() if p.name.startswith("website-batch-"))
                if len(found) < folder_count:
                    continue
                try:
                    done = json.loads((found[-1] / site_batch.PROGRESS_NAME).read_text(encoding="utf-8")).get("finished")
                except (OSError, ValueError):
                    done = False
                if done:
                    self._pump(1.0)                                # let the window show the final statuses
                    return
            self.fail("the batch did not finish")

        with mock.patch("site_batch.time.sleep", lambda *_: None):
            self.app._run_site_batch(settings)
            finish_batch(1)
            folders = [p for p in self.out.iterdir() if p.name.startswith("website-batch-")]
            self.assertEqual(len(folders), 1)
            progress = folders[0] / site_batch.PROGRESS_NAME
            data = json.loads(progress.read_text(encoding="utf-8"))
            self.assertTrue(data["finished"])
            data["finished"] = False                       # pretend the app was closed part way through
            progress.write_text(json.dumps(data), encoding="utf-8")
            with mock.patch("app_site_batch.messagebox.askyesno", return_value=True) as asked:
                self.app._run_site_batch(settings)
                finish_batch(1)
            self.assertEqual(asked.call_count, 1)
            self.assertIn("1 sites are already saved", asked.call_args[0][1])
            self.assertEqual(len([p for p in self.out.iterdir() if p.name.startswith("website-batch-")]), 1)
            tree = self.app._site_batch_tree
            self.assertEqual([tree.item(i, "values")[1] for i in tree.get_children()], ["Saved", "Failed"])
            data["finished"] = False
            progress.write_text(json.dumps(data), encoding="utf-8")
            with mock.patch("app_site_batch.messagebox.askyesno", return_value=False):
                self.app._run_site_batch(settings)             # "no": a fresh run in a new folder
                finish_batch(2)
        self.assertEqual(len([p for p in self.out.iterdir() if p.name.startswith("website-batch-")]), 2)

    def test_custom_rules_end_up_in_the_saved_file_with_confidence(self):
        from unittest import mock
        settings = {"url": self.base + "/shop", "folder": self.out, "formats": ["json"], "follow": "none",
                    "max_pages": 1, "respect_robots": True,
                    "rules_text": "table: Laptops\nitems: .product\nModel: .product-title a\nBrand: .brand\nPage: .product-title a @href",
                    "rules_only": True}
        with mock.patch("app_site.messagebox.askyesno", return_value=False):
            self.app._run_site_scrape(settings)
            self._pump(4)
        data = json.loads(next(self.out.rglob("*.json")).read_text(encoding="utf-8"))
        tables = data["tables"]
        self.assertEqual(
            [table["name"] for table in tables if table.get("kind") not in {"audit", "diagnostics"}],
            ["Laptops"],
        )
        self.assertIn("Crawl coverage", [table["name"] for table in tables])
        self.assertEqual(data["tables"][0]["rows"][1], {"Model": "Beta 15", "Brand": "Bolt", "Page": self.base + "/p/2"})
        self.assertGreater(data["tables"][0]["confidence"], 0.8)

    def test_a_broken_rule_is_explained_before_anything_is_read(self):
        from unittest import mock
        settings = {"url": self.base + "/shop", "folder": self.out, "formats": ["json"], "follow": "none",
                    "max_pages": 1, "respect_robots": True, "rules_text": "Title: div["}
        with mock.patch("app_site.messagebox.showerror") as shown:
            self.app._run_site_scrape(settings)
        self.assertIn("not a valid CSS selector", shown.call_args[0][1])
        self.assertEqual(list(self.out.iterdir()), [])

    def test_rules_window_tests_a_page_and_hands_back_the_rules(self):
        got = []
        self.app._site_rules_dialog(self.root, "table: T\nitems: .product\nModel: .product-title a", False,
                                    self.base + "/shop", lambda text, only: got.append((text, only)))
        dialog = [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]

        def walk(widget):
            yield widget
            for child in widget.winfo_children():
                yield from walk(child)

        def button(label):
            return [w for w in walk(dialog) if w.winfo_class() == "TButton" and str(w.cget("text")) == label][0]

        button("Test on this page").invoke()
        self._pump(2)
        results = [w for w in walk(dialog) if w.winfo_class() == "Text"][-1]
        self.assertIn("T: 4 row(s)", results.get("1.0", "end"))
        button("Use these rules").invoke()
        self.assertEqual(got[0][0].splitlines()[0], "table: T")

    def test_cleaning_gives_real_numbers_in_the_saved_file(self):
        from unittest import mock
        settings = {"url": self.base + "/shop", "folder": self.out, "formats": ["json"], "follow": "none",
                    "max_pages": 1, "respect_robots": True, "clean": True}
        with mock.patch("app_site.messagebox.askyesno", return_value=False):
            self.app._run_site_scrape(settings)
            self._pump(4)
        data = json.loads(next(self.out.rglob("*.json")).read_text(encoding="utf-8"))
        items = next(t for t in data["tables"] if t["kind"] == "items")
        prices = [r["price"] for r in items["rows"]]
        self.assertEqual(prices[:3], [799.0, 999.0, 1249.5])
        self.assertTrue(any("Cleaned" in n for n in data["notes"]))

    def test_options_window_offers_cleaning_by_default(self):
        from unittest import mock
        captured = []
        self.app._site_options_dialog(self.base + "/shop", self.out)
        dialog = [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]
        self._pump(0.2)

        def walk(widget):
            yield widget
            for child in widget.winfo_children():
                yield from walk(child)

        format_labels = [
            str(widget.cget("text"))
            for widget in walk(dialog)
            if widget.winfo_class() == "TCheckbutton"
        ]
        self.assertIn("Word document (.docx)", format_labels)
        go = [w for w in walk(dialog) if w.winfo_class() == "TButton" and str(w.cget("text")) == "Get data"][0]
        markdown_option = [
            widget for widget in walk(dialog)
            if widget.winfo_class() == "TCheckbutton"
            and str(widget.cget("text")).startswith("Convert linked documents and images to Markdown")
        ][0]
        markdown_option.invoke()
        with mock.patch.object(self.app, "_run_site_scrape", side_effect=captured.append):
            go.invoke()
        self.assertTrue(captured[0]["clean"])
        self.assertTrue(captured[0]["use_feeds"])
        self.assertTrue(captured[0]["markdown_assets"])
        self.assertNotIn("docx", captured[0]["formats"])

    def test_saved_profile_applies_selectors_and_monitored_fields_to_the_crawl(self):
        import site_profiles
        from unittest import mock
        profile = site_profiles.from_settings("Demo profile", self.base + "/shop", {
            "follow": "next", "max_pages": 2, "render_js": True,
            "wait_selector": "main", "click_selector": "button.load-more",
            "click_limit": 2, "track_fields": "Price, Stock",
        })
        self.app.history.set_setting(site_profiles.SETTING_KEY, site_profiles.dump([profile]))
        self.app._site_options_dialog(self.base + "/shop", self.out)
        dialog = [widget for widget in self.root.winfo_children() if widget.winfo_class() == "Toplevel"][-1]
        self._pump(0.2)

        def walk(widget):
            yield widget
            for child in widget.winfo_children():
                yield from walk(child)

        buttons = {
            str(widget.cget("text")): widget for widget in walk(dialog)
            if widget.winfo_class() == "TButton"
        }
        buttons["Apply"].invoke()
        captured = []
        with mock.patch.object(self.app, "_run_site_scrape", side_effect=captured.append):
            buttons["Get data"].invoke()

        self.assertEqual(captured[0]["wait_selector"], "main")
        self.assertEqual(captured[0]["click_selector"], "button.load-more")
        self.assertEqual(captured[0]["click_limit"], 2)
        self.assertEqual(captured[0]["track_fields"], ["Price", "Stock"])
        self.assertEqual((captured[0]["follow"], captured[0]["max_pages"]), ("next", 2))

    def test_save_current_profile_persists_for_the_site_host(self):
        import site_profiles
        from unittest import mock
        self.app.history.set_setting(site_profiles.SETTING_KEY, "[]")
        self.app._site_options_dialog(self.base + "/shop", self.out)
        dialog = [widget for widget in self.root.winfo_children() if widget.winfo_class() == "Toplevel"][-1]
        self._pump(0.2)

        def walk(widget):
            yield widget
            for child in widget.winfo_children():
                yield from walk(child)

        button = next(widget for widget in walk(dialog)
                      if widget.winfo_class() == "TButton" and str(widget.cget("text")) == "Save current")
        with mock.patch("app_site.simpledialog.askstring", return_value="Store profile"):
            button.invoke()

        saved = site_profiles.load(self.app.history.get_setting(site_profiles.SETTING_KEY))
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0].name, "Store profile")
        self.assertEqual(saved[0].host, "127.0.0.1")
        dialog.destroy()

    def test_there_is_no_way_to_switch_robots_txt_off(self):
        from unittest import mock

        def walk(widget):
            yield widget
            for child in widget.winfo_children():
                yield from walk(child)

        self.app._site_options_dialog(self.base + "/shop", self.out)
        dialog = [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]
        self._pump(0.2)
        self.assertEqual([w for w in walk(dialog) if w.winfo_class() == "TCheckbutton" and "robots" in str(w.cget("text")).lower()], [])
        captured = []
        go = [w for w in walk(dialog) if w.winfo_class() == "TButton" and str(w.cget("text")) == "Get data"][0]
        with mock.patch.object(self.app, "_run_site_scrape", side_effect=captured.append):
            go.invoke()
        self.assertTrue(captured[0]["respect_robots"])

    def test_an_old_saved_schedule_that_ignored_robots_now_respects_it(self):
        from unittest import mock
        seen = []
        settings = {"url": self.base + "/shop", "folder": self.out, "formats": ["json"], "follow": "none",
                    "max_pages": 1, "respect_robots": False, "_site": site_scraper.SiteData(self.base + "/shop")}
        with mock.patch("app_site.messagebox.askyesno", return_value=False), \
                mock.patch.object(site_scraper, "scrape", side_effect=lambda *a, **k: seen.append(k.get("respect_robots"))):
            self.app._run_site_scrape(settings)
        self.assertTrue(settings["respect_robots"])

    def test_sample_box_uses_selected_page_limit_and_does_not_repeat(self):
        from unittest import mock
        captured = []
        self.app._site_options_dialog(self.base + "/shop", self.out)
        dialog = [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]
        self._pump(0.2)

        def walk(widget):
            yield widget
            for child in widget.winfo_children():
                yield from walk(child)

        site_scope = [
            w for w in walk(dialog)
            if w.winfo_class() == "TRadiobutton"
            and "This page and other pages of the same website" in str(w.cget("text"))
        ]
        self.assertEqual(len(site_scope), 1)
        site_scope[0].invoke()
        page_limits = [
            w for w in walk(dialog)
            if w.winfo_class() == "TSpinbox" and any(
                child.winfo_class() == "TLabel" and str(child.cget("text")) == "Up to"
                for child in w.master.winfo_children()
            )
        ]
        self.assertEqual(len(page_limits), 1)
        page_limits[0].set(25)
        boxes = [w for w in walk(dialog) if w.winfo_class() == "TCheckbutton" and "small sample" in str(w.cget("text"))]
        self.assertEqual(len(boxes), 1)
        boxes[0].invoke()
        sample_counts = [
            w for w in walk(dialog)
            if w.winfo_class() == "TSpinbox" and any(
                child.winfo_class() == "TLabel"
                and "Maximum sample pages" in str(child.cget("text"))
                for child in w.master.winfo_children()
            )
        ]
        self.assertEqual(len(sample_counts), 1)
        sample_counts[0].set(20)
        go = [w for w in walk(dialog) if w.winfo_class() == "TButton" and str(w.cget("text")) == "Get data"][0]
        with mock.patch.object(self.app, "_run_site_scrape", side_effect=captured.append):
            go.invoke()
        self.assertTrue(captured[0]["sample"])
        self.assertEqual(captured[0]["max_pages"], 20)
        self.assertEqual(captured[0]["repeat"], "Don't repeat")

    def test_second_run_says_what_changed_and_writes_changes_md(self):
        from unittest import mock

        def fake(rows):
            def scrape(url, **kw):
                body = "".join(f"<tr><td>{n}</td><td>{p}</td></tr>" for n, p in rows)
                page = site_scraper.parse_page(f"<table><tr><th>Item</th><th>Price</th></tr>{body}</table>", url)
                return site_scraper.SiteData(url, pages=[page], datasets=list(page.datasets))
            return scrape

        asked = []
        settings = {"url": "http://shop.test/list", "folder": self.out, "formats": ["json", "sqlite"], "follow": "none",
                    "max_pages": 1, "respect_robots": True}
        with mock.patch("app_site.messagebox.askyesno", side_effect=lambda *a, **k: asked.append(a[1]) or False):
            with mock.patch.object(site_scraper, "scrape", fake([("Pen", "10"), ("Ink", "30"), ("Cap", "5")])):
                self.app._run_site_scrape(dict(settings))
                self._pump_until(lambda: len(asked) >= 1, message="first history comparison did not finish")
            with mock.patch.object(site_scraper, "scrape", fake([("Pen", "12"), ("Ink", "30"), ("Cup", "7")])):
                self.app._run_site_scrape(dict(settings))
                self._pump_until(lambda: len(asked) >= 2, message="second history comparison did not finish")
        self.assertIn("First run", asked[0])
        self.assertIn("1 new, 1 gone, 1 changed", asked[1])
        folders = sorted(p for p in self.out.iterdir() if p.is_dir() and not p.name.startswith("."))
        self.assertEqual(len(folders), 2)
        self.assertFalse((folders[0] / "changes.md").exists())
        self.assertIn("Cup", (folders[1] / "changes.md").read_text(encoding="utf-8"))
        self.assertTrue(any(f.suffix == ".sqlite" for f in folders[1].iterdir()))

    def test_history_window_lists_runs_shows_changes_and_forgets(self):
        from unittest import mock
        import site_history
        key = site_history.config_key("http://shop.test/", "none", 1)
        db = self.out / site_history.DB_NAME

        def snap(rows):
            return {"address": "x", "read_on": "t", "summary": "s", "tables": [
                {"name": "T", "kind": "table", "source": "", "columns": ["Item", "Price"],
                 "rows": [{"Item": i, "Price": p} for i, p in rows]}]}

        site_history.compare_and_record(db, key, "http://shop.test/", snap([("Pen", "10"), ("Ink", "30")]), self.out / "r1" / "changes.md")
        site_history.compare_and_record(db, key, "http://shop.test/", snap([("Pen", "12"), ("Cap", "5")]), self.out / "r2" / "changes.md")
        self.app._site_history_window(self.out)
        window = [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]
        self._pump(0.4)

        def walk(widget):
            yield widget
            for child in widget.winfo_children():
                yield from walk(child)

        trees = [w for w in walk(window) if w.winfo_class() == "Treeview"]
        sites_tree, runs_tree = trees[0], trees[1]
        self.assertEqual(sites_tree.item("0", "values")[0], "http://shop.test/")
        self.assertEqual(len(runs_tree.get_children()), 2)
        text = [w for w in walk(window) if w.winfo_class() == "Text"][-1]
        self.assertIn("1 new, 1 gone, 1 changed", text.get("1.0", "end"))
        def button(label):
            return [w for w in walk(window) if w.winfo_class() == "TButton" and str(w.cget("text")) == label][0]
        opened = []
        with mock.patch.object(self.app, "_open_path", side_effect=opened.append):
            button("Open overview page").invoke()
        self.assertTrue((self.out / "website-history.html").is_file())
        self.assertEqual(opened[0].name, "website-history.html")
        with mock.patch("app_site_history.messagebox.askyesno", return_value=True):
            button("Forget this website").invoke()
        self._pump(0.2)
        self.assertEqual(site_history.list_sites(db), [])
        self.assertEqual(len(sites_tree.get_children()), 0)

    def test_bad_link_is_refused_before_anything_happens(self):
        from unittest import mock
        with mock.patch("app_site.messagebox.showerror") as shown:
            self.app._start_site_scrape("not a link")
        self.assertTrue(shown.called)

    def test_add_download_in_website_mode_goes_to_the_scraper(self):
        from unittest import mock
        self.app.mode.set("Website data")
        self.app.url_entry.insert(0, self.base + "/shop")
        with mock.patch.object(self.app, "_start_site_scrape") as start:
            self.app.add_download()
        start.assert_called_once_with(self.base + "/shop")


class ScheduleTests(unittest.TestCase):
    def test_due_and_missed_runs_happen_once(self):
        import site_schedule as sc
        item = sc.Schedule(
            "http://x.test/", "/tmp", ["json"], 60, next_run=1000,
            wait_selector="main", click_selector="button.more", click_limit=2,
            track_fields=["Price"], markdown_assets=True,
        )
        self.assertEqual(sc.due([item], now=999), [])
        self.assertEqual(sc.due([item], now=10_000_000), [item])
        sc.mark_run(item, "ok", "a.json", now=10_000_000)
        self.assertEqual(item.next_run, 10_000_000 + 3600)
        self.assertEqual(sc.due([item], now=10_000_001), [])
        again = sc.load(sc.dump([item]))
        self.assertEqual(again[0].url, "http://x.test/")
        self.assertEqual((again[0].wait_selector, again[0].click_selector, again[0].click_limit), (
            "main", "button.more", 2))
        self.assertEqual(again[0].track_fields, ["Price"])
        self.assertTrue(again[0].markdown_assets)
        old_schedule = sc.load(
            '[{"url":"https://old.test/","folder":"/tmp","formats":["json"],"every_minutes":60}]'
        )[0]
        self.assertEqual(old_schedule.track_fields, [])
        self.assertFalse(old_schedule.markdown_assets)
        self.assertEqual(sc.load("not json"), [])

    def test_diff_finds_new_gone_and_changed_rows(self):
        import site_schedule as sc
        def table(rows):
            return {"tables": [{"name": "Items 1", "kind": "items", "columns": ["title", "link", "price"], "rows": rows}]}
        old = table([{"title": "A", "link": "/a", "price": "$1"}, {"title": "B", "link": "/b", "price": "$2"}])
        new = table([{"title": "A", "link": "/a", "price": "$9"}, {"title": "C", "link": "/c", "price": "$3"}])
        changes = sc.diff_tables(old, new)
        self.assertEqual(len(changes[0]["added"]), 1)
        self.assertEqual(len(changes[0]["removed"]), 1)
        self.assertEqual(changes[0]["changed"][0]["fields"], {"price": ("$1", "$9")})
        self.assertEqual(sc.summarize(changes), "1 new, 1 gone, 1 changed")
        self.assertEqual(sc.diff_tables(old, old), [])
        with tempfile.TemporaryDirectory() as tmp:
            report = sc.write_change_report(changes, Path(tmp) / "changes.md", "previous")
            text = report.read_text(encoding="utf-8")
        self.assertIn("$1 → $9", text)


class ChangeDetectionTests(unittest.TestCase):
    def table(self, rows, columns=("title", "link", "price"), name="Items 1", kind="items"):
        return {"name": name, "kind": kind, "columns": list(columns), "rows": rows}

    def diff(self, old, new):
        import site_schedule as sc
        return sc.diff_tables({"tables": old}, {"tables": new})

    def test_duplicate_keys_do_not_lose_rows(self):
        row = lambda price: {"title": "Same", "link": "/a", "price": price}
        old = [self.table([row("$1"), row("$1"), {"title": "B", "link": "/b", "price": "$2"}])]
        new = [self.table([row("$1"), {"title": "B", "link": "/b", "price": "$2"}])]
        changes = self.diff(old, new)
        self.assertEqual(len(changes[0]["removed"]), 1)               # one of the two identical rows went
        self.assertEqual(changes[0]["added"], [])

    def test_blank_keys_fall_back_to_the_whole_row(self):
        old = [self.table([{"title": "A", "link": "", "price": "$1"}, {"title": "B", "link": "", "price": "$2"},
                           {"title": "C", "link": "", "price": "$3"}])]
        new = [self.table([{"title": "A", "link": "", "price": "$1"}, {"title": "C", "link": "", "price": "$3"},
                           {"title": "D", "link": "", "price": "$4"}])]
        change = self.diff(old, new)[0]
        self.assertEqual([r["title"] for r in change["added"]], ["D"])
        self.assertEqual([r["title"] for r in change["removed"]], ["B"])
        self.assertEqual(change["key"], "title")                     # blank links are skipped, titles identify rows

    def test_whole_row_is_used_when_no_column_identifies_rows(self):
        cols = ("city", "country")
        rows = lambda *pairs: [{"city": c, "country": k} for c, k in pairs]
        old = [self.table(rows(("Paris", "FR"), ("Paris", "US"), ("Rome", "IT")), columns=cols)]
        new = [self.table(rows(("Paris", "FR"), ("Rome", "IT"), ("Rome", "US")), columns=cols)]
        change = self.diff(old, new)[0]
        self.assertEqual(change["key"], "(whole row)")
        self.assertEqual([r["country"] for r in change["added"]], ["US"])
        self.assertEqual([(r["city"], r["country"]) for r in change["removed"]], [("Paris", "US")])

    def test_a_repeated_link_column_is_not_used_as_the_key(self):
        rows = lambda prices: [{"title": f"T{i}", "link": "/same-page", "price": p} for i, p in enumerate(prices)]
        change = self.diff([self.table(rows(["$1", "$2", "$3"]))], [self.table(rows(["$1", "$9", "$3"]))])[0]
        self.assertEqual(change["key"], "title")
        self.assertEqual(change["changed"][0]["fields"], {"price": ("$2", "$9")})

    def test_removed_and_new_tables_are_reported(self):
        gone = self.table([{"title": "A", "link": "/a", "price": "$1"}], name="Specs", kind="table")
        fresh = self.table([{"title": "Z", "link": "/z", "price": "$1"}], name="Reviews", kind="table",
                           columns=("title", "link", "price"))
        fresh["columns"] = ["Reviewer", "Stars"]
        fresh["rows"] = [{"Reviewer": "x", "Stars": "5"}]
        changes = self.diff([gone], [fresh])
        statuses = {c["table"]: c["status"] for c in changes}
        self.assertEqual(statuses, {"Reviews": "table_added", "Specs": "table_removed"})
        import site_schedule as sc
        self.assertIn("1 table(s) gone", sc.summarize(changes))

    def test_changed_columns_are_reported_and_common_columns_still_compared(self):
        old = [self.table([{"title": "A", "link": "/a", "price": "$1"}, {"title": "B", "link": "/b", "price": "$2"}])]
        new = [self.table([{"title": "A", "link": "/a", "stock": "5"}, {"title": "B", "link": "/b", "stock": "0"},
                           {"title": "C", "link": "/c", "stock": "1"}], columns=("title", "link", "stock"))]
        change = self.diff(old, new)[0]
        self.assertEqual(change["status"], "schema_changed")
        self.assertEqual(change["schema"], {"added_columns": ["stock"], "removed_columns": ["price"]})
        self.assertEqual([r["title"] for r in change["added"]], ["C"])

    def test_renamed_table_with_same_columns_is_still_matched(self):
        old = [self.table([{"title": "A", "link": "/a", "price": "$1"}], name="Items 1 (grid)")]
        new = [self.table([{"title": "A", "link": "/a", "price": "$2"}], name="Items 1 (products)")]
        changes = self.diff(old, new)
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0]["status"], "changed")
        self.assertEqual(changes[0]["changed"][0]["fields"], {"price": ("$1", "$2")})

    def test_identical_runs_have_no_changes_and_report_is_readable(self):
        import site_schedule as sc
        t = [self.table([{"title": "A", "link": "/a", "price": "$1"}])]
        self.assertEqual(self.diff(t, t), [])
        changes = self.diff(t, [self.table([{"title": "A", "link": "/a", "price": "$5"}], columns=("title", "link", "price"))])
        with tempfile.TemporaryDirectory() as tmp:
            text = sc.write_change_report(changes, Path(tmp) / "c.md", "old").read_text(encoding="utf-8")
        self.assertIn("$1 → $5", text)
        self.assertIn("rows matched by link", text)

    def test_monitoring_filter_reports_only_selected_fields_and_related_tables(self):
        import site_schedule as sc
        old_item = self.table(
            [{"title": "Pen", "link": "/pen", "price": "$1", "stock": "8"},
             {"title": "Ink", "link": "/ink", "price": "$2", "stock": "4"}],
            columns=("title", "link", "price", "stock"))
        new_item = self.table(
            [{"title": "Pen", "link": "/pen", "price": "$3", "stock": "0"},
             {"title": "Cap", "link": "/cap", "price": "$4", "stock": "2"}],
            columns=("title", "link", "price", "stock"))
        old_diagnostics = self.table([{"Finding": "OK"}], columns=("Finding",), name="Crawl diagnostics")
        new_diagnostics = self.table([{"Finding": "Warning"}], columns=("Finding",), name="Crawl diagnostics")

        changes = sc.diff_tables(
            {"tables": [old_item, old_diagnostics]},
            {"tables": [new_item, new_diagnostics]},
            track_fields=["PRICE"],
        )

        self.assertEqual([change["table"] for change in changes], ["Items 1"])
        self.assertEqual(changes[0]["changed"][0]["fields"], {"price": ("$1", "$3")})
        self.assertNotIn("stock", changes[0]["changed"][0]["fields"])
        self.assertTrue(all("stock" not in row for row in changes[0]["added"] + changes[0]["removed"]))
        self.assertEqual(len(changes[0]["added"]), 1)
        self.assertEqual(len(changes[0]["removed"]), 1)

    def test_crawl_audit_tables_do_not_appear_as_site_content_changes(self):
        import site_schedule as sc
        old_tables = [
            self.table([{"target": "/old"}], columns=("target",), name="Crawl coverage", kind="audit"),
            self.table([{"Finding": "No issues"}], columns=("Finding",), name="Crawl diagnostics",
                       kind="diagnostics"),
        ]
        new_tables = [
            self.table([{"target": "/new"}], columns=("target",), name="Crawl coverage", kind="audit"),
            self.table([{"Finding": "One warning"}], columns=("Finding",), name="Crawl diagnostics",
                       kind="diagnostics"),
        ]
        self.assertEqual(
            sc.diff_tables({"tables": old_tables}, {"tables": new_tables}),
            [],
        )


class ScheduledRunFlowTests(AppFlowTests):
    def test_repeat_registers_then_next_run_reports_changes(self):
        from unittest import mock
        import site_schedule as sc
        original = ROUTES["/shop"]
        self.addCleanup(lambda: ROUTES.__setitem__("/shop", original))
        settings = {"url": self.base + "/shop", "folder": self.out, "formats": ["json"], "follow": "none",
                    "max_pages": 1, "respect_robots": True, "repeat": "Every day"}
        with mock.patch("app_site.messagebox.askyesno", return_value=False):
            self.app._run_site_scrape(settings)
            self._pump_until(lambda: len(self.app._site_schedules()) == 1,
                             message="initial scheduled scrape did not register its schedule")
        schedules = self.app._site_schedules()
        self.assertEqual(len(schedules), 1)
        self.assertEqual(schedules[0].every_minutes, 1440)
        ROUTES["/shop"] = (original[0], original[1].replace("$799.00", "$699.00").replace("Delta 17", "Omega 19").replace("/p/4", "/p/9"))
        initial_last_run = schedules[0].last_run
        schedules[0].next_run = 0
        self.app._site_schedules_save(schedules)
        self.app._site_schedule_tick()
        self._pump_until(lambda: bool(self.app._site_schedules()) and
                         self.app._site_schedules()[0].last_run > initial_last_run,
                         message="scheduled follow-up scrape did not finish")
        done = self.app._site_schedules()[0]
        self.assertIn("1 new, 1 gone, 1 changed", done.last_result)
        report = list(self.out.glob("*/changes.md"))
        self.assertEqual(len(report), 1)
        self.assertIn("$799.00 → $699.00", report[0].read_text(encoding="utf-8"))
        self.assertGreater(done.next_run, __import__("time").time())

    def test_second_scheduled_run_sends_the_known_etag_and_reuses_the_page(self):
        """The piece that was missing before: the conditional-request support in
        site_scraper.py already let a crawl send back a page's previous ETag and reuse it
        on a 304, but nothing in the app called it for a repeating schedule, so a scheduled
        re-check re-read every page from scratch every single time. Uses the shared
        "/etag-page" route (see Handler.do_GET) so this needs no server or app of its own."""
        from unittest import mock
        settings = {"url": self.base + "/etag-page", "folder": self.out, "formats": ["json"], "follow": "none",
                    "max_pages": 1, "respect_robots": True, "repeat": "Every day"}
        ETAG_REQUESTS_SEEN.clear()
        with mock.patch("app_site.messagebox.askyesno", return_value=False):
            self.app._run_site_scrape(settings)
            self._pump_until(lambda: len(self.app._site_schedules()) == 1,
                             message="initial scheduled scrape did not register its schedule")
        self.assertEqual(ETAG_REQUESTS_SEEN, [None])          # nothing known yet on the very first run
        cache_files = list((self.out / ".site_checkpoints").glob("*.conditional.json"))
        self.assertEqual(len(cache_files), 1, "the first scheduled run should have saved a conditional cache")

        schedules = self.app._site_schedules()
        initial_last_run = schedules[0].last_run
        schedules[0].next_run = 0
        self.app._site_schedules_save(schedules)
        ETAG_REQUESTS_SEEN.clear()
        self.app._site_schedule_tick()
        self._pump_until(lambda: bool(self.app._site_schedules()) and
                         self.app._site_schedules()[0].last_run > initial_last_run,
                         message="scheduled follow-up scrape did not finish")

        self.assertEqual(ETAG_REQUESTS_SEEN, [ETAG_PAGE_VALUE], "the second run should send back the saved ETag")
        done = self.app._site_schedules()[0]
        self.assertNotIn("Failed", done.last_result)
        exported = sorted(self.out.glob("*/*.json"))          # the later run's folder sorts last
        saved = json.loads(exported[-1].read_text(encoding="utf-8"))
        self.assertEqual(saved["pages"][0]["title"], "Home")  # reused content survived the 304, not lost


class FetchBudgetTests(unittest.TestCase):
    def _response(self, chunks, headers=None):
        from unittest.mock import Mock
        response = Mock()
        response.headers = headers or {"Content-Type": "text/html"}
        response.encoding = "utf-8"
        response.status_code = 200
        response.url = "https://example.test/"
        response.iter_content.return_value = iter(chunks)
        return response

    def test_oversized_page_is_rejected_instead_of_silently_truncated(self):
        from unittest import mock
        fetcher = site_scraper.Fetcher(respect_robots=False)
        response = self._response([b"1234", b"5678"])
        with mock.patch.object(site_scraper, "_validate_public_url", side_effect=lambda url: url), \
             mock.patch.object(fetcher.session, "get", return_value=response), \
             mock.patch.object(site_scraper, "MAX_PAGE_BYTES", 6):
            with self.assertRaises(ScrapeError) as caught:
                fetcher.get("https://example.test/")
        self.assertEqual(caught.exception.reason, "size_limit")
        response.close.assert_called_once()

    def test_declared_oversized_page_is_rejected_before_body_read(self):
        from unittest import mock
        fetcher = site_scraper.Fetcher(respect_robots=False)
        response = self._response([], {"Content-Type": "text/html", "Content-Length": "99"})
        with mock.patch.object(site_scraper, "_validate_public_url", side_effect=lambda url: url), \
             mock.patch.object(fetcher.session, "get", return_value=response), \
             mock.patch.object(site_scraper, "MAX_PAGE_BYTES", 10):
            with self.assertRaises(ScrapeError) as caught:
                fetcher.get("https://example.test/")
        self.assertEqual(caught.exception.reason, "size_limit")
        response.iter_content.assert_not_called()
        response.close.assert_called_once()

    def test_total_crawl_response_budget_is_enforced_across_pages(self):
        from unittest import mock
        fetcher = site_scraper.Fetcher(respect_robots=False)
        fetcher.byte_limit = 6
        first = self._response([b"1234"])
        second = self._response([b"5678"])
        with mock.patch.object(site_scraper, "_validate_public_url", side_effect=lambda url: url), \
             mock.patch.object(fetcher.session, "get", side_effect=[first, second]), \
             mock.patch.object(site_scraper, "MAX_PAGE_BYTES", 10):
            fetcher.get("https://example.test/one")
            with self.assertRaises(ScrapeError) as caught:
                fetcher.get("https://example.test/two")
        self.assertEqual(caught.exception.reason, "crawl_budget")
        self.assertEqual(fetcher.bytes_read, 4)
        second.close.assert_called_once()



class URLSafetyTests(unittest.TestCase):
    def _public_dns(self, host, port, type=None):
        return [(None, None, None, None, ("93.184.216.34", port))]

    def _private_dns(self, host, port, type=None):
        return [(None, None, None, None, ("10.0.0.8", port))]

    def test_rejects_localhost_private_ip_and_url_credentials(self):
        for url in ("http://127.0.0.1/", "http://[::1]/", "http://localhost/",
                    "http://user:pass@example.com/"):
            with self.subTest(url=url), self.assertRaises(ScrapeError) as caught:
                site_scraper._validate_public_url(url)
            self.assertEqual(caught.exception.reason, "unsafe_url")

    def test_rejects_hostname_resolving_to_private_address(self):
        from unittest import mock
        with mock.patch.object(site_scraper.socket, "getaddrinfo", side_effect=self._private_dns):
            with self.assertRaises(ScrapeError) as caught:
                site_scraper._validate_public_url("https://private.example/")
        self.assertEqual(caught.exception.reason, "unsafe_url")

    def test_rejects_mixed_public_and_private_dns_answers(self):
        from unittest import mock
        def mixed(host, port, type=None):
            return self._public_dns(host, port, type) + self._private_dns(host, port, type)
        with mock.patch.object(site_scraper.socket, "getaddrinfo", side_effect=mixed):
            with self.assertRaises(ScrapeError):
                site_scraper._validate_public_url("https://mixed.example/")

    def test_accepts_public_dns_answer(self):
        from unittest import mock
        with mock.patch.object(site_scraper.socket, "getaddrinfo", side_effect=self._public_dns):
            self.assertEqual(site_scraper._validate_public_url("https://public.example/"),
                             "https://public.example/")

class SafeProxyConnectionTests(unittest.TestCase):
    def test_connect_uses_the_exact_address_from_its_single_dns_lookup(self):
        import socket
        from unittest import mock

        checked = ("203.0.113.17", 443)
        records = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", checked)]
        upstream = mock.Mock()
        with mock.patch.object(site_render_proxy.socket, "getaddrinfo", return_value=records) as resolve:
            with mock.patch.object(site_render_proxy, "is_allowed", return_value=True):
                with mock.patch.object(site_render_proxy.socket, "socket", return_value=upstream):
                    result = site_render_proxy.SafeProxy()._connect("public.example", 443)
        self.assertIs(result, upstream)
        resolve.assert_called_once_with("public.example", 443, type=socket.SOCK_STREAM)
        upstream.connect.assert_called_once_with(checked)

    def test_private_dns_answer_is_rejected_before_socket_creation(self):
        import socket
        from unittest import mock

        records = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
        with mock.patch.object(site_render_proxy.socket, "getaddrinfo", return_value=records):
            with mock.patch.object(site_render_proxy, "is_allowed", return_value=False):
                with mock.patch.object(site_render_proxy.socket, "socket") as make_socket:
                    with self.assertRaises(site_render_proxy._Blocked):
                        site_render_proxy.SafeProxy()._connect("private.example", 443)
        make_socket.assert_not_called()

    def test_dns_lookup_failure_is_upstream_error_not_policy_block(self):
        import socket
        from unittest import mock

        with mock.patch.object(site_render_proxy.socket, "getaddrinfo", side_effect=socket.gaierror("no answer")):
            with self.assertRaises(site_render_proxy._UpstreamConnectError):
                site_render_proxy.SafeProxy()._connect("missing.example", 443)

    def test_failed_connect_to_permitted_address_is_upstream_error(self):
        import socket
        from unittest import mock

        records = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("203.0.113.18", 443))]
        upstream = mock.Mock()
        upstream.connect.side_effect = OSError("connection refused")
        with mock.patch.object(site_render_proxy.socket, "getaddrinfo", return_value=records):
            with mock.patch.object(site_render_proxy, "is_allowed", return_value=True):
                with mock.patch.object(site_render_proxy.socket, "socket", return_value=upstream):
                    with self.assertRaises(site_render_proxy._UpstreamConnectError):
                        site_render_proxy.SafeProxy()._connect("public.example", 443)
        upstream.close.assert_called_once()
