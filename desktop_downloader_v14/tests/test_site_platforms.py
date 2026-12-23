"""Shopify / WooCommerce / WordPress feeds."""
import http.server
import json
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_platforms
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


STATE = {"kind": "shopify", "robots": "", "feed_status": 200, "requests": []}

SHOPIFY_HOME = '<html><head><title>Shop</title><script src="https://cdn.shopify.com/s/x.js"></script></head><body><main><h1>Home</h1><a href="/collections/all">All</a></main></body></html>'
WOO_HOME = '<html><head><title>Woo</title></head><body class="woocommerce home"><main><h1>Home</h1></main></body></html>'
WP_HOME = '<html><head><title>Blog</title><meta name="generator" content="WordPress 6.4"><link rel="stylesheet" href="/wp-content/x.css"></head><body><main><h1>Blog</h1></main></body></html>'
DRUPAL_HOME = '<html><head><title>News</title><meta name="generator" content="Drupal 10"></head><body><main><h1>News</h1></main></body></html>'
MAGENTO_HOME = '<html><head><title>Store</title><script type="text/x-magento-init">{}</script></head><body><main><h1>Store</h1></main></body></html>'
PLAIN = "<html><head><title>Plain</title></head><body><main><h1>Plain</h1><p>Hello there friend.</p></main></body></html>"


def shopify_products(n):
    return [{"title": f"Item {i}", "vendor": "Acme", "product_type": "Gadget", "handle": f"item-{i}", "tags": ["a", "b"],
             "published_at": "2024-01-05T10:00:00Z", "updated_at": "2024-02-06T10:00:00Z",
             "variants": [{"price": "19.99", "compare_at_price": "24.99" if i % 2 else None, "available": i % 3 != 0, "sku": f"S{i}"},
                          {"price": "29.00", "compare_at_price": None, "available": False, "sku": ""}],
             "images": [{"src": f"https://cdn.example/i{i}.jpg"}]} for i in range(n)]


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, body, ctype="application/json", status=200):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parts = urlsplit(self.path)
        query = parse_qs(parts.query)
        STATE["requests"].append(self.path)
        page = int(query.get("page", ["1"])[0])
        current_page = int(query.get("searchCriteria[currentPage]", ["1"])[0])
        if parts.path == "/robots.txt":
            return self.send(STATE["robots"], "text/plain", 200 if STATE["robots"] else 404)
        feed = (
            parts.path in (
                "/products.json", "/wp-json/wc/store/v1/products", "/wp-json/wp/v2/posts",
                "/jsonapi/node/article", "/rest/V1/products",
            )
            or parts.path.endswith("/products.json")
        )
        if feed:
            if STATE["feed_status"] != 200:
                return self.send("{}", status=STATE["feed_status"])
            if parts.path.endswith("/products.json"):
                everything = shopify_products(253)
                return self.send(json.dumps({"products": everything[(page - 1) * 250: page * 250]}))
            if "wc/store" in parts.path:
                prods = [{"name": f"Mug &amp; {i}", "prices": {"price": str(1999 + i), "regular_price": "2500", "sale_price": str(1999 + i),
                          "currency_code": "USD", "currency_minor_unit": 2}, "is_in_stock": True, "sku": f"M{i}",
                          "categories": [{"name": "Kitchen"}], "average_rating": "4.5", "review_count": 3,
                          "short_description": "<p>Nice <b>mug</b></p>", "permalink": f"http://x/m{i}", "images": [{"src": "http://x/i.jpg"}]}
                         for i in range(3)]
                return self.send(json.dumps(prods if page == 1 else []))
            if parts.path == "/jsonapi/node/article":
                articles = [{
                    "id": "article-1",
                    "attributes": {
                        "title": "Public Drupal story",
                        "created": "2026-01-02T08:00:00",
                        "changed": "2026-01-03T09:00:00",
                        "status": True,
                        "body": {"summary": "<p>Story summary</p>", "value": "<p>Full story</p>"},
                    },
                    "links": {"self": {"href": "http://x/jsonapi/node/article/article-1"}},
                }]
                return self.send(json.dumps({"data": articles if page == 1 else []}))
            if parts.path == "/rest/V1/products":
                products = [{
                    "id": 4, "name": "Public Magento item", "sku": "M-4", "price": 14.5,
                    "type_id": "simple", "status": 1, "visibility": 4,
                    "custom_attributes": [
                        {"attribute_code": "manufacturer", "value": "Acme"},
                        {"attribute_code": "description", "value": "<p>Item details</p>"},
                    ],
                }]
                return self.send(json.dumps({"items": products if current_page == 1 else []}))
            posts = [{"id": 1, "date": "2024-03-01T08:00:00", "modified": "2024-03-02T08:00:00", "link": "http://x/p1",
                      "title": {"rendered": "Hello &amp; welcome"}, "excerpt": {"rendered": "<p>First post.</p>"}}]
            return self.send(json.dumps(posts if page == 1 else []))
        home = {
            "shopify": SHOPIFY_HOME, "woo": WOO_HOME, "wp": WP_HOME,
            "drupal": DRUPAL_HOME, "magento": MAGENTO_HOME, "plain": PLAIN,
        }[STATE["kind"]]
        self.send(home, "text/html")


