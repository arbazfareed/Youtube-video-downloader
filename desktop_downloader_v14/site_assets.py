"""Save the images and linked documents found on scraped pages."""
from __future__ import annotations

import csv
import hashlib
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable
from urllib.parse import unquote, urlsplit

import requests

import site_render_proxy
from site_scraper import BROWSER_UA, SiteData, ScrapeError, iter_arrived, safe_get

DOC_EXT = {
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".csv", ".tsv", ".json", ".jsonl",
    ".html", ".htm", ".xhtml", ".xml", ".md", ".markdown", ".log", ".ppt", ".pptx",
    ".zip", ".tar", ".gz", ".bz2", ".xz", ".rar", ".txt", ".epub",
}
IMAGE_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif", "image/webp": ".webp",
               "image/svg+xml": ".svg", "image/avif": ".avif", "image/bmp": ".bmp"}
MAX_FILE_SECONDS = 300.0
MAX_FILES = 300
MAX_TOTAL_BYTES = 1024 * 1024 * 1024        # whole batch of assets from one site
MIN_FREE_SPACE_BYTES = 256 * 1024 * 1024    # preserve headroom on the destination volume


def collect_urls(site: SiteData, images: bool, documents: bool) -> list[tuple[str, str]]:
    """(kind, url) pairs, de-duplicated, capped."""
    return _collect_urls(site, images, documents)[0]


def _collect_urls(
    site: SiteData, images: bool, documents: bool,
) -> tuple[list[tuple[str, str]], int]:
    seen: dict[str, str] = {}
    for page in site.pages:
        if images:
            for image in page.images:
                seen.setdefault(image["url"], "images")
        if documents:
            for link in page.links:
                if Path(unquote(urlsplit(link["url"]).path)).suffix.casefold() in DOC_EXT:
                    seen.setdefault(link["url"], "files")
    jobs = [(kind, url) for url, kind in seen.items()]
    return jobs[:MAX_FILES], max(0, len(jobs) - MAX_FILES)


def _filename(url: str, index: int, content_type: str) -> str:
    name = Path(unquote(urlsplit(url).path)).name or f"file-{index}"
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)[:90]
    if not Path(name).suffix and content_type in IMAGE_TYPES:
        name += IMAGE_TYPES[content_type]
    return f"{index:03d}-{name}"


def save_assets(
    site: SiteData, folder: Path, *, images: bool = True, documents: bool = False,
    progress: Callable[[str], None] | None = None, cancelled: Callable[[], bool] | None = None,
    session: requests.Session | None = None,
) -> tuple[list[Path], list[str]]:
    """Download into ``folder/images`` and ``folder/files``.  Returns (saved, problems)."""
    jobs, omitted = _collect_urls(site, images, documents)
    saved: list[Path] = []
    problems = (
        [f"{omitted} additional asset link(s) skipped (maximum {MAX_FILES} per site)."]
        if omitted else []
    )
    if not jobs:
        return saved, problems
    session = session or requests.Session()
    session.headers.setdefault("User-Agent", BROWSER_UA)
    referer = site.start_url
    budget = {"used": 0}
    lock = threading.Lock()
    proxy_ref: dict = {"proxy": None}                    # one checking proxy shared by the four download threads
    info: dict[Path, tuple[str, str, int, str]] = {}      # file -> (url, kind, bytes, sha256)

    def fetch(item: tuple[int, tuple[str, str]]):
        index, (kind, url) = item
        if cancelled and cancelled():
            return None
        with lock:
            if budget["used"] >= MAX_TOTAL_BYTES:
                return f"{url}: skipped, the {MAX_TOTAL_BYTES // 2**20} MB total limit was reached"
        try:
            target_dir = folder / kind
            target_dir.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(target_dir).free < MIN_FREE_SPACE_BYTES:
                return (
                    f"{url}: skipped to preserve at least {MIN_FREE_SPACE_BYTES // 2**20} MB "
                    "of free disk space"
                )
            with safe_get(session, url, stream=True, timeout=25, headers={"Referer": referer},
                          proxy=proxy_ref["proxy"]) as response:
                if response.status_code >= 400:
                    return f"{url}: HTTP {response.status_code}"
                content_type = response.headers.get("Content-Type", "").split(";")[0].strip().casefold()
                if kind == "images" and content_type and not content_type.startswith("image/"):
                    return f"{url}: not an image"
                target = target_dir / _filename(url, index, content_type)
                size = 0
                digest = hashlib.sha256()
                started = time.monotonic()
                complete = False
                try:
                    with target.open("wb") as handle:
                        for chunk in iter_arrived(response, 65536):
                            if cancelled and cancelled():
                                return f"{url}: cancelled while downloading"
                            if time.monotonic() - started > MAX_FILE_SECONDS:
                                return f"{url}: sent too slowly (more than {int(MAX_FILE_SECONDS)} seconds), skipped"
                            with lock:
                                if shutil.disk_usage(target_dir).free - len(chunk) < MIN_FREE_SPACE_BYTES:
                                    raise ScrapeError(
                                        f"Stopped to preserve {MIN_FREE_SPACE_BYTES // 2**20} MB of free disk space.",
                                        "storage",
                                    )
                                if budget["used"] + len(chunk) > MAX_TOTAL_BYTES:
                                    return (
                                        f"{url}: too large, skipped "
                                        f"({MAX_TOTAL_BYTES // 2**20} MB total limit)"
                                    )
                                budget["used"] += len(chunk)
                                size += len(chunk)
                                digest.update(chunk)
                                handle.write(chunk)
                    if cancelled and cancelled():
                        return f"{url}: cancelled while downloading"
                    complete = True
                finally:
                    # Never leave a partial asset behind after cancellation, stream errors,
                    # time limits, or size-limit rejection.
                    if not complete:
                        target.unlink(missing_ok=True)
                        with lock:
                            budget["used"] -= size
                if size == 0:
                    target.unlink(missing_ok=True)
                    return f"{url}: empty"
                info[target] = (url, kind, size, digest.hexdigest())
                return target
        except (requests.RequestException, ScrapeError, OSError) as error:
            return f"{url}: {error}"

    done = 0
    with ThreadPoolExecutor(max_workers=4) as pool, site_render_proxy.SafeProxy(max_bytes=None, deadline_seconds=None) as proxy:
        proxy_ref["proxy"] = proxy
        for result in pool.map(fetch, enumerate(jobs, start=1)):
            done += 1
            if progress:
                progress(f"Saving images and files… {done}/{len(jobs)}")
            if isinstance(result, Path):
                saved.append(result)
            elif isinstance(result, str):
                problems.append(result)
    # The same file under different addresses (CDN sizes, tracking links) is kept once.
    first_by_hash: dict[str, Path] = {}
    unique: list[Path] = []
    for path in sorted(saved):
        digest = info[path][3]
        if digest in first_by_hash:
            path.unlink(missing_ok=True)
            problems.append(f"{info[path][0]}: same file as {first_by_hash[digest].name}, kept once")
            del info[path]
        else:
            first_by_hash[digest] = path
            unique.append(path)
    if unique:
        with (folder / "assets.csv").open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.writer(handle)
            writer.writerow(["File", "Address", "Kind", "Bytes", "SHA-256"])
            for path in unique:
                url, kind, size, digest = info[path]
                writer.writerow([str(path.relative_to(folder)), site_export_safe(url), kind, size, digest])
    return unique, problems


def site_export_safe(value: str) -> str:
    from site_export import safe_cell
    return safe_cell(value)
