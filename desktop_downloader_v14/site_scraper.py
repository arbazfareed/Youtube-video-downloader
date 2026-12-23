"""Read a web page (or a few pages of one site) and turn it into tidy data.

The user pastes a link; this module fetches the page and pulls out what is on it:
tables, form schemas, repeated "cards" (products, articles, listings, people ...),
plain lists, readable text, headings, page details (title, description, Open Graph),
structured data many sites embed (JSON-LD and JSON blobs), links, images and public
contact details. ``site_export`` then writes the result as Excel, CSV, JSON or Markdown.

Honest limits (also shown to the user in the app):
* It reads the HTML the server sends.  Pages that build their content with
  JavaScript after loading need browser mode; selector actions are explicit and bounded.
* It does not sign in, solve CAPTCHAs or get around blocks.
* It respects robots.txt in the crawler's page requests.

Page parsing, profile validation, diagnostics, and change comparison are testable
without live websites; network and browser operations are kept behind explicit calls.
"""
from __future__ import annotations

import copy
import csv
import email.utils
import hashlib
import heapq
import io
import ipaddress
import json
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import weakref
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from typing import Callable, Iterable, Iterator
from html import unescape
from urllib.parse import parse_qsl, urldefrag, unquote, urljoin, urlsplit

import requests
import urllib3
import site_discovery
import site_robots
import site_soft404
from bs4 import BeautifulSoup, Tag

USER_AGENT_TOKEN = "SmartDownloader"
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
MAX_PAGE_BYTES = 8 * 1024 * 1024
JS_ONLY_NOTE = "This page builds its content with JavaScript after it loads, so little data is in the HTML. "
MAX_ROBOTS_SECONDS = 20.0         # robots.txt must arrive within this long, or the site is treated as "do not crawl"
MAX_PAGE_SECONDS = 120.0           # one download may not take longer than this, however slowly the server drips it
MAX_CRAWL_BYTES = 200 * 1024 * 1024            # smallest total-download allowance for one crawl
CRAWL_BYTES_PER_PAGE = 2 * 1024 * 1024          # the allowance grows with the page limit (real pages are 100 KB to 1 MB of HTML)
MAX_CHECKPOINT_BYTES = 400 * 1024 * 1024         # a saved-progress file larger than this is ignored


def crawl_byte_limit(max_pages: int) -> int:
    """Total bytes one crawl may download: never less than 200 MB, and 2 MB per allowed page for big jobs."""
    return max(MAX_CRAWL_BYTES, int(max_pages) * CRAWL_BYTES_PER_PAGE)
MAX_CRAWL_SECONDS = 300.0
MAX_QUEUED_URLS = 5000
MAX_TEXT_CHARS = 200_000
MAX_LINKS = 2000
MAX_IMAGES = 1000
MAX_ROWS = 50_000
MAX_COVERAGE_LINKS = 50_000
MAX_BROWSER_ACTION_CLICKS = 5
MAX_SELECTOR_WAIT_SECONDS = 8.0
MAX_SITE_PAGES = 10000
CRAWL_SECONDS_PER_PAGE = 2.5                 # time budget grows with the page limit
MAX_CRAWL_SECONDS_LARGE = 10800.0
CHECKPOINT_EVERY_PAGES = 10
CHECKPOINT_EVERY_SECONDS = 15.0
MAX_ROBOTS_CRAWL_DELAY = 30.0
MAX_FETCH_ATTEMPTS = 3
RETRYABLE_HTTP_STATUSES = {408, 425, 429, 500, 502, 503, 504}
ADAPTIVE_BANDWIDTH_FLOOR = 128 * 1024   # effective payload throughput below 1 Mbps
MIN_ADAPTIVE_BANDWIDTH_SAMPLE_BYTES = 32 * 1024
MAX_ADAPTIVE_BANDWIDTH_PAUSE = 5.0

_NOISE_TAGS = ("script", "style", "noscript", "template", "svg", "iframe", "form", "button", "select")
_CHROME_TAGS = {"nav", "header", "footer", "aside"}
_CHROME_WORDS = re.compile(
    r"(?:^|[-_ ])(nav|navbar|menu|breadcrumb|breadcrumbs|footer|pagination|pager|social|share|sidebar|cookie|"
    r"banner|toolbar|skip|tabs)(?:$|[-_ ])", re.I)
_SKIP_LINK_EXT = re.compile(
    r"\.(?:jpe?g|png|gif|webp|svg|ico|css|js|pdf|zip|rar|7z|gz|mp4|mp3|webm|avi|mov|exe|dmg|apk|xml|json|rss)(?:\?|$)", re.I)
_PRICE = re.compile(
    r"(?:(?:[$€£¥₹]|US\$|Rs\.?|PKR|USD|EUR|GBP|INR|AED)\s?\d[\d,.\s]*\d|(?:[$€£¥₹])\s?\d)"
    r"|(?:(?<![\w.])\d[\d,]*(?:\.\d+)?\s?(?:USD|EUR|GBP|PKR|INR|AED|Rs)\b(?!\.?\s?\d))", re.I)
_RATING = re.compile(r"\b(\d(?:\.\d)?)\s*(?:/|out of)\s*(5|10)\b", re.I)
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_OBFUSCATED_EMAIL = re.compile(
    r"(?<![\w.+-])([A-Za-z0-9._%+-]+)\s*(?:\[\s*at\s*\]|\(\s*at\s*\)|\{\s*at\s*\}|\s+at\s+)\s*"
    r"([A-Za-z0-9-]+(?:\s*(?:\.|\[\s*dot\s*\]|\(\s*dot\s*\)|\{\s*dot\s*\}|\s+dot\s+)\s*[A-Za-z0-9-]+)+)",
    re.I,
)
_PHONE_CANDIDATE = re.compile(
    r"(?<![\w])(?:\+\d{7,15}|\+?(?:\(?\d{1,5}\)?[ .-]){1,4}\d{3,8})"
    r"(?:\s*(?:ext\.?|x)\s*\d{1,6})?(?![\w])",
    re.I,
)
_SENSITIVE_META = re.compile(
    r"(?:csrf|token|nonce|password|secret|authorization|session|api[-_]?key|access[-_]?key|verification)",
    re.I,
)
_SOCIAL_DOMAINS = {
    "bsky.app": "Bluesky", "facebook.com": "Facebook", "instagram.com": "Instagram",
    "linkedin.com": "LinkedIn", "pinterest.com": "Pinterest", "reddit.com": "Reddit",
    "threads.net": "Threads", "tiktok.com": "TikTok", "x.com": "X",
    "youtube.com": "YouTube", "youtu.be": "YouTube", "t.me": "Telegram",
    "telegram.me": "Telegram", "discord.com": "Discord", "discord.gg": "Discord",
    "mastodon.social": "Mastodon", "medium.com": "Medium",
}
_DOCUMENT_LINK_EXTENSIONS = {
    ".bz2", ".csv", ".doc", ".docx", ".epub", ".gz", ".htm", ".html", ".json",
    ".jsonl", ".log", ".markdown", ".md", ".pdf", ".ppt", ".pptx", ".rar", ".rtf",
    ".tar", ".tsv", ".txt", ".xls", ".xlsx", ".xml", ".xhtml", ".xz", ".zip",
}
_MEDIA_LINK_EXTENSIONS = {
    ".aac", ".avi", ".flac", ".m4a", ".m4v", ".mkv", ".mov", ".mp3",
    ".mp4", ".ogg", ".wav", ".webm",
}
_NEXT_WORDS = {"next", "next page", "next »", "next ›", "older", "older posts", "›", "»", "→", ">", "more", "load more"}
_FIELD_LABELS = (
    "author", "date", "time", "brand", "category", "location", "company", "salary", "stock", "sku",
    "tag", "type", "city", "address", "phone", "email", "role", "job", "position", "occupation",
    "rating", "reviews", "views", "duration",
    "size", "year", "status", "publisher", "source", "model", "color", "discount", "score", "comments", "age", "user",
)
_SPEC_KEY_VALUE_LABELS = {
    "brand", "manufacturer", "model", "product type", "sku", "upc", "ean", "isbn", "mpn",
    "price", "regular price", "sale price", "currency", "material", "color", "colour", "size",
    "dimensions", "weight", "height", "width", "depth", "capacity", "memory", "ram", "storage",
    "disk", "display", "screen", "screen size", "resolution", "processor", "cpu", "operating system",
    "battery", "connectivity", "ports", "warranty", "condition", "availability", "stock", "rating",
    "release date", "country of origin", "energy rating", "voltage", "frequency",
}


def iter_arrived(response, size: int = 65536):
    """Yield the bytes of a streamed response as they arrive.

    ``iter_content(size)`` waits until a whole ``size`` block has come in, so a server that sends one byte every
    few seconds would hold a time-limit check hostage for hours.  ``read1`` returns whatever has arrived, so the
    caller's checks run after every packet.
    """
    raw = getattr(response, "raw", None)
    if isinstance(raw, urllib3.response.HTTPResponse) and hasattr(raw, "read1"):
        while True:
            try:
                chunk = raw.read1(size, decode_content=True)
            except urllib3.exceptions.ProtocolError as error:       # same translations requests itself makes
                raise requests.exceptions.ChunkedEncodingError(error) from error
            except urllib3.exceptions.DecodeError as error:
                raise requests.exceptions.ContentDecodingError(error) from error
            except urllib3.exceptions.ReadTimeoutError as error:
                raise requests.exceptions.ConnectionError(error) from error
            except urllib3.exceptions.SSLError as error:
                raise requests.exceptions.SSLError(error) from error
            if not chunk:
                return
            yield chunk
    else:
        yield from response.iter_content(size)


class ScrapeError(Exception):
    """A page could not be read.  ``reason`` is a short machine-readable cause."""

    def __init__(self, message: str, reason: str = "failed") -> None:
        super().__init__(message)
        self.reason = reason


class _RobotsTooSlow(Exception):
    """robots.txt was being sent too slowly to read."""


class RobotsDisallowed(ScrapeError):
    def __init__(self, url: str, unreachable: bool = False) -> None:
        super().__init__(
            "This site's robots.txt could not be loaded (its server returned an error), so to be polite the page was not read. Try again later."
            if unreachable else "This site's robots.txt asks automated tools not to read this page.", "robots")
        self.url = url
        self.unreachable = unreachable


@dataclass
class Dataset:
    name: str
    kind: str                      # table | items | embedded | structured | forms | pages
    headers: list[str]
    rows: list[list[str]]
    source: str = ""               # page it came from
    confidence: float = -1.0       # 0..1 how trustworthy the table looks; -1 = not rated
    reason: str = ""               # plain-language why
    types: list[str] = field(default_factory=list)   # per column after cleaning: text | number:N | date | datetime
    missing_by_column: list[int] = field(default_factory=list)   # per header: rows blank/absent in that column


