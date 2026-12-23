"""Scrape many websites in one job: a list of links in, one folder per site and a summary out."""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

import site_assets
import site_discovery
import site_export
import site_scraper
from site_scraper import RobotsDisallowed, ScrapeError

MAX_BATCH_SITES = 5000
MAX_WORKERS = 12
_DOMAIN_LIKE = re.compile(r"^(?:[^\W_](?:[^\W_]|-)*\.)+[^\W\d_]{2,}(?::\d+)?(?:[/?#].*)?$")


@dataclass
class SiteResult:
    url: str
    host: str = ""
    status: str = "waiting"        # waiting | running | ok | failed | skipped | cancelled
    message: str = ""              # progress while running, plain reason when not ok
    pages: int = 0
    tables: int = 0
    rows: int = 0
    folder: str = ""
    seconds: float = 0.0
    notes: list[str] = field(default_factory=list)
    changes: str = ""


_WRAP = "\"'<>()[]{}"
_TRAIL = ".,;:!?"


def _clean_token(token: str) -> str:
    """Lift a link out of the punctuation people paste it with: <url>, (url), "url", "url."."""
    previous = None
    while token and token != previous:
        previous = token
        token = token.strip().strip(_WRAP).rstrip(_TRAIL)
    return token


def _split_tokens(line: str) -> list[str]:
    tokens = []
    for chunk in re.split(r"[\s;]+", line):
        chunk = _clean_token(chunk)
        # A comma separates links only when every piece looks like a link / domain ("a.com,b.com");
        # otherwise it belongs to the address (".../items?ids=1,2").
        pieces = [_clean_token(p) for p in chunk.split(",")] if "," in chunk else [chunk]
        if len(pieces) > 1 and all(re.match(r"^(?:https?://)?[^\s/:@]+\.[^\s/:@]{2,}", p) for p in pieces if p):
            tokens.extend(p for p in pieces if p)
        else:
            tokens.append(chunk)
    return tokens


