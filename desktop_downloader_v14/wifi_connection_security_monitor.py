"""Monitor changes in this PC's currently connected Wi-Fi security session.

This is read-only: it inspects local Windows WLAN interface metadata and compares
it with a user-approved trusted access-point baseline. It never joins or probes
networks and never reads Wi-Fi credentials.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class WifiConnectionSnapshot:
    connected: bool
    ssid: str = ""
    bssid: str = ""
    authentication: str = ""
    cipher: str = ""


@dataclass(frozen=True)
class SecurityFinding:
    level: str
    title: str
    detail: str


def snapshot_from_overview(overview) -> WifiConnectionSnapshot:
    connected = str(getattr(overview, "state", "")).casefold() == "connected"
    return WifiConnectionSnapshot(
        connected=connected,
        ssid=str(getattr(overview, "connected_ssid", "") or "").strip() if connected else "",
        bssid=str(getattr(overview, "bssid", "") or "").strip().upper().replace("-", ":") if connected else "",
        authentication=str(getattr(overview, "authentication", "") or "").strip() if connected else "",
        cipher=str(getattr(overview, "cipher", "") or "").strip() if connected else "",
    )


def _security_level(authentication: str, cipher: str) -> int | None:
    auth = (authentication or "").casefold()
    encryption = (cipher or "").casefold()
    if not auth and not encryption:
        return None
    if "open" in auth or encryption == "none" or "wep" in auth or "wep" in encryption:
        return 0
    if auth == "wpa" or "tkip" in encryption:
        return 1
    if "wpa2" in auth and ("aes" in encryption or "ccmp" in encryption):
        return 2
    if "wpa3" in auth:
        return 3
    return None


def analyze_trusted_connection(snapshot: WifiConnectionSnapshot, trusted: dict) -> list[SecurityFinding]:
    if not snapshot.connected:
        return []
    if not snapshot.ssid:
        return [SecurityFinding("review", "Connected network name unavailable",
                                "Windows reports a connection but did not provide its network name.")]
    record = trusted.get(snapshot.ssid)
    if not isinstance(record, dict):
        return [SecurityFinding("info", "No trusted baseline for this network",
                                "This connection has not been approved as trusted on this computer. No safety verdict is being made.")]
    findings: list[SecurityFinding] = []
    known_bssids = {str(value).strip().upper().replace("-", ":")
                    for value in record.get("bssids", ()) if value}
    current_bssid = snapshot.bssid
    if not current_bssid:
        findings.append(SecurityFinding("review", "Access point identity unavailable",
            "Windows did not provide the connected BSSID, so it cannot be compared with the trusted baseline."))
    elif current_bssid not in known_bssids:
        findings.append(SecurityFinding("warning", "Unrecognized connected access point",
            "The connected BSSID is not in your approved baseline. Mesh nodes, extenders, or router replacement can be legitimate; verify it with the network owner."))
    baseline_level = _security_level(str(record.get("authentication", "")), str(record.get("encryption", "")))
    current_level = _security_level(snapshot.authentication, snapshot.cipher)
    if baseline_level is not None and current_level is not None and current_level < baseline_level:
        level = "critical" if current_level == 0 else "warning"
        findings.append(SecurityFinding(level, "Wi-Fi security downgrade detected",
            "The connected authentication/encryption is weaker than the approved baseline. Check the router settings with its owner before trusting this connection."))
    return findings


class WifiConnectionSecurityMonitor:
    """Keep a bounded event log and report only state transitions."""

    def __init__(self, max_events: int = 100) -> None:
        if max_events < 1:
            raise ValueError("max_events must be at least 1")
        self.max_events = max_events
        self.previous: WifiConnectionSnapshot | None = None
        self.events: list[SecurityFinding] = []
        self.latest: WifiConnectionSnapshot | None = None
        self.latest_findings: list[SecurityFinding] = []

    def _record(self, level: str, title: str, detail: str) -> None:
        finding = SecurityFinding(level, title, detail)
        self.events.append(finding)
        if len(self.events) > self.max_events:
            del self.events[:-self.max_events]

    def observe(self, snapshot: WifiConnectionSnapshot, trusted: dict | None = None) -> list[SecurityFinding]:
        trusted = trusted or {}
        previous = self.previous
        self.latest = snapshot
        self.latest_findings = analyze_trusted_connection(snapshot, trusted)

        if previous is None:
            if snapshot.connected:
                self._record("info", "Monitoring started",
                             f"Currently connected to {snapshot.ssid or 'an unnamed network'}.")
            else:
                self._record("info", "Currently disconnected",
                             "No active Wi-Fi connection was reported at the first check.")
        elif previous.connected and not snapshot.connected:
            self._record("warning", "Wi-Fi connection lost",
                         "This PC is no longer connected to the previously observed Wi-Fi network.")
        elif not previous.connected and snapshot.connected:
            self._record("info", "Wi-Fi connection restored",
                         f"This PC connected to {snapshot.ssid or 'an unnamed network'}.")
        elif previous.connected and snapshot.connected:
            if previous.ssid != snapshot.ssid:
                self._record("info", "Connected network changed",
                             f"The connection changed from {previous.ssid or 'unknown'} to {snapshot.ssid or 'unknown'}.")
            elif previous.bssid and snapshot.bssid and previous.bssid != snapshot.bssid:
                known = set()
                record = trusted.get(snapshot.ssid, {})
                if isinstance(record, dict):
                    known = {str(value).strip().upper().replace("-", ":")
                             for value in record.get("bssids", ()) if value}
                level = "info" if snapshot.bssid in known else "warning"
                self._record(level, "Connected access point changed",
                             f"The BSSID changed from {previous.bssid} to {snapshot.bssid}. A roaming or mesh transition can be normal; verify an unrecognized access point.")
            if (previous.authentication, previous.cipher) != (snapshot.authentication, snapshot.cipher):
                old_level = _security_level(previous.authentication, previous.cipher)
                new_level = _security_level(snapshot.authentication, snapshot.cipher)
                if old_level is not None and new_level is not None and new_level < old_level:
                    self._record("critical" if new_level == 0 else "warning",
                                 "Live Wi-Fi security downgrade",
                                 "The connected security mode became weaker since the previous check.")
                else:
                    self._record("info", "Wi-Fi security details changed",
                                 "The reported authentication or cipher changed. Review the current values and router configuration.")

        self.previous = snapshot
        return list(self.latest_findings)

    def report_lines(self) -> list[str]:
        snapshot = self.latest
        if snapshot is None:
            return ["No connection sample has been collected yet."]
        if snapshot.connected:
            lines = [
                f"Current network: {snapshot.ssid or 'Unknown'}",
                f"Connected BSSID: {snapshot.bssid or 'Unavailable'}",
                f"Security: {snapshot.authentication or 'Unknown'} / {snapshot.cipher or 'Unknown'}",
            ]
        else:
            lines = ["Current state: Disconnected."]
        lines.append("")
        lines.append("Trusted-baseline assessment:")
        lines.extend(f"{item.level.upper()}: {item.title}. {item.detail}"
                     for item in self.latest_findings)
        if not self.latest_findings:
            lines.append("No issue was identified from the available trusted-baseline metadata.")
        lines.extend(["", "Recent connection changes:"])
        lines.extend(f"{item.level.upper()}: {item.title}. {item.detail}"
                     for item in self.events[-12:] or [SecurityFinding("info", "No events", "No connection changes have been observed yet.")])
        lines.extend([
            "",
            "This monitors only the connected Wi-Fi metadata reported by this PC. It cannot authenticate a router or prove an attack.",
            "An unfamiliar BSSID may be a legitimate mesh node, extender, or router replacement. Confirm changes with the network owner.",
            "Sampling runs only while this window is open; event history is in memory and is cleared when the window closes.",
        ])
        return lines
