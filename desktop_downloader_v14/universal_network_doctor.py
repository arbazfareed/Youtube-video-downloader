"""Cross-platform, read-only internet path diagnostics using Python's stdlib."""
from __future__ import annotations

import socket
import time
import urllib.error
import urllib.request
from typing import Any, Callable

DEFAULT_ENDPOINTS = (
    ("Cloudflare", "www.cloudflare.com", "https://www.cloudflare.com/"),
    ("Example", "example.com", "https://example.com/"),
)
PORTAL_URL = "http://connectivitycheck.gstatic.com/generate_204"
USER_AGENT = "SmartDownloader-NetworkDoctor/1.0"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _dns_probe(host: str, timeout: float) -> tuple[bool, str]:
    del timeout  # getaddrinfo has no portable per-call timeout parameter.
    try:
        addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        return bool(addresses), f"{len(addresses)} address record(s)"
    except OSError as error:
        return False, str(error)


def _tcp_probe(host: str, timeout: float) -> tuple[bool, str]:
    try:
        with socket.create_connection((host, 443), timeout=timeout):
            return True, "TCP port 443 reachable"
    except OSError as error:
        return False, str(error)


def _https_probe(url: str, timeout: float) -> tuple[bool, str]:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = int(getattr(response, "status", response.getcode()))
            return 200 <= status < 400, f"HTTP {status}"
    except urllib.error.HTTPError as error:
        return False, f"HTTP {error.code}"
    except (OSError, urllib.error.URLError, TimeoutError) as error:
        return False, str(getattr(error, "reason", error))


def _portal_probe(timeout: float) -> dict[str, Any]:
    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(PORTAL_URL, headers={"User-Agent": USER_AGENT})
    started = time.monotonic()
    try:
        with opener.open(request, timeout=timeout) as response:
            status = int(response.status)
            final_url = response.geturl()
            body = response.read(1024)
        elapsed = round((time.monotonic() - started) * 1000, 1)
        detected = status != 204 or final_url != PORTAL_URL or bool(body)
        return {"status": "detected" if detected else "clear", "http_status": status,
                "redirected": final_url != PORTAL_URL, "latency_ms": elapsed, "detail": ""}
    except urllib.error.HTTPError as error:
        elapsed = round((time.monotonic() - started) * 1000, 1)
        if 300 <= error.code < 400:
            return {"status": "detected", "http_status": error.code, "redirected": True,
                    "latency_ms": elapsed, "detail": "HTTP redirect returned by connectivity check"}
        return {"status": "inconclusive", "http_status": error.code, "redirected": False,
                "latency_ms": elapsed, "detail": f"HTTP {error.code}"}
    except (OSError, urllib.error.URLError, TimeoutError) as error:
        elapsed = round((time.monotonic() - started) * 1000, 1)
        return {"status": "inconclusive", "http_status": None, "redirected": False,
                "latency_ms": elapsed, "detail": str(getattr(error, "reason", error))}


def run_diagnostics(
    *,
    timeout: float = 3.0,
    endpoints: tuple[tuple[str, str, str], ...] = DEFAULT_ENDPOINTS,
    dns_probe: Callable[[str, float], tuple[bool, str]] = _dns_probe,
    tcp_probe: Callable[[str, float], tuple[bool, str]] = _tcp_probe,
    https_probe: Callable[[str, float], tuple[bool, str]] = _https_probe,
    portal_probe: Callable[[float], dict[str, Any]] = _portal_probe,
) -> dict[str, Any]:
    """Run bounded DNS/TCP/TLS/HTTPS and captive-portal checks.

    The endpoint list is deliberately small. Only ordinary connection requests
    are made; no packet capture, port scanning, credentials, or router changes.
    Probe functions are injectable so tests never need network access.
    """
    timeout = max(0.5, min(float(timeout), 8.0))
    results = []
    for label, host, url in endpoints:
        started = time.monotonic()
        dns_ok, dns_detail = dns_probe(host, timeout)
        tcp_ok, tcp_detail = tcp_probe(host, timeout) if dns_ok else (False, "Skipped: DNS failed")
        https_ok, https_detail = https_probe(url, timeout) if tcp_ok else (False, "Skipped: TCP failed")
        results.append({
            "label": label, "host": host, "dns_ok": bool(dns_ok), "dns_detail": str(dns_detail),
            "tcp_ok": bool(tcp_ok), "tcp_detail": str(tcp_detail),
            "https_ok": bool(https_ok), "https_detail": str(https_detail),
            "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
        })

    portal = portal_probe(timeout)
    dns_count = sum(row["dns_ok"] for row in results)
    tcp_count = sum(row["tcp_ok"] for row in results)
    https_count = sum(row["https_ok"] for row in results)
    if portal.get("status") == "detected":
        status = "captive_portal"
    elif dns_count == 0:
        status = "dns_failure"
    elif tcp_count == 0:
        status = "tcp_unreachable"
    elif https_count == 0:
        status = "https_failure"
    elif https_count < len(results):
        status = "partial_connectivity"
    else:
        status = "healthy"
    return {
        "status": status, "endpoints": results, "captive_portal": portal,
        "summary": {"dns_passed": dns_count, "tcp_passed": tcp_count,
                    "https_passed": https_count, "endpoint_count": len(results)},
        "timeout_seconds": timeout,
    }


