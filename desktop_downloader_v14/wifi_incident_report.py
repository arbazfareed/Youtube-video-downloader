"""Privacy-conscious export for the Wi-Fi incident timeline.

The export contains normalized event metadata only. SSIDs are redacted by default;
raw Windows event XML, passwords, BSSIDs, IP addresses, and traffic are never exported.
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


_SCHEMA_VERSION = 1
_EVENT_FIELDS = ("timestamp", "label", "source", "provider", "ssid",
                 "reason_code", "category", "event_id")


def _event_value(event: Any, field: str) -> Any:
    if isinstance(event, Mapping):
        return event.get(field)
    return getattr(event, field, None)


def _safe_event(event: Any, redact_network_names: bool) -> dict[str, Any]:
    row: dict[str, Any] = {}
    for field in _EVENT_FIELDS:
        value = _event_value(event, field)
        if value is None:
            continue
        if field == "ssid" and redact_network_names and value:
            value = "[redacted]"
        if isinstance(value, (str, int, float, bool)):
            row[field] = value
    return row


def build_export_payload(report: Mapping[str, Any], *,
                         redact_network_names: bool = True,
                         generated_at: str | None = None) -> dict[str, Any]:
    """Build a stable, JSON-safe report without exporting raw event-log data."""
    if not isinstance(report, Mapping):
        raise TypeError("report must be a mapping")
    events = report.get("events", [])
    correlated = report.get("correlated_events", [])
    if not isinstance(events, (list, tuple)) or not isinstance(correlated, (list, tuple)):
        raise ValueError("report event collections must be lists")

    timestamp = generated_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    payload = {
        "schema_version": _SCHEMA_VERSION,
        "generated_at_utc": timestamp,
        "history_days": report.get("days"),
        "summary": {
            key: report.get(key, 0)
            for key in ("total", "failures", "disconnects", "successes")
        },
        "correlation_window_seconds": report.get("correlation_window_seconds"),
        "events": [_safe_event(event, redact_network_names) for event in events],
        "correlated_events": [
            _safe_event(event, redact_network_names) for event in correlated
        ],
        "hints": [str(item) for item in report.get("hints", [])],
        "warnings": [str(item) for item in report.get("warnings", [])],
        "privacy": {
            "network_names_redacted": bool(redact_network_names),
            "raw_event_xml_included": False,
            "credentials_or_traffic_included": False,
        },
    }
    return payload


def export_report(report: Mapping[str, Any], destination: str | os.PathLike[str], *,
                  redact_network_names: bool = True) -> Path:
    """Atomically write the incident report as UTF-8 JSON."""
    path = Path(destination).expanduser()
    if path.suffix.casefold() != ".json":
        raise ValueError("Wi-Fi incident reports must use a .json extension")
    payload = build_export_payload(report, redact_network_names=redact_network_names)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n",
            dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp",
            delete=False,
        ) as stream:
            temporary = stream.name
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
    return path
