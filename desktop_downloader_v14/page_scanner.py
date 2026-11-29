"""Find video links hidden inside an ordinary web page.

Used when no site extractor recognises a link and the page is plain HTML: many
small sites put the video in a <video> tag, an og:video tag, JSON-LD data, a
script variable or an embedded iframe.  Everything here is offline except
``fetch_page``; ``find_media_candidates`` is a pure function.
"""
from __future__ import annotations

import html as html_lib
import json
import re
from urllib.parse import urljoin, urlsplit

import requests

MEDIA_EXTENSIONS = (".m3u8", ".mpd", ".mp4", ".webm", ".m4v", ".mov", ".mkv", ".mp3", ".m4a")
_MANIFESTS = (".m3u8", ".mpd")
_MAX_PAGE_BYTES = 3 * 1024 * 1024
_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

_TAG_SRC = re.compile(
    r"<(?:video|source|audio)\b[^>]*?\b(?:src|data-src|data-video-src)\s*=\s*[\"']([^\"']+)[\"']", re.I)
_META = re.compile(
    r"<meta\b[^>]*?(?:property|name)\s*=\s*[\"'](?:og:video(?::secure_url|:url)?|twitter:player:stream)[\"'][^>]*?content\s*=\s*[\"']([^\"']+)[\"']"
    r"|<meta\b[^>]*?content\s*=\s*[\"']([^\"']+)[\"'][^>]*?(?:property|name)\s*=\s*[\"'](?:og:video(?::secure_url|:url)?|twitter:player:stream)[\"']", re.I)
_LD_JSON = re.compile(r"<script\b[^>]*application/ld\+json[^>]*>(.*?)</script>", re.I | re.S)
_IFRAME = re.compile(r"<iframe\b[^>]*?\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.I)
_URL_CHAR = r"""(?:[^\s"'<>\\)]|\\/|\\u0026)"""
_URL_IN_TEXT = re.compile(
    r"(?:https?:)?(?:\\?/){2}" + _URL_CHAR + r"+?\.(?:m3u8|mpd|mp4|webm|m4v|mov|mp3|m4a)(?:\?" + _URL_CHAR + r"*)?", re.I)
_SKIP = re.compile(r"(?:/ads?/|doubleclick|googlesyndication|/pixel|preroll|tracking)", re.I)


def _clean(url: str, base: str) -> str:
    url = html_lib.unescape(url.strip()).replace("\\/", "/").replace("\\u0026", "&")
    if not url or url.startswith(("data:", "blob:", "javascript:", "#")):
        return ""
    url = urljoin(base, url)
    return url if urlsplit(url).scheme in ("http", "https") else ""


def _ext(url: str) -> str:
    path = urlsplit(url).path.lower()
    return "." + path.rsplit(".", 1)[-1] if "." in path.rsplit("/", 1)[-1] else ""


def _walk_json(value, found: list[str]) -> None:
    if isinstance(value, dict):
        for key in ("contentUrl", "embedUrl", "url"):
            item = value.get(key)
            if isinstance(item, str) and (key != "url" or value.get("@type") == "VideoObject"):
                found.append(item)
        for item in value.values():
            _walk_json(item, found)
    elif isinstance(value, list):
        for item in value:
            _walk_json(item, found)


def find_media_candidates(page: str, base_url: str) -> tuple[list[str], list[str]]:
    """Return (media links best-first, iframe page links) found in an HTML page."""
    structured: list[str] = []
    for match in _TAG_SRC.finditer(page):
        structured.append(match.group(1))
    for match in _META.finditer(page):
        structured.append(match.group(1) or match.group(2))
    for block in _LD_JSON.findall(page):
        try:
            _walk_json(json.loads(html_lib.unescape(block.strip())), structured)
        except ValueError:
            continue
    scripted = [m.group(0) for m in _URL_IN_TEXT.finditer(page)]

    media, seen = [], set()
    def add(raw: str, from_script: bool) -> None:
        url = _clean(raw, base_url)
        if not url or url in seen or _SKIP.search(url):
            return
        if from_script or _ext(url) in MEDIA_EXTENSIONS or True:
            seen.add(url)
            media.append(url)

    for raw in structured:
        add(raw, False)
    for raw in sorted(scripted, key=lambda u: not _ext(_clean(u, base_url)) in _MANIFESTS):
        add(raw, True)
    # an og:video / embedUrl that is itself a web page is better treated as an iframe
    pages = [u for u in media if _ext(u) not in MEDIA_EXTENSIONS]
    media = [u for u in media if _ext(u) in MEDIA_EXTENSIONS]
    frames = []
    for raw in _IFRAME.findall(page):
        url = _clean(raw, base_url)
        if url and url not in frames:
            frames.append(url)
    for url in pages:
        if url not in frames:
            frames.append(url)
    return media[:8], frames[:4]


def fetch_page(url: str, headers: dict | None = None, proxy: str | None = None, timeout: int = 20) -> str:
    request_headers = {"User-Agent": _BROWSER_UA, "Accept": "text/html,*/*"}
    request_headers.update(headers or {})
    proxies = {"http": proxy, "https": proxy} if proxy else None
    with requests.get(url, headers=request_headers, timeout=timeout, stream=True, proxies=proxies) as response:
        response.raise_for_status()
        raw = b""
        for chunk in response.iter_content(65536):
            raw += chunk
            if len(raw) > _MAX_PAGE_BYTES:
                break
        return raw.decode(response.encoding or "utf-8", errors="replace")
