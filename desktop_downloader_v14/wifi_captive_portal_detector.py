"""Read-only captive portal detection using standard connectivity-check endpoints.

Only small, unauthenticated HTTP GET requests are sent. No browser cookies,
credentials, Wi-Fi passwords, or browsing history are accessed.
"""
from __future__ import annotations

import urllib.error
import urllib.request
from urllib.parse import urlsplit


PROBES = (
    ("Windows connectivity check", "http://www.msftconnecttest.com/connecttest.txt", "Microsoft Connect Test"),
    ("Apple connectivity check", "http://captive.apple.com/hotspot-detect.html", "Success"),
)
_TIMEOUT_SECONDS = 4
_MAX_BODY_BYTES = 4096


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def classify_probe(*, status_code: int | None, body: str = "",
                   redirect_host: str = "", error: str = "") -> str:
    """Classify one endpoint without treating transport failures as a portal."""
    if redirect_host:
        return "redirected"
    if status_code == 200:
        return "expected" if body.strip() in {
            "Microsoft Connect Test", "Success"
        } else "unexpected_content"
    if status_code is not None:
        return "unexpected_status"
    return "error"


def probe_endpoint(url: str, expected_body: str, *, opener=None) -> dict[str, object]:
    """Make one bounded, credential-free HTTP probe without following redirects."""
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "SmartDownloader-NetworkCheck/1.0",
            "Cache-Control": "no-cache",
            "Accept": "text/plain,text/html;q=0.9,*/*;q=0.1",
        },
        method="GET",
    )
    if opener is None:
        opener = urllib.request.build_opener(_NoRedirectHandler())
    try:
        with opener.open(request, timeout=_TIMEOUT_SECONDS) as response:
            status = int(response.getcode())
            body = response.read(_MAX_BODY_BYTES).decode("utf-8", errors="replace")
            outcome = classify_probe(status_code=status, body=body)
            return {
                "name": expected_body,
                "outcome": outcome,
                "status_code": status,
                "redirect_host": "",
                "error": "",
            }
    except urllib.error.HTTPError as error:
        location = error.headers.get("Location", "") if error.headers else ""
        host = (urlsplit(location).hostname or "") if location else ""
        outcome = classify_probe(
            status_code=error.code,
            redirect_host=host if 300 <= error.code < 400 else "",
        )
        return {
            "name": expected_body,
            "outcome": outcome,
            "status_code": error.code,
            "redirect_host": host if 300 <= error.code < 400 else "",
            "error": "",
        }
    except (OSError, TimeoutError, urllib.error.URLError) as error:
        return {
            "name": expected_body,
            "outcome": "error",
            "status_code": None,
            "redirect_host": "",
            "error": type(error).__name__,
        }


def classify_results(results: list[dict[str, object]]) -> str:
    outcomes = [str(item.get("outcome", "error")) for item in results]
    if "redirected" in outcomes or "unexpected_content" in outcomes or "unexpected_status" in outcomes:
        return "portal_suspected"
    if "expected" in outcomes:
        return "no_portal_detected"
    return "inconclusive"


def run_detection(*, probe=probe_endpoint) -> dict[str, object]:
    """Check well-known endpoints; never follows a captive-portal redirect."""
    results = [probe(url, expected) for _name, url, expected in PROBES]
    return {"status": classify_results(results), "probes": results}


def build_report(result: dict[str, object]) -> list[str]:
    status = result.get("status")
    lines = [
        "Wi-Fi Captive Portal Detection",
        "Read-only check. It sends small unauthenticated requests to standard connectivity-check endpoints.",
    ]
    if status == "portal_suspected":
        lines.extend([
            "A captive portal, network filter, or custom connectivity page may be intercepting HTTP checks.",
            "Open your operating system's Wi-Fi sign-in notification or a browser and complete sign-in only on the network you intended to join.",
            "Do not enter sensitive information unless you trust the network and its sign-in page.",
        ])
    elif status == "no_portal_detected":
        lines.append("At least one standard connectivity endpoint returned its expected response. No captive portal was detected by this check.")
    else:
        lines.append("The check could not reach the standard endpoints, so portal status is inconclusive. A firewall, proxy, DNS issue, or blocked endpoint may be responsible.")
    for item in result.get("probes", []):
        outcome = item.get("outcome", "error")
        name = item.get("name", "Connectivity endpoint")
        if outcome == "redirected":
            host = item.get("redirect_host") or "unknown host"
            lines.append(f"{name}: HTTP redirect to {host}.")
        elif outcome == "expected":
            lines.append(f"{name}: expected response received.")
        elif outcome == "unexpected_content":
            lines.append(f"{name}: unexpected response content.")
        elif outcome == "unexpected_status":
            lines.append(f"{name}: unexpected HTTP status {item.get('status_code')}.")
        else:
            lines.append(f"{name}: request unavailable ({item.get('error') or 'network error'}).")
    lines.append("No login page was opened, no redirect was followed, and no network settings were changed.")
    return lines
