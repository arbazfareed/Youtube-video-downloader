"""Passive comparison of nearby Wi-Fi access points with user-trusted baselines.

This module never connects to networks, probes devices, reads credentials, or
claims that an unfamiliar BSSID proves an evil-twin attack.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

_BSSID_RE = re.compile(r"^(?:[0-9A-F]{2}[:-]){5}[0-9A-F]{2}$")


@dataclass(frozen=True)
class Finding:
    network: str
    bssid: str
    level: str
    summary: str
    detail: str


def normalize_bssid(value: str) -> str | None:
    candidate = (value or "").strip().upper().replace("-", ":")
    return candidate if _BSSID_RE.fullmatch(candidate) else None


def _value(network, name: str, default=""):
    return network.get(name, default) if isinstance(network, dict) else getattr(network, name, default)


def _security_level(authentication: str, encryption: str) -> int:
    auth, cipher = (authentication or "").casefold(), (encryption or "").casefold()
    if "open" in auth or cipher == "none" or "wep" in auth or "wep" in cipher:
        return 0
    if auth == "wpa" or "tkip" in cipher:
        return 1
    if "wpa2" in auth and ("aes" in cipher or "ccmp" in cipher):
        return 2
    if "wpa3" in auth:
        return 3
    return 1


def trusted_store_path() -> Path:
    root = os.environ.get("APPDATA")
    base = Path(root) if root else Path.home() / "AppData" / "Roaming"
    return base / "SmartDownloader" / "wifi_trusted_access_points.json"


def load_trusted_networks(path: Path | None = None) -> dict:
    target = path or trusted_store_path()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    clean = {}
    for ssid, record in raw.items():
        if not isinstance(ssid, str) or not isinstance(record, dict):
            continue
        bssids = sorted({item for value in record.get("bssids", [])
                         if (item := normalize_bssid(str(value)))})
        clean[ssid] = {
            "bssids": bssids,
            "authentication": str(record.get("authentication", "")),
            "encryption": str(record.get("encryption", "")),
        }
    return clean


def save_trusted_networks(networks: dict, path: Path | None = None) -> None:
    target = path or trusted_store_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(networks, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, target)
    finally:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass


def trust_network(network, path: Path | None = None) -> dict:
    name = str(_value(network, "name", "")).strip()
    if not name or name.casefold() == "<hidden network>":
        raise ValueError("A visible Wi-Fi network name is required.")
    bssids = sorted({item for value in (_value(network, "bssids", ()) or ())
                     if (item := normalize_bssid(str(value)))})
    if not bssids:
        raise ValueError("At least one valid access-point BSSID is required.")
    trusted = load_trusted_networks(path)
    previous = trusted.get(name, {})
    trusted[name] = {
        "bssids": sorted(set(previous.get("bssids", ())) | set(bssids)),
        "authentication": previous.get("authentication") or str(_value(network, "authentication", "")),
        "encryption": previous.get("encryption") or str(_value(network, "encryption", "")),
    }
    save_trusted_networks(trusted, path)
    return trusted


def analyze(observations: Iterable, trusted: dict) -> list[Finding]:
    findings: list[Finding] = []
    for network in observations:
        name = str(_value(network, "name", "")).strip()
        if not name or name.casefold() == "<hidden network>":
            continue
        record = trusted.get(name)
        if not record:
            valid_bssids = sorted({
                item for value in (_value(network, "bssids", ()) or ())
                if (item := normalize_bssid(str(value)))
            })
            identity = valid_bssids[0] if valid_bssids else ""
            if valid_bssids:
                detail = (
                    "This network has not been explicitly added to your trusted baseline. "
                    "Select it and use 'Trust selected network' only after verifying it "
                    "belongs to you. This is an unverified observation, not evidence of an attack."
                )
            else:
                detail = (
                    "No trusted baseline exists and Windows did not provide a usable BSSID. "
                    "A detailed access-point scan is required before this network can be trusted or compared."
                )
            findings.append(Finding(
                name, identity, "info", "Not yet in trusted baseline", detail
            ))
            continue
        known = {item for value in record.get("bssids", ())
                 if (item := normalize_bssid(str(value)))}
        current_auth = str(_value(network, "authentication", ""))
        current_cipher = str(_value(network, "encryption", ""))
        baseline_level = _security_level(str(record.get("authentication", "")), str(record.get("encryption", "")))
        current_level = _security_level(current_auth, current_cipher)
        valid_bssids = sorted({item for value in (_value(network, "bssids", ()) or ())
                               if (item := normalize_bssid(str(value)))})
        if not valid_bssids:
            findings.append(Finding(name, "", "review", "Access point identity unavailable",
                "Windows did not provide a valid BSSID; this network cannot be compared with the trusted baseline."))
            continue
        for bssid in valid_bssids:
            if bssid not in known:
                findings.append(Finding(name, bssid, "warning", "Unrecognized access point",
                    "This BSSID was not in your saved baseline. It may be a legitimate mesh node, extender, or router replacement; verify it with the network owner."))
            if current_level < baseline_level:
                level = "critical" if current_level == 0 else "warning"
                findings.append(Finding(name, bssid, level, "Wi-Fi security downgrade detected",
                    "The observed authentication/encryption is weaker than the trusted baseline. Confirm the router configuration before reconnecting."))
    return findings


def build_report(findings: Iterable[Finding]) -> list[str]:
    rows = list(findings)
    if not rows:
        return [
            "No changes were detected for networks with a saved trusted baseline.",
            "Networks without a baseline are not assessed as trusted or safe.",
        ]
    lines = []
    for item in rows:
        identity = f" ({item.bssid})" if item.bssid else ""
        lines.append(f"{item.level.upper()}: {item.network}{identity} — {item.summary}. {item.detail}")
    lines.extend([
        "An unfamiliar BSSID is not proof of an evil-twin attack; mesh systems and extenders commonly use multiple access points.",
        "This checks broadcast SSID/BSSID/security metadata only. It cannot authenticate an access point, inspect router ownership, or guarantee that a network is safe.",
        "Trusted baselines are stored locally on this computer. No Wi-Fi passwords are read or saved, and no network is contacted or joined.",
    ])
    return lines