def _ascii_host(url: str) -> str:
    """Accept internationalised domain names (bücher.de) by converting the host to its ASCII form."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if host and not host.isascii():
        try:
            ascii_host = host.encode("idna").decode("ascii")
        except UnicodeError:
            return url
        netloc = parts.netloc.replace(host, ascii_host, 1) if host in parts.netloc else ascii_host
        return parts._replace(netloc=netloc).geturl()
    return url


def parse_site_list(text: str) -> tuple[list[str], list[str]]:
    """Links from pasted text or a file: one per line, or separated by spaces/commas/semicolons.

    Bare domains (example.com) get https://.  Lines starting with # are comments.
    Returns (urls, problems).  Duplicates and over-limit entries are reported, not silently dropped.
    """
    urls: list[str] = []
    problems: list[str] = []
    seen: set[str] = set()
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        for token in _split_tokens(line):
            if not token:
                continue
            if "://" not in token:
                if not _DOMAIN_LIKE.match(token):
                    problems.append(f"Not a web address: {token[:80]}")
                    continue
                token = "https://" + token
            token = _ascii_host(token)
            parts = urlsplit(token)
            if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
                problems.append(f"Not a web address: {token[:80]}")
                continue
            key = site_discovery.site_key(token)
            if key in seen:
                continue
            if len(urls) >= MAX_BATCH_SITES:
                problems.append(f"Over the {MAX_BATCH_SITES}-site limit, skipped: {token[:80]}")
                continue
            seen.add(key)
            urls.append(token)
    return urls, problems


def _plain_error(error: Exception) -> str:
    if isinstance(error, ScrapeError):
        return str(error)
    return f"{type(error).__name__}: {error}"[:300]


def run_batch(
    urls: list[str],
    base_folder: Path,
    *,
    follow: str = "none",
    max_pages: int = 1,
    formats: list[str] | tuple[str, ...] = ("xlsx", "json", "md"),
    respect_robots: bool = True,
    headers: dict[str, str] | None = None,
    images: bool = False,
    documents: bool = False,
    workers: int = 3,
    gap: float = 1.0,
    rules: list | None = None,
    rules_only: bool = False,
    clean: bool = False,
    use_feeds: bool = False,
    history_db: Path | None = None,
    cancelled: Callable[[], bool] | None = None,
    on_update: Callable[[SiteResult], None] | None = None,
    scrape_fn: Callable[..., site_scraper.SiteData] | None = None,
    progress_file: Path | None = None,
    signature: str = "",
) -> list[SiteResult]:
    """Run every link independently.  One failing site never stops the others.

    Sites run in parallel (``workers``) but links of the *same* host run one after another with a
    pause between them, so a long list for one site is never hammered.
    """
    scrape_fn = scrape_fn or site_scraper.scrape
    results = [SiteResult(url=u, host=(urlsplit(u).hostname or "").removeprefix("www.")) for u in urls]
    groups: dict[str, list[SiteResult]] = {}
    for result in results:
        groups.setdefault(urlsplit(result.url).netloc.casefold().removeprefix("www."), []).append(result)
    sites_folder = Path(base_folder) / "sites"
    stop = cancelled or (lambda: False)
    # With ``progress_file`` the run records every saved site, so an interrupted job can be continued: sites saved
    # earlier are not read again.
    already = load_progress(progress_file, signature) if progress_file else {}
    save_lock = threading.Lock()

    def remember(finished: bool = False) -> None:
        if progress_file:
            with save_lock:
                try:
                    _save_progress(progress_file, signature, results, finished)
                except OSError:
                    pass                    # not being able to note progress must never stop the batch

    def notify(result: SiteResult) -> None:
        if on_update:
            on_update(result)

    def one(result: SiteResult) -> None:
        if result.url in already:
            previous = already[result.url]
            for name in ("status", "pages", "tables", "rows", "folder", "seconds", "notes", "changes"):
                setattr(result, name, getattr(previous, name))
            result.message = "Saved earlier - not read again." if result.status == "ok" else result.message
            notify(result)
            return
        if stop():
            result.status, result.message = "cancelled", "Stopped before this site was read."
            notify(result)
            return
        started = time.monotonic()
        result.status, result.message = "running", "Starting…"
        notify(result)

        def progress(message: str) -> None:
            result.message = message
            notify(result)

        try:
            site = scrape_fn(result.url, follow=follow, max_pages=max_pages, headers=headers,
                             respect_robots=respect_robots, progress=progress, cancelled=stop,
                             **({"rules": rules, "rules_only": rules_only} if rules else {}),
                             **({"clean": True} if clean else {}),
                             **({"use_feeds": True} if use_feeds else {}))
            if not (site.datasets or any(p.text for p in site.pages)):
                raise ScrapeError(" ".join(site.notes) or "No readable data was found.", "empty")
            result.pages = len(site.pages)
            result.tables = len(site.datasets)
            result.rows = sum(len(d.rows) for d in site.datasets)
            result.notes = ([f"{len(site.failures)} page(s) could not be read - see the failed-pages list in its files"]
                            if site.failures else []) + list(site.notes)
            result.message = "Writing files…"
            notify(result)
            sites_folder.mkdir(parents=True, exist_ok=True)
            folder, _files = site_export.export_site(site, sites_folder, list(formats))
            if images or documents:
                _saved, problems = site_assets.save_assets(site, folder, images=images, documents=documents, cancelled=stop)
                if problems:
                    result.notes.append(f"{len(problems)} image/file(s) could not be saved.")
            result.folder = str(folder)
            if history_db is not None:
                import site_history
                key = site_history.config_key(
                    result.url, follow, max_pages, "" if not rules else __import__("site_custom").signature(rules),
                    rules_only, clean, use_feeds=use_feeds)
                result.changes = site_history.compare_and_record(
                    Path(history_db), key, result.url, site_export.site_to_dict(site), folder / "changes.md")
            result.status, result.message = "ok", ""
        except RobotsDisallowed:
            result.status, result.message = "skipped", "The site's robots.txt asks tools not to read this page."
        except Exception as error:      # one site must never stop the batch
            cancelled_now = isinstance(error, ScrapeError) and error.reason == "cancelled"
            result.status = "cancelled" if cancelled_now else "failed"
            result.message = "Stopped." if cancelled_now else _plain_error(error)
        result.seconds = round(time.monotonic() - started, 1)
        notify(result)
        remember()

    def host_worker(group: list[SiteResult]) -> None:
        for index, result in enumerate(group):
            one(result)
            if index < len(group) - 1 and not stop() and result.url not in already:
                time.sleep(gap)

    workers = max(1, min(int(workers), MAX_WORKERS))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(host_worker, groups.values()))
    remember(finished=not stop())
    return results


# ----------------------------------------------------------------------- summary
_HEADERS = ["Website", "Status", "Pages", "Tables", "Rows", "Folder", "Seconds", "Why / notes", "Changes since last run"]


def summary_rows(results: list[SiteResult]) -> list[list[str]]:
    rows = []
    for r in results:
        why = r.message if r.status != "ok" else "; ".join(r.notes[:3])
        rows.append([r.url, r.status, str(r.pages), str(r.tables), str(r.rows), r.folder, str(r.seconds), why, r.changes])
    return rows


def counts(results: list[SiteResult]) -> dict[str, int]:
    tally: dict[str, int] = {}
    for r in results:
        tally[r.status] = tally.get(r.status, 0) + 1
    return tally


def describe(results: list[SiteResult]) -> str:
    tally = counts(results)
    parts = [f"{tally.get('ok', 0)} of {len(results)} sites saved"]
    for status, label in (("failed", "failed"), ("skipped", "skipped by robots.txt"), ("cancelled", "stopped")):
        if tally.get(status):
            parts.append(f"{tally[status]} {label}")
    rows = sum(r.rows for r in results)
    return ", ".join(parts) + f"; {rows} rows in total"


def write_summary(results: list[SiteResult], folder: Path) -> list[Path]:
    """batch-summary.csv / .xlsx / .md next to the per-site folders."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    rows = summary_rows(results)
    written: list[Path] = []
    csv_path = folder / "batch-summary.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(_HEADERS)
        for row in rows:
            writer.writerow([site_export.safe_cell(c) for c in row])
    written.append(csv_path)
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Sites"
    sheet.append(_HEADERS)
    for row in rows:
        sheet.append([site_export.safe_cell(c) for c in row])
    for cell in sheet[1]:
        cell.font, cell.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="2F5597")
    sheet.freeze_panes = "A2"
    for column, width in zip("ABCDEFGHI", (46, 11, 8, 8, 8, 50, 9, 70, 40)):
        sheet.column_dimensions[column].width = width
    xlsx_path = folder / "batch-summary.xlsx"
    workbook.save(xlsx_path)
    written.append(xlsx_path)
    md = [f"# Website batch — {datetime.now():%Y-%m-%d %H:%M}", "", describe(results), "",
          "| Website | Status | Pages | Rows | Why / notes | Changes |", "| --- | --- | --- | --- | --- | --- |"]
    for r in results:
        why = (r.message if r.status != "ok" else "; ".join(r.notes[:2])).replace("|", "\\|")
        md.append(f"| {r.url} | {r.status} | {r.pages} | {r.rows} | {why} | {r.changes.replace(chr(124), chr(92) + chr(124))} |")
    md_path = folder / "batch-summary.md"
    md_path.write_text("\n".join(md) + "\n", encoding="utf-8")
    written.append(md_path)
    return written