class PlatformTests(unittest.TestCase):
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
        STATE.update(kind="shopify", robots="", feed_status=200, requests=[])

    def scrape(self, path="/", follow="site", **kw):
        fetcher = site_scraper.Fetcher()
        fetcher.wait = lambda s: None
        return site_scraper.scrape(self.base + path, follow=follow, max_pages=2, delay=0, fetcher=fetcher, use_sitemap=False, **kw)

    @staticmethod
    def feed(site):
        return next(
            d for d in site.datasets
            if d.kind == "structured" and d.source.endswith("feed)")
        )

    def test_detection(self):
        self.assertEqual(site_platforms.detect(SHOPIFY_HOME), "shopify")
        self.assertEqual(site_platforms.detect(WOO_HOME), "woocommerce")
        self.assertEqual(site_platforms.detect(WP_HOME), "wordpress")
        self.assertEqual(site_platforms.detect(DRUPAL_HOME), "drupal")
        self.assertEqual(site_platforms.detect(MAGENTO_HOME), "magento")
        self.assertEqual(site_platforms.detect(PLAIN), "")

    def test_shopify_feed_gives_every_product_across_pages(self):
        site = self.scrape(use_feeds=True)
        table = self.feed(site)
        self.assertEqual(table.name, "Products (Shopify feed)")
        self.assertEqual(len(table.rows), 253)                                   # 250 + 3: two feed pages
        first = dict(zip(table.headers, table.rows[1]))
        self.assertEqual((first["Title"], first["Price"], first["Compare-at price"], first["In stock"], first["SKU"]),
                         ("Item 1", "19.99", "24.99", "yes", "S1"))
        self.assertEqual(first["URL"], self.base + "/products/item-1")
        self.assertEqual(first["Updated"], "2024-02-06")
        self.assertGreater(table.confidence, 0.7)
        self.assertTrue(any("Recognised a Shopify site and read 253" in n for n in site.notes))

    def test_collection_url_uses_the_collection_feed(self):
        self.scrape("/collections/shoes", use_feeds=True)
        self.assertTrue(any(r.startswith("/collections/shoes/products.json") for r in STATE["requests"]))

    def test_woocommerce_prices_and_text(self):
        STATE["kind"] = "woo"
        table = self.feed(self.scrape(use_feeds=True))
        row = dict(zip(table.headers, table.rows[0]))
        self.assertEqual(table.name, "Products (WooCommerce feed)")
        self.assertEqual((row["Title"], row["Price"], row["Regular price"], row["Currency"], row["Description"]),
                         ("Mug & 0", "19.99", "25.00", "USD", "Nice mug"))

    def test_wordpress_posts(self):
        STATE["kind"] = "wp"
        table = self.feed(self.scrape(use_feeds=True))
        self.assertEqual(table.rows[0][:3], ["Hello & welcome", "2024-03-01", "2024-03-02"])
        self.assertEqual(table.rows[0][3], "First post.")

    def test_drupal_public_jsonapi_feed(self):
        STATE["kind"] = "drupal"
        table = self.feed(self.scrape(use_feeds=True))
        self.assertEqual(table.name, "Articles (Drupal JSON:API)")
        row = dict(zip(table.headers, table.rows[0]))
        self.assertEqual((row["Title"], row["Published"], row["Summary"], row["ID"]),
                         ("Public Drupal story", "2026-01-02", "Story summary", "article-1"))

    def test_magento_anonymous_rest_feed(self):
        STATE["kind"] = "magento"
        table = self.feed(self.scrape(use_feeds=True))
        self.assertEqual(table.name, "Products (Magento REST)")
        row = dict(zip(table.headers, table.rows[0]))
        self.assertEqual((row["Name"], row["SKU"], row["Price"], row["Brand"], row["Description"]),
                         ("Public Magento item", "M-4", "14.50", "Acme", "Item details"))
        self.assertTrue(any("searchCriteria%5BcurrentPage%5D" in path for path in STATE["requests"]))

    def test_off_by_default_and_for_single_page_mode(self):
        self.assertFalse(any(d.name.endswith("feed)") for d in self.scrape().datasets))
        self.assertFalse(any(d.name.endswith("feed)") for d in self.scrape(follow="none", use_feeds=True).datasets))
        self.assertFalse(any("products.json" in r for r in STATE["requests"]))

    def test_unknown_site_and_missing_feed_fall_back_quietly(self):
        STATE["kind"] = "plain"
        site = self.scrape(use_feeds=True)
        self.assertFalse(any("feed" in n for n in site.notes))
        STATE.update(kind="shopify", feed_status=404)
        site = self.scrape(use_feeds=True)
        self.assertFalse(any(d.name.endswith("feed)") for d in site.datasets))
        self.assertTrue(site.pages)                                              # normal pages still read

    def test_robots_that_forbid_the_feed_are_obeyed_and_explained(self):
        STATE["robots"] = "User-agent: *\nDisallow: /products.json\n"
        site = self.scrape(use_feeds=True)
        self.assertFalse(any(d.name.endswith("feed)") for d in site.datasets))
        self.assertTrue(any("robots.txt asks not to read the data feed" in n for n in site.notes))
        self.assertFalse(any(r.startswith("/products.json") for r in STATE["requests"]))

    def test_feed_works_with_cleaning_and_rows_become_numbers(self):
        site = self.scrape(use_feeds=True, clean=True)
        table = self.feed(site)
        self.assertTrue(any(t.startswith("number") for t in table.types))


if __name__ == "__main__":
    unittest.main()
