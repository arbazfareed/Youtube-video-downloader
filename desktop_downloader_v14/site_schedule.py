"""Repeat a website scrape on a timer and report what changed since last time."""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, asdict, field
from pathlib import Path

EVERY = {"Every hour": 60, "Every day": 24 * 60, "Every week": 7 * 24 * 60}
SETTING_KEY = "site_schedules"
TASK_ENABLED_KEY = "site_schedule_task_enabled"


@dataclass
class Schedule:
    url: str
    folder: str
    formats: list[str]
    every_minutes: int
    follow: str = "none"
    max_pages: int = 1
    respect_robots: bool = True
    render_js: bool = False
    scroll_for_more: bool = False
    wait_selector: str = ""
    click_selector: str = ""
    click_limit: int = 1
    track_fields: list[str] = field(default_factory=list)
    rules_text: str = ""
    rules_only: bool = False
    use_feeds: bool = False         # old schedules keep page reading so their snapshots stay comparable
    clean: bool = False             # old schedules keep raw values so their snapshots stay comparable
    markdown_assets: bool = False
    retry_count: int = 2
    alert_changes: bool = True
    alert_failures: bool = True
    professional_reports: bool = False
    report_template: str = "default"
    report_formats: list[str] = field(default_factory=lambda: ["xlsx", "pdf"])
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    next_run: float = 0.0
    last_run: float = 0.0
    last_json: str = ""
    last_result: str = "Not run yet"
    market_watch: dict[str, str] = field(default_factory=dict)


def load(raw: str) -> list[Schedule]:
    try:
        items = json.loads(raw or "[]")
        return [Schedule(**item) for item in items if isinstance(item, dict)]
    except (ValueError, TypeError):
        return []


def dump(schedules: list[Schedule]) -> str:
    return json.dumps([asdict(s) for s in schedules])


def due(schedules: list[Schedule], now: float | None = None) -> list[Schedule]:
    now = time.time() if now is None else now
    return [s for s in schedules if s.next_run <= now]


def mark_run(schedule: Schedule, result: str, last_json: str = "", now: float | None = None) -> None:
    now = time.time() if now is None else now
    schedule.last_run = now
    schedule.next_run = now + schedule.every_minutes * 60       # a missed run happens once, not once per missed slot
    schedule.last_result = result
    if last_json:
        schedule.last_json = last_json


_KEY_CANDIDATES = ("link", "url", "id", "sku", "title", "name", "item", "product", "model", "headline")
_IGNORED_COLUMNS = {"Source page"}


def _clean(value) -> str:
    return " ".join(str(value if value is not None else "").split())


def _pick_key(columns: list[str], rows: list[dict]) -> str | None:
    """A column that identifies rows: almost always filled in and almost never repeated.

    Returns None when no column qualifies, and the whole row is used instead.
    """
    if not rows:
        return None
    lowered = {c.casefold(): c for c in columns}
    for wanted in _KEY_CANDIDATES:
        column = lowered.get(wanted)
        if column is None:
            continue
        values = [_clean(r.get(column)) for r in rows]
        filled = [v for v in values if v]
        if len(filled) >= 0.95 * len(values) and len(set(filled)) >= 0.98 * len(filled):
            return column
    return None


def _identities(rows: list[dict], columns: list[str], key: str | None) -> dict[str, dict]:
    """Row identity -> row.  Repeated identities get a #2, #3 ... suffix so no row is lost."""
    seen: dict[str, int] = {}
    result: dict[str, dict] = {}
    content = [c for c in columns if c not in _IGNORED_COLUMNS]
    for row in rows:
        base = _clean(row.get(key)) if key else ""
        if not base:
            base = " | ".join(_clean(row.get(c)) for c in content)
        seen[base] = seen.get(base, 0) + 1
        result[base if seen[base] == 1 else f"{base} #{seen[base]}"] = row
    return result


def _match_old_table(table: dict, old_tables: list[dict], used: set[int]) -> dict | None:
    columns = tuple(table["columns"])
    options = [
        lambda t: t["name"] == table["name"] and tuple(t["columns"]) == columns,
        lambda t: t["kind"] == table["kind"] and tuple(t["columns"]) == columns,       # renamed table
        lambda t: t["name"] == table["name"] and t["kind"] == table["kind"],            # changed columns
    ]
    for test in options:
        for index, old in enumerate(old_tables):
            if index not in used and test(old):
                used.add(index)
                return old
    return None


