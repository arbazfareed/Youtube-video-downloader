"""Read-only Windows WLAN event-log analysis for recent disconnects.

The analyzer reads only the local WLAN-AutoConfig Operational log. It never
changes adapter, router, profile, or connection settings and never reads keys.
"""
from __future__ import annotations

import platform
import subprocess
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from typing import Iterable


_LOG_NAME = "Microsoft-Windows-WLAN-AutoConfig/Operational"
_MAX_EVENTS = 500
_EVENT_LABELS = {
    8000: ("Connection attempt started", "info"),
    8001: ("Connected successfully", "success"),
    8002: ("Connection attempt failed", "failure"),
    8003: ("Disconnected from network", "disconnect"),
    11000: ("Wireless association started", "info"),
    11001: ("Wireless association succeeded", "success"),
    11002: ("Wireless association failed", "failure"),
    11004: ("Wireless security negotiation started", "info"),
    11005: ("Wireless security negotiation succeeded", "success"),
    11006: ("Wireless security negotiation failed", "failure"),
    12011: ("Wireless connection attempt failed", "failure"),
    12012: ("Wireless connection attempt failed", "failure"),
}


class WifiEventLogUnavailable(RuntimeError):
    """Raised when the local WLAN event log cannot be read."""


@dataclass(frozen=True)
class WifiEvent:
    event_id: int
    timestamp: str
    label: str
    category: str
    ssid: str = ""
    reason_code: str = ""
    interface: str = ""


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _event_nodes(xml_output: str) -> list[ET.Element]:
    if not isinstance(xml_output, str) or not xml_output.strip():
        return []
    # wevtutil emits adjacent Event elements rather than one document root.
    cleaned = xml_output.lstrip("\ufeff")
    cleaned = cleaned.replace("<?xml version='1.0' encoding='utf-8'?>", "")
    cleaned = cleaned.replace('<?xml version="1.0" encoding="utf-8"?>', "")
    try:
        root = ET.fromstring("<Events>" + cleaned + "</Events>")
    except ET.ParseError as error:
        raise ValueError("The WLAN event log returned malformed XML.") from error
    return [node for node in root if _local_name(node.tag) == "Event"]


def parse_event_log(xml_output: str) -> list[WifiEvent]:
    """Parse wevtutil's XML output, tolerating unknown event IDs."""
    parsed: list[WifiEvent] = []
    for event in _event_nodes(xml_output):
        system = next((node for node in event if _local_name(node.tag) == "System"), None)
        if system is None:
            continue
        event_id = None
        timestamp = ""
        for child in system:
            name = _local_name(child.tag)
            if name == "EventID":
                try:
                    event_id = int((child.text or "").strip())
                except ValueError:
                    event_id = None
            elif name == "TimeCreated":
                timestamp = child.attrib.get("SystemTime", "")
        if event_id is None:
            continue
        label, category = _EVENT_LABELS.get(event_id, (f"WLAN event {event_id}", "other"))
        fields: dict[str, str] = {}
        for container in event:
            if _local_name(container.tag) not in {"EventData", "UserData"}:
                continue
            for item in container.iter():
                key = item.attrib.get("Name") or item.attrib.get("name")
                if key and item.text:
                    fields.setdefault(key.casefold(), item.text.strip())
        parsed.append(WifiEvent(
            event_id=event_id,
            timestamp=timestamp,
            label=label,
            category=category,
            ssid=fields.get("ssid", fields.get("networkname", "")),
            reason_code=fields.get("reasoncode", fields.get("reason", "")),
            interface=fields.get("interfacename", fields.get("interface", "")),
        ))
    return parsed


def analyze_events(events: Iterable[WifiEvent]) -> dict[str, object]:
    """Summarize evidence and produce cautious, evidence-based next checks."""
    ordered = sorted(list(events), key=lambda item: item.timestamp, reverse=True)
    counts = Counter(event.category for event in ordered)
    failures = [event for event in ordered if event.category == "failure"]
    disconnects = [event for event in ordered if event.category == "disconnect"]
    successes = [event for event in ordered if event.category == "success"]
    hints: list[str] = []
    failure_ids = {event.event_id for event in failures}

    if 11006 in failure_ids:
        hints.append(
            "Security negotiation failures were logged. Verify the saved profile's "
            "security mode matches the router (for example WPA2/WPA3) and re-enter "
            "the password only if you know it has changed."
        )
    if 11002 in failure_ids:
        hints.append(
            "Association failures were logged. Check access-point availability, "
            "signal quality, channel congestion, and whether the router is accepting clients."
        )
    if 8002 in failure_ids or 12011 in failure_ids:
        hints.append(
            "Connection attempts failed. Compare the event timestamps with router "
            "restarts, password changes, and adapter-driver updates."
        )
    if disconnects:
        hints.append(
            "Disconnect events were recorded. Check signal strength, distance, "
            "interference, power-saving settings, and router logs at the same times."
        )
    if not hints:
        hints.append(
            "No recognized connection-failure pattern was found in the available log. "
            "This does not prove the connection was stable; Windows may have limited or "
            "disabled event history."
        )
    if successes and failures:
        hints.append(
            "Both successful and failed connection events exist, so compare their "
            "timestamps and reason codes rather than assuming a single cause."
        )

    return {
        "total": len(ordered),
        "failures": len(failures),
        "disconnects": len(disconnects),
        "successes": len(successes),
        "other": counts.get("other", 0) + counts.get("info", 0),
        "hints": hints,
        "events": ordered[:_MAX_EVENTS],
    }


def read_recent_events(days: int = 7, limit: int = 250) -> dict[str, object]:
    """Read recent local WLAN events with wevtutil; no system settings are changed."""
    if platform.system() != "Windows":
        raise WifiEventLogUnavailable("WLAN event history is available on Windows only.")
    if not isinstance(days, int) or not 1 <= days <= 30:
        raise ValueError("Choose a history range from 1 to 30 days.")
    if not isinstance(limit, int) or not 1 <= limit <= _MAX_EVENTS:
        raise ValueError(f"Event limit must be between 1 and {_MAX_EVENTS}.")
    milliseconds = days * 24 * 60 * 60 * 1000
    query = f"*[System[TimeCreated[timediff(@SystemTime) <= {milliseconds}]]]"
    try:
        result = subprocess.run(
            ["wevtutil.exe", "qe", _LOG_NAME, "/q:" + query, "/f:xml", "/c:" + str(limit)],
            capture_output=True, text=True, timeout=25,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise WifiEventLogUnavailable(f"Could not read Windows WLAN event history: {error}") from error
    if result.returncode:
        detail = (result.stderr or result.stdout or "Windows could not read the WLAN event log.").strip()
        raise WifiEventLogUnavailable(detail)
    events = parse_event_log(result.stdout)
    report = analyze_events(events)
    report["days"] = days
    return report
