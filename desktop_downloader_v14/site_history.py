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
KEEP_RUNS = 10                      # per website and settings


def config_key(url: str, follow: str, max_pages: int, rules_signature: str = "", rules_only: bool = False,
               clean: bool = False) -> str:
    """Runs are only compared when they used the same settings (raw vs cleaned would differ everywhere)."""
    raw = "|".join([url.strip(), follow, str(max_pages), rules_signature, str(bool(rules_only)), str(bool(clean))])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=20)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL, url TEXT NOT NULL,"
            " taken_at TEXT NOT NULL, summary TEXT, snapshot BLOB NOT NULL)")
        conn.execute("CREATE INDEX IF NOT EXISTS runs_key ON runs(key, id)")
    except sqlite3.Error:
        conn.close()                    # a corrupt file must not stay open (Windows would lock it)
        raise
    return conn


def _slim(current: dict) -> dict:
    """Only what comparing needs (tables), not every page's text and links."""
    return {"address": current.get("address", ""), "read_on": current.get("read_on", ""),
            "summary": current.get("summary", ""), "tables": current.get("tables", [])}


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


def record_run(db_path: Path, key: str, url: str, current: dict) -> bool:
    """Save this run (keeping the newest ``KEEP_RUNS``).  False if the database could not be written."""
    blob = gzip.compress(json.dumps(_slim(current), ensure_ascii=False).encode("utf-8"))
    try:
        conn = _connect(Path(db_path))
        try:
            with conn:
                conn.execute("INSERT INTO runs(key, url, taken_at, summary, snapshot) VALUES (?,?,?,?,?)",
                             (key, url, datetime.now(timezone.utc).isoformat(timespec="seconds"),
                              current.get("summary", ""), blob))
                conn.execute("DELETE FROM runs WHERE key=? AND id NOT IN "
                             "(SELECT id FROM runs WHERE key=? ORDER BY id DESC LIMIT ?)", (key, key, KEEP_RUNS))
        finally:
            conn.close()
        return True
    except (sqlite3.Error, OSError):
        return False


def compare_and_record(db_path: Path, key: str, url: str, current: dict, report_path: Path | None = None) -> str:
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
            changes = site_schedule.diff_tables(old, current)
            text = f"Since {when[:16].replace('T', ' ')} UTC: {site_schedule.summarize(changes)}"
            if report_path is not None:
                site_schedule.write_change_report(changes, Path(report_path), when[:16].replace("T", " ") + " UTC")
        if not record_run(db_path, key, url, current):
            text += " (could not save this run to the history)"
        return text
    except Exception as error:          # noqa: BLE001 - never break the scrape
        return f"Comparison skipped ({error.__class__.__name__})"
