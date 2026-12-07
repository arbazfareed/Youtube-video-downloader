"""Bounded, opt-in Wi-Fi internet speed and latency measurements.

Uses Cloudflare's public speed-test endpoint. A run transfers at most about
4.5 MiB (4 MiB download plus 512 KiB upload). No credentials or browsing data
are accessed or stored.
"""
from __future__ import annotations

import re
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

DOWNLOAD_BYTES = 4 * 1024 * 1024
UPLOAD_BYTES = 512 * 1024
DOWNLOAD_URL = "https://speed.cloudflare.com/__down?bytes={size}"
UPLOAD_URL = "https://speed.cloudflare.com/__up"
_PING_TIME = re.compile(r"time[=<]\s*([0-9]+(?:\.[0-9]+)?)\s*ms", re.IGNORECASE)
_TTL = re.compile(r"\bTTL\s*=", re.IGNORECASE)


def parse_ping_samples(output: str) -> list[float]:
    """Extract reply times from Windows and common Unix ping output."""
    return [float(value) for value in _PING_TIME.findall(output or "")]


def summarize_ping(samples: list[float], attempted: int = 5) -> dict[str, object]:
    values = [max(0.0, float(value)) for value in samples]
    replies = len(values)
    jitter = (
        round(sum(abs(values[i] - values[i - 1]) for i in range(1, replies)) / (replies - 1), 1)
        if replies > 1 else None
    )
    return {
        "replies": replies,
        "attempted": max(0, int(attempted)),
        "average_ms": round(sum(values) / replies, 1) if replies else None,
        "min_ms": round(min(values), 1) if replies else None,
        "max_ms": round(max(values), 1) if replies else None,
        "jitter_ms": jitter,
        "packet_loss_percent": round(100 * (1 - replies / attempted), 1) if attempted > 0 else None,
    }


def transfer_mbps(byte_count: int, elapsed_seconds: float) -> float | None:
    if byte_count <= 0 or elapsed_seconds <= 0:
        return None
    return round((byte_count * 8) / elapsed_seconds / 1_000_000, 2)


def _download_sample() -> tuple[int, float]:
    request = Request(
        DOWNLOAD_URL.format(size=DOWNLOAD_BYTES),
        headers={"User-Agent": "SmartDownloader-WiFiMonitor/1.0", "Cache-Control": "no-cache"},
    )
    started = time.perf_counter()
    total = 0
    with urlopen(request, timeout=20) as response:
        while total < DOWNLOAD_BYTES:
            chunk = response.read(min(64 * 1024, DOWNLOAD_BYTES - total))
            if not chunk:
                break
            total += len(chunk)
    return total, time.perf_counter() - started


def _upload_sample() -> tuple[int, float]:
    payload = bytes(range(256)) * (UPLOAD_BYTES // 256)
    request = Request(
        UPLOAD_URL,
        data=payload,
        headers={
            "User-Agent": "SmartDownloader-WiFiMonitor/1.0",
            "Content-Type": "application/octet-stream",
        },
        method="POST",
    )
    started = time.perf_counter()
    with urlopen(request, timeout=20) as response:
        response.read(1024)
    return len(payload), time.perf_counter() - started


def _ping_sample() -> dict[str, object]:
    if sys.platform == "win32":
        args = ["ping", "-n", "5", "-w", "1200", "1.1.1.1"]
    else:
        args = ["ping", "-c", "5", "-W", "2", "1.1.1.1"]
    try:
        completed = subprocess.run(
            args, capture_output=True, text=True, timeout=12, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return summarize_ping(
            parse_ping_samples((completed.stdout or "") + "\n" + (completed.stderr or "")),
            attempted=5,
        )
    except (OSError, subprocess.SubprocessError) as error:
        result = summarize_ping([], attempted=5)
        result["error"] = str(error)
        return result


def run_speed_test(*, connected: bool) -> dict[str, object]:
    """Run a single capped test; callers must obtain user consent before calling."""
    result: dict[str, object] = {
        "connected": bool(connected),
        "download_mbps": None,
        "upload_mbps": None,
        "download_bytes": 0,
        "upload_bytes": 0,
        "ping": summarize_ping([], attempted=5),
        "download_error": "",
        "upload_error": "",
    }
    if not connected:
        result["status"] = "wifi_disconnected"
        return result

    result["ping"] = _ping_sample()
    try:
        count, elapsed = _download_sample()
        result["download_bytes"] = count
        result["download_mbps"] = transfer_mbps(count, elapsed)
        if count < DOWNLOAD_BYTES:
            result["download_error"] = "The speed-test server returned less data than requested."
    except (OSError, URLError, TimeoutError, ValueError) as error:
        result["download_error"] = str(error)

    try:
        count, elapsed = _upload_sample()
        result["upload_bytes"] = count
        result["upload_mbps"] = transfer_mbps(count, elapsed)
    except (OSError, URLError, TimeoutError, ValueError) as error:
        result["upload_error"] = str(error)

    if result["download_mbps"] is not None and result["upload_mbps"] is not None:
        result["status"] = "complete"
    elif result["download_mbps"] is not None or result["upload_mbps"] is not None:
        result["status"] = "partial"
    else:
        result["status"] = "failed"
    return result


def build_report(result: dict[str, object]) -> list[str]:
    lines = [
        "Wi-Fi Speed & Latency Monitor",
        "One bounded test against Cloudflare's public speed-test service. Results vary with server load, ISP routing, and other network activity.",
    ]
    if not result.get("connected"):
        return lines + ["This PC is not currently connected to Wi-Fi. Connect and try again."]
    for label, key, error_key in (
        ("Download speed", "download_mbps", "download_error"),
        ("Upload speed", "upload_mbps", "upload_error"),
    ):
        value = result.get(key)
        lines.append(f"{label}: {value} Mbps" if value is not None else f"{label}: unavailable")
        if result.get(error_key):
            lines.append(f"{label} detail: {result[error_key]}")
    ping = result.get("ping") or {}
    replies = int(ping.get("replies", 0))
    attempted = int(ping.get("attempted", 5))
    lines.append(f"Ping: {ping.get('average_ms')} ms average ({replies}/{attempted} replies)")
    lines.append(f"Latency range: {ping.get('min_ms')}–{ping.get('max_ms')} ms")
    lines.append(f"Jitter: {ping.get('jitter_ms')} ms average change between replies")
    lines.append(f"Packet loss: {ping.get('packet_loss_percent')}%")
    if ping.get("error"):
        lines.append(f"Ping detail: {ping['error']}")
    lines.append(
        f"Data transferred: {int(result.get('download_bytes') or 0) / (1024 * 1024):.2f} MiB downloaded; "
        f"{int(result.get('upload_bytes') or 0) / (1024 * 1024):.2f} MiB uploaded."
    )
    lines.append("These are internet measurements, not the Wi-Fi link rate shown by Windows.")
    lines.append("A single test is a snapshot, not a guaranteed ISP speed or a continuous connection-quality score.")
    lines.append("No passwords, browsing history, or network traffic were inspected or saved.")
    return lines
