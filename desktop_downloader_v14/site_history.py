"""Remember earlier results so every run can say what changed since the last one."""
from __future__ import annotations

import gzip
import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import site_schedule

DB_NAME = ".website-history.sqlite"
KEEP_RUNS = 30                      # per website and settings
MAX_HEALTH_HISTORY_ROWS = 1_000
MAX_HISTORY_PAGES = 200
MAX_HISTORY_PAGE_TEXT = 4000


def config_key(url: str, follow: str, max_pages: int, rules_signature: str = "", rules_only: bool = False,
               clean: bool = False, render_js: bool = False, use_feeds: bool = False,
               scroll_for_more: bool = False, track_fields: list[str] | tuple[str, ...] | None = None,
               wait_selector: str = "", click_selector: str = "", click_limit: int = 1) -> str:
    """Return a stable history key; runs with different data-acquisition modes are not comparable."""
    tracked = ",".join(sorted({str(name).strip().casefold() for name in (track_fields or []) if str(name).strip()}))
    raw = "|".join([url.strip(), follow, str(max_pages), rules_signature, str(bool(rules_only)),
                    str(bool(clean)), str(bool(render_js)), str(bool(use_feeds)), str(bool(scroll_for_more)),
                    tracked, wait_selector.strip(), click_selector.strip(), str(click_limit)])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=20)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL, url TEXT NOT NULL,"
            " taken_at TEXT NOT NULL, summary TEXT, snapshot BLOB NOT NULL, domain_health TEXT)")
        conn.execute("CREATE INDEX IF NOT EXISTS runs_key ON runs(key, id)")
        have = {row[1] for row in conn.execute("PRAGMA table_info(runs)")}
        for column, kind in (
            ("rows", "INTEGER"), ("tables", "INTEGER"), ("folder", "TEXT"),
            ("changes", "TEXT"), ("domain_health", "TEXT"),
        ):
            if column not in have:                       # databases made by the first version
                conn.execute(f"ALTER TABLE runs ADD COLUMN {column} {kind}")
        conn.commit()
    except sqlite3.Error:
        conn.close()                    # a corrupt file must not stay open (Windows would lock it)
        raise
    return conn


def _slim(current: dict, track_fields: list[str] | tuple[str, ...] | None = None) -> dict:
    """Keep comparable table data and a bounded text snapshot for page diffs."""
    raw_pages = current.get("pages", [])
    if not isinstance(raw_pages, list):
        raw_pages = []
    pages = []
    for page in raw_pages[:MAX_HISTORY_PAGES]:
        if not isinstance(page, dict):
            continue
        headings = page.get("headings", [])
        pages.append({
            "url": str(page.get("url") or ""),
            "title": str(page.get("title") or ""),
            "description": str(page.get("description") or ""),
            "headings": [
                [str(heading[0]), str(heading[1])]
                for heading in headings
                if isinstance(heading, (tuple, list)) and len(heading) >= 2
            ],
            "text": str(page.get("text") or "")[:MAX_HISTORY_PAGE_TEXT],
        })
    return {"address": current.get("address", ""), "read_on": current.get("read_on", ""),
            "summary": current.get("summary", ""), "tables": current.get("tables", []),
            "track_fields": list(track_fields or []), "pages": pages,
            "pages_truncated": len(raw_pages) >= MAX_HISTORY_PAGES}


def last_run(db_path: Path, key: str) -> tuple[dict, str] | None:
    """(snapshot, when) of the newest earlier run with these settings, or None."""
    try:
        with closing(_connect(Path(db_path))) as conn:          # `with conn` alone would leave the file open (locked on Windows)
            row = conn.execute("SELECT snapshot, taken_at FROM runs WHERE key=? ORDER BY id DESC LIMIT 1", (key,)).fetchone()
        if not row:
            return None
        return json.loads(gzip.decompress(row[0]).decode("utf-8")), row[1]
    except (sqlite3.Error, OSError, ValueError, EOFError):
        return None