# ---------------------------------------------------------------------- carrying on
PROGRESS_NAME = ".batch-progress.json"
_REUSABLE = {"ok", "skipped"}            # failed or stopped sites are tried again when a run is continued


def batch_signature(urls: list[str], **settings) -> str:
    """Identifies "the same job": the same links and the same options.  Changed options must not reuse old results."""
    payload = json.dumps({"urls": sorted(urls), "settings": {k: settings[k] for k in sorted(settings)}},
                         sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def _read_progress(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def load_progress(path: Path, signature: str) -> dict[str, SiteResult]:
    """Sites already saved by an earlier, unfinished run of this same job (empty if the job differs)."""
    data = _read_progress(path)
    if data.get("signature") != signature:
        return {}
    names = {f.name for f in fields(SiteResult)}
    done: dict[str, SiteResult] = {}
    for url, raw in (data.get("results") or {}).items():
        if isinstance(raw, dict) and raw.get("status") in _REUSABLE:
            done[url] = SiteResult(**{k: v for k, v in raw.items() if k in names})
    return done


def _save_progress(path: Path, signature: str, results: list[SiteResult], finished: bool) -> None:
    payload = {"signature": signature, "finished": finished,
               "results": {r.url: asdict(r) for r in results if r.status in _REUSABLE}}
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


def find_unfinished(base: Path, signature: str) -> tuple[Path, int] | None:
    """The newest earlier batch folder of this same job that did not finish, with how many sites it already saved."""
    folders = sorted((p for p in Path(base).glob("website-batch-*") if p.is_dir()), reverse=True)[:30]
    for folder in folders:
        data = _read_progress(folder / PROGRESS_NAME)
        if data.get("signature") == signature and not data.get("finished"):
            done = load_progress(folder / PROGRESS_NAME, signature)
            if done:
                return folder, len(done)
    return None


def batch_folder(base: Path, now: datetime | None = None) -> Path:
    now = now or datetime.now()
    folder = Path(base) / f"website-batch-{now:%Y%m%d-%H%M}"
    counter = 2
    while folder.exists():
        folder = Path(base) / f"website-batch-{now:%Y%m%d-%H%M}-{counter}"
        counter += 1
    return folder