def build_report(result: dict[str, Any]) -> list[str]:
    """Convert diagnostic evidence into cautious, actionable user guidance."""
    labels = {
        "healthy": "Internet path looks healthy.",
        "partial_connectivity": "Some endpoints are reachable, but connectivity is inconsistent.",
        "captive_portal": "A captive portal or network sign-in redirect was detected.",
        "dns_failure": "DNS resolution failed for all tested endpoints.",
        "tcp_unreachable": "DNS works, but secure web connections could not reach the tested endpoints.",
        "https_failure": "TCP connections work, but HTTPS requests failed; TLS, proxy, or filtering may be involved.",
    }
    lines = [
        "Universal Network Path Doctor",
        labels.get(str(result.get("status")), "The result is inconclusive."),
        "Checks: DNS lookup → TCP port 443 → HTTPS response, plus a captive-portal redirect check.",
        "Only a small number of ordinary requests to public test endpoints are made. No traffic is captured and no settings are changed.",
    ]
    portal = result.get("captive_portal") or {}
    if portal.get("status") == "detected":
        lines.append("Captive portal: redirect or unexpected response detected. Open a browser and sign in only if you recognize and trust the network.")
    elif portal.get("status") == "clear":
        lines.append("Captive portal: no redirect detected by the connectivity check.")
    else:
        lines.append(f"Captive portal: inconclusive ({portal.get('detail') or 'test endpoint unavailable'}).")

    for row in result.get("endpoints", []):
        lines.append(f"{row.get('label')} ({row.get('host')}): DNS {'OK' if row.get('dns_ok') else 'FAIL'}; TCP {'OK' if row.get('tcp_ok') else 'FAIL'}; HTTPS {'OK' if row.get('https_ok') else 'FAIL'}.")
        if not row.get("dns_ok"):
            lines.append(f"  DNS detail: {row.get('dns_detail')}")
        elif not row.get("tcp_ok"):
            lines.append(f"  TCP detail: {row.get('tcp_detail')}")
        elif not row.get("https_ok"):
            lines.append(f"  HTTPS detail: {row.get('https_detail')}")

    advice = {
        "captive_portal": "If this is a hotel, campus, airport, or guest network, complete its sign-in page. Avoid entering sensitive information unless the portal is legitimate.",
        "dns_failure": "Check the configured DNS service and router/ISP status. Do not change DNS settings until you confirm the correct settings with the network owner.",
        "tcp_unreachable": "Check whether a firewall, VPN, proxy, router, or ISP is blocking outbound secure web connections.",
        "https_failure": "Check the system clock, VPN/proxy settings, and security software HTTPS filtering. Never bypass certificate warnings.",
        "partial_connectivity": "A destination may be temporarily unavailable or filtered. Repeat the test and compare another trusted network.",
        "healthy": "If an application still fails, its own service, proxy configuration, or account may be the issue rather than general internet reachability.",
    }
    lines.append("Suggested next step: " + advice.get(str(result.get("status")), "Repeat the check on a trusted network."))
    lines.append("This diagnoses the internet path, not Wi-Fi radio signal strength or router hardware.")
    return lines