def page_diffs_for_run(db_path: Path, run_id: int) -> list[dict]:
    """Page-level visible text diffs between this run and its previous run."""
    try:
        with closing(_connect(Path(db_path))) as conn:
            row = conn.execute("SELECT key FROM runs WHERE id=?", (run_id,)).fetchone()
            if not row:
                return []
            before = conn.execute(
                "SELECT id FROM runs WHERE key=? AND id<? ORDER BY id DESC LIMIT 1",
                (row[0], run_id),
            ).fetchone()
            if not before:
                return []
            previous = _snapshot(conn, before[0])
            current = _snapshot(conn, run_id)
            if previous is None or current is None:
                return []
            if "pages" not in previous:
                return []
        from unique_features import page_diff

        old_pages = {
            str(page.get("url") or ""): page
            for page in previous.get("pages", [])
            if isinstance(page, dict)
        }
        current_pages = [
            page for page in current.get("pages", [])
            if isinstance(page, dict)
        ]
        current_urls = {str(page.get("url") or "") for page in current_pages}
        result = []
        for page in current_pages:
            address = str(page.get("url") or "")
            if address not in old_pages:
                if not previous.get("pages_truncated"):
                    result.append({
                        "url": address,
                        "added": 1,
                        "removed": 0,
                        "changed": 0,
                        "unchanged": 0,
                        "diff": "New page in this run.",
                    })
                continue
            diff = page_diff(old_pages[address], page)
            if diff["added"] or diff["removed"] or diff["changed"]:
                diff["url"] = address
                result.append(diff)
        if not current.get("pages_truncated"):
            for address in old_pages:
                if address not in current_urls:
                    result.append({
                        "url": address,
                        "added": 0,
                        "removed": 1,
                        "changed": 0,
                        "unchanged": 0,
                        "diff": "Page no longer appears in this run.",
                    })
        return result
    except (sqlite3.Error, OSError, ValueError, EOFError):
        return []


def _count_rows(current: dict) -> tuple[int, int]:
    tables = [t for t in current.get("tables", []) if t.get("kind") != "pages"]
    return sum(len(t.get("rows", [])) for t in tables), len(tables)


def _domain_health_records(current: dict) -> list[dict[str, str]]:
    records = []
    for table in current.get("tables", []):
        if table.get("name") != "Crawl diagnostics":
            continue
        columns = table.get("columns", [])
        for row in table.get("rows", []):
            if isinstance(row, dict):
                values = row
            elif isinstance(row, (list, tuple)):
                values = dict(zip(columns, row))
            else:
                continue
            if values.get("Check") == "Domain health":
                records.append({
                    "domain": str(values.get("Page", "")),
                    "severity": str(values.get("Severity", "")),
                    "finding": str(values.get("Finding", "")),
                })
    return records


def record_run(db_path: Path, key: str, url: str, current: dict, folder: str = "", changes: str = "",
               track_fields: list[str] | tuple[str, ...] | None = None) -> bool:
    """Save this run (keeping the newest ``KEEP_RUNS``).  False if the database could not be written."""
    blob = gzip.compress(json.dumps(_slim(current, track_fields), ensure_ascii=False).encode("utf-8"))
    domain_health = json.dumps(_domain_health_records(current), ensure_ascii=False)
    try:
        conn = _connect(Path(db_path))
        try:
            with conn:
                rows, tables = _count_rows(current)
                conn.execute(
                    "INSERT INTO runs(key, url, taken_at, summary, snapshot, rows, tables, folder, changes, domain_health)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?)",
                             (key, url, datetime.now(timezone.utc).isoformat(timespec="seconds"),
                              current.get("summary", ""), blob, rows, tables, folder, changes, domain_health))
                conn.execute("DELETE FROM runs WHERE key=? AND id NOT IN "
                             "(SELECT id FROM runs WHERE key=? ORDER BY id DESC LIMIT ?)", (key, key, KEEP_RUNS))
        finally:
            conn.close()
        return True
    except (sqlite3.Error, OSError):
        return False


def compare_and_record(
    db_path: Path, key: str, url: str, current: dict, report_path: Path | None = None,
    track_fields: list[str] | tuple[str, ...] | None = None,
) -> str:
    """Compare with the previous run, write ``changes.md`` if there is one, remember this run.

    Returns a short plain sentence for the person ("3 new, 1 gone, 2 changed", "First run…").
    Never raises: history is a convenience and must not break a scrape.
    """
    try:
        previous = last_run(db_path, key)
        if previous is None:
            text = "First run with these settings (nothing to compare yet)"
        else:
            old, when = previous
            changes = site_schedule.diff_tables(old, current, track_fields=track_fields)
            text = f"Since {when[:16].replace('T', ' ')} UTC: {site_schedule.summarize(changes)}"
            if report_path is not None:
                try:
                    site_schedule.write_change_report(changes, Path(report_path), when[:16].replace("T", " ") + " UTC")
                except OSError:
                    pass                                # a report that cannot be written must not lose the history entry
        folder = str(Path(report_path).parent) if report_path is not None else ""
        if not record_run(db_path, key, url, current, folder, text, track_fields):
            text += " (could not save this run to the history)"
        return text
    except Exception as error:          # noqa: BLE001 - never break the scrape
        return f"Comparison skipped ({error.__class__.__name__})"


