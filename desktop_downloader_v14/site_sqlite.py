"""Write scraped tables into a SQLite database any tool can open (DB Browser, Python, Power BI…)."""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from site_scraper import Dataset, SiteData

_RESERVED = {"select", "table", "index", "group", "order", "where", "from", "values", "limit", "default", "primary", "key"}


def _identifier(raw: str, used: set[str], fallback: str) -> str:
    name = re.sub(r"[^0-9A-Za-z_]+", "_", raw).strip("_").lower()[:40] or fallback
    if name[0].isdigit() or name in _RESERVED:
        name = f"{fallback}_{name}"
    candidate, n = name, 2
    while candidate in used:
        candidate = f"{name}_{n}"
        n += 1
    used.add(candidate)
    return candidate


def _sql_type(kind: str) -> str:
    if kind.startswith("number"):
        return "REAL"
    return "TEXT"


def write_sqlite(site: SiteData, path: Path, tables: list[Dataset] | None = None) -> Path:
    """One SQL table per dataset (real numbers for numeric columns), plus ``_tables`` and ``_columns``
    that map the readable names back to the originals, and ``_site`` with where it came from."""
    import site_clean
    path = Path(path)
    if path.exists():
        path.unlink()
    conn = sqlite3.connect(str(path))
    try:
        with conn:
            conn.execute('CREATE TABLE "_site" (key TEXT, value TEXT)')
            conn.executemany('INSERT INTO "_site" VALUES (?,?)', [
                ("address", site.start_url), ("read_on", site.fetched_at), ("summary", site.summary()),
                *[("note", n) for n in site.notes]])
            conn.execute('CREATE TABLE "_tables" (sql_name TEXT, name TEXT, kind TEXT, rows INTEGER, confidence REAL, reason TEXT)')
            conn.execute('CREATE TABLE "_columns" (sql_table TEXT, sql_column TEXT, original_name TEXT, type TEXT)')
            used_tables = {"_site", "_tables", "_columns"}
            for dataset in (tables if tables is not None else site.datasets):
                table = _identifier(dataset.name, used_tables, "table")
                used_cols: set[str] = set()
                columns = [_identifier(h, used_cols, "col") for h in dataset.headers]
                types = [dataset.types[i] if i < len(dataset.types) else "text" for i in range(len(columns))]
                ddl = ", ".join(f'"{c}" {_sql_type(t)}' for c, t in zip(columns, types))
                conn.execute(f'CREATE TABLE "{table}" ({ddl})')
                values = []
                for row in dataset.rows:
                    cells = []
                    for i in range(len(columns)):
                        cell = row[i] if i < len(row) else ""
                        typed = site_clean.typed_value(cell, types[i]) if cell and types[i] != "text" else cell
                        if hasattr(typed, "isoformat"):
                            typed = typed.isoformat(sep=" ") if hasattr(typed, "hour") else typed.isoformat()
                        cells.append(None if typed == "" else typed)
                    values.append(cells)
                marks = ",".join("?" * len(columns))
                conn.executemany(f'INSERT INTO "{table}" VALUES ({marks})', values)
                conn.execute('INSERT INTO "_tables" VALUES (?,?,?,?,?,?)', (
                    table, dataset.name, dataset.kind, len(dataset.rows),
                    dataset.confidence if dataset.confidence >= 0 else None, dataset.reason))
                conn.executemany('INSERT INTO "_columns" VALUES (?,?,?,?)', [
                    (table, c, h, t) for c, h, t in zip(columns, dataset.headers, types)])
    finally:
        conn.close()
    return path
