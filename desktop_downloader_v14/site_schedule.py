"""Repeat a website scrape on a timer and report what changed since last time."""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, asdict, field
from pathlib import Path

EVERY = {"Every hour": 60, "Every day": 24 * 60, "Every week": 7 * 24 * 60}
SETTING_KEY = "site_schedules"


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
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    next_run: float = 0.0
    last_run: float = 0.0
    last_json: str = ""
    last_result: str = "Not run yet"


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


def _key_column(headers: list[str]) -> int:
    lowered = [h.casefold() for h in headers]
    for wanted in ("link", "url", "id", "title", "name"):
        if wanted in lowered:
            return lowered.index(wanted)
    return 0


def diff_tables(previous: dict, current: dict) -> list[dict]:
    """Compare two ``site_export.site_to_dict`` results table by table."""
    old_tables = {(t["name"], tuple(t["columns"])): t for t in previous.get("tables", [])}
    changes = []
    for table in current.get("tables", []):
        before = old_tables.get((table["name"], tuple(table["columns"])))
        if before is None or table["kind"] == "pages":
            continue
        key = table["columns"][_key_column(table["columns"])]
        old_rows = {str(r.get(key, "")): r for r in before["rows"]}
        new_rows = {str(r.get(key, "")): r for r in table["rows"]}
        added = [r for k, r in new_rows.items() if k not in old_rows]
        removed = [r for k, r in old_rows.items() if k not in new_rows]
        changed = []
        for k, row in new_rows.items():
            old = old_rows.get(k)
            if old is None:
                continue
            fields = [c for c in table["columns"] if c != "Source page" and str(old.get(c, "")) != str(row.get(c, ""))]
            if fields:
                changed.append({"key": k, "fields": {c: (old.get(c, ""), row.get(c, "")) for c in fields}})
        if added or removed or changed:
            changes.append({"table": table["name"], "key": key, "added": added, "removed": removed, "changed": changed})
    return changes


def write_change_report(changes: list[dict], path: Path, previous_label: str) -> Path:
    lines = ["# What changed since the last run", "", f"Compared with: {previous_label}", ""]
    if not changes:
        lines.append("Nothing changed in the tables.")
    for change in changes:
        lines += [f"## {change['table']}", ""]
        lines.append(f"- New: {len(change['added'])}, removed: {len(change['removed'])}, changed: {len(change['changed'])}")
        lines.append("")
        for row in change["added"][:50]:
            lines.append(f"- **New** {row.get(change['key'], '')}")
        for row in change["removed"][:50]:
            lines.append(f"- **Gone** {row.get(change['key'], '')}")
        for item in change["changed"][:100]:
            detail = "; ".join(f"{c}: {a} → {b}" for c, (a, b) in item["fields"].items())
            lines.append(f"- **Changed** {item['key']} — {detail}")
        lines.append("")
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return path


def summarize(changes: list[dict]) -> str:
    if not changes:
        return "No changes"
    added = sum(len(c["added"]) for c in changes)
    removed = sum(len(c["removed"]) for c in changes)
    changed = sum(len(c["changed"]) for c in changes)
    return f"{added} new, {removed} gone, {changed} changed"