# ----------------------------------------------------------------- dashboard
def list_sites(db_path: Path) -> list[dict]:
    """One entry per tracked website + settings, newest activity first."""
    try:
        with closing(_connect(Path(db_path))) as conn:
            keys = conn.execute("SELECT key, MAX(id) FROM runs GROUP BY key ORDER BY MAX(id) DESC").fetchall()
            sites = []
            for key, last_id in keys:
                rows = conn.execute("SELECT id, url, taken_at, rows, tables, changes FROM runs WHERE key=? ORDER BY id", (key,)).fetchall()
                last = rows[-1]
                sites.append({"key": key, "url": last[1], "runs": len(rows), "first": rows[0][2], "last": last[2],
                              "rows": last[3] or 0, "tables": last[4] or 0, "changes": last[5] or "",
                              "trend": [r[3] or 0 for r in rows]})
            return sites
    except (sqlite3.Error, OSError):
        return []


def list_runs(db_path: Path, key: str) -> list[dict]:
    """Runs of one site, newest first."""
    try:
        with closing(_connect(Path(db_path))) as conn:
            return [{"id": r[0], "taken_at": r[1], "rows": r[2] or 0, "tables": r[3] or 0, "changes": r[4] or "", "folder": r[5] or ""}
                    for r in conn.execute("SELECT id, taken_at, rows, tables, changes, folder FROM runs WHERE key=? ORDER BY id DESC", (key,))]
    except (sqlite3.Error, OSError):
        return []


def domain_health_history(db_path: Path, key: str, limit: int = 10) -> list[dict[str, str]]:
    """Recent per-origin diagnostics saved with each website snapshot."""
    limit = max(0, min(int(limit), KEEP_RUNS))
    if not limit:
        return []
    try:
        with closing(_connect(Path(db_path))) as conn:
            runs = conn.execute(
                "SELECT taken_at, domain_health FROM runs WHERE key=? ORDER BY id DESC LIMIT ?",
                (key, limit),
            ).fetchall()
            health = []
            for taken_at, serialized_health in runs:
                try:
                    records = json.loads(serialized_health or "[]")
                except (TypeError, ValueError):
                    continue
                for record in records:
                    if not isinstance(record, dict):
                        continue
                    health.append({
                        "taken_at": str(taken_at),
                        "domain": str(record.get("domain", "")),
                        "severity": str(record.get("severity", "")),
                        "finding": str(record.get("finding", "")),
                    })
                    if len(health) >= MAX_HEALTH_HISTORY_ROWS:
                        return health
            return health
    except (sqlite3.Error, OSError):
        return []


def _snapshot(conn: sqlite3.Connection, run_id: int) -> dict | None:
    row = conn.execute("SELECT snapshot FROM runs WHERE id=?", (run_id,)).fetchone()
    return json.loads(gzip.decompress(row[0]).decode("utf-8")) if row else None


def changes_for_run(db_path: Path, run_id: int) -> list[dict] | None:
    """Changes between this run and the run before it (same site and settings); None for the first run."""
    try:
        with closing(_connect(Path(db_path))) as conn:
            row = conn.execute("SELECT key FROM runs WHERE id=?", (run_id,)).fetchone()
            if not row:
                return None
            before = conn.execute("SELECT id FROM runs WHERE key=? AND id<? ORDER BY id DESC LIMIT 1", (row[0], run_id)).fetchone()
            if not before:
                return None
            previous = _snapshot(conn, before[0])
            current = _snapshot(conn, run_id)
            if previous is None or current is None:
                return None
            return site_schedule.diff_tables(
                previous, current, track_fields=current.get("track_fields", []))
    except (sqlite3.Error, OSError, ValueError, EOFError):
        return None


def forget_site(db_path: Path, key: str) -> int:
    """Delete one site's history (not its saved files); returns how many runs were removed."""
    try:
        conn = _connect(Path(db_path))
        try:
            with conn:
                return conn.execute("DELETE FROM runs WHERE key=?", (key,)).rowcount
        finally:
            conn.close()
    except (sqlite3.Error, OSError):
        return 0


