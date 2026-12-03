"""Known website platforms: read their public product / post feeds instead of guessing from layout.

Shopify, WooCommerce and WordPress sites publish a machine-readable feed of their products or
posts at a standard address.  When one exists it is more complete and more exact than any layout
guessing (real prices, stock, SKUs, dates).  The feed is fetched through the same polite,
robots-respecting, address-checked fetcher as normal pages; if anything about it is unavailable
the normal page reading simply stands.
"""
from __future__ import annotations

import json
import re
from html import unescape
from urllib.parse import urlsplit

from site_scraper import Dataset, Fetcher, RobotsDisallowed, ScrapeError, score_dataset

MAX_FEED_ITEMS = 2000
MAX_FEED_REQUESTS = 25


def detect(html: str) -> str:
    """'shopify' | 'woocommerce' | 'wordpress' | '' from the markers in a page's source."""
    low = (html or "")[:400_000].casefold()
    if "cdn.shopify.com" in low or "shopify.theme" in low or ".myshopify.com" in low:
        return "shopify"
    if "woocommerce" in low:
        return "woocommerce"
    if "wp-content/" in low or "wp-json" in low or 'content="wordpress' in low:
        return "wordpress"
    return ""


def _plain(html: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", html or "")).split())


def _json(fetcher: Fetcher, url: str):
    _final, status, _kind, text = fetcher.get(url)
    if status != 200:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def _money(value) -> str:
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return ""


def _paged(fetcher: Fetcher, url_for_page, extract, per_page: int, delay: float, report) -> list:
    items: list = []
    for page in range(1, MAX_FEED_REQUESTS + 1):
        data = _json(fetcher, url_for_page(page))
        batch = extract(data)
        if not batch:
            break
        items.extend(i for i in batch if isinstance(i, dict))          # ignore anything that is not a record
        report(f"Reading the site's data feed: {len(items)} items so far")
        if len(batch) < per_page or len(items) >= MAX_FEED_ITEMS:
            break
        fetcher.wait(delay)
    return items[:MAX_FEED_ITEMS]


# ----------------------------------------------------------------------- Shopify
def _shopify(fetcher, origin: str, path: str, delay: float, report):
    handle = re.match(r"^/collections/([^/?#]+)", path)
    base = f"{origin}/collections/{handle.group(1)}/products.json" if handle and handle.group(1) != "all" else f"{origin}/products.json"
    items = _paged(fetcher, lambda n: f"{base}?limit=250&page={n}",
                   lambda d: d.get("products") if isinstance(d, dict) else None, 250, delay, report)
    headers = ["Title", "Vendor", "Type", "Price", "Compare-at price", "In stock", "SKU", "Variants", "Tags",
               "URL", "Image", "Published", "Updated"]
    rows = []
    for p in items:
        variants = p.get("variants") or []
        prices = [float(v["price"]) for v in variants if str(v.get("price", "")).replace(".", "", 1).isdigit()]
        compare = [float(v["compare_at_price"]) for v in variants if str(v.get("compare_at_price") or "").replace(".", "", 1).isdigit()]
        images = p.get("images") or []
        tags = p.get("tags")
        rows.append([
            (p.get("title") or ""), (p.get("vendor") or ""), (p.get("product_type") or ""),
            _money(min(prices)) if prices else "", _money(min(compare)) if compare else "",
            "yes" if any(v.get("available") for v in variants) else "no",
            next((v.get("sku") for v in variants if v.get("sku")), ""), str(len(variants)),
            ", ".join(tags) if isinstance(tags, list) else str(tags or ""),
            f"{origin}/products/{p.get('handle', '')}" if p.get("handle") else "",
            (images[0].get("src") if images and isinstance(images[0], dict) else "") or "",
            str(p.get("published_at") or "")[:10], str(p.get("updated_at") or "")[:10]])
    return "Products (Shopify feed)", headers, rows


# -------------------------------------------------------------------- WooCommerce
def _woocommerce(fetcher, origin: str, path: str, delay: float, report):
    items = _paged(fetcher, lambda n: f"{origin}/wp-json/wc/store/v1/products?per_page=100&page={n}",
                   lambda d: d if isinstance(d, list) else None, 100, delay, report)
    headers = ["Title", "Price", "Regular price", "Sale price", "Currency", "In stock", "SKU", "Categories",
               "Rating", "Reviews", "Description", "URL", "Image"]
    rows = []
    for p in items:
        prices = p.get("prices") or {}
        minor = int(prices.get("currency_minor_unit", 2) or 0)

        def amount(key):
            raw = prices.get(key)
            try:
                return _money(int(raw) / (10 ** minor)) if raw not in (None, "") else ""
            except (TypeError, ValueError):
                return ""

        images = p.get("images") or []
        rows.append([
            _plain(p.get("name", "")), amount("price"), amount("regular_price"), amount("sale_price"),
            prices.get("currency_code", ""), "yes" if p.get("is_in_stock") else "no", p.get("sku", "") or "",
            ", ".join(_plain(c.get("name", "")) for c in (p.get("categories") or []) if isinstance(c, dict)),
            str(p.get("average_rating", "") or ""), str(p.get("review_count", "") or ""),
            _plain(p.get("short_description", ""))[:300], p.get("permalink", ""),
            (images[0].get("src") if images and isinstance(images[0], dict) else "") or ""])
    return "Products (WooCommerce feed)", headers, rows


# --------------------------------------------------------------------- WordPress
def _wordpress(fetcher, origin: str, path: str, delay: float, report):
    fields = "id,date,modified,link,title,excerpt"
    items = _paged(fetcher, lambda n: f"{origin}/wp-json/wp/v2/posts?per_page=100&page={n}&_fields={fields}",
                   lambda d: d if isinstance(d, list) else None, 100, delay, report)
    headers = ["Title", "Published", "Updated", "Summary", "URL"]
    rows = [[_plain((p.get("title") or {}).get("rendered", "")), str(p.get("date", ""))[:10],
             str(p.get("modified", ""))[:10], _plain((p.get("excerpt") or {}).get("rendered", ""))[:400],
             p.get("link", "")] for p in items]
    return "Posts (WordPress feed)", headers, rows


_READERS = {"shopify": _shopify, "woocommerce": _woocommerce, "wordpress": _wordpress}
_LABEL = {"shopify": "Shopify", "woocommerce": "WooCommerce", "wordpress": "WordPress"}


def read_feed(fetcher: Fetcher, platform: str, start_url: str, delay: float = 1.0, report=None) -> tuple[list[Dataset], list[str]]:
    """(datasets, notes).  Never raises for an unavailable feed: the page-by-page result stands."""
    reader = _READERS.get(platform)
    if not reader:
        return [], []
    report = report or (lambda _m: None)
    parts = urlsplit(start_url)
    origin = f"{parts.scheme}://{parts.netloc}"
    label = _LABEL[platform]
    try:
        name, headers, rows = reader(fetcher, origin, parts.path or "/", max(0.0, delay), report)
    except RobotsDisallowed:
        return [], [f"This looks like a {label} site, but its robots.txt asks not to read the data feed, so pages were used instead."]
    except (AttributeError, TypeError, ValueError, KeyError, IndexError):
        return [], [f"This looks like a {label} site, but its data feed was in an unexpected format; pages were used instead."]
    except ScrapeError as error:
        if error.reason == "cancelled":
            return [], []
        return [], [f"This looks like a {label} site, but its data feed could not be read ({error}); pages were used instead."]
    if not rows:
        return [], []
    dataset = Dataset(name, "structured", headers, rows, f"{origin} ({label} feed)")
    score_dataset(dataset)
    return [dataset], [f"Recognised a {label} site and read {len(rows)} item(s) from its public data feed "
                       "(more complete than reading the pages)."]
