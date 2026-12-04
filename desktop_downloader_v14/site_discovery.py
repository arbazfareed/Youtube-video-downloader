"""Finding the right pages of a website: clean URLs, sitemaps and a filter for pages not worth reading."""
from __future__ import annotations

import re
import zlib
import xml.etree.ElementTree as ET
from typing import Callable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

MAX_SITEMAP_FILES = 8
MAX_SITEMAP_URLS = 5000
MAX_SITEMAP_BYTES = 8 * 1024 * 1024

_TRACKING = re.compile(
    r"^(utm_.*|fbclid|gclid|dclid|gbraid|wbraid|msclkid|yclid|mc_cid|mc_eid|igshid|_ga|_gl|ref|ref_src|"
    r"ref_url|source|spm|campaign|cmpid|trk|trkid|sessionid|session_id|sid|phpsessid|jsessionid|share|replytocom)$",
    re.I)
# Parameters that only re-sort, filter or re-size a list that is already reachable without them.
_VIEW_ONLY = re.compile(
    r"^(sort|sort_by|sortby|order|orderby|dir|direction|filter.*|f_.*|price.*|min_?price|max_?price|color|size|"
    r"brand|per_?page|per_page|limit|show|view|display|layout|grid|currency|lang|language|add-to-cart|add_to_cart|"
    r"action|print|format|output|rating|availability|instock)$", re.I)
_ACTION_PATH = re.compile(
    r"/(cart|basket|checkout|login|log-in|logout|signin|sign-in|signup|sign-up|register|account|my-account|wishlist|"
    r"compare|wp-admin|wp-login\.php|wp-json|xmlrpc\.php|feed|rss|comments/feed|cdn-cgi|search|print|share)(/|$)", re.I)
_INDEX_FILE = re.compile(r"/index\.(html?|php|aspx?)$", re.I)


def normalize_url(url: str) -> str:
    """One canonical spelling per page, used to spot duplicates."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return url
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    port = parts.port if parts.port not in {None, 80, 443} else None
    netloc = host + (f":{port}" if port else "")
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    path = _INDEX_FILE.sub("/", path)
    if len(path) > 1:
        path = path.rstrip("/")
    query = sorted((k, v) for k, v in parse_qsl(parts.query, keep_blank_values=False) if not _TRACKING.match(k))
    return urlunsplit((scheme, netloc, path, urlencode(query), ""))


def site_key(url: str) -> str:
    """Duplicate-detection key: like normalize_url but http/https and www/non-www count as the same page."""
    normalized = normalize_url(url)
    parts = urlsplit(normalized)
    host = parts.netloc.removeprefix("www.")
    return urlunsplit(("", host, parts.path, parts.query, ""))


def is_noise_url(url: str) -> bool:
    """Pages that repeat other pages or are traps: sorting/filtering views, carts, logins, endless calendars."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return True
    path = parts.path or "/"
    if _ACTION_PATH.search(path):
        return True
    segments = [s for s in path.split("/") if s]
    if len(segments) > 10:
        return True
    counts: dict[str, int] = {}
    for segment in segments:
        counts[segment] = counts.get(segment, 0) + 1
        if counts[segment] >= 3:                         # /a/b/a/b/a/b ... a crawler trap
            return True
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    if len(pairs) >= 4:
        return True
    return any(_VIEW_ONLY.match(k) for k, _ in pairs)


# ---------------------------------------------------------------- sitemaps
def robots_sitemaps(robots_text: str) -> list[str]:
    return [m.group(1).strip() for m in re.finditer(r"(?im)^\s*sitemap\s*:\s*(\S+)", robots_text or "")]


def parse_sitemap(xml_text: str) -> tuple[list[str], list[str]]:
    """(page urls, child sitemap urls).  Bad XML gives empty lists."""
    try:
        root = ET.fromstring(xml_text.strip().encode("utf-8"))
    except (ET.ParseError, ValueError):
        return [], []
    pages: list[str] = []
    children: list[str] = []
    is_index = root.tag.rsplit("}", 1)[-1].lower() == "sitemapindex"
    for entry in root:
        for part in entry:
            if part.tag.rsplit("}", 1)[-1].lower() == "loc" and (part.text or "").strip():
                (children if is_index else pages).append(part.text.strip())
    return pages, children


def _decompress_gzip_sitemap(payload: bytes, limit: int = MAX_SITEMAP_BYTES) -> str:
    """Decode gzip with a hard cap on expanded bytes."""
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        decoded = decoder.decompress(payload, limit + 1)
        if len(decoded) > limit or decoder.unconsumed_tail:
            raise ValueError("expanded sitemap exceeds size limit")
        decoded += decoder.flush(limit + 1 - len(decoded))
    except zlib.error as error:
        raise ValueError("invalid gzip sitemap") from error
    if len(decoded) > limit:
        raise ValueError("expanded sitemap exceeds size limit")
    if not decoder.eof:
        raise ValueError("incomplete gzip sitemap")
    return decoded.decode("utf-8-sig", errors="replace")


def discover_sitemap_urls(
    fetch: Callable[[str], str],
    start_url: str,
    same_site: Callable[[str, str], bool],
    limit: int = MAX_SITEMAP_URLS,
    *,
    fetch_bytes: Callable[[str], bytes] | None = None,
) -> tuple[list[str], list[str]]:
    """Page URLs listed in the site's sitemap(s).  ``fetch(url)`` returns text or raises.

    Returns (urls, notes).  Never raises: a missing sitemap simply gives an empty list.
    """
    parts = urlsplit(start_url)
    origin = f"{parts.scheme}://{parts.netloc}"
    notes: list[str] = []
    candidates: list[str] = []
    try:
        candidates.extend(robots_sitemaps(fetch(origin + "/robots.txt")))
    except Exception:
        pass
    for guess in ("/sitemap.xml", "/sitemap_index.xml"):
        if origin + guess not in candidates:
            candidates.append(origin + guess)
    urls: dict[str, None] = {}
    fetched = 0
    queue = list(candidates)
    seen_files: set[str] = set()
    while queue and fetched < MAX_SITEMAP_FILES and len(urls) < limit:
        sitemap = queue.pop(0)
        if sitemap in seen_files:
            continue
        seen_files.add(sitemap)
        try:
            if urlsplit(sitemap).path.lower().endswith(".gz"):
                if fetch_bytes is None:
                    continue
                text = _decompress_gzip_sitemap(fetch_bytes(sitemap))
            else:
                text = fetch(sitemap)
        except Exception:
            continue
        fetched += 1
        pages, children = parse_sitemap(text)
        for child in children:
            if same_site(start_url, child) and child not in seen_files:
                queue.append(child)
        for page in pages:
            if same_site(start_url, page):
                urls.setdefault(page, None)
                if len(urls) >= limit:
                    break
    if urls:
        notes.append(f"Found {len(urls)} pages in the site's sitemap.")
    return list(urls), notes
