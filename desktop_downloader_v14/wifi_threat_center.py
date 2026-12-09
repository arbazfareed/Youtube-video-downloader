"""Unified, evidence-based Wi-Fi threat assessment for the v14 desktop app.

This composes existing local metadata checks. It does not probe devices, inspect
traffic, connect to access points, or read Wi-Fi passwords.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

import wifi_security_audit
import wifi_evil_twin_detection


@dataclass(frozen=True)
class ThreatAssessment:
    level: str
    title: str
    detail: str
    source: str


def assess(overview, nearby: Iterable, trusted: dict) -> dict:
    """Combine current-link security and trusted-AP comparisons into one report."""
    assessments: list[ThreatAssessment] = []
    security = wifi_security_audit.audit_overview(overview)
    for item in security:
        if item.level in {"critical", "warning", "review"}:
            assessments.append(ThreatAssessment(
                item.level, f"Wi-Fi security: {item.network}",
                f"{item.authentication or 'Authentication not reported'} / "
                f"{item.cipher or 'cipher not reported'}. {item.advice}",
                "Saved/current profile metadata",
            ))

    observations = list(nearby or ())
    access_point_findings = wifi_evil_twin_detection.analyze(observations, trusted or {})
    for item in access_point_findings:
        assessments.append(ThreatAssessment(
            item.level, f"{item.summary}: {item.network}",
            f"{item.detail}" + (f" BSSID: {item.bssid}." if item.bssid else ""),
            "Nearby broadcast compared with local trusted baseline",
        ))

    priority = {"critical": 3, "warning": 2, "review": 1, "info": 0}
    assessments.sort(key=lambda item: (-priority.get(item.level, 0), item.title.casefold()))
    critical = sum(item.level == "critical" for item in assessments)
    warnings = sum(item.level == "warning" for item in assessments)
    reviews = sum(item.level == "review" for item in assessments)

    has_baseline = any(
        isinstance(trusted.get(getattr(network, "name", "")), dict)
        for network in observations
    )
    if not assessments and not has_baseline:
        score = None
        verdict = "INSUFFICIENT BASELINE"
    else:
        score = min(100, critical * 40 + warnings * 18 + reviews * 8)
        verdict = "HIGH RISK" if score >= 40 else "REVIEW" if score else "NO ISSUE DETECTED"

    return {
        "verdict": verdict,
        "risk_score": score,
        "critical": critical,
        "warnings": warnings,
        "reviews": reviews,
        "profiles_assessed": len(security),
        "nearby_networks": len(observations),
        "trusted_baselines": len(trusted or {}),
        "findings": assessments,
    }


def build_report(result: dict) -> list[str]:
    score = result.get("risk_score")
    score_text = "Not scored (no trusted baseline)" if score is None else f"{score}/100"
    lines = [
        "Wi-Fi Security & Threat Detection Center",
        f"Assessment: {result.get('verdict', 'UNKNOWN')}",
        f"Evidence-based risk score: {score_text}",
        f"Critical: {int(result.get('critical', 0))} | Warnings: "
        f"{int(result.get('warnings', 0))} | Review: {int(result.get('reviews', 0))}",
        f"Saved profiles assessed: {int(result.get('profiles_assessed', 0))}",
        f"Nearby networks observed: {int(result.get('nearby_networks', 0))}",
        f"Trusted baselines available: {int(result.get('trusted_baselines', 0))}",
        "",
    ]
    findings = result.get("findings", [])
    if findings:
        for item in findings:
            lines.append(f"{item.level.upper()}: {item.title}")
            lines.append(f"Evidence source: {item.source}")
            lines.append(item.detail)
            lines.append("")
    else:
        lines.append("No issue was identified from the available metadata.")
        lines.append("Without a trusted access-point baseline, unfamiliar nearby networks are not classified as safe or malicious.")
    lines.extend([
        "Scope: local Windows WLAN profile and nearby broadcast metadata only.",
        "This tool does not authenticate routers, inspect traffic, scan devices, or prove an attack.",
        "Mesh nodes, extenders, randomized addresses, DHCP changes, and router replacement can cause legitimate changes.",
        "No Wi-Fi passwords, keys, or traffic are read, stored, or transmitted. No settings are changed.",
    ])
    return lines
