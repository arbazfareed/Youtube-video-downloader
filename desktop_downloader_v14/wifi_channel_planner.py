"""Advisory Wi-Fi channel planning from nearby broadcast metadata only."""
from __future__ import annotations

import re
from collections import Counter


CHANNELS_24_GHZ = (1, 6, 11)
CHANNELS_5_GHZ = (36, 40, 44, 48, 149, 153, 157, 161)


def _channel(value: object) -> int | None:
    match = re.search(r"\b(\d{1,3})\b", str(value or ""))
    if not match:
        return None
    number = int(match.group(1))
    return number if 1 <= number <= 196 else None


def _signal_weight(value: object) -> float:
    match = re.search(r"(\d{1,3})\s*%", str(value or ""))
    if not match:
        return 1.0
    return max(0.5, min(1.0, int(match.group(1)) / 100))


def _access_point_count(network) -> int:
    bssids = getattr(network, "bssids", ()) or ()
    return max(1, len(bssids))


def analyze_channels(networks) -> dict[str, object]:
    """Return counts and conservative recommendations for supported common bands."""
    counts_24: Counter[int] = Counter()
    counts_5: Counter[int] = Counter()
    scores_24 = {channel: 0.0 for channel in CHANNELS_24_GHZ}
    total_24 = total_5 = ignored = 0

    for network in networks:
        channel = _channel(getattr(network, "channel", ""))
        if channel is None:
            ignored += 1
            continue
        count = _access_point_count(network)
        weight = _signal_weight(getattr(network, "signal", ""))
        if 1 <= channel <= 14:
            counts_24[channel] += count
            total_24 += count
            for candidate in CHANNELS_24_GHZ:
                # A simple overlap penalty; not a measurement of airtime or interference.
                scores_24[candidate] += count * weight * max(0.0, 1.0 - abs(channel - candidate) / 5.0)
        elif 32 <= channel <= 177:
            counts_5[channel] += count
            total_5 += count
        else:
            ignored += 1

    best_24 = min(CHANNELS_24_GHZ, key=lambda ch: (scores_24[ch], ch)) if total_24 else None
    available_5 = [ch for ch in CHANNELS_5_GHZ if counts_5[ch] == 0]
    # Do not suggest a 5 GHz channel unless the scan actually observed 5 GHz APs.
    best_5 = (
        min(available_5) if available_5 else min(CHANNELS_5_GHZ, key=lambda ch: (counts_5[ch], ch))
    ) if total_5 else None
    return {
        "counts_24": dict(counts_24),
        "counts_5": dict(counts_5),
        "scores_24": scores_24,
        "total_24": total_24,
        "total_5": total_5,
        "ignored": ignored,
        "recommended_24": best_24,
        "recommended_5": best_5,
        "5ghz_channel_unused": bool(best_5 is not None and counts_5[best_5] == 0),
    }


def build_channel_plan(networks) -> list[str]:
    result = analyze_channels(networks)
    lines = [
        "Nearby Wi-Fi Channel Planner",
        "This is a snapshot of broadcast metadata. It cannot measure airtime, hidden networks, interference, router channel width, or real throughput.",
        "",
        "2.4 GHz band:",
    ]
    if result["total_24"]:
        counts = result["counts_24"]
        rendered = ", ".join(f"channel {ch}: {counts[ch]} AP(s)" for ch in sorted(counts))
        lines.append(f"Observed access points by channel: {rendered}.")
        scores = result["scores_24"]
        lines.append("Estimated overlap scores (lower is clearer in this scan): " + ", ".join(
            f"{ch}: {scores[ch]:.2f}" for ch in CHANNELS_24_GHZ
        ) + ".")
        lines.append(f"Suggested 2.4 GHz channel: {result['recommended_24']} (one of 1, 6, or 11).")
    else:
        lines.append("No 2.4 GHz access points were identified in this scan; rescan near your router.")
    lines.extend(["", "5 GHz band:"])
    if result["total_5"]:
        counts = result["counts_5"]
        rendered = ", ".join(f"channel {ch}: {counts[ch]} AP(s)" for ch in sorted(counts))
        lines.append(f"Observed access points by channel: {rendered}.")
        recommendation = result["recommended_5"]
        if result["5ghz_channel_unused"]:
            lines.append(f"Suggested 5 GHz channel to consider: {recommendation} (not observed in this scan).")
        else:
            lines.append(f"Suggested 5 GHz channel to compare: {recommendation} (fewest observed access points among the common channels checked).")
    else:
        lines.append("No common 5 GHz channels were identified in this scan.")
    if result["ignored"]:
        lines.append(f"Networks with unknown or out-of-scope channels: {result['ignored']}.")
    lines.extend([
        "",
        "Before changing anything, check the router's supported channels and local regulations. DFS channels, channel width, neighboring buildings, and client compatibility can change the best choice.",
        "This tool only recommends settings. It does not log in to or modify your router.",
    ])
    return lines
