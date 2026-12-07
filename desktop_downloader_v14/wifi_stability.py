"""In-memory Wi-Fi connection stability observations for the current PC."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import re


def _signal_percent(value: str) -> int | None:
    match = re.search(r"(\d{1,3})\s*%", str(value or ""))
    if not match:
        return None
    return min(100, int(match.group(1)))


@dataclass(frozen=True)
class WifiSample:
    timestamp: str
    connected: bool
    signal_percent: int | None


class WifiStabilityMonitor:
    """Keep a bounded, non-persistent sample window and meaningful change events."""

    def __init__(self, max_samples: int = 60) -> None:
        if max_samples < 2:
            raise ValueError("max_samples must be at least 2")
        self.max_samples = max_samples
        self.samples: list[WifiSample] = []
        self.events: list[str] = []

    @property
    def sample_count(self) -> int:
        return len(self.samples)

    def observe(self, overview, timestamp: datetime | None = None) -> WifiSample:
        connected = str(getattr(overview, "state", "")).casefold() == "connected"
        sample = WifiSample(
            timestamp=(timestamp or datetime.now()).astimezone().isoformat(timespec="seconds"),
            connected=connected,
            signal_percent=_signal_percent(getattr(overview, "signal", "")) if connected else None,
        )
        previous = self.samples[-1] if self.samples else None
        if previous is None:
            event = "Initial sample: connected." if connected else "Initial sample: disconnected."
            self.events.append(f"{sample.timestamp} — {event}")
        elif previous.connected != connected:
            event = "Connection restored." if connected else "Connection lost."
            self.events.append(f"{sample.timestamp} — {event}")
        elif connected and previous.signal_percent is not None and sample.signal_percent is not None:
            change = sample.signal_percent - previous.signal_percent
            if abs(change) >= 15:
                direction = "increased" if change > 0 else "decreased"
                self.events.append(
                    f"{sample.timestamp} — Signal {direction} by {abs(change)} percentage points."
                )
        self.samples.append(sample)
        if len(self.samples) > self.max_samples:
            del self.samples[:-self.max_samples]
        if len(self.events) > self.max_samples:
            del self.events[:-self.max_samples]
        return sample

    def report_lines(self) -> list[str]:
        if not self.samples:
            return [
                "No samples yet.",
                "Samples are collected every 15 seconds while monitoring is active.",
                "History is held in memory only and is cleared when this window closes.",
            ]
        latest = self.samples[-1]
        connected_count = sum(sample.connected for sample in self.samples)
        total = len(self.samples)
        availability = round(100 * connected_count / total)
        if latest.connected:
            signal = (
                f"{latest.signal_percent}%"
                if latest.signal_percent is not None else "Unknown"
            )
            current = f"Current state: Connected · signal {signal}."
        else:
            current = "Current state: Disconnected."
        lines = [
            current,
            f"Samples: {total} · connected samples: {connected_count} · observed availability: {availability}%.",
            "Availability is based only on samples taken while this window was running; it is not a continuous uptime guarantee.",
            "Recent events:",
        ]
        lines.extend(self.events[-10:] or ["No connection or major signal changes observed."])
        lines.append("History is held in memory only and is cleared when this window closes.")
        lines.append("This monitor reads this PC's Wi-Fi link only. It does not test internet speed or inspect network traffic.")
        return lines
