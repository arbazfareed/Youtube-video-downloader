"""User-controlled, passive Wi-Fi threat monitoring with a local event history."""
from __future__ import annotations

import json
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable


def history_path() -> Path:
    root = os.environ.get("APPDATA")
    base = Path(root) if root else Path.home() / "AppData" / "Roaming"
    return base / "SmartDownloader" / "wifi_threat_watchtower_history.json"


def load_history(path: Path | None = None, limit: int = 500) -> list[dict]:
    target = path or history_path()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(raw, list):
        return []
    return [row for row in raw[-max(1, limit):] if isinstance(row, dict)]


def save_history(rows: list[dict], path: Path | None = None, limit: int = 500) -> None:
    target = path or history_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    safe_rows = [row for row in rows[-max(1, limit):] if isinstance(row, dict)]
    fd, temp_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(safe_rows, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, target)
    finally:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass


def finding_fingerprint(finding) -> tuple[str, str, str, str]:
    if isinstance(finding, dict):
        get = finding.get
    else:
        get = lambda key, default="": getattr(finding, key, default)
    return (
        str(get("level", "")).casefold(),
        str(get("title", get("summary", ""))).casefold(),
        str(get("detail", "")).casefold(),
        str(get("source", "")).casefold(),
    )


def finding_record(finding, timestamp: str | None = None) -> dict:
    if isinstance(finding, dict):
        get = finding.get
    else:
        get = lambda key, default="": getattr(finding, key, default)
    return {
        "timestamp": timestamp or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "level": str(get("level", "review")),
        "title": str(get("title", get("summary", "Wi-Fi finding"))),
        "detail": str(get("detail", "")),
        "source": str(get("source", "Local Wi-Fi metadata")),
    }


class ThreatWatchtower:
    """Runs a caller-supplied passive scan until stopped; callbacks run on worker thread."""

    def __init__(
        self,
        scan: Callable[[], dict],
        on_update: Callable[[dict, list[dict], Exception | None], None],
        interval_seconds: int = 30,
        path: Path | None = None,
    ):
        self.scan = scan
        self.on_update = on_update
        self.interval_seconds = max(15, min(3600, int(interval_seconds)))
        self.path = path
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._active: set[tuple[str, str, str, str]] = set()
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and not self._stop.is_set())

    def process_result(self, result: dict, timestamp: str | None = None) -> list[dict]:
        findings = list(result.get("findings", []))
        current = {finding_fingerprint(item) for item in findings}
        newly_active = current - self._active
        self._active = current
        rows = [finding_record(item, timestamp) for item in findings
                if finding_fingerprint(item) in newly_active]
        if rows:
            with self._lock:
                history = load_history(self.path)
                save_history(history + rows, self.path)
        return rows

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="WifiThreatWatchtower", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                result = self.scan()
                new_rows = self.process_result(result)
                self.on_update(result, new_rows, None)
            except Exception as error:
                self.on_update({}, [], error)
            if self._stop.wait(self.interval_seconds):
                break

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread and thread is not threading.current_thread():
            thread.join(timeout=max(0.0, timeout))


def format_history(rows: list[dict]) -> list[str]:
    if not rows:
        return ["No new threat findings have been recorded yet.",
                "Monitoring history is stored locally on this computer."]
    lines = ["Wi-Fi Threat Watchtower — Local Alert History", ""]
    for row in reversed(rows):
        lines.append(f"{row.get('timestamp', 'Unknown time')} | {str(row.get('level', 'review')).upper()}")
        lines.append(str(row.get("title", "Wi-Fi finding")))
        lines.append(str(row.get("detail", "")))
        lines.append(f"Evidence: {row.get('source', 'Local Wi-Fi metadata')}")
        lines.append("")
    lines.append("History is local to this computer. It contains findings, not Wi-Fi passwords or traffic.")
    return lines
