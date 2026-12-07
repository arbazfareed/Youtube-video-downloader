"""Read-only Wi-Fi internet reachability checks; no traffic capture or speed test."""
from __future__ import annotations

import re
import subprocess
import sys


_LATENCY = re.compile(r"time[=<]\s*([0-9]+(?:\.[0-9]+)?)\s*ms", re.IGNORECASE)
_TTL = re.compile(r"\bTTL\s*=", re.IGNORECASE)


def parse_ping_output(output: str) -> dict[str, object]:
    """Parse successful ICMP replies without relying on localized summary text."""
    replies = len(_TTL.findall(output or ""))
    latencies = [float(value) for value in _LATENCY.findall(output or "")]
    return {
        "replies": replies,
        "average_ms": round(sum(latencies) / len(latencies), 1) if latencies else None,
    }


def classify_health(*, connected: bool, dns_ok: bool, ping_replies: int) -> str:
    if not connected:
        return "wifi_disconnected"
    if dns_ok and ping_replies:
        return "online"
    if not dns_ok and not ping_replies:
        return "internet_or_dns_unavailable"
    if not dns_ok:
        return "dns_problem_or_blocked"
    return "icmp_blocked_or_route_issue"


def run_checks(*, connected: bool) -> dict[str, object]:
    """Run bounded DNS and ICMP checks against public infrastructure.

    ICMP can be filtered by networks, so a failed ping alone is never treated
    as proof that internet access is down.
    """
    result: dict[str, object] = {
        "connected": connected,
        "dns_ok": None,
        "dns_error": "",
        "ping_replies": 0,
        "ping_average_ms": None,
        "ping_error": "",
    }
    if not connected:
        result["status"] = classify_health(
            connected=False, dns_ok=False, ping_replies=0
        )
        return result

    try:
        dns = subprocess.run(
            ["nslookup", "example.com"], capture_output=True, text=True,
            timeout=6, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        dns_text = (dns.stdout or "") + "\n" + (dns.stderr or "")
        dns_lower = dns_text.casefold()
        dns_failed_markers = (
            "non-existent domain", "can't find", "server failed",
            "request timed out", "timed out", "no response from server",
        )
        result["dns_ok"] = dns.returncode == 0 and not any(
            marker in dns_lower for marker in dns_failed_markers
        )
        if not result["dns_ok"]:
            result["dns_error"] = "DNS lookup did not return a successful result."
    except (OSError, subprocess.SubprocessError) as error:
        result["dns_ok"] = False
        result["dns_error"] = str(error)

    if sys.platform == "win32":
        ping_args = ["ping", "-n", "3", "-w", "1200", "1.1.1.1"]
    else:
        ping_args = ["ping", "-c", "3", "-W", "2", "1.1.1.1"]
    try:
        ping = subprocess.run(
            ping_args, capture_output=True, text=True, timeout=7, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        parsed = parse_ping_output((ping.stdout or "") + "\n" + (ping.stderr or ""))
        result["ping_replies"] = parsed["replies"]
        result["ping_average_ms"] = parsed["average_ms"]
        if not parsed["replies"]:
            result["ping_error"] = "No ICMP echo replies received; the network may block ping."
    except (OSError, subprocess.SubprocessError) as error:
        result["ping_error"] = str(error)

    result["status"] = classify_health(
        connected=True,
        dns_ok=bool(result["dns_ok"]),
        ping_replies=int(result["ping_replies"]),
    )
    return result


def build_report(result: dict[str, object]) -> list[str]:
    """Create cautious user-facing findings from a health-check result."""
    lines = [
        "Wi-Fi Internet Health Check",
        "This checks DNS lookup and ICMP reachability only. It is not an internet speed test and does not inspect traffic.",
    ]
    status = result.get("status")
    if status == "wifi_disconnected":
        lines.extend([
            "The PC is not currently connected to Wi-Fi.",
            "Connect to your own or an authorized network, then run the check again.",
        ])
        return lines

    if result.get("dns_ok"):
        lines.append("DNS lookup: successful (example.com resolved).")
    else:
        lines.append("DNS lookup: unsuccessful or unavailable.")
        if result.get("dns_error"):
            lines.append(str(result["dns_error"]))

    replies = int(result.get("ping_replies") or 0)
    if replies:
        latency = result.get("ping_average_ms")
        suffix = f" · average reply {latency} ms" if latency is not None else ""
        lines.append(f"Internet endpoint ping: {replies}/3 replies{suffix}.")
    else:
        lines.append("Internet endpoint ping: no replies from 1.1.1.1.")
        lines.append("Some networks block ICMP ping; this result alone does not prove the internet is offline.")

    if status == "online":
        lines.append("Assessment: DNS and the public endpoint both responded.")
    elif status == "dns_problem_or_blocked":
        lines.extend([
            "Assessment: DNS lookup failed while ICMP responded.",
            "Check the configured DNS service or try the router/ISP's recommended DNS settings.",
        ])
    elif status == "icmp_blocked_or_route_issue":
        lines.extend([
            "Assessment: DNS worked, but ICMP did not respond.",
            "Internet access may still work if the network blocks ping. Try opening a trusted website before changing router settings.",
        ])
    else:
        lines.extend([
            "Assessment: both checks failed.",
            "Check the router's internet/WAN status, reconnect to your authorized Wi-Fi, and contact your ISP if the issue continues.",
        ])
    lines.append("No router settings were changed and no password or browsing data was accessed.")
    return lines
