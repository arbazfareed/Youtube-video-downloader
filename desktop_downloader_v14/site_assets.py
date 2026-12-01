"""Save the images and linked documents found on scraped pages."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable
from urllib.parse import unquote, urlsplit

import requests

from site_scraper import BROWSER_UA, SiteData, ScrapeError, safe_get

DOC_EXT = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".csv", ".ppt", ".pptx", ".zip", ".txt", ".epub"}
IMAGE_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif", "image/webp": ".webp",
               "image/svg+xml": ".svg", "image/avif": ".avif", "image/bmp": ".bmp"}
MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_FILES = 300


def collect_urls(site: SiteData, images: bool, documents: bool) -> list[tuple[str, str]]:
    """(kind, url) pairs, de-duplicated, capped."""
    seen: dict[str, str] = {}
    for page in site.pages:
        if images:
            for image in page.images:
                seen.setdefault(image["url"], "images")
        if documents:
            for link in page.links:
                if Path(unquote(urlsplit(link["url"]).path)).suffix.casefold() in DOC_EXT:
                    seen.setdefault(link["url"], "files")
    return [(kind, url) for url, kind in seen.items()][:MAX_FILES]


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
    jobs = collect_urls(site, images, documents)
    saved: list[Path] = []
    problems: list[str] = []
    if not jobs:
        return saved, problems
    session = session or requests.Session()
    session.headers.setdefault("User-Agent", BROWSER_UA)
    referer = site.start_url

    def fetch(item: tuple[int, tuple[str, str]]):
        index, (kind, url) = item
        if cancelled and cancelled():
            return None
        try:
            with safe_get(session, url, stream=True, timeout=25, headers={"Referer": referer}) as response:
                if response.status_code >= 400:
                    return f"{url}: HTTP {response.status_code}"
                content_type = response.headers.get("Content-Type", "").split(";")[0].strip().casefold()
                if kind == "images" and content_type and not content_type.startswith("image/"):
                    return f"{url}: not an image"
                target_dir = folder / kind
                target_dir.mkdir(parents=True, exist_ok=True)
                target = target_dir / _filename(url, index, content_type)
                size = 0
                with target.open("wb") as handle:
                    for chunk in response.iter_content(65536):
                        size += len(chunk)
                        if size > MAX_FILE_BYTES:
                            handle.close()
                            target.unlink(missing_ok=True)
                            return f"{url}: larger than 50 MB, skipped"
                        handle.write(chunk)
                if size == 0:
                    target.unlink(missing_ok=True)
                    return f"{url}: empty"
                return target
        except (requests.RequestException, ScrapeError) as error:
            return f"{url}: {error}"

    done = 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        for result in pool.map(fetch, enumerate(jobs, start=1)):
            done += 1
            if progress:
                progress(f"Saving images and files… {done}/{len(jobs)}")
            if isinstance(result, Path):
                saved.append(result)
            elif isinstance(result, str):
                problems.append(result)
    return saved, problems
