"""Correlate local WLAN disconnects with nearby Windows network events.

This is read-only diagnostics. Time proximity is evidence to investigate, not
proof that a DHCP, DNS, or driver event caused a disconnect.
"""
from __future__ import annotations

import platform
import re
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable

import wifi_disconnect_analyzer as wlan_analyzer


_SYSTEM_CHANNEL = "System"
_DNS_CHANNEL = "Microsoft-Windows-DNS-Client/Operational"
_MAX_EVENTS = 500
_CORRELATION_WINDOW = timedelta(minutes=3)


class WifiCorrelationUnavailable(RuntimeError):
    """Raised when the primary WLAN event history cannot be read."""


@dataclass(frozen=True)
class TimelineEvent:
    timestamp: str
    label: str
    source: str
    provider: str = ""
    ssid: str = ""
    reason_code: str = ""
    category: str = "other"
    event_id: int = 0


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _parse_timestamp(value: str) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed
    except (TypeError, ValueError):
        return None


def parse_infrastructure_events(xml_output: str, source: str) -> list[TimelineEvent]:
    """Extract only network infrastructure providers from a Windows event log."""
    if not xml_output or not xml_output.strip():
        return []
    cleaned = xml_output.lstrip("\ufeff")
    cleaned = re.sub(r"^\\s*<\\?xml[^?]*\\?>", "", cleaned, count=1, flags=re.IGNORECASE)
    try:
        root = ET.fromstring(cleaned)
    except ET.ParseError:
        try:
            root = ET.fromstring("<Events>" + cleaned + "</Events>")
        except ET.ParseError as error:
            raise ValueError("The Windows network event log returned malformed XML.") from error

    nodes = [root] if _local_name(root.tag) == "Event" else [
        node for node in root.iter() if _local_name(node.tag) == "Event"
    ]
    parsed: list[TimelineEvent] = []
    for node in nodes:
        system = next((child for child in node if _local_name(child.tag) == "System"), None)
        if system is None:
            continue
        provider = ""
        event_id = 0
        timestamp = ""
        for child in system:
            name = _local_name(child.tag)
            if name == "Provider":
                provider = child.attrib.get("Name", "")
            elif name == "EventID":
                try:
                    event_id = int((child.text or "").strip())
                except ValueError:
                    event_id = 0
            elif name == "TimeCreated":
                timestamp = child.attrib.get("SystemTime", "")

        normalized = provider.casefold()
        if not any(token in normalized for token in (
            "dhcp", "dns-client", "ndis", "tcpip", "netwtw", "netwlan", "wlan"
        )):
            continue

        category = (
            "dhcp" if "dhcp" in normalized else
            "dns" if "dns-client" in normalized else
            "adapter" if any(token in normalized for token in ("ndis", "netwtw", "netwlan")) else
            "network"
        )
        parsed.append(TimelineEvent(
            timestamp=timestamp,
            label=f"{provider or source} event {event_id}",
            source=source,
            provider=provider,
            category=category,
            event_id=event_id,
        ))
    return parsed