def diff_tables(
    previous: dict, current: dict, track_fields: list[str] | tuple[str, ...] | None = None,
) -> list[dict]:
    """Compare two ``site_export.site_to_dict`` results table by table.

    Also reports tables that appeared or disappeared and tables whose columns changed.
    Crawl coverage and diagnostic tables describe the run, not changes to site content,
    so they are excluded alongside the Pages overview.
    When ``track_fields`` is non-empty, cell changes and schema differences are limited
    to those field names; row additions and removals remain visible.
    """
    tracked = {str(name).strip().casefold() for name in (track_fields or []) if str(name).strip()}
    non_content_kinds = {"pages", "audit", "diagnostics"}

    def fields_only(row: dict, columns: list[str], key: str = "") -> dict:
        if not tracked:
            return row
        allowed = {column for column in columns if column.casefold() in tracked}
        if key:
            allowed.add(key)
        return {column: value for column, value in row.items() if column in allowed}

    old_tables = [t for t in previous.get("tables", []) if t.get("kind") not in non_content_kinds]
    used: set[int] = set()
    changes: list[dict] = []
    for table in current.get("tables", []):
        if table.get("kind") in non_content_kinds:
            continue
        before = _match_old_table(table, old_tables, used)
        if before is None:
            if tracked and not any(column.casefold() in tracked for column in table["columns"]):
                continue
            changes.append({"table": table["name"], "status": "table_added", "key": "", "added": [],
                            "removed": [], "changed": [], "rows": len(table["rows"])})
            continue
        old_columns, new_columns = list(before["columns"]), list(table["columns"])
        if tracked and not any(column.casefold() in tracked for column in old_columns + new_columns):
            continue
        new_only = [c for c in new_columns if c not in old_columns and c not in _IGNORED_COLUMNS]
        old_only = [c for c in old_columns if c not in new_columns and c not in _IGNORED_COLUMNS]
        if tracked:
            new_only = [column for column in new_only if column.casefold() in tracked]
            old_only = [column for column in old_only if column.casefold() in tracked]
        common = [c for c in new_columns if c in old_columns]
        key = _pick_key(common, table["rows"]) if common else None
        if key is not None and _pick_key(common, before["rows"]) != key:
            key = None                                   # the old data cannot be matched by this column
        old_rows = _identities(before["rows"], common, key)
        new_rows = _identities(table["rows"], common, key)
        added = [fields_only(r, common, key or "") for k, r in new_rows.items() if k not in old_rows]
        removed = [fields_only(r, common, key or "") for k, r in old_rows.items() if k not in new_rows]
        changed = []
        for k, row in new_rows.items():
            old = old_rows.get(k)
            if old is None:
                continue
            fields = [
                c for c in common
                if c not in _IGNORED_COLUMNS and (not tracked or c.casefold() in tracked)
                and _clean(old.get(c)) != _clean(row.get(c))
            ]
            if fields:
                changed.append({"key": k, "fields": {c: (old.get(c, ""), row.get(c, "")) for c in fields}})
        schema = {"added_columns": new_only, "removed_columns": old_only}
        if added or removed or changed or new_only or old_only:
            changes.append({"table": table["name"], "status": "schema_changed" if (new_only or old_only) else "changed",
                            "key": key or "(whole row)", "added": added, "removed": removed, "changed": changed,
                            "schema": schema})
    for index, old in enumerate(old_tables):
        if index not in used and (
                not tracked or any(column.casefold() in tracked for column in old.get("columns", []))):
            changes.append({"table": old["name"], "status": "table_removed", "key": "", "added": [],
                            "removed": [], "changed": [], "rows": len(old["rows"])})
    return changes


def write_change_report(changes: list[dict], path: Path, previous_label: str) -> Path:
    lines = ["# What changed since the last run", "", f"Compared with: {previous_label}", ""]
    if not changes:
        lines.append("Nothing changed in the tables.")
    for change in changes:
        status = change.get("status", "changed")
        lines += [f"## {change['table']}", ""]
        if status == "table_removed":
            lines += [f"- **Table gone**: it had {change.get('rows', 0)} rows last time and was not found this time.", ""]
            continue
        if status == "table_added":
            lines += [f"- **New table** with {change.get('rows', 0)} rows.", ""]
            continue
        schema = change.get("schema") or {}
        if schema.get("added_columns"):
            lines.append(f"- **New columns**: {', '.join(schema['added_columns'])}")
        if schema.get("removed_columns"):
            lines.append(f"- **Columns gone**: {', '.join(schema['removed_columns'])}")
        lines.append(f"- New: {len(change['added'])}, removed: {len(change['removed'])}, changed: {len(change['changed'])}"
                     f" (rows matched by {change['key']})")
        lines.append("")
        label = change["key"] if change["key"] != "(whole row)" else None
        for row in change["added"][:50]:
            lines.append(f"- **New** {_row_label(row, label)}")
        for row in change["removed"][:50]:
            lines.append(f"- **Gone** {_row_label(row, label)}")
        for item in change["changed"][:100]:
            detail = "; ".join(f"{c}: {a} → {b}" for c, (a, b) in item["fields"].items())
            lines.append(f"- **Changed** {item['key']} — {detail}")
        lines.append("")
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return path


def _row_label(row: dict, key: str | None) -> str:
    if key and _clean(row.get(key)):
        return _clean(row.get(key))
    return " | ".join(v for v in (_clean(x) for x in row.values()) if v)[:160]


def summarize(changes: list[dict]) -> str:
    if not changes:
        return "No changes"
    added = sum(len(c["added"]) for c in changes)
    removed = sum(len(c["removed"]) for c in changes)
    changed = sum(len(c["changed"]) for c in changes)
    parts = [f"{added} new, {removed} gone, {changed} changed"]
    gone = sum(1 for c in changes if c.get("status") == "table_removed")
    fresh = sum(1 for c in changes if c.get("status") == "table_added")
    schema = sum(1 for c in changes if c.get("status") == "schema_changed")
    if gone:
        parts.append(f"{gone} table(s) gone")
    if fresh:
        parts.append(f"{fresh} new table(s)")
    if schema:
        parts.append(f"{schema} table(s) with changed columns")
    return ", ".join(parts)
