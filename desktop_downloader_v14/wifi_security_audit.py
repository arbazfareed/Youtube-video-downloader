"""Read-only assessment of Wi-Fi authentication and cipher metadata."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SecurityFinding:
    network: str
    level: str
    authentication: str
    cipher: str
    advice: str


def assess_security(network: str, authentication: str, cipher: str) -> SecurityFinding:
    auth = (authentication or "").strip()
    enc = (cipher or "").strip()
    a = auth.casefold().replace("_", "-")
    c = enc.casefold().replace("_", "-")
    if not auth and not enc:
        return SecurityFinding(network, "unknown", auth, enc,
            "Security details were not reported; check the router or network administrator.")
    if "open" in a or a in {"none", ""} and c in {"none", ""}:
        return SecurityFinding(network, "critical", auth or "Open/unspecified", enc,
            "Avoid sending sensitive information on an open network; use a trusted secured network.")
    if "wep" in a or "wep" in c:
        return SecurityFinding(network, "critical", auth, enc,
            "WEP is obsolete. Configure WPA2-AES or WPA3 on the router.")
    if "wpa" in a and "wpa2" not in a and "wpa3" not in a:
        return SecurityFinding(network, "warning", auth, enc,
            "Legacy WPA is outdated. Prefer WPA2-AES or WPA3.")
    if "tkip" in c:
        return SecurityFinding(network, "warning", auth, enc,
            "TKIP is legacy encryption. Prefer AES/CCMP with WPA2 or WPA3.")
    if "wpa3" in a:
        return SecurityFinding(network, "good", auth, enc,
            "WPA3 is a modern choice; keep router firmware and device software updated.")
    if "wpa2" in a and ("aes" in c or "ccmp" in c):
        return SecurityFinding(network, "good", auth, enc,
            "WPA2 with AES/CCMP is a sound baseline; use WPA3 when all devices support it.")
    if "wpa2" in a:
        return SecurityFinding(network, "review", auth, enc,
            "WPA2 was reported, but the cipher is unclear. Confirm AES/CCMP in router settings.")
    return SecurityFinding(network, "review", auth, enc,
        "Security mode is not recognized. Confirm WPA2-AES or WPA3 in router settings.")


def audit_overview(overview) -> list[SecurityFinding]:
    """Audit saved profile metadata and the current connection without key material."""
    findings = []
    for item in getattr(overview, "networks", []) or []:
        findings.append(assess_security(
            getattr(item, "name", "Unnamed network"),
            getattr(item, "authentication", ""),
            getattr(item, "cipher", ""),
        ))
    connected = getattr(overview, "connected_ssid", "")
    if connected and not any(f.network.casefold() == connected.casefold() for f in findings):
        findings.append(assess_security(
            connected, getattr(overview, "authentication", ""),
            getattr(overview, "cipher", ""),
        ))
    return findings


def build_report(findings: list[SecurityFinding]) -> list[str]:
    lines = ["Wi-Fi Security Audit", f"Profiles assessed: {len(findings)}"]
    labels = {"critical": "Needs urgent attention", "warning": "Needs improvement",
              "review": "Review details", "good": "Good baseline", "unknown": "Unknown"}
    for item in findings:
        lines.append(
            f"{item.network}\nAssessment: {labels.get(item.level, 'Review details')}\n"
            f"Authentication: {item.authentication or 'Not reported'} | "
            f"Cipher: {item.cipher or 'Not reported'}\n{item.advice}"
        )
    lines.extend([
        "This is a metadata-based check of profiles saved on this PC and the current connection; it is not a router configuration scan.",
        "No Wi-Fi passwords or key material are read, displayed, stored, or transmitted.",
        "A good result does not guarantee router firmware, password strength, or the entire network is secure.",
    ])
    return lines
