"""Local, bounded history for user-approved Wi-Fi speed measurements.

Only aggregate measurements are stored. No SSID, IP address, credentials, or
browsing information is recorded.
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_RECORDS = 100
_FIELDS = ("download_mbps", "upload_mbps", "ping_average_ms", "jitter_ms", "packet_loss_percent")


def history_path() -> Path:
    root = os.environ.get("APPDATA")
    base = Path(root) if root else Path.home() / "AppData" / "Roaming"
    return base / "SmartDownloader" / "wifi_quality_history.json"


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    if value < 0 or value != value or value in (float("inf"), float("-inf")):
        return None
    return round(value, 2)


def make_record(result: dict[str, Any], timestamp: str | None = None) -> dict[str, Any]:
    ping = result.get("ping") if isinstance(result.get("ping"), dict) else {}
    record = {
        "timestamp": timestamp or datetime.now(timezone.utc).isoformat(),
        "download_mbps": _number(result.get("download_mbps")),
        "upload_mbps": _number(result.get("upload_mbps")),
        "ping_average_ms": _number(ping.get("average_ms")),
        "jitter_ms": _number(ping.get("jitter_ms")),
        "packet_loss_percent": _number(ping.get("packet_loss_percent")),
    }
    return record


def _valid_record(value: Any) -> bool:
    if not isinstance(value, dict) or not isinstance(value.get("timestamp"), str):
        return False
    try:
        datetime.fromisoformat(value["timestamp"].replace("Z", "+00:00"))
    except ValueError:
        return False
    return any(_number(value.get(field)) is not None for field in _FIELDS)


def load_history(path: str | Path | None = None) -> list[dict[str, Any]]:
    target = Path(path) if path is not None else history_path()
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return []
    rows = payload.get("records") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return []
    return [dict(row) for row in rows if _valid_record(row)][-MAX_RECORDS:]


def save_record(result: dict[str, Any], path: str | Path | None = None,
                timestamp: str | None = None) -> list[dict[str, Any]]:
    record = make_record(result, timestamp=timestamp)
    if not _valid_record(record):
        return load_history(path)
    target = Path(path) if path is not None else history_path()
    records = (load_history(target) + [record])[-MAX_RECORDS:]
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump({"version": 1, "records": records}, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
    return records


def build_report(records: list[dict[str, Any]]) -> list[str]:
    lines = ["Wi-Fi Quality History", "Local aggregate measurements only; no network identity is stored."]
    if not records:
        return lines + ["No completed speed-test measurements have been saved yet."]
    lines.append(f"Saved measurements: {len(records)} (latest {MAX_RECORDS} retained)")
    for field, label, unit in (
        ("download_mbps", "Download", "Mbps"),
        ("upload_mbps", "Upload", "Mbps"),
        ("ping_average_ms", "Average ping", "ms"),
        ("jitter_ms", "Jitter", "ms"),
        ("packet_loss_percent", "Packet loss", "%"),
    ):
        values = [value for row in records if (value := _number(row.get(field))) is not None]
        if values:
            lines.append(f"{label}: latest {values[-1]:g} {unit}; min {min(values):g}; max {max(values):g}")
    lines.append("Compare several tests taken under similar conditions; a small sample is not a diagnosis.")
    lines.append("History is stored locally and can be deleted by removing wifi_quality_history.json.")
    return lines
