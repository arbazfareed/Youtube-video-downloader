"""Observe Wi-Fi access-point roaming and link changes on this PC.

Only metadata returned by Windows for the active connection is sampled.
Samples are bounded, in-memory only, and never include credentials or traffic.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class RoamingSample:
    timestamp: str
    connected: bool
    ssid: str
    bssid: str
    channel: str
    radio_type: str
    signal_percent: str


class WifiRoamingMonitor:
    def __init__(self, max_samples: int = 120) -> None:
        if max_samples < 2:
            raise ValueError("max_samples must be at least 2")
        self.max_samples = max_samples
        self.samples: list[RoamingSample] = []
        self.events: list[str] = []
        self.roam_count = 0
        self.network_switch_count = 0

    @staticmethod
    def _value(value) -> str:
        return str(value or "").strip()

    @staticmethod
    def _short_bssid(value: str) -> str:
        parts = value.split(":")
        if len(parts) == 6:
            return "…:" + ":".join(parts[-2:])
        return value or "unknown"

    def observe(self, overview, timestamp: datetime | None = None) -> RoamingSample:
        connected = self._value(getattr(overview, "state", "")).casefold() == "connected"
        sample = RoamingSample(
            timestamp=(timestamp or datetime.now().astimezone()).astimezone().isoformat(timespec="seconds"),
            connected=connected,
            ssid=self._value(getattr(overview, "connected_ssid", "")) if connected else "",
            bssid=self._value(getattr(overview, "bssid", "")).casefold() if connected else "",
            channel=self._value(getattr(overview, "channel", "")) if connected else "",
            radio_type=self._value(getattr(overview, "radio_type", "")) if connected else "",
            signal_percent=self._value(getattr(overview, "signal", "")) if connected else "",
        )
        previous = self.samples[-1] if self.samples else None
        event = None
        if previous is None:
            event = "Initial connection observed." if connected else "Initial state: disconnected."
        elif previous.connected and not connected:
            event = "Connection lost."
        elif not previous.connected and connected:
            event = f"Connection restored to {sample.ssid or 'an unknown network'}."
        elif connected:
            if previous.ssid.casefold() != sample.ssid.casefold():
                self.network_switch_count += 1
                event = f"Network changed from {previous.ssid or 'unknown'} to {sample.ssid or 'unknown'}."
            elif previous.bssid and sample.bssid and previous.bssid != sample.bssid:
                self.roam_count += 1
                event = (
                    f"Roamed within {sample.ssid or 'the same network'}: "
                    f"{self._short_bssid(previous.bssid)} → {self._short_bssid(sample.bssid)}."
                )
            elif previous.channel and sample.channel and previous.channel != sample.channel:
                event = f"Channel changed from {previous.channel} to {sample.channel}."
            elif previous.radio_type and sample.radio_type and previous.radio_type != sample.radio_type:
                event = f"Radio type changed from {previous.radio_type} to {sample.radio_type}."
        if event:
            self.events.append(f"{sample.timestamp} — {event}")
        self.samples.append(sample)
        if len(self.samples) > self.max_samples:
            del self.samples[:-self.max_samples]
        if len(self.events) > self.max_samples:
            del self.events[:-self.max_samples]
        return sample

    def report_lines(self) -> list[str]:
        if not self.samples:
            return [
                "Wi-Fi Roaming Monitor",
                "No samples yet. Start monitoring to observe access-point changes.",
                "Samples are held in memory only and cleared when this window closes.",
            ]
        latest = self.samples[-1]
        if latest.connected:
            current = (
                f"Connected to {latest.ssid or 'unknown network'} · "
                f"access point {self._short_bssid(latest.bssid) if latest.bssid else 'not reported'} · "
                f"channel {latest.channel or 'unknown'} · "
                f"{latest.radio_type or 'radio type unknown'} · "
                f"signal {latest.signal_percent or 'unknown'}."
            )
        else:
            current = "Currently disconnected."
        lines = [
            "Wi-Fi Roaming Monitor",
            current,
            f"Samples: {len(self.samples)} · same-network roaming events: {self.roam_count} · network switches: {self.network_switch_count}.",
            "A BSSID change on the same SSID is counted as a roaming event; Windows may not expose every transition.",
            "Recent link events:",
        ]
        lines.extend(self.events[-15:] or ["No changes observed yet."])
        lines.extend([
            "This observes the active Wi-Fi link only; it does not test internet quality or inspect traffic.",
            "History is in memory only. No passwords or traffic contents are accessed or saved.",
        ])
        return lines
