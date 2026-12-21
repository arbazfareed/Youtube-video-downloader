"""Read-only Wi-Fi diagnostics for Windows."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass


class DiagnosticError(RuntimeError):
    """Raised when Windows cannot provide Wi-Fi diagnostic data."""


@dataclass(frozen=True)
class WifiLink:
    state: str
    ssid: str | None
    authentication: str | None
    cipher: str | None
    signal_percent: int | None
    radio_type: str | None
    channel: int | None
    receive_rate_mbps: float | None
    transmit_rate_mbps: float | None


@dataclass(frozen=True)
class NearbyNetwork:
    ssid: str
    authentication: str | None
    signal_percent: int | None
    channel: int | None


@dataclass(frozen=True)
class WifiReport:
    link: WifiLink
    security_rating: str
    health_score: int | None
    channel_counts: dict[int, int]
    same_channel_radios: int | None
    recommendations: list[str]


def _key_value_records(text: str, record_start: re.Pattern[str]) -> list[dict[str, str]]:
    records: list[dict[str, str]] = []
    current: dict[str, str] | None = None

    for line in text.splitlines():
        match = re.match(r"^\s*([^:]+?)\s*:\s*(.*?)\s*$", line)
        if match is None:
            continue
        key, value = match.groups()
        if record_start.fullmatch(key):
            if current is not None:
                records.append(current)
            current = {}
        if current is not None:
            normalized_key = re.sub(r"\s+\d+$", "", key.casefold())
            current[normalized_key] = value.strip()

    if current is not None:
        records.append(current)
    return records


def _integer(value: str | None) -> int | None:
    if value is None:
        return None
    match = re.search(r"\b(\d+)\b", value)
    return int(match.group(1)) if match else None


def _percent(value: str | None) -> int | None:
    if value is None:
        return None
    match = re.search(r"\b(\d{1,3})\s*%", value)
    if match is None:
        return None
    percent = int(match.group(1))
    return percent if 0 <= percent <= 100 else None


def _rate(value: str | None) -> float | None:
    if value is None:
        return None
    match = re.search(r"\b(\d+(?:\.\d+)?)", value)
    return float(match.group(1)) if match else None


def parse_interface_output(text: str) -> WifiLink:
    records = _key_value_records(text, re.compile(r"name", re.I))
    if not records:
        raise DiagnosticError(
            "Windows returned no wireless interface details. Check that a Wi-Fi adapter is enabled."
        )
    record = next(
        (item for item in records if item.get("state", "").casefold() == "connected"),
        records[0],
    )
    return WifiLink(
        state=record.get("state", "unknown"),
        ssid=record.get("ssid") or None,
        authentication=record.get("authentication") or None,
        cipher=record.get("cipher") or None,
        signal_percent=_percent(record.get("signal")),
        radio_type=record.get("radio type") or None,
        channel=_integer(record.get("channel")),
        receive_rate_mbps=_rate(record.get("receive rate (mbps)")),
        transmit_rate_mbps=_rate(record.get("transmit rate (mbps)")),
    )


def parse_networks_output(text: str) -> list[NearbyNetwork]:
    records = _key_value_records(text, re.compile(r"(?:ssid|bssid)\s+\d+", re.I))
    networks: list[NearbyNetwork] = []
    current_ssid = ""
    current_authentication: str | None = None
    for record in records:
        if "ssid" in record:
            current_ssid = record["ssid"].strip()
            current_authentication = record.get("authentication") or None
            if "signal" not in record and "channel" not in record:
                continue
        ssid = current_ssid
        if not ssid:
            continue
        networks.append(
            NearbyNetwork(
                ssid=ssid,
                authentication=record.get("authentication") or current_authentication,
                signal_percent=_percent(record.get("signal")),
                channel=_integer(record.get("channel")),
            )
        )
    return networks


def _security_rating(authentication: str | None) -> str:
    value = (authentication or "").casefold()
    if "wpa3" in value:
        return "strong"
    if "wpa2" in value:
        return "good"
    if "wep" in value or "open" in value or value in {"", "none"}:
        return "insecure or unknown"
    if "wpa" in value:
        return "legacy"
    return "unknown"


def _health_score(link: WifiLink, security_rating: str) -> int | None:
    if link.state.casefold() != "connected" or link.signal_percent is None:
        return None
    signal_points = round(link.signal_percent * 0.7)
    security_points = {
        "strong": 30,
        "good": 25,
        "legacy": 10,
        "insecure or unknown": 0,
        "unknown": 10,
    }[security_rating]
    return min(100, signal_points + security_points)


def _recommendations(
    link: WifiLink, security_rating: str, same_channel_radios: int | None,
) -> list[str]:
    advice: list[str] = []
    if link.state.casefold() != "connected":
        advice.append("No Wi-Fi connection is active. Connect through Windows Wi-Fi settings.")
        return advice

    if link.signal_percent is not None and link.signal_percent < 40:
        advice.append("Signal is weak; move closer to your router or reduce obstructions.")
    elif link.signal_percent is not None and link.signal_percent < 65:
        advice.append("Signal is moderate; router placement may improve reliability.")

    if security_rating == "insecure or unknown":
        advice.append("Check your router settings and use WPA2-AES or WPA3 with a strong passphrase.")
    elif security_rating == "legacy":
        advice.append("WPA is legacy; update your router to WPA2-AES or WPA3 if supported.")

    if same_channel_radios is not None and same_channel_radios >= 5:
        advice.append(
            "Several nearby radios use this channel; consider your router's automatic channel selection."
        )
    if not advice:
        advice.append("No obvious local Wi-Fi issue was detected. This score does not measure internet speed.")
    return advice


def build_report(link: WifiLink, nearby: list[NearbyNetwork]) -> WifiReport:
    channel_counts: dict[int, int] = {}
    for network in nearby:
        if network.channel is not None:
            channel_counts[network.channel] = channel_counts.get(network.channel, 0) + 1
    same_channel_radios = (
        channel_counts.get(link.channel, 0) if link.channel is not None else None
    )
    security_rating = _security_rating(link.authentication)
    return WifiReport(
        link=link,
        security_rating=security_rating,
        health_score=_health_score(link, security_rating),
        channel_counts=dict(sorted(channel_counts.items())),
        same_channel_radios=same_channel_radios,
        recommendations=_recommendations(link, security_rating, same_channel_radios),
    )


def _run_netsh(arguments: list[str]) -> str:
    try:
        result = subprocess.run(
            ["netsh", "wlan", *arguments],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
    except FileNotFoundError as error:
        raise DiagnosticError("The Windows netsh utility could not be found.") from error
    except subprocess.TimeoutExpired as error:
        raise DiagnosticError("Windows Wi-Fi diagnostics timed out.") from error
    if result.returncode != 0:
        native_message = result.stderr.strip() or result.stdout.strip()
        if "location permission" in native_message.casefold():
            message = (
                "Windows denied WLAN status access. Enable Location services in "
                "Settings > Privacy & security > Location, then retry. If Windows "
                "still reports an elevation requirement, use an elevated terminal "
                "only on a device you administer."
            )
        else:
            message = native_message or "Windows could not read Wi-Fi status."
        raise DiagnosticError(message)
    return result.stdout


def collect_report(scan_nearby: bool = True) -> WifiReport:
    if os.name != "nt":
        raise DiagnosticError("This standalone utility currently supports Windows only.")
    link = parse_interface_output(_run_netsh(["show", "interfaces"]))
    nearby = (
        parse_networks_output(_run_netsh(["show", "networks", "mode=bssid"]))
        if scan_nearby
        else []
    )
    return build_report(link, nearby)


def _text_report(report: WifiReport) -> str:
    link = report.link
    signal = (
        f"{link.signal_percent}%"
        if link.signal_percent is not None
        else "unknown"
    )
    lines = [
        "Wi-Fi diagnostics (local, read-only)",
        f"Status: {link.state}",
        f"Network: {link.ssid or 'not connected'}",
        f"Signal: {signal}",
        f"Security: {link.authentication or 'unknown'} ({report.security_rating})",
        f"Cipher: {link.cipher or 'unknown'}",
        f"Radio/channel: {link.radio_type or 'unknown'} / {link.channel or 'unknown'}",
        f"Link rates (receive/transmit): {link.receive_rate_mbps or 'unknown'} / "
        f"{link.transmit_rate_mbps or 'unknown'} Mbps",
        f"Local link/security indicator: "
        f"{report.health_score if report.health_score is not None else 'not available'} / 100",
        f"Nearby radios by channel: {report.channel_counts or 'not available'}",
        "Recommendations:",
        *(f"- {item}" for item in report.recommendations),
        "",
        "This tool does not retrieve, test, or reveal Wi-Fi passwords.",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only diagnostics for your Windows Wi-Fi link.")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument("--no-scan", action="store_true", help="skip the nearby-network scan")
    args = parser.parse_args(argv)

    try:
        report = collect_report(scan_nearby=not args.no_scan)
    except DiagnosticError as error:
        print(f"Wi-Fi diagnostics failed: {error}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(asdict(report), indent=2))
    else:
        print(_text_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