def _sparkline(values: list[int], width: int = 140, height: int = 34) -> str:
    if len(values) < 2:
        return ""
    low, high = min(values), max(values)
    span = (high - low) or 1
    step = width / (len(values) - 1)
    points = " ".join(f"{i * step:.1f},{height - 3 - (v - low) / span * (height - 6):.1f}" for i, v in enumerate(values))
    return (f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" aria-label="Rows over time">'
            f'<polyline fill="none" stroke="var(--line)" stroke-width="2" points="{points}"/></svg>')


def write_dashboard_html(db_path: Path, path: Path) -> Path:
    """A single self-contained web page: every tracked site, its row count trend and its latest changes."""
    from html import escape
    sites = list_sites(db_path)
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    total_runs = sum(s["runs"] for s in sites)
    cards = "".join(
        f'<div class="card"><b>{value}</b><span>{label}</span></div>'
        for value, label in ((len(sites), "websites tracked"), (total_runs, "runs saved"),
                             (sum(s["rows"] for s in sites), "rows in the latest runs")))
    body = []
    for site in sites:
        runs = list_runs(db_path, site["key"])
        folder = runs[0]["folder"] if runs and runs[0]["folder"] else ""
        link = f' · <a href="{escape(Path(folder).as_uri())}">open files</a>' if folder else ""
        history = "".join(
            f"<tr><td>{escape(r['taken_at'][:16].replace('T', ' '))}</td><td>{r['rows']}</td><td>{r['tables']}</td><td>{escape(r['changes'])}</td></tr>"
            for r in runs[:10])
        domain_health = domain_health_history(db_path, site["key"], limit=10)
        health_rows = "".join(
            f"<tr><td>{escape(row['taken_at'][:16].replace('T', ' '))}</td>"
            f"<td>{escape(row['domain'])}</td><td>{escape(row['severity'])}</td>"
            f"<td>{escape(row['finding'])}</td></tr>"
            for row in domain_health
        )
        health_table = (
            f'<h3>Domain health (recent runs)</h3><table><tr><th>When (UTC)</th><th>Domain</th>'
            f'<th>Severity</th><th>Scorecard</th></tr>{health_rows}</table>'
            if health_rows else ""
        )
        body.append(
            f'<section><h2><a href="{escape(site["url"])}" rel="noopener noreferrer">{escape(site["url"])}</a></h2>'
            f'<p class="muted">{site["runs"]} run(s), last {escape(site["last"][:16].replace("T", " "))} UTC{link}</p>'
            f'<div class="row">{_sparkline(site["trend"])}<p>{escape(site["changes"])}</p></div>'
            f'<table><tr><th>When (UTC)</th><th>Rows</th><th>Tables</th><th>What changed</th></tr>{history}</table>'
            f'{health_table}</section>')
    if not body:
        body.append("<p>No runs saved yet. Get data from a website and it will appear here.</p>")
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Website data history</title><style>
:root{{--bg:#fff;--fg:#1d2330;--muted:#5d667a;--card:#f3f5f9;--line:#2f5597;--rule:#dde2ec}}
@media (prefers-color-scheme:dark){{:root{{--bg:#12151c;--fg:#e6e9f0;--muted:#9aa3b5;--card:#1b2030;--line:#7aa2f7;--rule:#2a3045}}}}
body{{background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,Segoe UI,sans-serif;margin:0 auto;max-width:980px;padding:24px 16px}}
h1{{margin:0 0 4px}}h2{{font-size:17px;margin:0;word-break:break-all}}a{{color:var(--line)}}.muted{{color:var(--muted);margin:2px 0 8px}}
.cards{{display:flex;gap:12px;flex-wrap:wrap;margin:16px 0}}.card{{background:var(--card);border-radius:10px;padding:12px 18px;min-width:140px}}
.card b{{display:block;font-size:26px}}.card span{{color:var(--muted)}}section{{border-top:1px solid var(--rule);padding:16px 0}}
.row{{display:flex;gap:16px;align-items:center;flex-wrap:wrap}}table{{border-collapse:collapse;width:100%;margin-top:8px;font-size:14px}}
th,td{{text-align:left;padding:5px 8px;border-bottom:1px solid var(--rule)}}th{{color:var(--muted);font-weight:600}}
</style></head><body><h1>Website data history</h1><p class="muted">Made {escape(now)} from the app's run history.</p>
<div class="cards">{cards}</div>{"".join(body)}</body></html>"""
    Path(path).write_text(page, encoding="utf-8")
    return Path(path)