@dataclass
class PageData:
    url: str
    final_url: str = ""
    status: int = 200
    title: str = ""
    description: str = ""
    language: str = ""
    fetched_at: str = ""
    headings: list[tuple[int, str]] = field(default_factory=list)
    text: str = ""
    meta: dict[str, str] = field(default_factory=dict)
    structured: list[dict] = field(default_factory=list)
    datasets: list[Dataset] = field(default_factory=list)
    links: list[dict] = field(default_factory=list)
    images: list[dict] = field(default_factory=list)
    contacts: dict[str, list[str]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    next_url: str = ""
    soft_failure: str = ""          # "" | "soft_404" | "blocked" | "challenge" | "empty_shell":
                                     # a 200 status that still reads like a failure (site_soft404.py)
    etag: str = ""                  # the response's ETag, if any (conditional requests on a later run)
    last_modified: str = ""         # the response's Last-Modified, if any
    not_modified: bool = False      # true when this page's content was reused from a previous run
    contact_details: list[dict[str, str | float]] = field(default_factory=list)
    entities: list[dict[str, str | float]] = field(default_factory=list)
                                     # because the server answered 304 Not Modified, not freshly fetched


@dataclass
class SiteData:
    start_url: str
    pages: list[PageData] = field(default_factory=list)
    datasets: list[Dataset] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    fetched_at: str = ""
    failures: list[dict] = field(default_factory=list)      # pages that could not be read: {url, reason, message}
    conditional: dict[str, dict[str, str]] = field(default_factory=dict)
    # Per-URL {"etag":..., "last_modified":...} seen this run, for a caller to pass back into the
    # next run's scrape(..., conditional=...) so unchanged pages can be skipped with a 304 instead
    # of being fully re-read. Only populated for pages actually fetched (not reused via 304).

    @property
    def title(self) -> str:
        return self.pages[0].title if self.pages else ""

    def summary(self) -> str:
        pages = len(self.pages)
        rows = sum(len(d.rows) for d in self.datasets)
        links = sum(len(p.links) for p in self.pages)
        images = sum(len(p.images) for p in self.pages)
        parts = [f"{pages} page{'s' if pages != 1 else ''}"]
        parts.append(f"{len(self.datasets)} data table{'s' if len(self.datasets) != 1 else ''} ({rows} rows)")
        parts.append(f"{links} links, {images} images")
        if self.failures:
            parts.append(f"{len(self.failures)} page{'s' if len(self.failures) != 1 else ''} could not be read")
        return ", ".join(parts)


# ---------------------------------------------------------------- small helpers
def _clean(text: str) -> str:
    return " ".join((text or "").split())


def _absolute(base: str, href: str | None) -> str:
    if not href:
        return ""
    href = href.strip()
    if not href or href.startswith(("javascript:", "data:", "blob:", "#")):
        return ""
    try:
        return urldefrag(urljoin(base, href))[0]
    except ValueError:
        return ""


def _in_chrome(element: Tag) -> bool:
    for parent in [element, *element.parents]:
        if not isinstance(parent, Tag):
            continue
        if parent.name in _CHROME_TAGS:
            return True
        if parent.get("role") in {"navigation", "banner", "contentinfo", "complementary"}:
            return True
        ident = " ".join([parent.get("id") or "", " ".join(parent.get("class") or [])])
        if ident.strip() and _CHROME_WORDS.search(ident):
            return True
    return False


_IMAGE_SRCSET_ATTRS = (
    "data-lazy-srcset", "data-original-srcset", "data-srcset", "data-image-srcset",
    "data-bgset", "data-background-srcset", "srcset",
)
_IMAGE_SRC_ATTRS = (
    "data-zoom-image", "data-hi-res-src", "data-lazy-src", "data-original-src",
    "data-original", "data-src", "data-url", "data-image", "data-fallback-src",
    "data-lazy", "data-background-image", "data-background", "data-bg-src", "data-bg",
)
_BACKGROUND_SRC_ATTRS = (
    "data-background-image", "data-background", "data-bg-src", "data-bg",
)
_BACKGROUND_SRCSET_ATTRS = ("data-bgset", "data-background-srcset")


def _srcset_candidates(value: str) -> list[tuple[str, float]]:
    candidates = []
    position = 0
    while position < len(value):
        while position < len(value) and (value[position].isspace() or value[position] == ","):
            position += 1
        if position >= len(value):
            break
        data_url = value[position:position + 5].casefold() == "data:"
        start = position
        while position < len(value) and not value[position].isspace() \
                and (data_url or value[position] != ","):
            position += 1
        url = value[start:position].rstrip(",")
        if not url:
            continue
        if position < len(value) and value[position] == ",":
            candidates.append((url, 0.0))
            position += 1
            continue
        while position < len(value) and value[position].isspace():
            position += 1
        descriptor_start = position
        while position < len(value) and value[position] != ",":
            position += 1
        descriptor_text = value[descriptor_start:position].strip().split()
        descriptor = re.fullmatch(r"(\d+(?:\.\d+)?)(w|x)", descriptor_text[0]) if descriptor_text else None
        quality = float(descriptor.group(1)) if descriptor else 0.0
        if descriptor and descriptor.group(2) == "x":
            quality *= 1000
        candidates.append((url, quality))
        if position < len(value):
            position += 1
    return candidates


def _tag_image_candidates(tag: Tag, base: str) -> list[tuple[str, float]]:
    candidates = []
    source_bonus = 50 if tag.name == "source" else 0
    for attr in _IMAGE_SRCSET_ATTRS:
        for url, quality in _srcset_candidates(str(tag.get(attr) or "")):
            absolute = _absolute(base, url)
            if absolute.startswith(("http://", "https://")):
                candidates.append((absolute, 10_000 + quality + source_bonus))
    for index, attr in enumerate(_IMAGE_SRC_ATTRS):
        absolute = _absolute(base, str(tag.get(attr) or ""))
        if absolute.startswith(("http://", "https://")):
            candidates.append((absolute, 100 + len(_IMAGE_SRC_ATTRS) - index + source_bonus))
    absolute = _absolute(base, str(tag.get("src") or ""))
    if absolute.startswith(("http://", "https://")):
        candidates.append((absolute, source_bonus))
    return candidates


def _best_image_src(tags: Iterable[Tag], base: str) -> str:
    candidates = [
        (url, score, order)
        for order, tag in enumerate(tags)
        for url, score in _tag_image_candidates(tag, base)
    ]
    return max(candidates, key=lambda item: (item[1], item[2]))[0] if candidates else ""


def _first_src(tag: Tag, base: str) -> str:
    return _best_image_src((tag,), base)


def _picture_image_src(picture: Tag, image: Tag | None, base: str) -> str:
    sources = [
        source for source in picture.find_all("source")
        if not source.get("type") or (source.get("type") or "").casefold().startswith("image/")
    ]
    return _best_image_src([*sources, *([image] if image else [])], base)


def _css_image_urls(value: str) -> list[str]:
    urls = []
    for match in re.finditer(r"""url\(\s*(['"]?)(.*?)\1\s*\)""", value, re.I):
        url = match.group(2).strip()
        if url:
            urls.append(url)
    return urls


def _strip_noise(root: Tag) -> None:
    for node in root.find_all(_NOISE_TAGS):
        node.decompose()


# --------------------------------------------------------------------- tables
def _span(cell: Tag, name: str, limit: int) -> int:
    try:
        return min(limit, max(1, int(str(cell.get(name, 1)).strip() or 1)))
    except (TypeError, ValueError):
        return 1


def _is_key_value_row(cells: list[Tag], *, spec_table: bool = False) -> bool:
    if len(cells) != 2 or cells[1].name not in {"td", "th"}:
        return False
    label = _clean(cells[0].get_text(" ", strip=True))
    if not label:
        return False
    if cells[0].name == "th" and cells[1].name == "td":
        return True
    semantic_values = []
    for attr in ("class", "id"):
        value = cells[0].get(attr) or []
        semantic_values.extend([value] if isinstance(value, str) else value)
    semantic_tokens = {
        token for value in semantic_values for token in re.findall(r"[a-z0-9]+", str(value).casefold())
    }
    if semantic_tokens & {"field", "key", "label", "parameter", "property", "spec", "term"}:
        return True
    if spec_table and cells[0].find(["b", "strong"]):
        return True
    normalized = re.sub(r"\s*\([^)]*\)\s*$", "", label.casefold())
    normalized = re.sub(r"[^a-z0-9]+", " ", normalized).strip()
    return normalized in _SPEC_KEY_VALUE_LABELS


def _table_rows(table: Tag) -> list[tuple[list[str], bool, int]]:
    """Rows of text.  A cell that spans several rows or columns is repeated / padded so every value
    stays under the right heading (a rowspan used to shift the rest of the row to the left)."""
    rows: list[tuple[list[str], bool, int]] = []
    carried: dict[int, list] = {}              # column -> [text, rows still to fill]
    for tr in table.find_all("tr"):
        if tr.find_parent("table") is not table:
            continue
        cells = tr.find_all(["th", "td"], recursive=False)
        if not cells and not carried:
            continue
        row: list[str] = []

        def fill_carried() -> None:
            while len(row) in carried:
                column = len(row)
                text, left = carried[column]
                row.append(text)
                if left <= 1:
                    del carried[column]
                else:
                    carried[column][1] = left - 1

        for cell in cells:
            fill_carried()
            text = _clean(cell.get_text(" ", strip=True))
            width = _span(cell, "colspan", 20)
            height = _span(cell, "rowspan", 50)
            start = len(row)
            row.append(text)
            row.extend([""] * (width - 1))
            if height > 1:
                for offset in range(width):
                    carried[start + offset] = [text if offset == 0 else "", height - 1]
        fill_carried()
        if cells and any(row):
            rows.append((row, all(c.name == "th" for c in cells), len(cells)))
    return rows


def extract_tables(soup: BeautifulSoup) -> list[Dataset]:
    found: list[Dataset] = []
    for index, table in enumerate(soup.find_all("table"), start=1):
        if table.find("table"):
            continue                                   # a layout table that wraps other tables
        rows = _table_rows(table)
        if len(rows) < 2:
            continue
        width = max(len(r) for r, _, _ in rows)
        if width < 2:
            continue
        table_tokens = set()
        for attr in ("class", "id"):
            value = table.get(attr) or []
            table_tokens.update(
                token
                for raw in ([value] if isinstance(value, str) else value)
                for token in re.findall(r"[a-z0-9]+", str(raw).casefold())
            )
        spec_table = bool(table_tokens & {"spec", "specs", "specification", "specifications", "technical"})
        key_value_rows = []
        for row in table.find_all("tr"):
            if row.find_parent("table") is not table:
                continue
            cells = row.find_all(["th", "td"], recursive=False)
            if not _is_key_value_row(cells, spec_table=spec_table):
                key_value_rows = []
                break
            key_value_rows.append([
                _clean(cells[0].get_text(" ", strip=True)),
                _clean(cells[1].get_text(" ", strip=True)),
            ])
        if len(key_value_rows) == len(rows) and len(key_value_rows) >= 2:
            caption = table.find("caption")
            name = _clean(caption.get_text()) if caption else f"Table {index}"
            found.append(Dataset(name, "table", ["Field", "Value"], key_value_rows[:MAX_ROWS]))
            continue
        if not table.find("th") and len({n for _, _, n in rows}) > 1:
            continue                                   # no headings and ragged rows: page layout, not data
        header_row = rows[0][0] if (rows[0][1] or table.find("thead")) else None
        body_rows = [r for r, _, _ in (rows[1:] if header_row is not None else rows)]
        labels = header_row or []
        headers = [(labels[i] if i < len(labels) else "") or f"Column {i + 1}" for i in range(width)]
        padded = [r + [""] * (width - len(r)) for r in body_rows]
        caption = table.find("caption")
        name = _clean(caption.get_text()) if caption else ""
        found.append(Dataset(name or f"Table {index}", "table", _unique_headers(headers), padded[:MAX_ROWS]))
    return found


_IGNORED_FORM_TYPES = {"hidden", "password", "submit", "button", "reset", "image"}
_FORM_CONTROLS = ("input", "select", "textarea")


def _humanize_form_name(value: str) -> str:
    separated = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", value)
    return _clean(re.sub(r"[\[\]_.-]+", " ", separated))


def _form_field_label(soup: BeautifulSoup, control: Tag) -> str:
    identifier = str(control.get("id") or "")
    label = soup.find("label", attrs={"for": identifier}) if identifier else None
    if label is None:
        label = control.find_parent("label")
    if label is not None:
        text = _clean(label.get_text(" ", strip=True))
        if text:
            return text

    labelled_by = str(control.get("aria-labelledby") or "").split()
    labelled_text = []
    for label_id in labelled_by:
        label_node = soup.find(id=label_id)
        if label_node is not None:
            text = _clean(label_node.get_text(" ", strip=True))
            if text:
                labelled_text.append(text)
    if labelled_text:
        return " ".join(labelled_text)

    accessible_label = _clean(str(control.get("aria-label") or ""))
    if accessible_label:
        return accessible_label
    placeholder = _clean(str(control.get("placeholder") or ""))
    if placeholder:
        return placeholder
    return _humanize_form_name(str(control.get("name") or identifier))


def extract_forms(soup: BeautifulSoup, url: str) -> list[Dataset]:
    """Extract public form labels and choices, never submitted or default values."""
    found = []
    for form_index, form in enumerate(soup.find_all("form"), start=1):
        controls = form.find_all(_FORM_CONTROLS)
        if (
            form.get("role") == "search"
            or str(form.get("aria-label") or "").strip().casefold() == "search"
            or any(
                control.name == "input"
                and str(control.get("type") or "text").casefold() == "password"
                for control in controls
            )
        ):
            continue

        legend = form.find("legend")
        form_name = (
            _clean(legend.get_text(" ", strip=True))
            if legend is not None
            else _clean(str(form.get("aria-label") or form.get("name") or ""))
        ) or f"Form {form_index}"
        rows = []
        for control in controls:
            input_type = str(control.get("type") or "text").casefold()
            if control.name == "input" and input_type in _IGNORED_FORM_TYPES:
                continue
            if control.has_attr("disabled") or str(
                control.get("aria-hidden") or "",
            ).casefold() == "true":
                continue

            label = _form_field_label(soup, control)
            if not label:
                continue
            options = []
            if control.name == "select":
                for option in control.find_all("option"):
                    option_text = _clean(option.get_text(" ", strip=True))
                    option_value = str(option.get("value") or "").strip()
                    if not option_text or (option.has_attr("selected") and not option_value):
                        continue
                    options.append(option_text)
            field_type = input_type if control.name == "input" else control.name
            rows.append([
                form_name[:200],
                label[:200],
                str(control.get("name") or "")[:200],
                field_type[:40],
                "Yes" if control.has_attr("required") or str(
                    control.get("aria-required") or "",
                ).casefold() == "true" else "No",
                _clean(str(control.get("placeholder") or ""))[:300],
                " | ".join(options)[:1000],
            ])
        if rows:
            found.append(Dataset(
                "Form fields",
                "forms",
                ["Form", "Field", "Name", "Type", "Required", "Placeholder", "Options"],
                rows[:MAX_ROWS],
                source=url,
                confidence=0.95,
                reason="Public form labels and choices only; submitted values are not collected.",
            ))
    return found


def _unique_headers(headers: list[str]) -> list[str]:
    seen: Counter[str] = Counter()
    out = []
    for header in headers:
        header = header or "Column"
        seen[header] += 1
        out.append(header if seen[header] == 1 else f"{header} ({seen[header]})")
    return out


# --------------------------------------------------------- repeated item groups
_STATE_CLASSES = {"first", "last", "odd", "even", "active", "current", "selected", "featured", "sale", "new", "hover"}


def _signature(element: Tag) -> tuple:
    """Tag + stable classes: ignore per-item ids like post-123 and position/state markers."""
    classes = [c for c in (element.get("class") or []) if not any(ch.isdigit() for ch in c) and c.casefold() not in _STATE_CLASSES]
    return element.name, tuple(sorted(classes))


def _item_record(element: Tag, base: str) -> dict[str, str]:
    record: dict[str, str] = {}
    text = _clean(element.get_text(" ", strip=True))
    title_tag = element.find(["h1", "h2", "h3", "h4", "h5", "h6"])
    if title_tag is None:
        named = [t for t in element.find_all(attrs={"class": re.compile(r"title|name|headline", re.I)})
                 if len(_clean(t.get_text(" ", strip=True))) >= 3 and not re.fullmatch(r"[\d\W]+", _clean(t.get_text(" ", strip=True)))]
        title_tag = min(named, key=lambda t: len(t.get_text())) if named else None
    link_tag = (title_tag.find("a", href=True) or title_tag.find_parent("a", href=True)) if title_tag else None
    if link_tag is None:
        link_tag = element if element.name == "a" and element.get("href") else next(
            (a for a in element.find_all("a", href=True) if len(_clean(a.get_text(" ", strip=True))) >= 3),
            element.find("a", href=True))
    visible_title = _clean(title_tag.get_text(" ", strip=True)) if title_tag else ""
    title = visible_title
    if link_tag is not None:
        link_title = _clean(link_tag.get("title") or link_tag.get("aria-label") or "")
        if link_title and (
            not title
            or title.endswith(("...", "…"))
            and link_title.casefold().startswith(title.rstrip(".… ").casefold())
        ):
            title = link_title
    if not title and link_tag is not None:
        title = _clean(link_tag.get_text(" ", strip=True)) or _clean(link_tag.get("title") or "")
    if not title:
        strong = element.find(["strong", "b"])
        title = _clean(strong.get_text(" ", strip=True)) if strong else ""
    if not title:
        title = text[:120]
    record["title"] = title
    if link_tag is not None:
        record["link"] = _absolute(base, link_tag.get("href"))
    image = element.find("img")
    if image is not None:
        picture = image.find_parent("picture")
        record["image"] = _picture_image_src(picture, image, base) if picture else _first_src(image, base)
    price_tag = element.find(attrs={"class": re.compile(r"price", re.I)})
    price = _PRICE.search(_clean(price_tag.get_text(" ", strip=True))) if price_tag is not None else None
    price = price or _PRICE.search(text)
    if price:
        record["price"] = re.sub(r"^([$€£¥₹])\s+", r"\1", _clean(price.group(0)))
    rating_tag = element.find(attrs={"class": re.compile(r"rating|stars", re.I)})
    rating = ""
    rating_text = _clean(rating_tag.get_text(" ", strip=True)) if rating_tag is not None else ""
    if rating_tag is not None:
        rating = _clean(rating_tag.get("aria-label") or rating_tag.get("title") or rating_tag.get_text(" ", strip=True))
    if not rating:
        match = _RATING.search(text)
        rating = match.group(0) if match else ""
    if rating:
        record["rating"] = rating[:40]
    time_tag = element.find("time")
    time_text = ""
    if time_tag is not None:
        time_text = _clean(time_tag.get_text(" ", strip=True))
        record["date"] = _clean(time_tag.get("datetime") or time_text)
    for leaf in element.find_all(True):
        if leaf.find(True) and leaf.name not in {"a", "span", "p", "div", "li", "td"}:
            continue
        if leaf.find(["div", "p", "li", "ul", "table"]):
            continue
        class_tokens = {
            token
            for name in (leaf.get("class") or [])
            for token in re.split(r"[-_]+", name.casefold())
            if token
        }
        value = _clean(leaf.get_text(" ", strip=True))
        if not value or value == title or len(value) > 200:
            continue
        for label in _FIELD_LABELS:
            matches = label in class_tokens or label == "stock" and "instock" in class_tokens
            if label == "color" and "price" in class_tokens and _PRICE.fullmatch(value):
                matches = False
            if matches and label not in record:
                record[label] = value
                break
    used = {title, visible_title, rating_text, time_text, record.get("price", ""), record.get("rating", ""), record.get("date", "")} | {
        v for k, v in record.items() if k in _FIELD_LABELS}
    remainder = text
    for control in element.find_all(attrs={"class": re.compile(r"button|btn|add_to_cart|cart", re.I)}):
        used.add(_clean(control.get_text(" ", strip=True)))
    for piece in sorted((u for u in used if u), key=len, reverse=True):
        remainder = remainder.replace(piece, " ")
    remainder = re.sub(r"^(?:by\b\s*|[|•·-]\s*)+", "", _clean(remainder)).strip(" |")
    if remainder:
        record["description"] = remainder[:500]
    return record


def _looks_like_menu(items: list[Tag], records: list[dict[str, str]]) -> bool:
    average = sum(len(r.get("title", "")) for r in records) / max(1, len(records))
    has_images = any(r.get("image") for r in records)
    has_extras = any(set(r) - {"title", "link"} for r in records)
    return average < 22 and not has_images and not has_extras and len(records) < 8


def extract_item_groups(soup: BeautifulSoup, base: str, limit: int = 3) -> list[Dataset]:
    """Find lists of similar blocks (product cards, articles, rows of people, plain lists)."""
    root = soup.body or soup
    candidates: list[tuple[float, Tag, list[dict[str, str]]]] = []
    for parent in root.find_all(["table", "tbody"]):
        if parent.find("th") or parent.name == "table" and parent.find("tbody", recursive=False) or _in_chrome(parent):
            continue
        by_signature: dict[tuple, list[Tag]] = {}
        for row in parent.find_all("tr", recursive=False):
            signature = _signature(row)
            if signature[1]:
                by_signature.setdefault(signature, []).append(row)
        for signature, members in by_signature.items():
            if len(members) < 3:
                continue
            records = []
            for member in members:
                holder = BeautifulSoup("<div></div>", "html.parser").div
                holder.append(copy.copy(member))
                sibling = member.find_next_sibling("tr")
                while sibling is not None and _signature(sibling) != signature:
                    holder.append(copy.copy(sibling))
                    sibling = sibling.find_next_sibling("tr")
                records.append(_item_record(holder, base))
            if len([r for r in records if len(r.get("title", "")) >= 3]) < max(3, int(len(members) * 0.7)):
                continue
            fields = Counter(k for r in records for k in r)
            score = len(records) * (1 + sum(1 for c in fields.values() if c >= len(records) * 0.5))
            candidates.append((score, parent, records))
    for parent in root.find_all(True):
        if parent.name in {"table", "tr", "thead", "tbody", "select", "head", "script", "style", "dl", "tfoot"}:
            continue
        if parent.find_parent("table") is not None or _in_chrome(parent):
            continue
        groups: dict[tuple, list[Tag]] = {}
        for child in parent.find_all(True, recursive=False):
            if child.name in {"li", "div", "article", "section", "a", "p", "dd", "figure", "span"}:
                groups.setdefault(_signature(child), []).append(child)
        for members in groups.values():
            if len(members) < 3:
                continue
            records = [_item_record(m, base) for m in members]
            substantial = [r for r in records if len(r.get("title", "")) >= 3]
            if len(substantial) < max(3, int(len(members) * 0.7)):
                continue
            if _looks_like_menu(members, records):
                continue
            fields = Counter(k for r in records for k in r)
            filled = sum(1 for _, c in fields.items() if c >= len(records) * 0.5)
            score = len(records) * (1 + filled) + 3 * len(fields.keys() & {"price", "image", "link", "rating"})
            candidates.append((score, parent, records))
    candidates.sort(key=lambda c: c[0], reverse=True)
    chosen: list[tuple[Tag, list[dict[str, str]]]] = []
    for _, parent, records in candidates:
        if any(parent is other or parent in other.descendants or other in parent.descendants for other, _ in chosen):
            continue
        chosen.append((parent, records))
        if len(chosen) >= limit:
            break
    datasets: list[Dataset] = []
    for number, (parent, records) in enumerate(chosen, start=1):
        order = ["title", "link", "image", "price", "rating", "date", *_FIELD_LABELS, "description"]
        present = [k for k in dict.fromkeys(order) if any(r.get(k) for r in records)]
        present += sorted({k for r in records for k in r} - set(present))
        label = " ".join(filter(None, [parent.get("id") or "", *(parent.get("class") or [])]))[:40].strip()
        name = f"Items {number}" + (f" ({label})" if label else "")
        datasets.append(Dataset(
            name, "items", present, [[r.get(k, "") for k in present] for r in records][:MAX_ROWS]))
    return datasets


# ------------------------------------------------------------ embedded JSON data
def _flatten(value, prefix: str = "", depth: int = 0) -> dict[str, str]:
    out: dict[str, str] = {}
    if isinstance(value, dict):
        for key, inner in value.items():
            if str(key).startswith("@") and key not in {"@type", "@id"}:
                continue
            name = f"{prefix}.{key}" if prefix else str(key)
            if isinstance(inner, (dict, list)) and depth < 2:
                out.update(_flatten(inner, name, depth + 1))
            elif isinstance(inner, (dict, list)):
                out[name] = json.dumps(inner, ensure_ascii=False)[:300]
            elif inner is not None and inner != "":
                out[name] = str(inner)
    elif isinstance(value, list):
        if all(not isinstance(i, (dict, list)) for i in value):
            out[prefix or "value"] = ", ".join(str(i) for i in value[:20])
        elif depth < 2 and value:
            out.update(_flatten(value[0], prefix, depth + 1))
            out[f"{prefix}.count" if prefix else "count"] = str(len(value))
    elif value is not None:
        out[prefix or "value"] = str(value)
    return out


def _rows_dataset(name: str, kind: str, records: list[dict], source: str = "") -> Dataset | None:
    flat = [_flatten(r) for r in records if isinstance(r, dict)]
    flat = [f for f in flat if f]
    if len(flat) < 1:
        return None
    counts = Counter(k for f in flat for k in f)
    headers = [k for k, _ in counts.most_common(16)]
    keep = [h for h in headers if counts[h] >= max(1, len(flat) * 0.2)] or headers
    return Dataset(name, kind, keep, [[f.get(h, "") for h in keep] for f in flat][:MAX_ROWS], source)


def _find_record_lists(value, path: str = "", found: list | None = None, depth: int = 0) -> list[tuple[str, list]]:
    found = [] if found is None else found
    if depth > 7:
        return found
    if isinstance(value, list):
        dicts = [v for v in value if isinstance(v, dict)]
        if len(dicts) >= 3 and len(dicts) >= len(value) * 0.8:
            shared = Counter(k for d in dicts for k, v in d.items() if not isinstance(v, (dict, list)))
            if sum(1 for c in shared.values() if c >= len(dicts) * 0.6) >= 2:
                found.append((path or "data", dicts))
                return found
        for index, inner in enumerate(value[:50]):
            _find_record_lists(inner, f"{path}[{index}]", found, depth + 1)
    elif isinstance(value, dict):
        for key, inner in value.items():
            _find_record_lists(inner, f"{path}.{key}" if path else str(key), found, depth + 1)
    return found


def extract_json_data(soup: BeautifulSoup) -> tuple[list[dict], list[Dataset]]:
    """JSON-LD objects plus tables of records found in embedded JSON blobs."""
    structured: list[dict] = []
    datasets: list[Dataset] = []
    for script in soup.find_all("script"):
        kind = (script.get("type") or "").casefold()
        body = script.string or script.get_text() or ""
        if not body.strip() or len(body) > 3_000_000:
            continue
        if "ld+json" in kind:
            try:
                data = json.loads(body, strict=False)
            except ValueError:
                continue
            items = data.get("@graph", [data]) if isinstance(data, dict) else data
            structured.extend(i for i in items if isinstance(i, dict))
        elif "json" in kind or script.get("id") == "__NEXT_DATA__":
            try:
                data = json.loads(body, strict=False)
            except ValueError:
                continue
            for path, records in _find_record_lists(data)[:4]:
                dataset = _rows_dataset(f"Embedded data: {path[-40:]}", "embedded", records)
                if dataset and len(dataset.rows) >= 3:
                    datasets.append(dataset)
    if structured:
        listed: list[dict] = []
        for obj in structured:
            elements = obj.get("itemListElement") if isinstance(obj.get("itemListElement"), list) else None
            if elements:
                listed.extend(e.get("item", e) if isinstance(e, dict) else {} for e in elements)
        records = listed if len(listed) >= 2 else structured
        dataset = _rows_dataset("Structured data (JSON-LD)", "structured", records)
        if dataset:
            datasets.append(dataset)
    return structured, datasets


# ------------------------------------------------------------------ text and meta
def extract_text(soup: BeautifulSoup) -> str:
    body = soup.body or soup
    copy = BeautifulSoup(str(body), "html.parser")
    _strip_noise(copy)
    for tag in copy.find_all(list(_CHROME_TAGS)):
        tag.decompose()
    for tag in copy.find_all(attrs={"class": _CHROME_WORDS}) + copy.find_all(attrs={"id": _CHROME_WORDS}):
        tag.decompose()
    root = None
    articles = copy.find_all("article")
    if articles:
        root = max(articles, key=lambda a: len(a.get_text()))
        if len(root.get_text()) < 200:
            root = None
    root = root or copy.find("main") or copy.find(attrs={"role": "main"}) or copy
    blocks: list[str] = []
    block_tags = ["h1", "h2", "h3", "h4", "p", "li", "blockquote", "pre", "dd", "figcaption"]
    for tag in root.find_all([*block_tags, "div", "section"]):
        if tag.find(["p", "li", "blockquote", "pre"]) and tag.name in {"li", "blockquote"}:
            continue
        text = _clean(tag.get_text(" ", strip=True))
        if not text:
            continue
        if tag.name in {"div", "section"}:
            if len(text) < 30 or tag.find([*block_tags, "div", "section"]):
                continue
        if tag.name in {"li", "dd"} and len(text) < 25:
            continue
        if tag.name == "li":
            text = "• " + text
        blocks.append(text)
    deduped = [b for i, b in enumerate(blocks) if i == 0 or b != blocks[i - 1]]
    return "\n\n".join(deduped)[:MAX_TEXT_CHARS]


def extract_meta(soup: BeautifulSoup, base: str) -> dict[str, str]:
    meta: dict[str, str] = {}
    tags = soup.find_all("meta", limit=501)
    for tag in tags[:500]:
        key_source = (
            "property" if tag.get("property") else
            "name" if tag.get("name") else
            "itemprop" if tag.get("itemprop") else ""
        )
        raw_key = tag.get("property") or tag.get("name") or tag.get("itemprop") or ""
        key = _clean(" ".join(raw_key) if isinstance(raw_key, list) else str(raw_key)).casefold()[:120]
        value = _clean(str(tag.get("content") or ""))
        if not key and tag.get("charset"):
            key, value = "charset", _clean(str(tag.get("charset")))
        elif not key and tag.get("http-equiv"):
            key = "http-equiv:" + _clean(str(tag.get("http-equiv"))).casefold()[:100]
        if not key or not value or _SENSITIVE_META.search(key):
            continue
        if key_source == "itemprop":
            key = "itemprop:" + key
        key = key.replace(" ", "_")
        candidate, duplicate = key, 2
        while candidate in meta and meta[candidate] != value[:500]:
            candidate = f"{key}#{duplicate}"
            duplicate += 1
        meta.setdefault(candidate, value[:500])
    if len(tags) > 500:
        meta["metadata:truncated"] = "true"
    canonical = soup.find("link", rel=lambda r: r and "canonical" in r)
    if canonical is not None and canonical.get("href"):
        meta["canonical"] = _absolute(base, canonical.get("href"))
    return meta


def _social_platform(url: str) -> str:
    host = (urlsplit(url).hostname or "").casefold().removeprefix("www.")
    for domain, platform in _SOCIAL_DOMAINS.items():
        if host == domain or host.endswith("." + domain):
            return platform
    return ""


def extract_links(soup: BeautifulSoup, base: str) -> list[dict]:
    host = urlsplit(base).netloc.casefold().removeprefix("www.")
    seen: dict[str, dict] = {}
    for anchor in soup.find_all("a", href=True):
        href = anchor["href"].strip()
        if href.startswith(("mailto:", "tel:", "sms:")):
            continue
        url = _absolute(base, href)
        if not url.startswith(("http://", "https://")):
            continue
        text = _clean(anchor.get_text(" ", strip=True)) or _clean(anchor.get("title") or anchor.get("aria-label") or "")
        if url in seen:
            if not seen[url]["text"] and text:
                seen[url]["text"] = text
            continue
        link_host = urlsplit(url).netloc.casefold().removeprefix("www.")
        platform = _social_platform(url)
        filename = urlsplit(url).path.rsplit("/", 1)[-1]
        suffix = "." + filename.rsplit(".", 1)[-1].casefold() if "." in filename else ""
        rel = anchor.get("rel") or []
        if isinstance(rel, str):
            rel = rel.casefold().split()
        else:
            rel = [str(value).casefold() for value in rel]
        is_profile = bool(platform) or "me" in rel
        category = (
            "social profile" if is_profile else
            "document" if anchor.has_attr("download") or suffix in _DOCUMENT_LINK_EXTENSIONS else
            "media" if suffix in _MEDIA_LINK_EXTENSIONS else
            "web page"
        )
        seen[url] = {
            "text": text[:200], "url": url,
            "type": "internal" if link_host == host else "external",
            "category": category, "platform": platform,
        }
        if len(seen) >= MAX_LINKS:
            break
    return list(seen.values())


def _structured_image_entries(value, depth: int = 0) -> list[tuple[str, str]]:
    if depth > 5:
        return []
    if isinstance(value, str):
        return [(value, "")]
    if isinstance(value, list):
        return [entry for item in value[:100] for entry in _structured_image_entries(item, depth + 1)]
    if not isinstance(value, dict):
        return []
    caption = _clean(str(value.get("caption") or value.get("description") or value.get("name") or ""))
    entries = []
    for key in ("url", "contentUrl"):
        entries.extend(_structured_image_entries(value.get(key), depth + 1))
    if entries:
        return [(url, caption or nested_caption) for url, nested_caption in entries]
    return [
        entry for key, inner in value.items()
        if key not in {"@context", "@type", "caption", "description", "name"}
        for entry in _structured_image_entries(inner, depth + 1)
    ]


def extract_images(
    soup: BeautifulSoup, base: str, meta: dict[str, str], structured: list[dict] | None = None,
) -> list[dict]:
    seen: dict[str, dict] = {}
    def add(
        url: str, alt: str = "", width: str = "", height: str = "",
        caption: str = "", source: str = "",
    ) -> None:
        url = _absolute(base, url)
        if not url.startswith(("http://", "https://")):
            return
        if url not in seen and len(seen) >= MAX_IMAGES:
            return
        item = seen.setdefault(url, {
            "url": url, "alt": alt[:200], "width": width, "height": height,
            "caption": caption[:500], "source": source,
        })
        if not item["alt"] and alt:
            item["alt"] = alt[:200]
        if not item["width"] and width:
            item["width"] = width
        if not item["height"] and height:
            item["height"] = height
        if not item["caption"] and caption:
            item["caption"] = caption[:500]
        if source and source not in item["source"].split("; "):
            item["source"] = f"{item['source']}; {source}" if item["source"] else source

    for key in ("og:image", "og:image:url", "twitter:image", "twitter:image:src", "article:image", "product:image"):
        if meta.get(key):
            add(meta[key], "(social preview image)", source="metadata")

    for obj in structured or []:
        if "imageobject" in _schema_text(obj.get("@type")).casefold():
            for value, caption in _structured_image_entries(obj):
                add(value, caption=caption, source="JSON-LD")
        for key in ("image", "thumbnailUrl", "contentUrl"):
            for value, caption in _structured_image_entries(obj.get(key)):
                add(value, caption=caption, source="JSON-LD")

    picture_images: set[int] = set()
    for picture in soup.find_all("picture"):
        image = picture.find("img")
        chosen = _picture_image_src(picture, image, base)
        if chosen:
            figure = picture.find_parent("figure")
            figcaption = figure.find("figcaption") if figure else None
            caption = _clean(figcaption.get_text(" ", strip=True)) if figcaption else ""
            add(chosen, _clean(image.get("alt") or "") if image else "",
                str(image.get("width") or "") if image else "",
                str(image.get("height") or "") if image else "", caption, "picture element")
        if image:
            picture_images.add(id(image))

    for source in soup.find_all("source"):
        if source.find_parent("picture") is None and (source.get("type") or "").casefold().startswith("image/"):
            add(_first_src(source, base))

    for image in soup.find_all("img"):
        if id(image) in picture_images:
            continue
        url = _first_src(image, base)
        figure = image.find_parent("figure")
        figcaption = figure.find("figcaption") if figure else None
        caption = _clean(figcaption.get_text(" ", strip=True)) if figcaption else ""
        add(url, _clean(image.get("alt") or ""), str(image.get("width") or ""),
            str(image.get("height") or ""), caption or _clean(image.get("title") or ""), "img element")
        if len(seen) >= MAX_IMAGES:
            break
    for element in soup.find_all(True):
        if len(seen) >= MAX_IMAGES:
            break
        label = _clean(element.get("aria-label") or element.get("title") or "")
        responsive_backgrounds = []
        for attr in _BACKGROUND_SRCSET_ATTRS:
            for order, (url, quality) in enumerate(_srcset_candidates(str(element.get(attr) or ""))):
                absolute = _absolute(base, url)
                if absolute.startswith(("http://", "https://")):
                    responsive_backgrounds.append((absolute, quality, order))
        if responsive_backgrounds:
            add(max(responsive_backgrounds, key=lambda item: (item[1], item[2]))[0],
                label, source="background image")
        for attr in _BACKGROUND_SRC_ATTRS:
            value = str(element.get(attr) or "").strip()
            if value:
                values = _css_image_urls(value) or [value]
                for candidate in values:
                    add(candidate, label, source="background image")
        style = str(element.get("style") or "")
        if re.search(r"(?:^|;)\s*background(?:-image)?\s*:", style, re.I):
            for candidate in _css_image_urls(style):
                add(candidate, label, source="inline CSS background")
    return list(seen.values())


def _iter_structured_objects(values: list[dict]) -> list[dict]:
    objects: list[dict] = []
    stack: list[tuple[object, int]] = [(value, 0) for value in reversed(values)]
    while stack and len(objects) < 5000:
        value, depth = stack.pop()
        if depth > 8:
            continue
        if isinstance(value, dict):
            objects.append(value)
            stack.extend(
                (child, depth + 1) for key, child in reversed(list(value.items()))
                if key != "@context"
            )
        elif isinstance(value, list):
            stack.extend((child, depth + 1) for child in reversed(value[:100]))
    return objects


def _schema_text(value: object) -> str:
    if isinstance(value, (str, int, float)):
        return _clean(str(value))
    if isinstance(value, list):
        return "; ".join(filter(None, (_schema_text(item) for item in value[:10])))
    if isinstance(value, dict):
        for key in ("name", "url", "@id", "@value", "value"):
            result = _schema_text(value.get(key))
            if result:
                return result
    return ""


def _schema_address(value: object) -> str:
    if isinstance(value, str):
        return _clean(value)
    if isinstance(value, list):
        return "; ".join(filter(None, (_schema_address(item) for item in value[:10])))
    if not isinstance(value, dict):
        return ""
    fields = (
        "postOfficeBoxNumber", "streetAddress", "addressLocality", "addressRegion",
        "postalCode", "addressCountry",
    )
    return ", ".join(filter(None, (_schema_text(value.get(key)) for key in fields)))


def _email_addresses(value: str) -> list[str]:
    addresses = list(dict.fromkeys(_EMAIL.findall(value)))
    for local, domain in _OBFUSCATED_EMAIL.findall(value):
        decoded_domain = re.sub(
            r"\s*(?:\[\s*dot\s*\]|\(\s*dot\s*\)|\{\s*dot\s*\}|\s+dot\s+)\s*",
            ".", domain, flags=re.I,
        )
        address = f"{local}@{decoded_domain}"
        if _EMAIL.fullmatch(address) and address.casefold() not in {item.casefold() for item in addresses}:
            addresses.append(address)
    return addresses


def _microdata_objects(soup: BeautifulSoup) -> list[dict]:
    objects = []
    for scope in soup.find_all(attrs={"itemscope": True}, limit=200):
        itemtype = scope.get("itemtype") or ""
        if isinstance(itemtype, list):
            itemtype = " ".join(itemtype)
        if not itemtype:
            continue
        values: dict[str, object] = {"@type": str(itemtype).rsplit("/", 1)[-1], "@source": "Microdata"}
        for prop in scope.find_all(attrs={"itemprop": True}):
            parent_scope = prop.find_parent(attrs={"itemscope": True})
            if parent_scope is not None and parent_scope is not scope:
                continue
            names = prop.get("itemprop") or []
            if isinstance(names, str):
                names = names.split()
            value = (prop.get("content") or prop.get("href") or prop.get("src")
                     or prop.get("datetime") or prop.get("value")
                     or prop.get_text(" ", strip=True))
            if value:
                for name in names:
                    values[str(name)] = _clean(str(value))
        objects.append(values)
    return objects


def _entity_type(value: object) -> str:
    values = value if isinstance(value, list) else [value]
    for raw in values:
        name = str(raw or "").rstrip("/").rsplit("/", 1)[-1].rsplit("#", 1)[-1]
        folded = name.casefold()
        if folded == "person":
            return "Person"
        if (folded.endswith("organization") or folded in {
                "localbusiness", "store", "restaurant", "hotel", "hospital", "school"}):
            return "Organization"
    return ""


def extract_entities(
    soup: BeautifulSoup, structured: list[dict], meta: dict[str, str],
    datasets: list[Dataset] | None = None,
) -> list[dict[str, str | float]]:
    entities: list[dict[str, str | float]] = []
    seen: dict[tuple[str, str, str], dict[str, str | float]] = {}
    seen_by_name: dict[tuple[str, str], list[dict[str, str | float]]] = {}
    candidates = [(obj, str(obj.get("@source") or "JSON-LD")) for obj in _iter_structured_objects(
        [*structured, *_microdata_objects(soup)])]

    def add(entity_type: str, name: str, source: str, obj: dict | None = None) -> None:
        name = _clean(name)[:300]
        if not name or not entity_type:
            return
        obj = obj or {}
        role = _schema_text(obj.get("jobTitle") or obj.get("hasOccupation"))
        organization = _schema_text(obj.get("worksFor") or obj.get("affiliation"))
        address = _schema_address(obj.get("address"))
        email = _schema_text(obj.get("email"))
        if email.casefold().startswith("mailto:"):
            email = email[7:]
        phone = _schema_text(obj.get("telephone"))
        if phone.casefold().startswith("tel:"):
            phone = phone[4:]
        item = {
            "type": entity_type, "name": name,
            "url": _schema_text(obj.get("url") or obj.get("@id")),
            "role": role, "organization": organization, "address": address,
            "email": email, "phone": phone,
            "profiles": _schema_text(obj.get("sameAs")),
            "source": source, "confidence": {
                "JSON-LD": 0.95, "Microdata": 0.9, "Metadata": 0.85,
                "Repeated item list": 0.75,
            }.get(source, 0.75),
        }
        key = (entity_type.casefold(), name.casefold(), str(item["url"]).casefold())
        identity = key[:2]
        existing = seen.get(key)
        if existing is None:
            matches = seen_by_name.get(identity, [])
            if len(matches) == 1 and (not matches[0]["url"] or not item["url"]):
                existing = matches[0]
        if existing is None:
            if len(entities) >= 500:
                return
            seen[key] = item
            seen_by_name.setdefault(identity, []).append(item)
            entities.append(item)
            return
        seen[key] = existing
        for field_name in ("url", "role", "organization", "address", "email", "phone", "profiles"):
            if not existing[field_name] and item[field_name]:
                existing[field_name] = item[field_name]
        if source not in str(existing["source"]).split("; "):
            existing["source"] = f"{existing['source']}; {source}"
        existing["confidence"] = max(float(existing["confidence"]), float(item["confidence"]))

    for obj, source in candidates:
        entity_type = _entity_type(obj.get("@type") or obj.get("itemtype"))
        if entity_type:
            add(entity_type, _schema_text(obj.get("name")), source, obj)
        schema_kind = str(obj.get("@type") or "").casefold()
        if "article" in schema_kind:
            for role, value in (("author", obj.get("author")), ("publisher", obj.get("publisher"))):
                if isinstance(value, str):
                    add("Person" if role == "author" else "Organization", value, source)

    for key, value in meta.items():
        if key.casefold().rsplit(":", 1)[-1] in {"author", "article:author"} and value:
            add("Person", value, "Metadata")
    if meta.get("og:site_name"):
        add("Organization", meta["og:site_name"], "Metadata")
    for dataset in datasets or []:
        if dataset.kind != "items":
            continue
        columns = {re.sub(r"[^a-z0-9]", "", header.casefold()): index
                   for index, header in enumerate(dataset.headers)}
        role_index = next((columns[key] for key in ("role", "jobtitle", "job", "position", "occupation")
                           if key in columns), None)
        name_index = next((columns[key] for key in ("name", "person", "author", "title")
                           if key in columns), None)
        author_index = columns.get("author")
        if name_index is None or not (
                role_index is not None or author_index is not None
                or any(word in dataset.name.casefold() for word in ("people", "team", "staff", "author"))):
            continue
        for row in dataset.rows[:MAX_ROWS]:
            values = {re.sub(r"[^a-z0-9]", "", header.casefold()):
                      row[index] if index < len(row) else ""
                      for index, header in enumerate(dataset.headers)}
            name = row[name_index] if name_index < len(row) else ""
            if author_index is not None:
                name = row[author_index] if author_index < len(row) and row[author_index] else name
            organization = next((values[key] for key in ("organization", "company", "employer")
                                 if values.get(key)), "")
            add("Person", str(name), "Repeated item list", {
                "jobTitle": next((values[key] for key in ("role", "jobtitle", "job", "position", "occupation")
                                  if values.get(key)), ""),
                "worksFor": organization,
                "email": values.get("email", ""),
                "telephone": values.get("phone") or values.get("phonenumber") or values.get("telephone", ""),
                "address": values.get("address", ""),
            })
            if organization:
                add("Organization", organization, "Repeated item list")
    return entities


def _contact_normalized(kind: str, value: str) -> str:
    if kind == "email":
        return value.casefold()
    if kind in {"phone", "fax"}:
        match = re.match(r"^(.*?)(?:\s*(ext\.?|x)\s*(\d+))?$", value, re.I)
        if match is None:
            return value.casefold()
        number, extension = match.group(1), match.group(3)
        digits = "".join(char for char in number if char.isdigit())
        suffix = "x" + extension if extension else ""
        return ("+" if number.strip().startswith("+") else "") + digits + suffix
    if kind == "address":
        return " ".join(re.findall(r"[a-z0-9]+", value.casefold()))
    return _clean(value).casefold()


def _contact_details(
    soup: BeautifulSoup, text: str, structured: list[dict], links: list[dict], meta: dict[str, str],
) -> list[dict[str, str | float]]:
    details: list[dict[str, str | float]] = []
    by_identity: dict[tuple[str, str], dict[str, str | float]] = {}
    visible_soup = BeautifulSoup(str(soup.body or soup), "html.parser")
    _strip_noise(visible_soup)
    for tag in visible_soup.find_all(("code", "pre")):
        tag.decompose()
    visible_text = _clean(visible_soup.get_text(" ", strip=True)) or text
    cue = re.compile(r"\b(?:phone|telephone|tel|call|fax|mobile|whats\s?app)\b", re.I)
    date_like = re.compile(r"^(?:\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{4})$")

    def add(kind: str, value: str, source: str, confidence: float, context: str = "") -> None:
        value = _clean(value)[:1000]
        if not value:
            return
        normalized = _contact_normalized(kind, value)
        if not normalized:
            return
        identity = (kind, normalized)
        if identity in by_identity:
            current = by_identity[identity]
            if source not in str(current["source"]).split("; "):
                current["source"] = f"{current['source']}; {source}"
            if not current["context"] and context:
                current["context"] = _clean(context)[:240]
            current["confidence"] = max(float(current["confidence"]), confidence)
            return
        if kind == "address":
            new_tokens = set(normalized.split())
            for current in details:
                if current["kind"] != "address":
                    continue
                old_normalized = str(current["normalized"])
                old_tokens = set(old_normalized.split())
                smaller, larger = sorted((old_tokens, new_tokens), key=len)
                if len(smaller) >= 3 and smaller.issubset(larger) and len(smaller) / len(larger) >= 0.7:
                    old_identity = ("address", old_normalized)
                    if len(new_tokens) > len(old_tokens):
                        current["value"] = value
                        current["normalized"] = normalized
                        by_identity.pop(old_identity, None)
                        by_identity[identity] = current
                    if source not in str(current["source"]).split("; "):
                        current["source"] = f"{current['source']}; {source}"
                    if not current["context"] and context:
                        current["context"] = _clean(context)[:240]
                    current["confidence"] = max(float(current["confidence"]), confidence)
                    return
        if len(details) >= 500:
            return
        detail: dict[str, str | float] = {
            "kind": kind, "value": value, "normalized": normalized,
            "source": source, "confidence": confidence, "context": _clean(context)[:240],
        }
        by_identity[identity] = detail
        details.append(detail)

    for anchor in soup.find_all("a", href=True):
        href = unquote(anchor["href"].strip())
        context = _clean(anchor.get_text(" ", strip=True) or anchor.get("aria-label") or "")
        lowered = href.casefold()
        if lowered.startswith("mailto:"):
            address_text = href[7:].split("?", 1)[0]
            for address in _email_addresses(address_text):
                add("email", address, "mailto link", 1.0, context)
        elif lowered.startswith(("tel:", "sms:")):
            number = href.split(":", 1)[1].split("?", 1)[0]
            extension = re.search(r";ext=([^;]+)", number, re.I)
            number = number.split(";", 1)[0]
            if extension:
                number += " ext " + extension.group(1)
            if number:
                add("phone", number, f"{lowered.split(':', 1)[0]} link", 1.0, context)

    for address_match in _EMAIL.finditer(visible_text):
        start, end = address_match.span()
        add("email", address_match.group(), "visible text", 0.9,
            visible_text[max(0, start - 60):min(len(visible_text), end + 60)])
    for address in _OBFUSCATED_EMAIL.finditer(visible_text):
        local, domain = address.groups()
        decoded_domain = re.sub(
            r"\s*(?:\[\s*dot\s*\]|\(\s*dot\s*\)|\{\s*dot\s*\}|\s+dot\s+)\s*",
            ".", domain, flags=re.I,
        )
        start, end = address.span()
        add("email", f"{local}@{decoded_domain}", "visible text", 0.78,
            visible_text[max(0, start - 60):min(len(visible_text), end + 60)])

    for match in _PHONE_CANDIDATE.finditer(visible_text):
        value = match.group().strip()
        digits = "".join(char for char in value if char.isdigit())
        if not 7 <= len(digits) <= 15 or date_like.fullmatch(value):
            continue
        groups = re.findall(r"\d+", value)
        context = visible_text[max(0, match.start() - 70):min(len(visible_text), match.end() + 70)]
        has_phone_cue = bool(cue.search(context))
        if not has_phone_cue and len(groups) not in (3, 4) and not value.startswith("+"):
            continue
        if (len(groups) == 3 and len(groups[-1]) == 4
                and groups[0].isdigit() and groups[1].isdigit()
                and int(groups[0]) <= 12 and int(groups[1]) <= 31):
            continue
        if len(groups) == 2 and all(len(group) == 4 for group in groups):
            continue
        start, end = match.span()
        before = visible_text[max(0, start - 12):start]
        if re.search(r"(?:[$£€¥₹]|\b(?:usd|eur|gbp|pkr|inr|price|cost)\s*)\s*$", before, re.I):
            continue
        add("phone", value, "visible text", 0.96 if has_phone_cue else 0.82, context)

    for tag in soup.find_all("address"):
        value = _clean(tag.get_text(" ", strip=True))
        if value:
            add("address", value, "address element", 0.95, value)

    microdata = _microdata_objects(soup)
    for obj in _iter_structured_objects([*structured, *microdata]):
        source = str(obj.get("@source") or "JSON-LD")
        for kind, field_name in (("email", "email"), ("phone", "telephone"), ("fax", "faxNumber")):
            raw = _schema_text(obj.get(field_name))
            if kind == "email":
                raw = raw.removeprefix("mailto:")
                for address in _email_addresses(raw):
                    add(kind, address, source, 0.98, _schema_text(obj.get("name")))
            elif raw:
                add(kind, raw, source, 0.98, _schema_text(obj.get("name")))
        address = _schema_address(obj.get("address"))
        if not address and "postaladdress" in _schema_text(obj.get("@type")).casefold():
            address = _schema_address(obj)
        if address:
            add("address", address, source, 0.98, _schema_text(obj.get("name")))
        same_as = obj.get("sameAs")
        profile_values = same_as if isinstance(same_as, list) else [same_as]
        for profile in profile_values:
            profile_url = _schema_text(profile)
            platform = _social_platform(profile_url)
            if platform or profile_url.startswith(("http://", "https://")):
                add("social profile", profile_url, source, 0.98, platform or "schema.org sameAs")

    address_meta = []
    for key, value in meta.items():
        folded_key = key.casefold()
        if "email" in folded_key or folded_key in {"author", "contact"}:
            for address in _email_addresses(value):
                add("email", address, "metadata", 0.9, key)
        if any(token in folded_key for token in ("phone", "telephone", "fax")) and value.strip():
            kind = "fax" if "fax" in folded_key else "phone"
            add(kind, value, "metadata", 0.85, key)
        if any(token in folded_key for token in (
                "address", "street-address", "locality", "region", "postal-code", "country-name")):
            if value.strip():
                address_meta.append(value)
    if address_meta:
        add("address", ", ".join(dict.fromkeys(address_meta)), "metadata", 0.85, "Page metadata")

    for link in links:
        if link.get("category") == "social profile":
            add("social profile", str(link.get("url") or ""), "social profile link", 0.95,
                str(link.get("text") or link.get("platform") or ""))

    return details[:500]


def _contacts_from_details(details: list[dict[str, str | float]]) -> dict[str, list[str]]:
    groups = {
        "email": "emails", "phone": "phones", "fax": "faxes",
        "address": "addresses", "social profile": "social_profiles",
    }
    result: dict[str, list[str]] = {}
    for item in details:
        group = groups.get(str(item["kind"]))
        value = str(item["value"])
        if group and value not in result.setdefault(group, []):
            result[group].append(value)
    return result


def extract_contacts(
    soup: BeautifulSoup, text: str, structured: list[dict] | None = None,
    links: list[dict] | None = None, meta: dict[str, str] | None = None,
) -> dict[str, list[str]]:
    """Compatibility wrapper returning categorized contact values."""
    return _contacts_from_details(
        _contact_details(soup, text, structured or [], links or [], meta or {}))


_PAGINATION_CONTAINER_WORDS = re.compile(r"pag(?:e|ing|inat)|pager", re.I)
_CURRENT_PAGE_MARKER = re.compile(r"current|active|selected", re.I)


def _numbered_pagination_next_url(soup: BeautifulSoup, base: str) -> str:
    """Many sites show page numbers (1 2 3 ...) with no "next"/">" text and no ``rel="next"`` at
    all - only the page you are on is marked, usually with a "current"/"active" class. This finds
    the smallest numbered link greater than the current page inside a container that looks like a
    pagination widget, so a numbered-only pager is still followed."""
    best: tuple[int, str] | None = None
    for container in soup.find_all(["nav", "ul", "ol", "div"]):
        ident = " ".join([container.get("id") or "", " ".join(container.get("class") or []),
                           container.get("role") or ""])
        if not _PAGINATION_CONTAINER_WORDS.search(ident):
            continue
        current_number: int | None = None
        numbered_links: list[tuple[int, str]] = []
        for element in container.find_all(["a", "span", "strong", "li"]):
            text = _clean(element.get_text(" ", strip=True))
            if not text.isdigit():
                continue
            number = int(text)
            href = element.get("href") if element.name == "a" else None
            element_ident = " ".join([element.get("id") or "", " ".join(element.get("class") or [])])
            parent = element.parent if isinstance(element.parent, Tag) else None
            parent_ident = " ".join([parent.get("id") or "", " ".join(parent.get("class") or [])]) if parent else ""
            is_marked_current = bool(_CURRENT_PAGE_MARKER.search(element_ident)) or (
                not href and bool(_CURRENT_PAGE_MARKER.search(parent_ident)))
            if is_marked_current:
                current_number = number
            if href and href.strip() not in {"", "#"}:
                numbered_links.append((number, href))
        if not numbered_links:
            continue
        if current_number is None:
            # No element was explicitly marked "current" (common when page 1 is plain text,
            # not a link, with no class of its own): the smallest linked number is the next page.
            current_number = min(n for n, _ in numbered_links) - 1
        for number, href in numbered_links:
            if number <= current_number:
                continue
            if best is None or number < best[0]:
                best = (number, href)
    return _absolute(base, best[1]) if best else ""


_LOAD_MORE_URL_ATTRIBUTES = (
    "data-url", "data-next", "data-next-url", "data-href", "data-load-more-url",
    "data-loadmore-url", "data-page-url", "data-ajax-url", "data-endpoint", "data-target-url",
)


def _load_more_data_url(soup: BeautifulSoup, base: str) -> str:
    """A "Load more" control is usually a <button>, not a link - clicking it runs JavaScript that
    fetches the next batch from an address stashed in one of its own data-* attributes. This reads
    that address directly, so the next batch can be followed without running the page's script."""
    for element in soup.find_all(["button", "a"]):
        label = _clean(element.get_text(" ", strip=True)).casefold() or _clean(element.get("aria-label") or "").casefold()
        if label not in _NEXT_WORDS:
            continue
        for attribute in _LOAD_MORE_URL_ATTRIBUTES:
            value = element.get(attribute)
            if value and value.strip() not in {"", "#"}:
                return _absolute(base, value.strip())
    return ""


def find_next_url(soup: BeautifulSoup, base: str) -> str:
    for tag in soup.find_all(["link", "a"], rel=True):
        rel = tag.get("rel")
        rel = rel if isinstance(rel, list) else str(rel).split()
        if "next" in [r.casefold() for r in rel] and tag.get("href"):
            return _absolute(base, tag["href"])
    for anchor in soup.find_all("a", href=True):
        label = _clean(anchor.get_text(" ", strip=True)).casefold() or _clean(anchor.get("aria-label") or "").casefold()
        if label in _NEXT_WORDS and anchor["href"].strip() not in {"#", ""}:
            return _absolute(base, anchor["href"])
    found = _load_more_data_url(soup, base)
    if found:
        return found
    return _numbered_pagination_next_url(soup, base)


def _looks_login_walled(soup: BeautifulSoup, text: str) -> bool:
    return bool(soup.find("input", attrs={"type": "password"})) and len(text) < 600


def _looks_js_only(soup: BeautifulSoup, text: str, datasets: list[Dataset]) -> bool:
    scripts = len(soup.find_all("script"))
    html_root = soup.find(id=re.compile(r"^(root|app|__next|__nuxt)$", re.I))
    return len(text) < 400 and not datasets and (scripts >= 3 or html_root is not None)


# ------------------------------------------------------------------- parse a page
_GENERIC_HEADER = re.compile(r"^(column|col|field|unnamed)[\s_-]*\d*$", re.I)
_KIND_BASE = {"table": 0.9, "custom": 1.0, "structured": 0.9, "embedded": 0.85, "items": 0.75, "pages": 1.0}
_KIND_WHY = {
    "table": "a real table on the page", "custom": "your own rule", "structured": "the page's structured data",
    "embedded": "data embedded in the page", "items": "guessed from repeated blocks on the page",
}


def score_dataset(dataset: Dataset) -> Dataset:
    """Rate how much to trust a table (0..1) and say why in plain words."""
    rows, headers = dataset.rows, dataset.headers
    cells = sum(len(r) for r in rows) or 1
    filled = sum(1 for r in rows for c in r if str(c).strip())
    fill = filled / cells
    named = sum(1 for h in headers if h.strip() and not _GENERIC_HEADER.match(h.strip())) / max(1, len(headers))
    size = min(1.0, len(rows) / 5)
    base = _KIND_BASE.get(dataset.kind, 0.7)
    dataset.confidence = round(max(0.0, min(1.0, base * (0.5 * fill + 0.2 * named + 0.3 * size))), 2)
    dataset.missing_by_column = [
        sum(1 for row in rows if index >= len(row) or not str(row[index]).strip())
        for index in range(len(headers))
    ]
    parts = [f"{_KIND_WHY.get(dataset.kind, 'detected automatically')}", f"{len(rows)} row(s)",
             f"{round(fill * 100)}% of cells filled"]
    if named < 0.7:
        parts.append("some columns have no real name")
    if len(rows) < 3:
        parts.append("very few rows")
    dataset.reason = "; ".join(parts)
    return dataset


def field_quality(dataset: Dataset) -> list[dict]:
    """Per-column fill/missing counts for a table, so a gap in one field doesn't hide behind the
    table's single overall confidence score - e.g. a table that is "90% filled" could still be
    missing the one column you actually need in every row."""
    total = len(dataset.rows)
    missing_by_column = dataset.missing_by_column if len(dataset.missing_by_column) == len(dataset.headers) else [
        sum(1 for row in dataset.rows if index >= len(row) or not str(row[index]).strip())
        for index in range(len(dataset.headers))
    ]
    report = []
    for index, header in enumerate(dataset.headers):
        missing = missing_by_column[index]
        report.append({
            "column": header,
            "rows": total,
            "filled": total - missing,
            "missing": missing,
            "missing_percent": round(100 * missing / total, 1) if total else 0.0,
        })
    return report


_TABLE_TAG = re.compile(r"<(/?)(table|thead|tbody|tfoot|tr|td|th)\b[^>]*>", re.I)


def repair_table_markup(html: str) -> str:
    """Close the <td>/<th>/<tr> tags that old HTML leaves open (they are legal to omit), so the table
    parses as rows and cells instead of one deeply nested cell."""
    low = html.casefold()
    if low.count("<td") + low.count("<th ") + low.count("<th>") <= low.count("</td") + low.count("</th") + 0:
        return html
    out: list[str] = []
    position = 0
    stack: list[dict] = []                     # one entry per open <table>: {"cell": name|None, "row": bool}

    def close_cell(state) -> None:
        if state["cell"]:
            out.append(f"</{state['cell']}>")
            state["cell"] = None

    def close_row(state) -> None:
        close_cell(state)
        if state["row"]:
            out.append("</tr>")
            state["row"] = False

    for match in _TABLE_TAG.finditer(html):
        out.append(html[position:match.start()])
        position = match.end()
        closing, name = bool(match.group(1)), match.group(2).casefold()
        tag = match.group(0)
        if name == "table":
            if closing:
                if stack:
                    close_row(stack[-1])
                    stack.pop()
            else:
                stack.append({"cell": None, "row": False})
            out.append(tag)
            continue
        if not stack:
            out.append(tag)
            continue
        state = stack[-1]
        if name in {"thead", "tbody", "tfoot"}:
            close_row(state)
        elif name == "tr":
            if closing:
                close_cell(state)
                state["row"] = False
            else:
                close_row(state)
                state["row"] = True
        else:                                   # td / th
            if closing:
                state["cell"] = None
            else:
                close_cell(state)
                if not state["row"]:
                    out.append("<tr>")
                    state["row"] = True
                state["cell"] = name
        out.append(tag)
    out.append(html[position:])
    return "".join(out)


def parse_page(html: str, url: str, status: int = 200, rules: list | None = None, rules_only: bool = False) -> PageData:
    """Turn one page of HTML into structured data.  Pure and offline."""
    soup = BeautifulSoup(repair_table_markup(html), "html.parser")
    page = PageData(url=url, final_url=url, status=status,
                    fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    title_tag = soup.find("title")
    page.meta = extract_meta(soup, url)
    page.title = _clean(title_tag.get_text()) if title_tag else page.meta.get("og:title", "")
    page.description = page.meta.get("description") or page.meta.get("og:description", "")
    root = soup.find("html")
    page.language = (root.get("lang") if root is not None else "") or ""
    for tag in soup.find_all(["h1", "h2", "h3"]):
        text = _clean(tag.get_text(" ", strip=True))
        if text:
            page.headings.append((int(tag.name[1]), text[:200]))
    page.structured, embedded = extract_json_data(soup)
    page.datasets = (
        extract_tables(soup)
        + extract_item_groups(soup, url)
        + extract_forms(soup, url)
        + embedded
    )
    page.text = extract_text(soup)
    page.links = extract_links(soup, url)
    page.images = extract_images(soup, url, page.meta, page.structured)
    page.contact_details = _contact_details(soup, page.text, page.structured, page.links, page.meta)
    page.contacts = _contacts_from_details(page.contact_details)
    page.entities = extract_entities(soup, page.structured, page.meta, page.datasets)
    page.next_url = find_next_url(soup, url)
    if rules:
        import site_custom
        custom = []
        for dataset, note in site_custom.apply_rules(soup, url, rules):
            if dataset is not None:
                custom.append(dataset)
            if note:
                page.notes.append(note)
        page.datasets = custom if rules_only else custom + page.datasets
    for dataset in page.datasets:
        dataset.source = url
        if dataset.confidence < 0:
            score_dataset(dataset)
    login_walled = _looks_login_walled(soup, page.text)
    soft_failure = site_soft404.classify(page.title, page.text, page.status)
    # A sign-in page is often short on visible text too, but it is not a fake "not found"/blocked/
    # challenge/empty-shell page: it is a real page that is legitimately asking the visitor to log in,
    # so a login wall always takes priority over the (much less specific) empty_shell category. A page
    # that is nothing but a data table (no narrative text, no title) is real data too, not an empty
    # shell, so empty_shell never overrides a page where real datasets were actually extracted.
    is_overridden_empty_shell = soft_failure is not None and soft_failure.category == "empty_shell" and (
        login_walled or page.datasets)
    if soft_failure is not None and not is_overridden_empty_shell:
        page.soft_failure = soft_failure.category
        page.notes.append(soft_failure.note)
        page.datasets = []      # a fake "not found", blocked or challenge page has nothing worth keeping
    elif login_walled:
        page.notes.append("This page asks you to sign in. Only the public part could be read.")
    elif _looks_js_only(soup, page.text, page.datasets):
        page.notes.append(
            JS_ONLY_NOTE + "Tick \"Page needs JavaScript\" to read it through your Edge/Chrome, or use the site's own export or API.")
    if not (page.datasets or page.text or page.links):
        page.notes.append("No readable data was found on this page.")
    return page


def parse_json_response(text: str, url: str) -> PageData:
    """A link that points straight at JSON data."""
    page = PageData(url=url, final_url=url, title=urlsplit(url).path.rsplit("/", 1)[-1] or url,
                    fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    try:
        data = json.loads(text)
    except ValueError as error:
        raise ScrapeError(f"The link returned JSON that could not be read: {error}", "parse") from error
    lists = _find_record_lists(data)
    if isinstance(data, list) and data and all(isinstance(i, dict) for i in data):
        lists = [("data", data)] + [x for x in lists if x[0] != "data"]
    for path, records in lists[:6]:
        dataset = _rows_dataset(f"Data: {path[-40:]}", "embedded", records, url)
        if dataset:
            page.datasets.append(dataset)
    page.structured = [data] if isinstance(data, dict) else []
    page.text = json.dumps(data, ensure_ascii=False, indent=2)[:MAX_TEXT_CHARS]
    if not page.datasets:
        page.notes.append("The JSON has no list of similar records to turn into a table; the raw data is saved as text.")
    return page


def parse_csv_response(text: str, url: str) -> PageData:
    page = PageData(url=url, final_url=url, title=urlsplit(url).path.rsplit("/", 1)[-1] or url,
                    fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]
    if len(rows) >= 2:
        width = max(len(r) for r in rows)
        headers = _unique_headers([c.strip() or f"Column {i}" for i, c in enumerate(rows[0] + [""] * (width - len(rows[0])), 1)])
        page.datasets.append(Dataset("CSV data", "table", headers,
                                     [r + [""] * (width - len(r)) for r in rows[1:MAX_ROWS + 1]], url))
    return page


def _xml_local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].casefold()


def _xml_feed_root(text: str) -> ET.Element | None:
    try:
        root = ET.fromstring(text)
    except (ET.ParseError, ValueError):
        return None
    return root if _xml_local_name(root.tag) in {"rss", "feed", "rdf"} else None


def _discover_xml_feed_urls(html: str, base: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    feed_types = {"application/atom+xml", "application/rss+xml", "application/rdf+xml"}
    feeds = []
    seen = set()
    for link in soup.find_all("link", href=True):
        rel = link.get("rel", [])
        rel_values = rel.split() if isinstance(rel, str) else rel
        rel_tokens = {str(token).casefold() for token in rel_values}
        content_type = str(link.get("type") or "").split(";", 1)[0].strip().casefold()
        if "alternate" not in rel_tokens or content_type not in feed_types:
            continue
        target = _absolute(base, str(link.get("href") or ""))
        if not target or not _same_site(base, target):
            continue
        key = site_discovery.site_key(target)
        if key not in seen:
            seen.add(key)
            feeds.append(target)
        if len(feeds) >= 3:
            break
    return feeds


def _xml_child(element: ET.Element, names: set[str]) -> ET.Element | None:
    return next((child for child in element if _xml_local_name(child.tag) in names), None)


def _xml_value(element: ET.Element, names: set[str]) -> str:
    child = _xml_child(element, names)
    if child is None:
        return ""
    raw = (ET.tostring(child, encoding="unicode", method="html")
           if len(child) else "".join(child.itertext())).strip()
    if not raw:
        return ""
    if not re.search(r"<[A-Za-z!/][^>]*>|&lt;/?[A-Za-z]", raw, re.IGNORECASE):
        return _clean(unescape(raw))
    parsed = BeautifulSoup(unescape(raw), "html.parser")
    _strip_noise(parsed)
    return _clean(parsed.get_text(" ", strip=True))


def _xml_feed_item_link(item: ET.Element, atom: bool) -> str:
    links = [child for child in item if _xml_local_name(child.tag) == "link"]
    if atom:
        alternate = next((link for link in links if link.get("rel", "alternate") == "alternate"), None)
        link = alternate if alternate is not None else next(
            (candidate for candidate in links if candidate.get("href")), None)
        return (link.get("href") or "").strip() if link is not None else ""
    return "".join(links[0].itertext()).strip() if links else ""


def parse_xml_feed_response(text: str, url: str, status: int = 200) -> PageData:
    """Convert a public RSS/Atom feed into readable page details and a records table."""
    root = _xml_feed_root(text)
    if root is None:
        raise ScrapeError("The link did not contain a readable RSS or Atom feed.", "parse")

    root_name = _xml_local_name(root.tag)
    atom = root_name == "feed"
    channel = root if atom else _xml_child(root, {"channel"})
    if channel is None:
        channel = root
    item_parent = root if root_name == "rdf" else channel
    item_name = "entry" if atom else "item"
    items = [child for child in item_parent if _xml_local_name(child.tag) == item_name]
    feed_title = _xml_value(channel, {"title"})
    feed_description = _xml_value(channel, {"description", "subtitle"})
    page = PageData(
        url=url, final_url=url, status=status,
        title=feed_title or (urlsplit(url).path.rsplit("/", 1)[-1] or url),
        description=feed_description,
        language=channel.get("{http://www.w3.org/XML/1998/namespace}lang", "")
        or _xml_value(channel, {"language"}),
        fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        meta={"feed:type": "Atom" if atom else "RSS"},
    )
    for key, names in (
        ("generator", {"generator"}), ("updated", {"lastbuilddate", "updated"}),
        ("link", {"link"}), ("language", {"language"}),
    ):
        value = _xml_value(channel, names)
        if value:
            page.meta[key] = value
    if feed_title:
        page.headings.append((1, feed_title))

    records: list[dict[str, str]] = []
    for item in items[:MAX_ROWS]:
        record = {
            "title": _xml_value(item, {"title"}),
            "link": _xml_feed_item_link(item, atom),
            "published": _xml_value(item, {"pubdate", "published", "updated", "date"}),
            "author": _xml_value(item, {"creator", "author"}),
            "summary": _xml_value(item, {"description", "summary", "content", "encoded"}),
            "id": _xml_value(item, {"guid", "id"}),
            "categories": ", ".join(
                (child.get("term") or " ".join(child.itertext())).strip()
                for child in item if _xml_local_name(child.tag) == "category"
            ),
        }
        if any(record.values()):
            records.append(record)

    fields = ("title", "link", "published", "author", "summary", "id", "categories")
    headers = [field_name for field_name in fields if any(record[field_name] for record in records)]
    seen_authors: set[str] = set()
    seen_author_emails: set[str] = set()
    for record in records:
        author = record["author"]
        if not author:
            continue
        email_matches = _email_addresses(author)
        for email in email_matches:
            normalized = _contact_normalized("email", email)
            if normalized in seen_author_emails:
                continue
            seen_author_emails.add(normalized)
            page.contact_details.append({
                "kind": "email", "value": email, "normalized": normalized,
                "source": "RSS/Atom author", "confidence": 0.8,
                "context": record["title"][:240],
            })
        if email_matches:
            page.contacts["emails"] = list(dict.fromkeys(
                [*page.contacts.get("emails", []), *email_matches]))
        author_name = author
        for email in email_matches:
            author_name = author_name.replace(email, "")
        author_name = author_name.strip(" <>(),")
        author_key = author_name.casefold()
        if author_name and author_key not in seen_authors:
            seen_authors.add(author_key)
            page.entities.append({
                "type": "Person", "name": author_name, "url": "", "role": "",
                "organization": "", "address": "",
                "email": email_matches[0] if email_matches else "", "phone": "",
                "profiles": "", "source": "RSS/Atom item author", "confidence": 0.8,
            })
    if records and headers:
        page.datasets.append(Dataset(
            "Feed items", "structured", headers,
            [[record[field_name] for field_name in headers] for record in records], url,
        ))
        page.structured = records
        page.text = "\n\n".join(
            block for record in records
            for block in (record["title"], record["summary"])
            if block
        )[:MAX_TEXT_CHARS]
        host = urlsplit(url).netloc.casefold().removeprefix("www.")
        for record in records:
            target = _absolute(url, record["link"])
            if not target:
                continue
            target_host = urlsplit(target).netloc.casefold().removeprefix("www.")
            page.links.append({
                "text": record["title"][:200], "url": target,
                "type": "internal" if target_host == host else "external",
            })
            if len(page.links) >= MAX_LINKS:
                break
        score_dataset(page.datasets[0])
    else:
        page.notes.append("The RSS/Atom feed did not contain readable item records.")
    return page


# ------------------------------------------------------------------------ network
def find_browser() -> str | None:
    """Edge / Chrome / Chromium already installed on this computer (nothing is bundled)."""
    names = ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "chrome", "msedge"]
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    candidates: list[str] = []
    if sys.platform == "win32":
        for root in filter(None, (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"), os.environ.get("LOCALAPPDATA"))):
            candidates += [
                rf"{root}\Microsoft\Edge\Application\msedge.exe",
                rf"{root}\Google\Chrome\Application\chrome.exe",
            ]
    elif sys.platform == "darwin":
        candidates += [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ]
    return next((c for c in candidates if os.path.isfile(c)), None)


def _validate_public_url(url: str) -> str:
    """Reject malformed URLs and destinations that are not globally routable.

    DNS answers are checked on every request/redirect hop. The check deliberately
    rejects a hostname if any returned address is non-public.
    """
    try:
        parts = urlsplit(url)
        if parts.scheme.casefold() not in {"http", "https"}:
            raise ValueError("only HTTP and HTTPS are supported")
        if not parts.hostname or parts.username is not None or parts.password is not None:
            raise ValueError("a hostname is required and URL credentials are not allowed")
        if parts.port is not None and not 1 <= parts.port <= 65535:
            raise ValueError("invalid port")
        host = parts.hostname.rstrip(".").encode("idna").decode("ascii").casefold()
        if not host or host == "localhost" or host.endswith(".localhost"):
            raise ValueError("localhost destinations are not allowed")
        try:
            addresses = [ipaddress.ip_address(host)]
        except ValueError:
            records = socket.getaddrinfo(host, parts.port or (443 if parts.scheme == "https" else 80),
                                         type=socket.SOCK_STREAM)
            addresses = [ipaddress.ip_address(record[4][0].split("%", 1)[0]) for record in records]
        if not addresses or any(not address.is_global for address in addresses):
            raise ValueError("the host resolves to a private, local, or reserved network address")
        return url
    except ScrapeError:
        raise
    except (ValueError, UnicodeError, OSError, socket.gaierror) as error:
        raise ScrapeError(f"Unsafe or invalid website address: {error}", "unsafe_url") from error


def safe_get(session: requests.Session, url: str, *, max_redirects: int = 5, proxy=None, **kwargs):
    """GET through the pinned-address proxy, validating every redirect before following it.

    URL validation alone is not sufficient: requests resolves the hostname again when it opens
    the socket. SafeProxy performs the final DNS lookup and connects to the exact public sockaddr
    it checked, closing that DNS-rebinding window for ordinary HTTP fetches too.
    """
    import site_render_proxy

    current = _validate_public_url(url)
    original = urlsplit(current)
    owned = proxy is None               # a caller that makes many requests passes one shared proxy (starting one costs ~20 ms)
    if owned:
        proxy = site_render_proxy.SafeProxy(max_bytes=None, deadline_seconds=None)
        proxy.start()
    proxy_url = f"http://127.0.0.1:{proxy.port}"
    request_kwargs = {**kwargs, "proxies": {"http": proxy_url, "https": proxy_url}}
    try:
        for hop in range(max_redirects + 1):
            response = session.get(current, allow_redirects=False, **request_kwargs)
            if response.status_code not in {301, 302, 303, 307, 308}:
                original_close = response.close

                class _CloseWithProxyCleanup:
                    """Keep Response.close behaviour and its attributes while releasing the proxy."""

                    def __init__(self, close, owner):
                        self._close = close
                        self._owner = owner
                        self._closed = False

                    def __call__(self):
                        if self._closed:
                            return
                        self._closed = True
                        try:
                            self._close()
                        finally:
                            self._owner.stop()

                    def __getattr__(self, name):
                        # In particular, preserve Mock assertion helpers used by tests.
                        return getattr(self._close, name)

                if owned:        # keep the proxy alive for stream=True callers until the response is closed
                    response.close = _CloseWithProxyCleanup(original_close, proxy)
                return response
            location = response.headers.get("Location")
            response.close()
            if not location:
                raise ScrapeError("The site returned a redirect without a destination.", "redirect")
            if hop >= max_redirects:
                raise ScrapeError("The site redirected too many times.", "redirect")
            target = urljoin(current, location)
            _validate_public_url(target)
            target_parts = urlsplit(target)
            if (target_parts.scheme, target_parts.netloc) != (original.scheme, original.netloc):
                # Never forward caller-supplied credentials across origins.
                request_kwargs["headers"] = {**request_kwargs.get("headers", {}), "Authorization": None,
                                             "Cookie": None, "Proxy-Authorization": None}
            current = target
        raise ScrapeError("The site redirected too many times.", "redirect")
    except BaseException:
        if owned:
            proxy.stop()
        raise


MAX_SCROLL_ROUNDS = 20          # a hard ceiling regardless of what a caller asks for
SCROLL_SETTLE_ROUNDS = 2        # consecutive no-taller-than-before rounds before we stop scrolling
SCROLL_PAUSE_SECONDS = 1.0      # time to let lazily-loaded content arrive after each scroll
DEFAULT_SCROLL_ROUNDS = 8       # used by Fetcher when the "scroll for more" option is on


def _browser_base_flags(browser: str, port: int, profile: str) -> list[str]:
    """Flags shared by every headless launch: safe-network routing plus a quiet, disposable profile."""
    return [
        browser, "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars", "--mute-audio",
        "--no-first-run", "--disable-extensions", f"--user-data-dir={profile}",
        # Every request goes through our checking proxy - even ones to this computer (<-loopback>) - and the
        # browser may not look names up by itself, so there is no way around the check.
        f"--proxy-server=http://127.0.0.1:{port}", "--proxy-bypass-list=<-loopback>",
        "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1",
        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp", "--webrtc-ip-handling-policy=disable_non_proxied_udp",
        "--disable-background-networking", "--disable-component-update", "--disable-sync", "--no-pings",
        "--disable-default-apps", "--disable-domain-reliability", "--disable-breakpad",
        "--disable-features=OptimizationHints,Translate,MediaRouter,NetworkPrediction",
        f"--user-agent={BROWSER_UA}",
    ]


def _render_once(base_flags: list[str], url: str, timeout: float, wait_ms: int,
                  cancelled: Callable[[], bool] | None) -> str:
    """The previous, one-shot behaviour: load, wait a fixed (virtual) time budget, dump the DOM, exit.
    Cannot see content that only appears once a page is scrolled further down."""
    command = [*base_flags, f"--virtual-time-budget={wait_ms}", "--dump-dom", url]
    try:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    except OSError as error:
        raise ScrapeError(f"The browser could not be started: {error}", "no_browser") from error
    deadline = time.monotonic() + timeout
    output = b""
    try:
        while True:
            try:
                output, _ = process.communicate(timeout=0.3)
                break
            except subprocess.TimeoutExpired:
                if cancelled and cancelled():
                    raise ScrapeError("The website scraping operation was cancelled.", "cancelled") from None
                if time.monotonic() > deadline:
                    raise ScrapeError("The browser took too long to load the page.", "network") from None
    finally:
        if process.poll() is None:
            process.kill()
            try:
                process.communicate(timeout=5)
            except (subprocess.TimeoutExpired, OSError):
                pass
    return output.decode("utf-8", errors="replace")


def _render_with_scrolling(base_flags: list[str], profile: str, url: str, timeout: float, wait_ms: int,
                           scroll_rounds: int, cancelled: Callable[[], bool] | None,
                           wait_selector: str = "", click_selector: str = "", click_limit: int = 1,
                           action_notes: list[str] | None = None) -> str:
    """Load the page under real control (DevTools Protocol, over the browser's local debugging
    port) instead of the one-shot ``--dump-dom`` path, so it can be scrolled to the bottom
    repeatedly - picking up "infinite scroll" content that only loads once a page is scrolled
    this far - before its final HTML is read back."""
    import site_render_cdp
    command = [*base_flags, "--remote-debugging-port=0", "--remote-debugging-address=127.0.0.1", "about:blank"]
    try:
        process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    except OSError as error:
        raise ScrapeError(f"The browser could not be started: {error}", "no_browser") from error

    def check_alive() -> None:
        if cancelled and cancelled():
            raise ScrapeError("The website scraping operation was cancelled.", "cancelled")
        if process.poll() is not None:
            raise ScrapeError("The browser closed unexpectedly while reading this page.", "network")

    session = None
    try:
        check_alive()
        try:
            port = site_render_cdp.read_devtools_port(profile, timeout=min(10.0, timeout))
            session = site_render_cdp.CDPSession(port, timeout=min(10.0, timeout))
        except site_render_cdp.CDPError as error:
            raise ScrapeError(f"The browser could not be controlled for scrolling: {error}", "network") from error
        session.navigate(url, timeout=timeout)
        load_deadline = time.monotonic() + max(1.0, wait_ms / 1000)
        while time.monotonic() < load_deadline:
            check_alive()
            try:
                if session.evaluate("document.readyState") == "complete":
                    break
            except site_render_cdp.CDPError:
                pass            # the new document is still being set up right after navigation; try again
            time.sleep(0.1)
        if wait_selector:
            selector_json = json.dumps(wait_selector)
            selector_deadline = time.monotonic() + min(timeout, MAX_SELECTOR_WAIT_SECONDS)
            found = False
            while time.monotonic() < selector_deadline:
                check_alive()
                try:
                    found = bool(session.evaluate(
                        f"Boolean(document.querySelector({selector_json}))"))
                except site_render_cdp.CDPError as error:
                    raise ScrapeError(f"The wait selector could not be used: {error}", "invalid") from error
                if found:
                    break
                time.sleep(0.2)
            if not found and action_notes is not None:
                action_notes.append(
                    f"Wait selector '{wait_selector}' was not found on {url}; available page content was still read.")
        if click_selector:
            selector_json = json.dumps(click_selector)
            expression = (
                "(() => { const matches = Array.from(document.querySelectorAll(" + selector_json + ")); "
                "const button = matches.find(element => { "
                "if (!(element instanceof HTMLButtonElement) || element.type !== 'button' "
                "|| element.disabled || element.form) return false; "
                "const style = window.getComputedStyle(element); "
                "const label = [element.getAttribute('aria-label') || '', element.innerText || ''].join('\\n'); "
                "return element.getClientRects().length > 0 && style.visibility !== 'hidden' "
                "&& style.display !== 'none' && style.opacity !== '0' "
                "&& /^(load|show|view|see)\\s+more\\b|^more\\s+(results|items|posts|products)\\b|^load\\s+(older|next)\\b/mi.test(label); "
                "}); "
                "if (!button) return 'unavailable'; button.click(); return 'clicked'; })()")
            clicked = 0
            for _ in range(min(max(1, click_limit), MAX_BROWSER_ACTION_CLICKS)):
                check_alive()
                try:
                    result = session.evaluate(expression)
                except site_render_cdp.CDPError as error:
                    raise ScrapeError(f"The load-more selector could not be used: {error}", "invalid") from error
                if result != "clicked":
                    if action_notes is not None:
                        action_notes.append(
                            f"No enabled, non-form button matched '{click_selector}' on {url}; remaining clicks were skipped.")
                    break
                clicked += 1
                settle_deadline = time.monotonic() + 0.5
                while time.monotonic() < settle_deadline:
                    check_alive()
                    time.sleep(min(0.1, settle_deadline - time.monotonic()))
            if clicked and action_notes is not None:
                action_notes.append(f"Clicked the selected load-more button {clicked} time(s) on {url}.")
        previous_height = -1
        settled = 0
        for _ in range(min(max(0, scroll_rounds), MAX_SCROLL_ROUNDS)):
            check_alive()
            try:
                session.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                time.sleep(SCROLL_PAUSE_SECONDS)
                height = session.evaluate("document.body.scrollHeight")
            except site_render_cdp.CDPError:
                break           # the page's own script broke mid-scroll; read back whatever it has so far
            if not isinstance(height, (int, float)):
                break
            if height <= previous_height:
                settled += 1
                if settled >= SCROLL_SETTLE_ROUNDS:
                    break
            else:
                settled = 0
            previous_height = height
        try:
            html = session.evaluate("document.documentElement.outerHTML")
        except site_render_cdp.CDPError as error:
            raise ScrapeError(f"The page could not be read back after scrolling: {error}", "network") from error
        return html if isinstance(html, str) else ""
    finally:
        if session is not None:
            session.close()
        if process.poll() is None:
            process.kill()
            try:
                process.communicate(timeout=5)
            except (subprocess.TimeoutExpired, OSError):
                pass


def render_with_browser(url: str, timeout: float = 45.0, wait_ms: int = 8000, browser: str | None = None,
                        cancelled: Callable[[], bool] | None = None, blocked: list[str] | None = None,
                        scroll_rounds: int = 0, wait_selector: str = "", click_selector: str = "",
                        click_limit: int = 1, action_notes: list[str] | None = None) -> str:
    """The page's HTML after its JavaScript has run, using the installed browser headlessly.

    Safe-network mode: the browser can only reach the internet through :mod:`site_render_proxy`, which
    refuses every private, local or reserved destination (for the page itself, its scripts and images, its
    fetch/XHR calls and its redirects).  Anything refused is added to ``blocked`` when a list is passed.

    ``scroll_rounds`` (0 by default) asks the page to be scrolled to the bottom up to that many times,
    pausing after each scroll for content that only loads once the page is scrolled this far - the
    common "infinite scroll" pattern. 0 keeps the previous one-shot behaviour (load, wait, read) exactly
    as it was. ``wait_selector`` can wait for a CSS element; ``click_selector`` only clicks visible,
    enabled native "load more" buttons outside forms, up to ``click_limit`` times.
    """
    import site_profiles
    try:
        wait_selector = site_profiles.validate_selector(wait_selector, "wait-for")
        click_selector = site_profiles.validate_selector(click_selector, "load-more button")
    except site_profiles.ProfileError as error:
        raise ScrapeError(str(error), "invalid") from error
    if (not isinstance(click_limit, int) or isinstance(click_limit, bool)
            or not 1 <= click_limit <= MAX_BROWSER_ACTION_CLICKS):
        raise ScrapeError(f"Load-more clicks must be between 1 and {MAX_BROWSER_ACTION_CLICKS}.", "invalid")
    # Cancellation may already have been requested before a browser process exists.
    # Check before browser discovery/startup as well as while waiting for the process;
    # otherwise a fast browser exit can race past the polling-loop cancellation check.
    if cancelled is not None and cancelled():
        raise ScrapeError("The website scraping operation was cancelled.", "cancelled") from None
    import site_render_proxy
    browser = browser or find_browser()
    if not browser:
        raise ScrapeError(
            "JavaScript mode needs Microsoft Edge or Google Chrome installed on this computer, and none was found.",
            "no_browser")
    _validate_public_url(url)
    with site_render_proxy.SafeProxy(deadline_seconds=timeout + 15) as proxy, \
            tempfile.TemporaryDirectory(prefix="sd-render-", ignore_cleanup_errors=True) as profile:
        base_flags = _browser_base_flags(browser, proxy.port, profile)
        if scroll_rounds > 0 or wait_selector or click_selector:
            html = _render_with_scrolling(
                base_flags, profile, url, timeout, wait_ms, scroll_rounds, cancelled,
                wait_selector, click_selector, click_limit, action_notes)
        else:
            html = _render_once(base_flags, url, timeout, wait_ms, cancelled)
        if blocked is not None:
            blocked.extend(proxy.blocked)
        too_big = proxy.bytes > proxy.max_bytes
    if too_big:
        raise ScrapeError("The page and everything it loaded were larger than the safety limit.", "size_limit")
    if "<html" not in html.casefold():
        raise ScrapeError("The browser could not load the page (no content came back).", "network")
    return html


class Fetcher:
    """HTTP access with robots.txt awareness and a size cap."""

    def __init__(self, headers: dict[str, str] | None = None, respect_robots: bool = True,
                 timeout: float = 20.0, session: requests.Session | None = None, render: bool = False,
                 cancelled: Callable[[], bool] | None = None, scroll: bool = False,
                 conditional: dict[str, dict[str, str]] | None = None) -> None:
        self.render = render
        self.scroll = scroll           # only meaningful together with render=True
        self.wait_selector = ""
        self.click_selector = ""
        self.click_limit = 1
        self.session = session or requests.Session()
        self.session.headers.update({
            "User-Agent": BROWSER_UA, "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9"})
        if headers:
            self.session.headers.update(headers)
        self.respect_robots = respect_robots
        self.timeout = max(0.1, float(timeout))
        self.cancelled = cancelled or (lambda: False)
        self._robots: dict[str, "site_robots.Robots | None | bool"] = {}
        self.bytes_read = 0
        self.byte_limit = MAX_CRAWL_BYTES
        self._proxy = None                         # the checking proxy for this crawl, started on first use
        self.blocked_requests: list[str] = []      # destinations the browser tried to reach that safe-network mode refused
        self.browser_action_notes: list[str] = []
        self.throttled = 0              # times the site asked us to slow down (429 / 503)
        self.last_seconds = 0.0         # how long the last page took to arrive
        self.request_count = 0
        self.successful_requests = 0
        self.failed_requests = 0
        self.retry_count = 0
        self.blocked_responses = 0
        self.total_request_seconds = 0.0
        self._domain_throttles: dict[str, int] = {}
        self._domain_cooldowns: dict[str, float] = {}
        self._domain_metrics: dict[str, dict[str, int | float]] = {}
        self._domain_last_seconds: dict[str, float] = {}
        self._domain_last_transfer_rates: dict[str, float] = {}
        # ETag/Last-Modified validators known from a previous run (url -> {"etag":.., "last_modified":..}),
        # sent back as If-None-Match / If-Modified-Since so an unchanged page costs a 304, not a full read.
        self.conditional = dict(conditional) if conditional else {}
        self.new_conditional: dict[str, dict[str, str]] = {}   # validators seen this run, for the caller to save

    def _check_cancelled(self) -> None:
        if self.cancelled():
            raise ScrapeError("The website scraping operation was cancelled.", "cancelled")

    def wait(self, seconds: float) -> None:
        """Wait in short slices so cancellation is responsive during crawl delays/retries."""
        deadline = time.monotonic() + max(0.0, seconds)
        while True:
            self._check_cancelled()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(0.1, remaining))

    @staticmethod
    def _retry_after(response: requests.Response, fallback: float) -> float:
        value = response.headers.get("Retry-After", "").strip()
        if value:
            try:
                return min(30.0, max(0.0, float(value)))
            except ValueError:
                try:
                    retry_at = email.utils.parsedate_to_datetime(value)
                    if retry_at.tzinfo is None:
                        retry_at = retry_at.replace(tzinfo=timezone.utc)
                    return min(30.0, max(0.0, (retry_at - datetime.now(timezone.utc)).total_seconds()))
                except (TypeError, ValueError, OverflowError):
                    pass
        return fallback

    def _record_request(self, url: str, status: int | None, elapsed: float) -> None:
        self.request_count += 1
        self.total_request_seconds += elapsed
        origin = self._origin(url).casefold()
        metrics = self._domain_metrics.setdefault(origin, {
            "requests": 0, "successes": 0, "failures": 0, "retries": 0, "blocks": 0, "seconds": 0.0,
        })
        metrics["requests"] += 1
        metrics["seconds"] += elapsed
        if status is not None and status < 400:
            self.successful_requests += 1
            metrics["successes"] += 1
        else:
            self.failed_requests += 1
            metrics["failures"] += 1
        if status in {401, 403, 429, 503}:
            self.blocked_responses += 1
            metrics["blocks"] += 1

    def _record_retry(self, url: str) -> None:
        self.retry_count += 1
        origin = self._origin(url).casefold()
        metrics = self._domain_metrics.setdefault(origin, {
            "requests": 0, "successes": 0, "failures": 0, "retries": 0, "blocks": 0, "seconds": 0.0,
        })
        metrics["retries"] += 1

    def _record_throttle(self, url: str, response: requests.Response) -> None:
        self.throttled += 1
        origin = self._origin(url).casefold()
        count = self._domain_throttles.get(origin, 0) + 1
        self._domain_throttles[origin] = count
        backoff = min(60.0, 2.0 ** min(count - 1, 6))
        cooldown = max(self._retry_after(response, 0.0), backoff)
        until = time.monotonic() + cooldown
        self._domain_cooldowns[origin] = max(self._domain_cooldowns.get(origin, 0.0), until)

    def health_summary(self, url: str) -> dict[str, str | int | float]:
        """Per-crawl request health for this origin, suitable for the diagnostics export."""
        origin = self._origin(url)
        metrics = self._domain_metrics.get(origin.casefold(), {})
        attempts = int(metrics.get("requests", 0))
        successes = int(metrics.get("successes", 0))
        blocks = int(metrics.get("blocks", 0))
        return {
            "domain": urlsplit(origin).netloc,
            "requests": attempts,
            "successes": successes,
            "failures": int(metrics.get("failures", 0)),
            "success_rate": successes / attempts if attempts else 0.0,
            "average_latency_ms": float(metrics.get("seconds", 0.0)) * 1000 / attempts if attempts else 0.0,
            "retries": int(metrics.get("retries", 0)),
            "blocks": blocks,
            "block_rate": blocks / attempts if attempts else 0.0,
        }

    def health_summaries(self) -> list[dict[str, str | int | float]]:
        """Return scorecards for every origin contacted during this crawl."""
        return [self.health_summary(origin) for origin in sorted(self._domain_metrics)]

    def _get_with_retries(self, url: str, *, timeout: float | None = None, stream: bool = False,
                          headers: dict[str, str] | None = None):
        """Retry only transient transport/server failures; never retry policy or content errors."""
        last_error = None
        for attempt in range(MAX_FETCH_ATTEMPTS):
            self._check_cancelled()
            started = time.monotonic()
            try:
                response = safe_get(
                    self.session, url, proxy=self._fetch_proxy(),
                    timeout=(min(10.0, self.timeout), min(5.0, self.timeout)) if timeout is None else timeout,
                    stream=stream, headers=headers)
            except requests.exceptions.SSLError:
                self._record_request(url, None, time.monotonic() - started)
                raise
            except requests.exceptions.RequestException as error:
                self._record_request(url, None, time.monotonic() - started)
                last_error = error
                if attempt + 1 >= MAX_FETCH_ATTEMPTS:
                    raise
                self._record_retry(url)
                self.wait(min(4.0, 0.5 * (2 ** attempt)))
                continue
            self._record_request(url, response.status_code, time.monotonic() - started)
            if response.status_code in {429, 503}:
                self._record_throttle(url, response)
            if response.status_code not in RETRYABLE_HTTP_STATUSES or attempt + 1 >= MAX_FETCH_ATTEMPTS:
                return response
            self._record_retry(url)
            delay = self._retry_after(response, min(4.0, 0.5 * (2 ** attempt)))
            if response.status_code in {429, 503}:
                origin = self._origin(url).casefold()
                cooldown = max(0.0, self._domain_cooldowns.get(origin, 0.0) - time.monotonic())
                delay = max(delay, cooldown)
            response.close()
            self.wait(delay)
        if last_error:
            raise last_error
        raise ScrapeError("The request could not be completed.", "network")

    def _fetch_proxy(self):
        """One checking proxy for the whole crawl (a fresh one per request cost about 0.1 s each)."""
        if self._proxy is None:
            import site_render_proxy
            proxy = site_render_proxy.SafeProxy(max_bytes=None, deadline_seconds=None)
            proxy.start()
            self._proxy = proxy
            weakref.finalize(self, proxy.stop)         # also stopped if nobody calls close()
        return self._proxy

    def close(self) -> None:
        """Stop the checking proxy.  Safe to call more than once; a later request starts a new one."""
        proxy, self._proxy = self._proxy, None
        if proxy is not None:
            proxy.stop()

    @staticmethod
    def _origin(url: str) -> str:
        parts = urlsplit(url)
        return f"{parts.scheme}://{parts.netloc}"

    def allowed(self, url: str) -> bool:
        self._check_cancelled()
        if not self.respect_robots:
            return True
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            try:
                response = self._get_with_retries(origin + "/robots.txt", timeout=8, stream=True)
                try:
                    if response.headers.get("X-SafeProxy-Error") == "upstream-connect":
                        raise ScrapeError("Could not reach the website while checking robots.txt.", "network")
                    if response.status_code == 200 and "html" not in response.headers.get("Content-Type", "").lower():
                        self._robots[origin] = site_robots.Robots(self._read_robots(response))
                    elif response.status_code >= 500:
                        self._robots[origin] = False           # RFC 9309: server error means "do not crawl"
                    else:
                        self._robots[origin] = None            # no robots.txt: everything allowed
                finally:
                    response.close()
            except requests.RequestException:
                # A network failure is not evidence that the site has no robots.txt.
                # Fail closed so temporary DNS, TLS, timeout or connection failures
                # cannot silently turn into permission to crawl.
                self._robots[origin] = False
            except _RobotsTooSlow:
                self._robots[origin] = False                   # could not be read in time: be polite, do not crawl
        parser = self._robots[origin]
        if parser is False:
            return False
        if parser is None:
            return True
        return parser.allowed(USER_AGENT_TOKEN, url)

    def _read_robots(self, response) -> str:
        """Read at most the part of robots.txt that matters (512 KiB) and give up if it is dripped too slowly."""
        started = time.monotonic()
        body = bytearray()
        for chunk in iter_arrived(response, 16384):
            self._check_cancelled()
            if time.monotonic() - started > MAX_ROBOTS_SECONDS:
                raise _RobotsTooSlow()
            body.extend(chunk)
            if len(body) >= site_robots.MAX_BYTES:
                break
        return bytes(body[:site_robots.MAX_BYTES]).decode("utf-8-sig", errors="replace")

    def crawl_delay(self, url: str) -> float:
        """The site's own ``Crawl-delay`` (robots.txt), capped; 0 when none or not respecting robots."""
        if not self.respect_robots:
            return 0.0
        parts = urlsplit(url)
        parser = self._robots.get(f"{parts.scheme}://{parts.netloc}")
        if not parser:
            return 0.0
        value = parser.crawl_delay(USER_AGENT_TOKEN)
        return min(MAX_ROBOTS_CRAWL_DELAY, max(0.0, float(value))) if value else 0.0

    def pause_for(self, url: str, base: float) -> float:
        """Seconds to wait before the next page: the longer of our delay and the site's Crawl-delay,
        plus bounded jitter and any origin-specific cooldown."""
        crawl_delay = self.crawl_delay(url)
        pause = max(0.0, base, crawl_delay)
        origin = self._origin(url).casefold()
        throttles = self._domain_throttles.get(origin, 0)
        if throttles:
            pause += min(10.0, 1.0 * throttles)
        adaptive_pause = 0.0
        last_seconds = self._domain_last_seconds.get(origin, 0.0)
        if last_seconds > 3.0:
            adaptive_pause = min(MAX_ADAPTIVE_BANDWIDTH_PAUSE, last_seconds / 2)
        transfer_rate = self._domain_last_transfer_rates.get(origin, 0.0)
        if 0 < transfer_rate < ADAPTIVE_BANDWIDTH_FLOOR:
            rate_pause = min(
                MAX_ADAPTIVE_BANDWIDTH_PAUSE,
                ADAPTIVE_BANDWIDTH_FLOOR / transfer_rate - 1.0,
            )
            adaptive_pause = max(adaptive_pause, rate_pause)
        pause += adaptive_pause
        cooldown = max(0.0, self._domain_cooldowns.get(origin, 0.0) - time.monotonic())
        pause = max(pause, cooldown)
        if pause:
            jitter_limit = min(0.5, max(0.05, pause * 0.2))
            if crawl_delay >= MAX_ROBOTS_CRAWL_DELAY and pause <= MAX_ROBOTS_CRAWL_DELAY:
                jitter_limit = min(jitter_limit, MAX_ROBOTS_CRAWL_DELAY - pause)
            if jitter_limit:
                pause += random.uniform(0.0, jitter_limit)
        return pause

    def get(self, url: str) -> tuple[str, int, str, str]:
        """Return (final_url, status, content_type, text)."""
        started = time.monotonic()
        try:
            return self._get(url)
        finally:
            self.last_seconds = time.monotonic() - started
            self._domain_last_seconds[self._origin(url).casefold()] = self.last_seconds

    def _get(self, url: str) -> tuple[str, int, str, str]:
        self._check_cancelled()
        _validate_public_url(url)
        if not self.allowed(url):
            raise RobotsDisallowed(url, unreachable=self._robots.get(self._origin(url)) is False)
        final_url, status, content_type, text = self._get_plain(url)
        if status == 304 or not self.render or (content_type and "html" not in content_type):
            # A 304 Not Modified has no body to render, JavaScript or otherwise - the caller
            # reuses the previous run's page content for it.
            return final_url, status, content_type, text      # JSON, CSV, PDF and so on are never opened in the browser
        # JavaScript mode: the plain request above already answered the questions a browser cannot - the real
        # status (a 404, a block or a login page raises exactly as in normal mode) and the address after redirects.
        # Only a page that is really there is then opened in the browser to let its scripts build the content.
        action_notes: list[str] = []
        html = render_with_browser(
            final_url, cancelled=self.cancelled, blocked=self.blocked_requests,
            scroll_rounds=DEFAULT_SCROLL_ROUNDS if self.scroll else 0,
            wait_selector=self.wait_selector, click_selector=self.click_selector,
            click_limit=self.click_limit, action_notes=action_notes)
        self.browser_action_notes.extend(action_notes)
        if len(html.encode("utf-8", errors="ignore")) > MAX_PAGE_BYTES:
            raise ScrapeError(f"This page is larger than the {MAX_PAGE_BYTES // (1024 * 1024)} MB per-page limit.", "size_limit")
        return final_url, status, "text/html", html

    def _get_plain(self, url: str) -> tuple[str, int, str, str]:
        """One validated request without a browser: (final address, status, content type, text)."""
        conditional_headers: dict[str, str] = {}
        known = self.conditional.get(url)
        if known:
            if known.get("etag"):
                conditional_headers["If-None-Match"] = known["etag"]
            if known.get("last_modified"):
                conditional_headers["If-Modified-Since"] = known["last_modified"]
        try:
            response = self._get_with_retries(url, stream=True, headers=conditional_headers or None)
        except requests.exceptions.SSLError as error:
            raise ScrapeError(f"The site's security certificate could not be verified: {error}", "ssl") from error
        except requests.exceptions.RequestException as error:
            raise ScrapeError(f"Could not reach the site: {error}", "network") from error
        if response.status_code == 304:
            # The server confirms the page is unchanged: no body to read, and the same
            # validators are still good for the run after this one.
            final_url = response.url
            response.close()
            if known:
                self.new_conditional[final_url] = dict(known)
            return final_url, 304, "", ""
        try:
            declared_length = response.headers.get("Content-Length", "").strip()
            if declared_length.isdigit() and int(declared_length) > MAX_PAGE_BYTES:
                raise ScrapeError(
                    f"This page is larger than the {MAX_PAGE_BYTES // (1024 * 1024)} MB per-page limit.",
                    "size_limit")
            body = bytearray()
            download_started = time.monotonic()
            for chunk in iter_arrived(response, 65536):
                self._check_cancelled()
                if time.monotonic() - download_started > MAX_PAGE_SECONDS:
                    raise ScrapeError(
                        f"The site sent this page too slowly (more than {int(MAX_PAGE_SECONDS)} seconds), so it was skipped.",
                        "network")
                if not chunk:
                    continue
                if len(body) + len(chunk) > MAX_PAGE_BYTES:
                    raise ScrapeError(
                        f"This page exceeded the {MAX_PAGE_BYTES // (1024 * 1024)} MB per-page limit; "
                        "the response was stopped rather than silently parsing incomplete data.",
                        "size_limit")
                if self.bytes_read + len(chunk) > self.byte_limit:
                    raise ScrapeError(
                        f"This crawl reached its {self.byte_limit // (1024 * 1024)} MB total download limit.",
                        "crawl_budget")
                body.extend(chunk)
                self.bytes_read += len(chunk)
        except requests.RequestException as error:
            raise ScrapeError(f"The response was interrupted while downloading: {error}", "network") from error
        finally:
            response.close()
        elapsed = max(0.001, time.monotonic() - download_started)
        if len(body) >= MIN_ADAPTIVE_BANDWIDTH_SAMPLE_BYTES:
            self._domain_last_transfer_rates[self._origin(url).casefold()] = len(body) / elapsed
        content_type = response.headers.get("Content-Type", "").split(";")[0].strip().casefold()
        encoding = response.encoding
        if not encoding or (encoding.casefold() == "iso-8859-1" and "charset" not in response.headers.get("Content-Type", "").casefold()):
            head = bytes(body[:4096]).decode("ascii", "ignore")
            match = re.search(r"charset\s*=\s*[\"']?([\w-]+)", head, re.I)
            if match:
                encoding = match.group(1)
            elif bytes(body[:2]) in (b"\xff\xfe", b"\xfe\xff"):
                encoding = "utf-16"
            elif bytes(body[:3]) == b"\xef\xbb\xbf":
                encoding = "utf-8-sig"
            else:
                try:
                    bytes(body).decode("utf-8")
                    encoding = "utf-8"
                except UnicodeDecodeError:
                    encoding = "cp1252"                 # undeclared legacy pages are almost always Windows-1252
        try:
            text = bytes(body).decode(encoding, errors="replace")
        except LookupError:
            text = bytes(body).decode("utf-8", errors="replace")
        status = response.status_code
        if status in (502, 504):
            raise ScrapeError(f"The upstream site could not be reached (HTTP {status}).", "network")
        if status == 503 and not _looks_blocked(text):
            raise ScrapeError("The site is temporarily unavailable (HTTP 503). Try again later.", "http")
        if status in (401, 403, 429, 503) or (status >= 400 and _looks_blocked(text)):
            raise ScrapeError(_blocked_message(status, text), "blocked" if status != 401 else "login")
        if status == 404 or status == 410:
            raise ScrapeError("The page was not found (HTTP %d). Check the link." % status, "gone")
        if status >= 400:
            raise ScrapeError(f"The site answered with an error (HTTP {status}).", "http")
        if _looks_blocked(text) and len(text) < 20000:
            raise ScrapeError(_blocked_message(status, text), "blocked")
        etag = response.headers.get("ETag", "")
        last_modified = response.headers.get("Last-Modified", "")
        if etag or last_modified:
            self.new_conditional[response.url] = {"etag": etag, "last_modified": last_modified}
        return response.url, status, content_type, text


_BLOCK_MARKERS = re.compile(
    r"just a moment|attention required|cf-browser-verification|enable javascript and cookies|captcha|"
    r"access denied|verify you are (?:a )?human|unusual traffic|are you a robot|request blocked", re.I)


def _looks_blocked(text: str) -> bool:
    return bool(_BLOCK_MARKERS.search(text[:6000]))


def _blocked_message(status: int, text: str) -> str:
    if status == 401:
        return "This page needs you to sign in (HTTP 401), which the scraper can't do."
    if status == 429:
        return "The site says too many requests were made (HTTP 429). Wait a while and try again."
    return (
        "The site is blocking automated readers (a CAPTCHA, bot check or access-denied page). "
        "The scraper does not get around these. Try again later, or use the site's own export or API.")


# --------------------------------------------------------------------- the driver
_META_REFRESH = re.compile(
    r"<meta[^>]+http-equiv\s*=\s*[\"']?refresh[\"']?[^>]*content\s*=\s*[\"']?\s*\d+\s*;\s*url\s*=\s*['\"]?([^\"'>\s]+)", re.I)


def meta_refresh_target(text: str, base_url: str) -> str:
    """Where a nearly empty 'redirect page' (<meta http-equiv=refresh>) sends the browser, or ''."""
    match = _META_REFRESH.search(text[:6000])
    if not match:
        return ""
    visible = re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style).*?</\1>", " ", text))
    if len(" ".join(visible.split())) > 400:
        return ""                                    # a real page that also happens to carry the tag
    return urljoin(base_url, unescape(match.group(1)))


def _page_from_response(final_url: str, status: int, content_type: str, text: str, rules: list | None = None, rules_only: bool = False) -> PageData:
    head = text.lstrip()[:1]
    lowered_text = text.lstrip().casefold()
    xml_candidate = (
        "xml" in content_type
        or lowered_text.startswith(("<?xml", "<rss", "<feed", "<rdf:rdf"))
    )
    is_xml_feed = "rss" in content_type or "atom" in content_type
    if not is_xml_feed and xml_candidate:
        is_xml_feed = _xml_feed_root(text) is not None
    if is_xml_feed:
        page = parse_xml_feed_response(text, final_url, status)
    elif "json" in content_type or (head in "[{" and not content_type.startswith("text/html")):
        page = parse_json_response(text, final_url)
    elif "csv" in content_type:
        page = parse_csv_response(text, final_url)
    elif "html" in content_type or "xml" in content_type or not content_type or "<html" in text[:2000].casefold() or "<body" in text[:4000].casefold():
        page = parse_page(text, final_url, status, rules, rules_only)
    else:
        raise ScrapeError(
            f"This link is a file ({content_type or 'unknown type'}), not a web page. Use a normal download for it.", "not_page")
    page.final_url = final_url
    page.status = status
    for dataset in page.datasets:
        if dataset.confidence < 0:
            score_dataset(dataset)
    return page


def _same_site(a: str, b: str) -> bool:
    return urlsplit(a).netloc.casefold().removeprefix("www.") == urlsplit(b).netloc.casefold().removeprefix("www.")


_CRAWL_CONTENT_PATH_TERMS = {
    "article", "articles", "blog", "blogs", "news", "story", "stories", "guide", "guides",
    "review", "reviews", "product", "products", "item", "items", "listing", "listings",
    "table", "tables", "data", "dataset", "datasets", "spec", "specs", "specification",
    "specifications", "catalog", "catalogue",
}
_CRAWL_LOW_VALUE_PATH_TERMS = {
    "login", "log-in", "signin", "sign-in", "signup", "sign-up", "register", "account",
    "accounts", "tag", "tags", "search", "help", "support", "contact", "privacy", "terms",
    "legal", "cookies", "settings",
}
_CRAWL_LOW_VALUE_QUERY_TERMS = {"q", "query", "search", "tag", "tags", "sort", "filter"}
_CRAWL_PAGINATION_LABEL = re.compile(
    r"\b(?:next|older|load more|show more|page\s*\d+)\b|[›»→]", re.I
)


def crawl_link_relevance(url: str, link_text: str = "", *, is_next: bool = False) -> int:
    """Score discovered links so useful public content is crawled before utility pages."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return -10
    path_terms = {
        token.casefold()
        for segment in unquote(parts.path).split("/")
        if segment
        for token in re.findall(r"[a-z0-9]+", segment.casefold())
    }
    label_terms = set(re.findall(r"[a-z0-9]+", unquote(link_text).casefold()))
    score = 20 if is_next or _CRAWL_PAGINATION_LABEL.search(link_text) else 0

    for term in path_terms & _CRAWL_CONTENT_PATH_TERMS:
        score += 12 if term in {"product", "products", "item", "items"} else 10
    score += 4 * len(label_terms & _CRAWL_CONTENT_PATH_TERMS)

    query_terms = {
        token.casefold()
        for key, value in parse_qsl(parts.query, keep_blank_values=False)
        for token in re.findall(r"[a-z0-9]+", f"{key} {value}")
    }
    if path_terms & {"page", "pagination", "paged"} or query_terms & {
        "page", "paged", "offset", "cursor"
    }:
        score += 8

    score -= 14 * len(path_terms & _CRAWL_LOW_VALUE_PATH_TERMS)
    score -= 10 * len(query_terms & _CRAWL_LOW_VALUE_QUERY_TERMS)
    score -= 3 * len(label_terms & {"help", "support", "contact", "privacy", "terms", "legal"})
    return score


class CrawlFrontier:
    """Stable max-priority queue that preserves URL/score pairs in checkpoints."""

    def __init__(self, urls: Iterable[str] = (), scores: dict[str, int] | None = None):
        self._heap: list[tuple[int, int, str]] = []
        self._active: dict[str, tuple[int, int, str]] = {}
        self._sequence = 0
        for url in urls:
            self.add(url, (scores or {}).get(url))

    def __bool__(self) -> bool:
        return bool(self._active)

    def __len__(self) -> int:
        return len(self._active)

    def __iter__(self) -> Iterator[str]:
        return (entry[2] for entry in sorted(self._active.values()))

    def add(self, url: str, score: int | None = None) -> bool:
        if url in self._active:
            return False
        priority = crawl_link_relevance(url) if score is None else score
        entry = (-priority, self._sequence, url)
        self._sequence += 1
        self._active[url] = entry
        heapq.heappush(self._heap, entry)
        return True

    def raise_priority(self, url: str, score: int) -> None:
        current = self._active.get(url)
        if current is not None and score > -current[0]:
            del self._active[url]
            self.add(url, score)

    def append(self, url: str) -> None:
        self.add(url)

    def appendleft(self, url: str) -> None:
        highest = max((-entry[0] for entry in self._active.values()), default=0)
        self.add(url, highest + 1)

    def extend(self, urls: Iterable[str]) -> None:
        for url in urls:
            self.append(url)

    def extend_fifo(self, urls: Iterable[str], *, after_existing: bool = False) -> None:
        """Add URLs in order, optionally placing them behind the existing frontier."""
        current_scores = [-entry[0] for entry in self._active.values()]
        score = min(current_scores, default=0) - 1 if after_existing else max(current_scores, default=0) + 1
        for url in urls:
            self.add(url, score)

    def popleft(self) -> str:
        while self._heap:
            entry = heapq.heappop(self._heap)
            if self._active.get(entry[2]) == entry:
                del self._active[entry[2]]
                return entry[2]
        raise IndexError("pop from an empty crawl frontier")

    def checkpoint_scores(self) -> dict[str, int]:
        return {url: -entry[0] for url, entry in self._active.items()}


def merge_datasets(pages: list[PageData]) -> list[Dataset]:
    """Combine tables with the same columns from different pages, dropping repeated rows."""
    merged: dict[tuple, Dataset] = {}
    sources: dict[tuple, set[str]] = {}
    seen_rows: dict[tuple, set[tuple]] = {}
    order: list[tuple] = []
    for page in pages:
        for dataset in page.datasets:
            key = (dataset.kind, tuple(dataset.headers))
            if key not in merged:
                merged[key] = Dataset(dataset.name, dataset.kind, list(dataset.headers), [], dataset.source)
                merged[key].confidence = dataset.confidence
                sources[key], seen_rows[key] = set(), set()
                order.append(key)
            for row in dataset.rows:
                marker = tuple(row)
                if marker in seen_rows[key]:
                    continue
                seen_rows[key].add(marker)
                merged[key].rows.append(row + [page.final_url or page.url])
                sources[key].add(page.final_url or page.url)
    result = []
    for key in order:
        dataset = merged[key]
        if dataset.rows and dataset.confidence >= 0:
            score_dataset(dataset)                    # re-rate on the combined rows
        if len(sources[key]) > 1:
            dataset.headers = dataset.headers + ["Source page"]
        else:
            dataset.rows = [r[:-1] for r in dataset.rows]
        result.append(dataset)
    # unique, readable names
    names: Counter[str] = Counter()
    for dataset in result:
        names[dataset.name] += 1
        if names[dataset.name] > 1:
            dataset.name = f"{dataset.name} #{names[dataset.name]}"
    return result


def pages_overview(pages: list[PageData]) -> Dataset:
    return Dataset(
        "Pages", "pages",
        ["URL", "HTTP status", "Title", "Description", "Language", "Main heading",
         "Words", "Tables found", "Soft failure", "Notes"],
        [[p.final_url or p.url, str(p.status), p.title, p.description[:300], p.language,
          next((h for level, h in p.headings if level == 1), ""),
          str(len(p.text.split())), str(len(p.datasets)),
          site_soft404.LABELS.get(p.soft_failure, ""), " ".join(p.notes)] for p in pages])


def crawl_coverage_dataset(site: SiteData) -> Dataset | None:
    """Summarize outcomes for discovered links without making additional requests."""
    if not site.pages:
        return None

    def key_for(address: str) -> str:
        try:
            return site_discovery.site_key(address) if address else ""
        except ValueError:
            return ""

    fetched_pages: dict[str, PageData] = {}
    for page in site.pages:
        for address in (page.url, page.final_url, page.meta.get("canonical", "")):
            key = key_for(address)
            if key:
                fetched_pages.setdefault(key, page)
    failures: dict[str, dict] = {
        key: failure
        for failure in site.failures
        if (key := key_for(str(failure.get("url", ""))))
    }

    headers = ["Source page", "Link text", "Target URL", "Scope", "Crawl status", "HTTP status", "Details"]
    rows = []
    seen: set[tuple[str, str]] = set()
    for page in site.pages:
        source = page.final_url or page.url
        for link in page.links:
            target = str(link.get("url", "")).strip()
            if not target:
                continue
            identity = (source, target)
            if identity in seen:
                continue
            seen.add(identity)
            is_internal = link.get("type") == "internal"
            scope = "Internal" if is_internal else "External"
            status, http_status, details = "Not attempted", "", "Not fetched during this crawl."
            if not is_internal:
                status, details = "Not checked", "External links are not probed."
            else:
                key = key_for(target)
                fetched = fetched_pages.get(key)
                failure = failures.get(key)
                if fetched:
                    status, http_status = "Fetched", str(fetched.status)
                    details = site_soft404.LABELS.get(fetched.soft_failure, fetched.soft_failure)
                elif failure:
                    status = "Failed"
                    details = ": ".join(filter(None, (
                        str(failure.get("reason", "")), str(failure.get("message", "")),
                    )))
            rows.append([
                source, str(link.get("text", "")), target, scope, status, http_status, details,
            ])
            if len(rows) >= MAX_COVERAGE_LINKS:
                break
        if len(rows) >= MAX_COVERAGE_LINKS:
            break
    if not rows:
        return None
    return Dataset("Crawl coverage", "audit", headers, rows, site.start_url)


def _read_discovered_xml_feed(
    fetcher: Fetcher, address: str, delay: float, report: Callable[[str], None],
) -> tuple[PageData | None, str]:
    report(f"Reading discovered RSS/Atom feed: {address}")
    try:
        fetcher.wait(fetcher.pause_for(address, delay))
        final_url, status, content_type, text = fetcher.get(address)
        page = _page_from_response(final_url, status, content_type, text)
    except RobotsDisallowed:
        return None, f"Skipped the discovered feed because robots.txt disallows it: {address}"
    except ScrapeError as error:
        if error.reason == "cancelled":
            return None, "Feed reading was cancelled; page results were kept."
        return None, f"Could not read the discovered feed {address}: {error}"
    if page.meta.get("feed:type") not in {"RSS", "Atom"}:
        return None, f"The discovered feed link did not contain RSS/Atom data: {address}"
    return page, ""


def _checkpoint_headers_fingerprint(headers) -> str:
    """Fingerprint request headers without writing credentials into checkpoint files."""
    items = headers.items() if hasattr(headers, "items") else ()
    normalized = sorted((str(name).strip().casefold(), str(value)) for name, value in items)
    encoded = json.dumps(normalized, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _checkpoint_config(*, follow: str, max_pages: int, render_js: bool, fetcher: Fetcher,
                       use_sitemap: bool, use_feeds: bool, rules: list | None,
                       rules_only: bool, scroll_for_more: bool = False,
                       wait_selector: str = "", click_selector: str = "", click_limit: int = 1) -> dict:
    """Return every setting that can change crawl access or collected results."""
    import site_custom

    session = getattr(fetcher, "session", None)
    effective_headers = getattr(session, "headers", {})
    return {
        "follow": follow,
        "max_pages": max_pages,
        "render_js": bool(render_js),
        "scroll_for_more": bool(scroll_for_more),
        "wait_selector": wait_selector,
        "click_selector": click_selector,
        "click_limit": click_limit,
        "respect_robots": bool(getattr(fetcher, "respect_robots", True)),
        "use_sitemap": bool(use_sitemap),
        "use_feeds": bool(use_feeds),
        "headers_sha256": _checkpoint_headers_fingerprint(effective_headers),
        "rules": site_custom.signature(rules or []),
        "rules_only": bool(rules_only),
    }


def _checkpoint_payload(
    site: SiteData, queue: CrawlFrontier | Iterable[str], seen: set[str], config: dict,
) -> dict:
    queue_items = list(queue)
    return {
        "version": 1, "config": config, "start_url": site.start_url,
        "fetched_at": site.fetched_at, "notes": site.notes,
        "pages": [asdict(page) for page in site.pages],
        "queue": queue_items,
        "frontier_scores": (
            queue.checkpoint_scores() if isinstance(queue, CrawlFrontier)
            else {address: crawl_link_relevance(address) for address in queue_items}
        ),
        "seen": sorted(seen), "failures": list(site.failures),
    }


def _write_checkpoint(
    path: str, site: SiteData, queue: CrawlFrontier | Iterable[str], seen: set[str], config: dict,
) -> None:
    """Atomically persist completed pages and the remaining frontier."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    payload = _checkpoint_payload(site, queue, seen, config)
    fd, temporary = tempfile.mkstemp(prefix=".scrape-checkpoint-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        try:
            if os.path.exists(temporary):
                os.unlink(temporary)
        except OSError:
            pass


def _remove_checkpoint(path: str) -> None:
    """Delete a finished checkpoint and its folder if that leaves it empty."""
    try:
        os.unlink(path)
    except OSError:
        pass
    try:
        os.rmdir(os.path.dirname(os.path.abspath(path)))      # only succeeds when empty
    except OSError:
        pass


def _save_checkpoint(
    path: str | None, site: SiteData, queue: CrawlFrontier | Iterable[str], seen: set[str], config: dict,
) -> None:
    """Only a crawl that already has pages is worth resuming; otherwise leave nothing behind."""
    if not path:
        return
    if site.pages:
        _write_checkpoint(path, site, queue, seen, config)
    else:
        _remove_checkpoint(path)


def _load_checkpoint(path: str, url: str, config: dict) -> tuple[SiteData, CrawlFrontier, set[str]] | None:
    try:
        if os.path.getsize(path) > MAX_CHECKPOINT_BYTES:
            return None
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        if (payload.get("version") != 1 or payload.get("start_url") != url
                or payload.get("config") != config):
            return None
        pages = []
        for raw_page in payload.get("pages", []):
            page = dict(raw_page)
            page["headings"] = [tuple(item) for item in page.get("headings", [])]
            page["datasets"] = [Dataset(**item) for item in page.get("datasets", [])]
            pages.append(PageData(**page))
        queue_items = payload.get("queue", [])
        seen_items = payload.get("seen", [])
        if (not isinstance(queue_items, list) or not all(isinstance(item, str) for item in queue_items)
                or not isinstance(seen_items, list) or not all(isinstance(item, str) for item in seen_items)
                or len(pages) > MAX_SITE_PAGES):
            return None
        raw_scores = payload.get("frontier_scores", {})
        if not isinstance(raw_scores, dict):
            return None
        frontier_scores = {
            item: score for item, score in raw_scores.items()
            if item in queue_items and isinstance(score, int) and not isinstance(score, bool)
        }
        notes = [n for n in payload.get("notes", []) if not str(n).startswith("Scraping was cancelled")]
        failures = [f for f in payload.get("failures", []) if isinstance(f, dict)]
        site = SiteData(url, pages=pages, notes=notes, failures=failures,
                        fetched_at=str(payload.get("fetched_at") or ""))
        return site, CrawlFrontier(queue_items, frontier_scores), set(seen_items)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def save_conditional_cache(path: str, site: SiteData) -> None:
    """Remember this run's ETag/Last-Modified validators and finished pages so a later,
    separate ``scrape()`` call (a scheduled re-check, not a mid-crawl resume) can send
    conditional requests and reuse a page's previous content instead of re-downloading
    and re-parsing it when the server reports nothing has changed. Written atomically,
    the same way as a crawl checkpoint; a failed write just means the next run starts
    from scratch rather than losing any data."""
    if not path or not site.conditional:
        return
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    payload = {"version": 1, "conditional": site.conditional, "pages": [asdict(page) for page in site.pages]}
    fd, temporary = tempfile.mkstemp(prefix=".scrape-conditional-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        try:
            if os.path.exists(temporary):
                os.unlink(temporary)
        except OSError:
            pass


def load_conditional_cache(path: str) -> tuple[dict, dict[str, "PageData"]]:
    """Read back what ``save_conditional_cache`` wrote. Returns ``(conditional, previous_pages)``,
    the exact keyword arguments ``scrape()`` accepts to make conditional requests - both empty,
    never raising, if the file is missing, corrupt, too large, or from an incompatible version,
    so a scheduled run always falls back to a normal, non-conditional fetch rather than failing."""
    try:
        if not path or os.path.getsize(path) > MAX_CHECKPOINT_BYTES:
            return {}, {}
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        if payload.get("version") != 1:
            return {}, {}
        conditional = payload.get("conditional")
        conditional = dict(conditional) if isinstance(conditional, dict) else {}
        previous_pages: dict[str, PageData] = {}
        for raw_page in payload.get("pages", []):
            page = dict(raw_page)
            page["headings"] = [tuple(item) for item in page.get("headings", [])]
            page["datasets"] = [Dataset(**item) for item in page.get("datasets", [])]
            built = PageData(**page)
            previous_pages[built.final_url or built.url] = built
        return conditional, previous_pages
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}, {}


def scrape(
    url: str,
    *,
    follow: str = "none",                 # none | next | site
    max_pages: int = 1,
    headers: dict[str, str] | None = None,
    respect_robots: bool = True,
    delay: float = 0.7,
    progress: Callable[[str], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    fetcher: Fetcher | None = None,
    render_js: bool = False,
    scroll_for_more: bool = False,
    wait_selector: str = "",
    click_selector: str = "",
    click_limit: int = 1,
    checkpoint_path: str | None = None,
    use_sitemap: bool = True,
    rules: list | None = None,
    rules_only: bool = False,
    clean: bool = False,
    use_feeds: bool = False,
    stats: dict | None = None,
    paused: Callable[[], bool] | None = None,
    conditional: dict[str, dict[str, str]] | None = None,
    previous_pages: dict[str, PageData] | None = None,
) -> SiteData:
    """Read ``url`` (and, if asked, more pages of the same site) into a SiteData.

    ``conditional`` is the per-URL {"etag":.., "last_modified":..} this site answered with last
    time (``SiteData.conditional`` from a previous call); passing it back in lets an unchanged
    page cost a 304 instead of a full re-read. ``previous_pages`` (keyed by each page's
    ``final_url`` from that previous ``SiteData``) supplies the content to reuse when the server
    does answer 304. Without ``previous_pages``, a 304 still saves the download but the page is
    recorded as a failure, since there is nothing to reuse - so pass both together or neither.
    """
    parts = urlsplit(url.strip())
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ScrapeError("Enter a full web address that starts with http:// or https://", "invalid")
    _validate_public_url(url.strip())
    import site_profiles
    try:
        wait_selector = site_profiles.validate_selector(wait_selector, "wait-for")
        click_selector = site_profiles.validate_selector(click_selector, "load-more button")
    except site_profiles.ProfileError as error:
        raise ScrapeError(str(error), "invalid") from error
    if (not isinstance(click_limit, int) or isinstance(click_limit, bool)
            or not 1 <= click_limit <= MAX_BROWSER_ACTION_CLICKS):
        raise ScrapeError(f"Load-more clicks must be between 1 and {MAX_BROWSER_ACTION_CLICKS}.", "invalid")
    effective_render_js = bool(render_js or getattr(fetcher, "render", False))
    effective_scroll = bool(scroll_for_more or getattr(fetcher, "scroll", False))
    if (wait_selector or click_selector) and not effective_render_js:
        raise ScrapeError("Enable JavaScript mode to use page selectors.", "invalid")
    max_pages = max(1, min(int(max_pages), MAX_SITE_PAGES))
    owns_fetcher = fetcher is None
    auto_render_tried = False
    fetcher = fetcher or Fetcher(headers, respect_robots, render=effective_render_js, cancelled=cancelled,
                                 scroll=effective_scroll, conditional=conditional)
    fetcher.render = effective_render_js
    fetcher.scroll = effective_scroll
    fetcher.wait_selector = wait_selector
    fetcher.click_selector = click_selector
    fetcher.click_limit = click_limit
    previous_pages = previous_pages or {}
    if hasattr(fetcher, "byte_limit"):
        fetcher.byte_limit = max(fetcher.byte_limit, crawl_byte_limit(max_pages))
    if cancelled is not None:
        fetcher.cancelled = cancelled
    checkpoint_config = _checkpoint_config(
        follow=follow, max_pages=max_pages, render_js=effective_render_js, fetcher=fetcher,
        use_sitemap=use_sitemap, use_feeds=use_feeds, rules=rules, rules_only=rules_only,
        scroll_for_more=effective_scroll, wait_selector=wait_selector,
        click_selector=click_selector, click_limit=click_limit,
    )
    restored = _load_checkpoint(checkpoint_path, url, checkpoint_config) if checkpoint_path else None
    if restored is None:
        site = SiteData(url, fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        queue = CrawlFrontier([url])
        seen: set[str] = set()
    else:
        site, queue, seen = restored
    keys: set[str] = {site_discovery.site_key(u) for u in (*seen, *queue)}
    queued_by_key = {site_discovery.site_key(address): address for address in queue}
    read_keys: set[str] = {site_discovery.site_key(p.final_url or p.url) for p in site.pages}
    sitemap_done = bool(site.pages)

    def enqueue(target: str, link_text: str = "", *, is_next: bool = False) -> None:
        if (not _same_site(url, target) or _SKIP_LINK_EXT.search(urlsplit(target).path)
                or site_discovery.is_noise_url(target)):
            return
        key = site_discovery.site_key(target)
        score = crawl_link_relevance(target, link_text, is_next=is_next)
        if key in keys:
            queued = queued_by_key.get(key)
            if queued:
                queue.raise_priority(queued, score)
            return
        if len(queue) >= MAX_QUEUED_URLS:
            return
        keys.add(key)
        normalized = site_discovery.normalize_url(target)
        queue.add(normalized, score)
        queued_by_key[key] = normalized

    platform = ""
    discovered_feed_urls: list[str] = []
    started_at = time.monotonic()
    time_budget = min(MAX_CRAWL_SECONDS_LARGE, max(MAX_CRAWL_SECONDS, max_pages * CRAWL_SECONDS_PER_PAGE))
    last_checkpoint = {"pages": len(site.pages), "at": time.monotonic()}
    slowed_note = {"done": False}
    report = progress or (lambda _msg: None)
    deferred: list[str] = []                    # pages that failed once for a passing reason: tried again at the end
    retried: set[str] = set()
    stats = stats if stats is not None else {}

    def record_failure(address: str, reason: str, message: str) -> None:
        site.failures.append({"url": address, "reason": reason, "message": message})
        site.notes.append(f"Could not read {address}: {message}")

    def publish_stats() -> None:
        stats.update(read=len(site.pages), waiting=len(queue) + len(deferred), failed=len(site.failures),
                     limit=max_pages)

    while (queue or deferred) and len(site.pages) < max_pages:
        publish_stats()
        if paused is not None and paused():                 # the person pressed Pause: wait, without using up the time budget
            paused_at = time.monotonic()
            while paused() and not (cancelled and cancelled()):
                time.sleep(0.2)
            started_at += time.monotonic() - paused_at
        if not queue and deferred:
            report(f"Trying {len(deferred)} page(s) again…")
            try:
                fetcher.wait(min(5.0, max(delay, 1.0) * 2))
            except ScrapeError:
                site.notes.append("Stopped before every page was read.")
                break
            queue.extend_fifo(deferred)
            for address in deferred:
                seen.discard(address)
                queued_by_key[site_discovery.site_key(address)] = address
            retried.update(deferred)
            deferred.clear()
        if time.monotonic() - started_at >= time_budget:
            site.notes.append(f"Stopped after the {int(time_budget)} second crawl time budget.")
            break
        if cancelled and cancelled():
            site.notes.append("Stopped before every page was read.")
            break
        current = queue.popleft()
        current_key = site_discovery.site_key(current)
        if queued_by_key.get(current_key) == current:
            del queued_by_key[current_key]
        if current in seen:
            continue
        seen.add(current)
        report(f"Reading page {len(site.pages) + 1}: {current}")
        try:
            final_url, status, content_type, text = fetcher.get(current)
            for _hop in range(2):                       # a tiny "redirecting…" page: follow it like a browser would
                target = meta_refresh_target(text, final_url)
                if not target or target == final_url:
                    break
                final_url, status, content_type, text = fetcher.get(target)
            if status == 304:
                # The server confirms this page has not changed since the validators we sent -
                # reuse what we read about it last time instead of treating an empty body as a page.
                previous = previous_pages.get(final_url) or previous_pages.get(current)
                if previous is None:
                    record_failure(
                        current, "not_modified_uncached",
                        "The server said this page was unchanged (304 Not Modified), but no earlier "
                        "copy of it was supplied to reuse.")
                    continue
                page = replace(previous, final_url=final_url, status=304, not_modified=True,
                               fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
            else:
                page = _page_from_response(final_url, status, content_type, text, rules, rules_only)
                if (not site.pages and not auto_render_tried and hasattr(fetcher, "render") and not fetcher.render
                        and any(note.startswith(JS_ONLY_NOTE) for note in page.notes) and find_browser()):
                    # The first page is an empty JavaScript shell: read it the way a browser would, without making the person find a tick box.
                    auto_render_tried = True
                    report("This page needs JavaScript: switching to your browser…")
                    fetcher.render = True
                    checkpoint_config["render_js"] = True
                    final_url, status, content_type, text = fetcher.get(current)
                    page = _page_from_response(final_url, status, content_type, text, rules, rules_only)
                    page.notes.append("This page builds its content with JavaScript, so it was read through your browser automatically.")
        except RobotsDisallowed:
            if not site.pages:
                raise
            site.failures.append({"url": current, "reason": "robots", "message": "robots.txt asks tools not to read this page"})
            site.notes.append(f"Skipped (robots.txt): {current}")
            continue
        except ScrapeError as error:
            if error.reason == "cancelled":
                queue.appendleft(current)
                queued_by_key[current_key] = current
                seen.discard(current)              # not read yet: a resumed crawl must fetch it
                site.notes.append("Scraping was cancelled. Results already collected were kept; no incomplete page was added.")
                _save_checkpoint(checkpoint_path, site, queue, seen, checkpoint_config)
                break
            if error.reason == "crawl_budget" and site.pages:
                queue.appendleft(current)           # not read: one clear stop instead of a failure for every page left
                queued_by_key[current_key] = current
                seen.discard(current)
                site.notes.append(
                    f"Stopped after {len(site.pages)} pages: the crawl reached its "
                    f"{getattr(fetcher, 'byte_limit', MAX_CRAWL_BYTES) // (1024 * 1024)} MB total download limit with "
                    f"{len(queue) + len(deferred)} page(s) still waiting. Run it again to carry on where it stopped.")
                break
            if not site.pages and not deferred and not retried:
                raise
            if error.reason in {"network", "http"} and current not in retried:
                deferred.append(current)                     # a passing problem: one more try at the end
                continue
            record_failure(current, error.reason, str(error))
            continue
        final_key = site_discovery.site_key(final_url)
        canonical = page.meta.get("canonical", "")
        canonical_key = site_discovery.site_key(canonical) if canonical and _same_site(url, canonical) else final_key
        seen.add(final_url)
        keys.update({final_key, canonical_key})
        if follow == "site" and (final_key in read_keys or canonical_key in read_keys):
            site.notes.append(f"Skipped a duplicate of a page already read: {final_url}")
            continue                                  # same page under another address
        read_keys.update({final_key, canonical_key})
        site.pages.append(page)
        if use_feeds and follow != "none" and len(site.pages) == 1:
            discovered_feed_urls = _discover_xml_feed_urls(text, final_url)
        if use_feeds and not platform and len(site.pages) == 1:
            import site_platforms
            platform = site_platforms.detect(text)
        if follow == "next" and page.next_url and page.next_url not in seen and _same_site(url, page.next_url):
            queue.append(page.next_url)
            queued_by_key[site_discovery.site_key(page.next_url)] = page.next_url
        elif follow == "site":
            next_key = site_discovery.site_key(page.next_url) if page.next_url else ""
            for link in page.links:
                if link["type"] == "internal":
                    link_key = site_discovery.site_key(link["url"])
                    enqueue(link["url"], link.get("text", ""), is_next=link_key == next_key)
            if page.next_url:
                enqueue(page.next_url, "Next page", is_next=True)
            if use_sitemap and not sitemap_done:
                sitemap_done = True
                report("Looking for the site's sitemap…")
                listed, sitemap_notes = site_discovery.discover_sitemap_urls(
                    lambda address: fetcher.get(address)[3], url, _same_site)
                for address in listed:
                    enqueue(address)
                site.notes.extend(sitemap_notes)
        if checkpoint_path and (len(site.pages) - last_checkpoint["pages"] >= max(CHECKPOINT_EVERY_PAGES, len(site.pages) // 10)
                                or time.monotonic() - last_checkpoint["at"] >= CHECKPOINT_EVERY_SECONDS
                                or len(site.pages) <= 1):
            pending = CrawlFrontier(queue, queue.checkpoint_scores())
            pending.extend_fifo(deferred, after_existing=True)
            _write_checkpoint(checkpoint_path, site, pending, seen - set(deferred), checkpoint_config)
            last_checkpoint.update(pages=len(site.pages), at=time.monotonic())
        if queue and len(site.pages) < max_pages:
            pause = fetcher.pause_for(final_url, delay)
            if pause > delay + 0.01 and not slowed_note["done"]:
                slowed_note["done"] = True
                site.notes.append(
                    f"Slowed down to {pause:.1f} s between pages because the site asked for it "
                    "(Crawl-delay in robots.txt, or it was slow / asked us to back off).")
            try:
                fetcher.wait(pause)
            except ScrapeError as error:
                if error.reason != "cancelled":
                    raise
                site.notes.append("Scraping was cancelled between pages. Results already collected were kept.")
                break
    for address in deferred:                    # stopped before the second try: keep them for a resumed job
        queue.append(address)
        seen.discard(address)
    deferred.clear()
    publish_stats()
    if getattr(fetcher, "blocked_requests", None):
        site.notes.append(
            f"JavaScript mode refused {len(fetcher.blocked_requests)} request(s) from the page(s) to private, local or "
            f"reserved addresses (for example {fetcher.blocked_requests[0]}).")
    for note in dict.fromkeys(getattr(fetcher, "browser_action_notes", [])):
        site.notes.append(note)
    if follow == "next" and queue and len(site.pages) >= max_pages:
        site.notes.append(f"Stopped after {max_pages} pages; there are more.")
    if follow == "site" and len(site.pages) >= max_pages and queue:
        site.notes.append(f"Stopped after {max_pages} pages; the site has more.")
    site.datasets = merge_datasets(site.pages)
    if use_feeds and platform and follow != "none" and not (cancelled and cancelled()):
        import site_platforms
        feed_tables, feed_notes = site_platforms.read_feed(fetcher, platform, url, delay, report)
        site.datasets = feed_tables + site.datasets
        site.notes.extend(feed_notes)
    elif use_feeds and discovered_feed_urls and follow != "none" and not (cancelled and cancelled()):
        for address in discovered_feed_urls:
            feed_page, feed_note = _read_discovered_xml_feed(fetcher, address, delay, report)
            if feed_note:
                site.notes.append(feed_note)
                if cancelled and cancelled():
                    break
                continue
            if feed_page is None:
                continue
            site.datasets = feed_page.datasets + site.datasets
            site.notes.extend(feed_page.notes)
            if site.pages:
                known_links = {link.get("url", "") for link in site.pages[0].links}
                for link in feed_page.links:
                    if len(site.pages[0].links) >= MAX_LINKS:
                        break
                    if link.get("url") and link["url"] not in known_links:
                        site.pages[0].links.append(link)
                        known_links.add(link["url"])
            item_count = sum(len(dataset.rows) for dataset in feed_page.datasets)
            site.notes.append(
                f"Discovered and read the site's {feed_page.meta['feed:type']} feed "
                f"({item_count} item(s)).")
            break
    if checkpoint_path:
        if queue:
            _save_checkpoint(checkpoint_path, site, queue, seen, checkpoint_config)
        else:
            _remove_checkpoint(checkpoint_path)
    if clean:
        import site_clean
        site_clean.clean_site(site)
    if len(site.pages) > 1:
        site.datasets.insert(0, pages_overview(site.pages))
    coverage = crawl_coverage_dataset(site)
    if coverage is not None:
        site.datasets.append(coverage)
    for page in site.pages[:1]:
        site.notes.extend(page.notes)
    if len(site.pages) > 1:
        for page in site.pages[1:]:
            site.notes.extend(f"{page.final_url}: {n}" for n in page.notes)
    import site_diagnostics
    site.datasets.append(site_diagnostics.dataset(site, fetcher.health_summaries()))
    site.conditional = dict(getattr(fetcher, "new_conditional", {}))
    if owns_fetcher:
        fetcher.close()
    return site
