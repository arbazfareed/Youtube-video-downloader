"""Read-only audit of saved Wi-Fi auto-connect and network-discovery settings."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ProfileFinding:
    network: str
    level: str
    connection_mode: str
    network_broadcast: str
    auto_switch: str
    advice: str


def assess_profile(network: str, connection_mode: str, network_broadcast: str,
                   auto_switch: str = "") -> ProfileFinding:
    mode = (connection_mode or "").strip()
    broadcast = (network_broadcast or "").strip()
    switch = (auto_switch or "").strip()
    mode_key = mode.casefold()
    broadcast_key = broadcast.casefold()
    switch_key = switch.casefold()

    if not mode:
        return ProfileFinding(network, "unknown", mode, broadcast, switch,
            "Windows did not report the connection mode. Review this profile in Windows Wi-Fi settings.")

    automatic = "automatically" in mode_key
    manual = "manually" in mode_key
    hidden_probe = ("not broadcasting" in broadcast_key or "even if" in broadcast_key) and "connect" in broadcast_key
    switch_enabled = ("switch" in switch_key and "do not" not in switch_key
                      and "disabled" not in switch_key and "no" != switch_key)

    if hidden_probe and automatic:
        return ProfileFinding(network, "warning", mode, broadcast, switch,
            "This profile may auto-connect and is configured to connect when the network is not broadcasting. "
            "Consider disabling auto-connect or reviewing whether this saved network is still needed.")
    if automatic:
        return ProfileFinding(network, "review", mode, broadcast, switch,
            "Windows may join this saved network automatically when it is in range. Keep auto-connect enabled "
            "only for networks you recognize and still trust.")
    if manual:
        advice = "Connection is user-initiated. This reduces unexpected joins to this saved profile."
        if switch_enabled:
            advice += " Automatic switching is also enabled; review this if you want to choose networks yourself."
            return ProfileFinding(network, "review", mode, broadcast, switch, advice)
        return ProfileFinding(network, "good", mode, broadcast, switch, advice)
    return ProfileFinding(network, "unknown", mode, broadcast, switch,
        "The connection mode was not recognized. Review this profile in Windows Wi-Fi settings.")


def audit_profiles(profiles) -> list[ProfileFinding]:
    """Assess metadata already returned by site_wifi; never reads password material."""
    return [assess_profile(
        getattr(item, "name", "Unnamed network"),
        getattr(item, "connection_mode", ""),
        getattr(item, "network_broadcast", ""),
        getattr(item, "auto_switch", ""),
    ) for item in (profiles or [])]


def build_report(findings: list[ProfileFinding]) -> list[str]:
    lines = ["Wi-Fi Auto-Connect Privacy Audit", f"Saved profiles assessed: {len(findings)}"]
    labels = {"warning": "Review soon", "review": "Review settings",
              "good": "User-controlled", "unknown": "Unknown"}
    for item in findings:
        lines.append(
            f"{item.network}\\nAssessment: {labels.get(item.level, 'Review settings')}\\n"
            f"Connection mode: {item.connection_mode or 'Not reported'}\\n"
            f"Network broadcast: {item.network_broadcast or 'Not reported'}\\n"
            f"Automatic switching: {item.auto_switch or 'Not reported'}\\n{item.advice}"
        )
    lines.extend([
        "This audit reads saved Wi-Fi profile metadata only. It does not change Windows settings or connect to networks.",
        "No Wi-Fi passwords, key material, traffic contents, or browsing activity are accessed.",
        "Windows wording can vary by language and version; unrecognized or missing fields are reported as unknown.",
    ])
    return lines