def correlate_events(wlan_events: Iterable[object],
                     infrastructure_events: Iterable[TimelineEvent]) -> dict[str, object]:
    """Build a chronological timeline and cautious time-window correlations."""
    wlan_rows = [
        TimelineEvent(
            timestamp=event.timestamp,
            label=event.label,
            source="WLAN",
            provider="Microsoft-Windows-WLAN-AutoConfig",
            ssid=getattr(event, "ssid", ""),
            reason_code=getattr(event, "reason_code", ""),
            category=getattr(event, "category", "other"),
            event_id=getattr(event, "event_id", 0),
        )
        for event in wlan_events
    ]
    infra_rows = list(infrastructure_events)
    triggers = [
        event for event in wlan_rows
        if event.category in {"failure", "disconnect"}
    ]

    correlated: list[TimelineEvent] = []
    matched_categories: set[str] = set()
    for infra in infra_rows:
        infra_time = _parse_timestamp(infra.timestamp)
        if infra_time is None:
            continue
        for trigger in triggers:
            trigger_time = _parse_timestamp(trigger.timestamp)
            if trigger_time is None:
                continue
            if abs(infra_time - trigger_time) <= _CORRELATION_WINDOW:
                correlated.append(infra)
                matched_categories.add(infra.category)
                break

    hints: list[str] = []
    if "dhcp" in matched_categories:
        hints.append(
            "A DHCP event occurred within three minutes of a WLAN failure or disconnect. "
            "This may indicate an address/lease problem; check the event details and router DHCP log."
        )
    if "dns" in matched_categories:
        hints.append(
            "A DNS Client event occurred near a WLAN failure or disconnect. "
            "This may explain name-resolution symptoms, but does not by itself explain a radio disconnect."
        )
    if "adapter" in matched_categories:
        hints.append(
            "A network-adapter or NDIS event occurred near a WLAN failure or disconnect. "
            "Check the adapter driver and Windows System event details."
        )
    if "network" in matched_categories:
        hints.append(
            "A TCP/IP networking event occurred near a WLAN failure or disconnect. "
            "Review its event details before changing network settings."
        )
    if not hints:
        hints.append(
            "No DHCP, DNS, adapter, or TCP/IP event was found within three minutes of a WLAN failure. "
            "The available logs may be incomplete; this is not proof that those components are healthy."
        )

    timeline = sorted(wlan_rows + infra_rows, key=lambda event: event.timestamp, reverse=True)
    return {
        "total": len(timeline),
        "failures": sum(event.category == "failure" for event in wlan_rows),
        "disconnects": sum(event.category == "disconnect" for event in wlan_rows),
        "successes": sum(event.category == "success" for event in wlan_rows),
        "events": timeline[:_MAX_EVENTS],
        "correlated_events": correlated,
        "correlation_window_seconds": int(_CORRELATION_WINDOW.total_seconds()),
        "hints": hints,
    }


def _read_channel(channel: str, days: int, limit: int) -> tuple[list[TimelineEvent], str]:
    milliseconds = days * 24 * 60 * 60 * 1000
    query = f"*[System[TimeCreated[timediff(@SystemTime) <= {milliseconds}]]]"
    try:
        result = subprocess.run(
            ["wevtutil.exe", "qe", channel, "/q:" + query, "/f:xml", "/c:" + str(limit)],
            capture_output=True, text=True, timeout=25,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as error:
        return [], f"{channel}: {error}"
    if result.returncode:
        detail = (result.stderr or result.stdout or "Windows could not read this event log.").strip()
        return [], f"{channel}: {detail}"
    try:
        return parse_infrastructure_events(result.stdout, channel), ""
    except ValueError as error:
        return [], f"{channel}: {error}"


def read_diagnostic_timeline(days: int = 7, limit: int = 250) -> dict[str, object]:
    """Read WLAN plus System/DNS event logs without changing any network setting."""
    if platform.system() != "Windows":
        raise WifiCorrelationUnavailable("Wi-Fi event correlation is available on Windows only.")
    if not isinstance(days, int) or not 1 <= days <= 30:
        raise ValueError("Choose a history range from 1 to 30 days.")
    if not isinstance(limit, int) or not 1 <= limit <= _MAX_EVENTS:
        raise ValueError(f"Event limit must be between 1 and {_MAX_EVENTS}.")

    try:
        wlan_report = wlan_analyzer.read_recent_events(days, limit)
    except Exception as error:
        raise WifiCorrelationUnavailable(str(error)) from error

    infrastructure: list[TimelineEvent] = []
    warnings: list[str] = []
    for channel in (_SYSTEM_CHANNEL, _DNS_CHANNEL):
        rows, warning = _read_channel(channel, days, limit)
        infrastructure.extend(rows)
        if warning:
            warnings.append(warning)

    report = correlate_events(wlan_report.get("events", []), infrastructure)
    report["days"] = days
    report["warnings"] = warnings
    report["sources"] = ["WLAN-AutoConfig", _SYSTEM_CHANNEL, _DNS_CHANNEL]
    return report
