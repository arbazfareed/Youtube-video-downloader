"""Cross-platform, privacy-conscious network failure trend intelligence.

This is explainable trend analysis, not machine-learning certainty. It stores
only aggregate diagnostic outcomes and response durations; no SSID, IP,
hostname, credentials, traffic, or browsing data is persisted.
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from typing import Any

MAX_RECORDS = 120
_ALLOWED = {
    "healthy", "partial_connectivity", "captive_portal",
    "dns_failure", "tcp_unreachable", "https_failure", "unknown",
}


def history_path() -> Path:
    """Return an OS-appropriate per-user state path."""
    if os.name == "nt":
        root = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
        return root / "SmartDownloader" / "network_failure_history.json"
    if __import__("sys").platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "SmartDownloader" / "network_failure_history.json"
    root = Path(os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local" / "state"))
    return root / "smartdownloader" / "network_failure_history.json"


def _safe_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if number < 0 or number != number or number in (float("inf"), float("-inf")):
        return None
    return round(number, 1)


def make_record(result: dict[str, Any], timestamp: str | None = None) -> dict[str, Any]:
    """Reduce a diagnostic result to a small, identity-free aggregate record."""
    status = str(result.get("status") or "unknown")
    if status not in _ALLOWED:
        status = "unknown"
    summary = result.get("summary") if isinstance(result.get("summary"), dict) else {}
    endpoints = result.get("endpoints") if isinstance(result.get("endpoints"), list) else []
    durations = [
        number for row in endpoints if isinstance(row, dict)
        if (number := _safe_number(row.get("elapsed_ms"))) is not None
    ]
    return {
        "timestamp": timestamp or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "status": status,
        "dns_passed": max(0, min(10, int(summary.get("dns_passed", 0) or 0))),
        "tcp_passed": max(0, min(10, int(summary.get("tcp_passed", 0) or 0))),
        "https_passed": max(0, min(10, int(summary.get("https_passed", 0) or 0))),
        "endpoint_count": max(0, min(10, int(summary.get("endpoint_count", len(endpoints)) or 0))),
        "median_endpoint_ms": round(median(durations), 1) if durations else None,
    }


def _valid_record(row: Any) -> bool:
    if not isinstance(row, dict) or row.get("status") not in _ALLOWED:
        return False
    if not isinstance(row.get("timestamp"), str):
        return False
    try:
        datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00"))
    except ValueError:
        return False
    for key in ("dns_passed", "tcp_passed", "https_passed", "endpoint_count"):
        if isinstance(row.get(key), bool) or not isinstance(row.get(key), int) or row[key] < 0:
            return False
    value = row.get("median_endpoint_ms")
    return value is None or _safe_number(value) is not None


def load_history(path: str | Path | None = None) -> list[dict[str, Any]]:
    target = Path(path) if path is not None else history_path()
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return []
    rows = payload.get("records") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return []
    return [dict(row) for row in rows if _valid_record(row)][-MAX_RECORDS:]


def save_record(result: dict[str, Any], path: str | Path | None = None,
                timestamp: str | None = None) -> list[dict[str, Any]]:
    record = make_record(result, timestamp)
    if not _valid_record(record):
        return load_history(path)
    target = Path(path) if path is not None else history_path()
    records = (load_history(target) + [record])[-MAX_RECORDS:]
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump({"version": 1, "records": records}, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
    return records


def assess(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Return cautious risk, likely cause, trend, evidence and confidence."""
    rows = [row for row in records if _valid_record(row)][-MAX_RECORDS:]
    if not rows:
        return {
            "risk": "unknown", "score": 0, "confidence": "none",
            "likely_cause": "insufficient_data",
            "outlook": "Collect diagnostic samples before assessing a trend.",
            "findings": ["No diagnostic history is available yet."],
            "recommendations": ["Run the network diagnosis more than once, with time between samples."],
        }

    recent = rows[-8:]
    latest = recent[-1]
    statuses = [row["status"] for row in recent]
    failed = [value for value in statuses if value != "healthy"]
    score = 0
    findings: list[str] = []
    recommendations: list[str] = []
    cause = "no_repeated_failure"
    cause_advice = "No repeated failure category is established. Continue observing before changing settings."

    if latest["status"] == "captive_portal":
        score += 55
        cause = "captive_portal"
        findings.append("The latest check detected a captive-portal redirect or unexpected response.")
        cause_advice = "If this is a guest network, verify the sign-in page with the network owner before entering credentials."
    elif statuses.count("dns_failure") >= 2:
        score += 45
        cause = "dns"
        findings.append(f"DNS failed in {statuses.count('dns_failure')} of the recent {len(recent)} samples.")
        cause_advice = "Compare the configured DNS service with the router or ISP guidance; do not change DNS automatically."
    elif statuses.count("tcp_unreachable") >= 2:
        score += 45
        cause = "routing_or_filtering"
        findings.append("DNS worked in repeated checks, but secure TCP connections were unreachable.")
        cause_advice = "Check VPN, proxy, firewall, router WAN status, and ISP filtering."
    elif statuses.count("https_failure") >= 2:
        score += 40
        cause = "https_tls_or_proxy"
        findings.append("TCP connections succeeded but HTTPS requests failed repeatedly.")
        cause_advice = "Check system time, proxy/VPN configuration, and HTTPS filtering. Never bypass certificate warnings."
    elif statuses.count("partial_connectivity") >= 2:
        score += 35
        cause = "intermittent_or_destination_specific"
        findings.append("Partial connectivity recurred; some tested destinations responded while others did not.")
        cause_advice = "Repeat the check and compare a second trusted network; one unavailable destination may be temporary."

    if len(failed) >= 3:
        score += min(25, (len(failed) - 2) * 10)
        findings.append(f"{len(failed)} of the latest {len(recent)} samples were not fully healthy.")
        recommendations.append("Compare the next sample with router and ISP status at the same time.")
    elif failed:
        score += 8
        findings.append("A non-healthy result occurred, but the sample count is too small to establish recurrence.")
        recommendations.append("Collect another sample before changing network settings.")

    timings = [row["median_endpoint_ms"] for row in recent if row["median_endpoint_ms"] is not None]
    if len(timings) >= 4:
        older = median(timings[:max(2, len(timings) // 2)])
        newer = median(timings[len(timings) // 2:])
        if older > 0 and newer >= older * 1.8 and newer - older >= 150:
            score += 15
            findings.append("Median diagnostic response time has increased substantially across the recent window.")
            recommendations.append("Repeat while idle and compare router/ISP load; this timing includes DNS and connection setup.")
    score = min(100, score)
    risk = "high" if score >= 65 else "medium" if score >= 30 else "low"
    confidence = "high" if len(rows) >= 8 else "medium" if len(rows) >= 4 else "low"
    if not findings:
        findings.append("No repeated failure pattern is visible in the available diagnostic samples.")
    recommendations.insert(0, cause_advice)
    outlook = {
        "high": "A recurring issue is present; another failure is more plausible if the same conditions continue.",
        "medium": "Some warning evidence exists; instability may recur, but the cause is not yet certain.",
        "low": "No strong deterioration pattern is visible in the collected samples.",
    }[risk]
    return {
        "risk": risk, "score": score, "confidence": confidence,
        "likely_cause": cause, "outlook": outlook,
        "sample_count": len(rows), "recent_count": len(recent),
        "findings": findings, "recommendations": list(dict.fromkeys(recommendations)),
    }


def build_report(records: list[dict[str, Any]]) -> list[str]:
    result = assess(records)
    lines = [
        "Network Failure Prediction & Root-Cause Intelligence",
        f"Risk: {result['risk'].upper()} · evidence score {result['score']}/100 · confidence {result['confidence']}.",
        f"Likely cause: {result['likely_cause'].replace('_', ' ')}.",
        str(result["outlook"]),
        f"Samples retained: {len(records[-MAX_RECORDS:])} (maximum {MAX_RECORDS}).",
        "Evidence:",
    ]
    lines.extend("• " + item for item in result["findings"])
    lines.append("Recommended next steps:")
    lines.extend("• " + item for item in result["recommendations"])
    lines.extend([
        "This is explainable trend analysis, not a guaranteed prediction or proof of an attack.",
        "Only aggregate diagnostic outcomes and response durations are saved locally. No SSID, IP, passwords, traffic, or browsing history is stored.",
    ])
    return lines
