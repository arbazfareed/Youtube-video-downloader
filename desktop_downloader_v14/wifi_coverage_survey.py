"""Manual, local Wi-Fi coverage survey using Windows-reported link signal.

Samples are labelled by a user-entered room/position. No GPS, credentials,
network traffic, or persistent storage is used.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import re
from statistics import mean, median


def parse_signal_percent(value: str) -> int | None:
    """Parse a Windows signal percentage; reject missing or out-of-range values."""
    match = re.search(r"(\\d{1,3})\\s*%", str(value or ""))
    if not match:
        return None
    result = int(match.group(1))
    return result if 0 <= result <= 100 else None


def signal_quality(value: float) -> str:
    if value >= 80:
        return "Excellent"
    if value >= 65:
        return "Good"
    if value >= 40:
        return "Fair"
    return "Weak"


@dataclass(frozen=True)
class CoverageSample:
    location: str
    ssid: str
    signal_percent: int
    timestamp: str


class WifiCoverageSurvey:
    """Bounded in-memory samples grouped by user-labelled locations."""

    def __init__(self, max_samples: int = 200) -> None:
        if max_samples < 1:
            raise ValueError("max_samples must be at least 1")
        self.max_samples = max_samples
        self.samples: list[CoverageSample] = []

    def add_sample(
        self, location: str, signal: str, ssid: str = "",
        timestamp: datetime | None = None,
    ) -> CoverageSample:
        label = str(location or "").strip()
        if not label:
            raise ValueError("Enter a room or location label before capturing a sample.")
        if len(label) > 60:
            raise ValueError("Location labels must be 60 characters or fewer.")
        percent = parse_signal_percent(signal)
        if percent is None:
            raise ValueError("Windows did not provide a valid Wi-Fi signal percentage.")
        sample = CoverageSample(
            location=label,
            ssid=str(ssid or "").strip(),
            signal_percent=percent,
            timestamp=(timestamp or datetime.now().astimezone()).astimezone().isoformat(timespec="seconds"),
        )
        self.samples.append(sample)
        if len(self.samples) > self.max_samples:
            del self.samples[:-self.max_samples]
        return sample

    def clear(self) -> None:
        self.samples.clear()

    def summaries(self) -> list[dict[str, object]]:
        grouped: dict[str, list[int]] = {}
        networks: dict[str, set[str]] = {}
        for sample in self.samples:
            key = sample.location.casefold()
            grouped.setdefault(key, []).append(sample.signal_percent)
            networks.setdefault(key, set()).add(sample.ssid)
        labels: dict[str, str] = {}
        for sample in self.samples:
            labels.setdefault(sample.location.casefold(), sample.location)
        result = []
        for key, values in grouped.items():
            average = round(mean(values), 1)
            result.append({
                "location": labels[key],
                "samples": len(values),
                "average": average,
                "median": round(median(values), 1),
                "minimum": min(values),
                "maximum": max(values),
                "quality": signal_quality(average),
                "networks": sorted(name for name in networks[key] if name),
            })
        return sorted(result, key=lambda row: str(row["location"]).casefold())

    def report_lines(self) -> list[str]:
        if not self.samples:
            return [
                "Wi-Fi Coverage Survey",
                "No locations measured yet. Enter a room or position and capture several samples.",
                "Samples are held in memory only and are cleared when this window closes.",
            ]
        lines = [
            "Wi-Fi Coverage Survey",
            f"Samples captured: {len(self.samples)} across {len(self.summaries())} labelled locations.",
            "Signal is the percentage reported by Windows, not a calibrated dBm measurement.",
            "Compare locations using the same PC, adapter, and connected Wi-Fi network where possible.",
            "",
            "Location results:",
        ]
        for row in self.summaries():
            network_text = ", ".join(row["networks"]) or "SSID not reported"
            lines.append(
                f'{row["location"]}: {row["quality"]} — average {row["average"]}% '
                f'(median {row["median"]}%, range {row["minimum"]}–{row["maximum"]}%, '
                f'{row["samples"]} samples; {network_text})'
            )
        weak = [row for row in self.summaries() if row["average"] < 40]
        fair = [row for row in self.summaries() if 40 <= row["average"] < 65]
        lines.append("")
        if weak:
            lines.append("Weak-coverage locations: " + ", ".join(str(row["location"]) for row in weak))
            lines.append("Try moving the router to a more central, open position or repositioning a mesh node.")
        elif fair:
            lines.append("Fair-coverage locations: " + ", ".join(str(row["location"]) for row in fair))
            lines.append("Compare these areas with nearby rooms and repeat measurements at different times.")
        else:
            lines.append("No weak-coverage locations were measured in this survey.")
        lines.extend([
            "A short manual survey is a snapshot, not a guarantee of future coverage or internet speed.",
            "No GPS, passwords, browsing data, or network traffic are accessed. Results are not saved to disk.",
        ])
        return lines
