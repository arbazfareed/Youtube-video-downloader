"""Read-only Windows network-adapter byte counters and calculate short-term rates."""
from __future__ import annotations

import json
import math
import subprocess


def parse_adapter_counters(output: str) -> list[dict[str, int | str]]:
    """Parse PowerShell JSON from Get-NetAdapterStatistics."""
    if not output or not output.strip():
        return []
    payload = json.loads(output)
    if isinstance(payload, dict):
        payload = [payload]
    if not isinstance(payload, list):
        raise ValueError("Unexpected adapter statistics format.")
    adapters = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        name = str(item.get("Name") or item.get("InterfaceDescription") or "").strip()
        try:
            received = int(item.get("ReceivedBytes", 0))
            sent = int(item.get("SentBytes", 0))
        except (TypeError, ValueError, OverflowError):
            continue
        if not name or received < 0 or sent < 0:
            continue
        adapters.append({"name": name, "received_bytes": received, "sent_bytes": sent})
    return sorted(adapters, key=lambda item: str(item["name"]).casefold())


def read_adapter_counters() -> list[dict[str, int | str]]:
    """Read local adapter counters; no packets are captured or sent."""
    script = (
        "Get-NetAdapterStatistics | "
        "Select-Object Name,ReceivedBytes,SentBytes | ConvertTo-Json -Compress"
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, text=True, timeout=12, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "Could not read network adapter statistics.")
    return parse_adapter_counters(result.stdout)


def calculate_rates(previous: list[dict], current: list[dict], elapsed_seconds: float) -> dict[str, dict[str, float]]:
    """Return receive/send bytes per second; counter resets produce zero rates."""
    if not math.isfinite(elapsed_seconds) or elapsed_seconds <= 0:
        raise ValueError("elapsed_seconds must be a positive finite number")
    old = {str(row["name"]): row for row in previous}
    rates = {}
    for row in current:
        name = str(row["name"])
        before = old.get(name)
        if before is None:
            continue
        received = int(row["received_bytes"]) - int(before["received_bytes"])
        sent = int(row["sent_bytes"]) - int(before["sent_bytes"])
        rates[name] = {
            "receive_bps": max(0, received) / elapsed_seconds,
            "send_bps": max(0, sent) / elapsed_seconds,
        }
    return rates


def format_bytes(value: float | int) -> str:
    amount = max(0.0, float(value))
    units = ("B", "KiB", "MiB", "GiB", "TiB")
    for unit in units:
        if amount < 1024 or unit == units[-1]:
            return f"{amount:.1f} {unit}"
        amount /= 1024
    return f"{amount:.1f} TiB"


def build_report(adapters: list[dict], rates: dict[str, dict[str, float]] | None = None) -> list[str]:
    rates = rates or {}
    lines = ["Live Network Data Usage", f"Adapters found: {len(adapters)}"]
    if not adapters:
        lines.append("No network adapter counters were returned.")
    for row in adapters:
        name = str(row["name"])
        rate = rates.get(name, {})
        lines.append(
            f"{name}\nReceived total: {format_bytes(row['received_bytes'])} | "
            f"Sent total: {format_bytes(row['sent_bytes'])}\n"
            f"Receive rate: {format_bytes(rate.get('receive_bps', 0))}/s | "
            f"Send rate: {format_bytes(rate.get('send_bps', 0))}/s"
        )
    lines.extend([
        "Totals are Windows adapter counters since the adapter or system counter was reset; they are not ISP billing totals.",
        "Rates are short samples and may include background apps and other traffic on this computer.",
        "No packet contents, websites, passwords, or other devices are inspected. Nothing is stored by this monitor.",
    ])
    return lines
