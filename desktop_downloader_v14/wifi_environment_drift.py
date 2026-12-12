"""Passive, privacy-conscious wireless-environment drift intelligence.

A user-established baseline is compared with repeated nearby-WLAN observations.
SSID/BSSID values are one-way hashed before persistence; no credentials,
traffic, device probes, or network configuration changes are involved.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_EVENTS = 200
MAX_ACCESS_POINTS = 500
_REQUIRED = ("identity", "channel", "security", "signal")


def history_path() -> Path:
    root = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    return root / "SmartDownloader" / "wifi_environment_drift.json"


def _text(value: Any) -> str:
    return str(value or "").strip()


def _identity(network: Any) -> str | None:
    name = _text(network.get("name") if isinstance(network, dict) else getattr(network, "name", ""))
    bssids = network.get("bssids", ()) if isinstance(network, dict) else getattr(network, "bssids", ())
    normalized = sorted({_text(value).upper().replace("-", ":") for value in (bssids or ()) if _text(value)})
    if not name or name.casefold() == "<hidden network>" or not normalized:
        return None
    raw = name.casefold() + "|" + "|".join(normalized)
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()


def _field(network: Any, key: str, default: Any = "") -> Any:
    return network.get(key, default) if isinstance(network, dict) else getattr(network, key, default)


def _signal(value: Any) -> int | None:
    digits = "".join(ch for ch in _text(value) if ch.isdigit())
    if not digits:
        return None
    try:
        return max(0, min(100, int(digits)))
    except ValueError:
        return None


def _security_level(authentication: str, encryption: str) -> int:
    auth, cipher = authentication.casefold(), encryption.casefold()
    if "open" in auth or cipher == "none" or "wep" in auth or "wep" in cipher:
        return 0
    if "wpa3" in auth:
        return 3
    if "wpa2" in auth and ("aes" in cipher or "ccmp" in cipher):
        return 2
    if "wpa" in auth:
        return 1
    return -1


def _snapshot(networks: list[Any]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for network in networks or []:
        identity = _identity(network)
        if not identity:
            continue
        result[identity] = {
            "identity": identity,
            "channel": _text(_field(network, "channel")),
            "security": _security_level(
                _text(_field(network, "authentication")),
                _text(_field(network, "encryption")),
            ),
            "signal": _signal(_field(network, "signal")),
        }
    return dict(list(sorted(result.items()))[:MAX_ACCESS_POINTS])


def _empty_state() -> dict[str, Any]:
    """Return a complete state shape, including when no usable file exists."""
    return {
        "version": 1,
        "baseline": {},
        "events": [],
        "pending": {},
        "missing": {},
        "connection": None,
        "observations": 0,
    }


def _safe_nonnegative_int(value: Any, default: int = 0) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return default


def _valid_state(raw: Any) -> dict[str, Any]:
    # Always return the complete schema. Callers can safely inspect state even
    # after a missing, truncated, or older/corrupt history file.
    state = _empty_state()
    if not isinstance(raw, dict):
        return state

    baseline = raw.get("baseline")
    if isinstance(baseline, dict):
        for key, row in baseline.items():
            if (isinstance(key, str) and len(key) == 64 and isinstance(row, dict)
                    and all(k in row for k in _REQUIRED)):
                state["baseline"][key] = {k: row[k] for k in _REQUIRED}

    events = raw.get("events")
    if isinstance(events, list):
        state["events"] = [
            {
                "timestamp": str(row.get("timestamp", "")),
                "kind": str(row.get("kind", "event")),
                "title": str(row.get("title", "Event")),
                "detail": str(row.get("detail", "")),
            }
            for row in events[-MAX_EVENTS:]
            if isinstance(row, dict)
        ]

    for field in ("pending", "missing"):
        values = raw.get(field)
        if isinstance(values, dict):
            state[field] = {
                str(key): (bool(value) if field == "missing" and str(key).endswith(":reported")
                           else _safe_nonnegative_int(value))
                for key, value in values.items()
                if isinstance(key, str)
            }

    state["connection"] = raw.get("connection") if isinstance(raw.get("connection"), bool) else None
    state["observations"] = _safe_nonnegative_int(raw.get("observations", 0))
    return state

def load_state(path: str | Path | None = None) -> dict[str, Any]:
    target = Path(path) if path is not None else history_path()
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return _valid_state({})
    return _valid_state(payload)


def save_state(state: dict[str, Any], path: str | Path | None = None) -> None:
    target = Path(path) if path is not None else history_path()
    clean = _valid_state(state)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(clean, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


class EnvironmentDrift:
    """Compare passive WLAN observations with a user-approved local baseline."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path is not None else history_path()
        self.state = load_state(self.path)

    @property
    def has_baseline(self) -> bool:
        return bool(self.state["baseline"])

    def establish_baseline(self, networks: list[Any], connected: bool | None = None,
                           timestamp: str | None = None) -> dict[str, Any]:
        snapshot = _snapshot(networks)
        if not snapshot:
            raise ValueError("No visible access points with BSSID metadata were available.")
        self.state = {
            "version": 1, "baseline": snapshot, "events": [], "pending": {},
            "missing": {}, "connection": connected, "observations": 1,
        }
        self._event("baseline", "Wireless baseline established",
                    f"{len(snapshot)} access-point identities recorded; names and BSSIDs are not stored.",
                    timestamp)
        self._save()
        return self.state

    def _event(self, kind: str, title: str, detail: str, timestamp: str | None) -> None:
        self.state["events"].append({
            "timestamp": timestamp or datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "kind": kind, "title": title, "detail": detail,
        })
        self.state["events"] = self.state["events"][-MAX_EVENTS:]

    def observe(self, networks: list[Any], connected: bool | None = None,
                timestamp: str | None = None) -> list[dict[str, str]]:
        if not self.has_baseline:
            raise ValueError("Establish a baseline before monitoring.")
        current = _snapshot(networks)
        baseline = self.state["baseline"]
        pending = self.state["pending"]
        missing = self.state["missing"]
        before = len(self.state["events"])

        for identity, row in current.items():
            if identity not in baseline:
                pending[identity] = int(pending.get(identity, 0)) + 1
                if pending[identity] >= 3:
                    baseline[identity] = row
                    self._event("new_access_point", "New access point persisted",
                                "A previously unseen nearby access-point identity appeared in three consecutive scans. Verify whether it is an expected mesh node, extender, or neighbour.", timestamp)
                    pending.pop(identity, None)
            else:
                pending.pop(identity, None)
                previous = baseline[identity]
                if row["channel"] and previous["channel"] and row["channel"] != previous["channel"]:
                    key = identity + ":channel"
                    pending[key] = int(pending.get(key, 0)) + 1
                    if pending[key] >= 2:
                        self._event("channel_change", "Access-point channel changed",
                                    "A known access point reported a different channel in consecutive scans.", timestamp)
                        previous["channel"] = row["channel"]
                        pending.pop(key, None)
                else:
                    pending.pop(identity + ":channel", None)
                if row["security"] >= 0 and previous["security"] >= 0 and row["security"] < previous["security"]:
                    key = identity + ":security"
                    pending[key] = int(pending.get(key, 0)) + 1
                    if pending[key] >= 2:
                        self._event("security_downgrade", "Wireless security level decreased",
                                    "A known access point repeatedly advertised weaker authentication/encryption than its baseline. Confirm the router configuration.", timestamp)
                        previous["security"] = row["security"]
                        pending.pop(key, None)
                else:
                    pending.pop(identity + ":security", None)
                old_signal, new_signal = previous.get("signal"), row.get("signal")
                if old_signal is not None and new_signal is not None and abs(old_signal - new_signal) >= 25:
                    key = identity + ":signal"
                    pending[key] = int(pending.get(key, 0)) + 1
                    if pending[key] >= 3:
                        self._event("signal_drift", "Large signal-level shift persisted",
                                    "The same access-point identity showed a signal change of at least 25 percentage points across repeated scans. This can reflect movement, obstruction, interference, or radio changes.", timestamp)
                        previous["signal"] = new_signal
                        pending.pop(key, None)
                else:
                    pending.pop(identity + ":signal", None)

        for identity in baseline:
            if identity not in current:
                missing[identity] = int(missing.get(identity, 0)) + 1
                if missing[identity] >= 3 and not missing.get(identity + ":reported"):
                    self._event("access_point_missing", "Known access point no longer observed",
                                "A baseline access point was absent in three consecutive scans. It may be offline, out of range, renamed, or temporarily hidden.", timestamp)
                    missing[identity + ":reported"] = True
            else:
                missing.pop(identity, None)
                missing.pop(identity + ":reported", None)

        previous_connection = self.state.get("connection")
        if connected is not None and previous_connection is True and connected is False:
            self._event("connection_loss", "This PC lost its Wi-Fi connection",
                        "The local connection-loss observation is timestamped alongside nearby environment changes.", timestamp)
        elif connected is not None and previous_connection is False and connected is True:
            self._event("connection_restored", "This PC reconnected to Wi-Fi",
                        "The local reconnection observation is timestamped alongside nearby environment changes.", timestamp)
        if connected is not None:
            self.state["connection"] = bool(connected)

        self.state["observations"] += 1
        self._save()
        return self.state["events"][before:]

    def _save(self) -> None:
        save_state(self.state, self.path)

    def report_lines(self) -> list[str]:
        baseline = self.state["baseline"]
        events = self.state["events"]
        lines = [
            "Wi-Fi Environment Change Intelligence",
            f"Baseline access-point identities: {len(baseline)}",
            f"Observation scans: {self.state['observations']}",
            f"Recorded environment/connection events: {len(events)}",
            "Identity privacy: SSID and BSSID values are one-way hashed before local storage.",
            "",
            "Recent timeline:",
        ]
        for row in events[-25:]:
            lines.append(f"{row.get('timestamp', '')} · {row.get('title', 'Event')}")
            lines.append(str(row.get("detail", "")))
        if not events:
            lines.append("No environment changes have been confirmed.")
        lines.extend([
            "",
            "Changes are indicators, not proof of an attack. Mesh nodes, extenders, channel optimization, movement, and router replacement can cause legitimate changes.",
            "Passive broadcast metadata only. No credentials, traffic inspection, device probing, or network configuration changes.",
        ])
        return lines
