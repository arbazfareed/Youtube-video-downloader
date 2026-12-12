"""Passive Wi-Fi channel-contention estimates correlated with local quality history.

This is an evidence-limited heuristic, not an RF airtime measurement. It stores
only per-channel counts and aggregate quality metrics; no SSID/BSSID, traffic,
credentials, or device identifiers are retained.
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from typing import Any

MAX_SAMPLES = 120
MAX_CHANNELS = 80


def history_path() -> Path:
    root = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    return root / "SmartDownloader" / "wifi_interference_history.json"


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    if value < 0 or value != value or value in (float("inf"), float("-inf")):
        return None
    return round(value, 2)


def _channel(value: Any) -> int | None:
    try:
        channel = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return channel if 1 <= channel <= 233 else None


def _signal(value: Any) -> int | None:
    text = str(value or "").strip().replace("%", "")
    try:
        return max(0, min(100, int(text)))
    except (TypeError, ValueError):
        return None


def summarize_environment(networks: list[Any], timestamp: str | None = None) -> dict[str, Any]:
    """Reduce visible AP metadata to anonymous per-channel counts and signal bins."""
    channels: dict[str, dict[str, int]] = {}
    seen = 0
    for network in networks or []:
        get = network.get if isinstance(network, dict) else lambda key, default=None: getattr(network, key, default)
        channel = _channel(get("channel", ""))
        if channel is None:
            continue
        signal = _signal(get("signal", ""))
        row = channels.setdefault(str(channel), {"count": 0, "strong": 0, "medium": 0})
        row["count"] += 1
        if signal is not None and signal >= 60:
            row["strong"] += 1
        elif signal is not None and signal >= 35:
            row["medium"] += 1
        seen += 1
    channels = dict(sorted(channels.items(), key=lambda item: int(item[0]))[:MAX_CHANNELS])
    return {
        "timestamp": timestamp or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "channels": channels,
        "access_point_count": min(seen, 500),
    }


def _valid_sample(row: Any) -> bool:
    if not isinstance(row, dict) or not isinstance(row.get("timestamp"), str):
        return False
    try:
        datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00"))
    except ValueError:
        return False
    channels = row.get("channels")
    if not isinstance(channels, dict) or len(channels) > MAX_CHANNELS:
        return False
    for channel, counts in channels.items():
        if _channel(channel) is None or not isinstance(counts, dict):
            return False
        for key in ("count", "strong", "medium"):
            value = counts.get(key)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > 500:
                return False
    count = row.get("access_point_count")
    return isinstance(count, int) and not isinstance(count, bool) and 0 <= count <= 500


def load_history(path: str | Path | None = None) -> list[dict[str, Any]]:
    target = Path(path) if path is not None else history_path()
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return []
    rows = payload.get("samples") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return []
    return [dict(row) for row in rows if _valid_sample(row)][-MAX_SAMPLES:]


def save_sample(sample: dict[str, Any], path: str | Path | None = None) -> list[dict[str, Any]]:
    if not _valid_sample(sample):
        return load_history(path)
    target = Path(path) if path is not None else history_path()
    samples = (load_history(target) + [sample])[-MAX_SAMPLES:]
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump({"version": 1, "samples": samples}, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
    return samples


def _overlap_weight(left: int, right: int) -> float:
    # 2.4 GHz channels substantially overlap within four channel numbers.
    if left <= 14 and right <= 14:
        distance = abs(left - right)
        return 1.0 if distance == 0 else (0.65 if distance <= 2 else (0.3 if distance <= 4 else 0.0))
    # For 5/6 GHz, use same-channel co-channel observations only; channel
    # numbering alone cannot reliably infer width or regulatory overlap.
    return 1.0 if left == right else 0.0


def assess_congestion(sample: dict[str, Any]) -> dict[str, Any]:
    """Estimate visible competing AP density; never claim actual airtime use."""
    if not _valid_sample(sample):
        return {"level": "unknown", "score": 0, "confidence": "none",
                "findings": ["No valid wireless environment sample is available."]}
    channels = {int(key): value for key, value in sample["channels"].items()}
    if not channels:
        return {"level": "unknown", "score": 0, "confidence": "none",
                "findings": ["No usable channel metadata was reported by the adapter."]}
    scores: dict[int, float] = {}
    for channel in channels:
        load = 0.0
        for other, counts in channels.items():
            load += _overlap_weight(channel, other) * (counts["count"] + 0.5 * counts["medium"] + 0.75 * counts["strong"])
        scores[channel] = load
    best = min(scores, key=scores.get)
    busiest = max(scores, key=scores.get)
    peak = scores[busiest]
    # A bounded heuristic scale; no measured airtime or throughput is implied.
    score = max(0, min(100, round(peak * 12)))
    level = "low" if score < 25 else ("moderate" if score < 55 else "high")
    confidence = "low" if sample["access_point_count"] < 3 else ("medium" if sample["access_point_count"] < 8 else "higher")
    findings = [
        f"{sample['access_point_count']} visible access-point observations were grouped into {len(channels)} channels.",
        f"Channel {busiest} has the highest estimated nearby overlap; channel {best} has the lowest among observed channels.",
        "This estimates nearby AP density only; it cannot measure airtime use, hidden clients, interference from non-Wi-Fi devices, or actual channel width.",
    ]
    return {"level": level, "score": score, "confidence": confidence,
            "busiest_channel": busiest, "least_busy_observed_channel": best,
            "channel_scores": scores, "findings": findings}


def correlate_quality(samples: list[dict[str, Any]], quality_records: list[dict[str, Any]],
                      window_minutes: int = 20) -> dict[str, Any]:
    """Correlate a scan with nearby-in-time quality samples, without causal claims."""
    valid = [row for row in samples if _valid_sample(row)]
    quality = [row for row in quality_records if isinstance(row, dict)]
    if not valid or not quality:
        return {"matched": 0, "finding": "No nearby-in-time speed/latency history is available."}
    def parse(value: str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except (ValueError, AttributeError):
            return None
    scan_times = [(parse(row["timestamp"]), row) for row in valid]
    quality_times = [(parse(row.get("timestamp", "")), row) for row in quality]
    matched = []
    for stamp, scan in scan_times:
        if stamp is None:
            continue
        nearby = [(abs((qstamp - stamp).total_seconds()), qrow) for qstamp, qrow in quality_times
                  if qstamp is not None and abs((qstamp - stamp).total_seconds()) <= window_minutes * 60]
        if nearby:
            matched.append((scan, min(nearby, key=lambda item: item[0])[1]))
    if not matched:
        return {"matched": 0, "finding": f"No speed/latency sample was within {window_minutes} minutes of a wireless scan."}
    poor = []
    for scan, row in matched:
        ping = _number(row.get("ping_average_ms"))
        loss = _number(row.get("packet_loss_percent"))
        if (ping is not None and ping >= 100) or (loss is not None and loss >= 5):
            poor.append(scan)
    congestion_scores = [assess_congestion(scan)["score"] for scan, _ in matched]
    if len(matched) < 3:
        finding = "Too few paired observations to assess whether congestion and poor quality recur together."
    elif len(poor) >= 2 and sum(congestion_scores) / len(congestion_scores) >= 35:
        finding = "Several paired samples show elevated nearby-channel overlap alongside poor latency or packet loss. This is a correlation, not proof of RF interference."
    else:
        finding = "The paired samples do not establish a repeated link between nearby-channel overlap and poor latency or packet loss."
    return {"matched": len(matched), "poor_quality_matches": len(poor),
            "mean_congestion_score": round(sum(congestion_scores) / len(congestion_scores), 1),
            "finding": finding}


def build_report(sample: dict[str, Any] | None, samples: list[dict[str, Any]],
                 quality_records: list[dict[str, Any]]) -> list[str]:
    lines = ["Wi-Fi Interference Pattern Intelligence",
             "Passive estimate only: nearby AP density is not measured RF airtime."]
    if sample is None:
        return lines + ["No environment sample has been collected yet."]
    assessment = assess_congestion(sample)
    lines += [f"Estimated nearby channel overlap: {assessment['level']} (heuristic score {assessment['score']}/100; confidence {assessment['confidence']})."]
    lines.extend(assessment["findings"])
    if assessment.get("busiest_channel") is not None:
        lines.append(f"Least-busy observed channel: {assessment['least_busy_observed_channel']} (not a recommendation to change router settings automatically).")
    correlation = correlate_quality(samples, quality_records)
    lines.append(f"Quality correlation: {correlation['finding']}")
    lines.append(f"Paired observations: {correlation['matched']}.")
    lines.append("For a useful trend, collect scans and run speed/latency tests at different times under comparable conditions.")
    return lines
