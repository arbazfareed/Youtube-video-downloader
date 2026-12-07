"""Read-only Wi-Fi diagnostics based on Windows link and broadcast metadata."""
from __future__ import annotations
import re


def signal_assessment(signal: str) -> tuple[str, str]:
    """Classify Windows signal percentage conservatively."""
    match = re.search(r"(\d{1,3})\s*%", str(signal or ""))
    if not match:
        return "Unknown", "Signal percentage is unavailable; move closer to the router and retest."
    percent = min(100, int(match.group(1)))
    if percent >= 75:
        return "Strong", "Signal looks strong. If performance is poor, check the router, ISP, and device load."
    if percent >= 50:
        return "Moderate", "Try moving closer to the router or reducing walls and obstacles."
    if percent >= 30:
        return "Weak", "Move closer, raise the router into an open position, and retest."
    return "Very weak", "Move closer to the router; check obstacles and consider a mesh node or access point."


def channel_observations(current_channel: str, nearby_networks, current_ssid: str = "") -> dict[str, object]:
    """Count visible APs on same/nearby channels; do not infer actual interference."""
    try:
        channel = int(str(current_channel).strip())
    except (TypeError, ValueError):
        return {"band": "Unknown", "same_channel": None, "nearby_channels": None,
                "note": "Channel information is unavailable."}
    observed = []
    own_name = str(current_ssid or "").strip().casefold()
    for network in nearby_networks or ():
        if own_name and str(getattr(network, "name", "")).strip().casefold() == own_name:
            continue
        try:
            observed.append(int(str(getattr(network, "channel", "")).strip()))
        except (TypeError, ValueError):
            continue
    if 1 <= channel <= 14:
        same = sum(value == channel for value in observed)
        nearby = sum(value != channel and abs(value - channel) <= 4 for value in observed)
        band = "2.4 GHz"
    else:
        same = sum(value == channel for value in observed)
        nearby = 0
        band = "5/6 GHz or region-specific"
    return {
        "band": band, "same_channel": same, "nearby_channels": nearby,
        "note": "Visible access-point counts do not prove interference or congestion; radio conditions and airtime use are not measured.",
    }


def build_diagnostics(overview, nearby_networks) -> list[str]:
    """Build plain-language diagnostics from a WifiOverview and nearby AP list."""
    lines = ["Wi-Fi Diagnostics"]
    if str(getattr(overview, "state", "")).casefold() != "connected":
        lines.extend([
            "Connection: Not connected.",
            "Check that Wi-Fi is enabled, airplane mode is off, and the router is powered on.",
            "If the network is saved, try disconnecting and reconnecting, then restart the router if the owner controls it.",
            "If other devices also cannot connect, contact the ISP or router administrator.",
        ])
        return lines
    ssid = getattr(overview, "connected_ssid", "") or "Unknown"
    lines.append(f"Connected network: {ssid}")
    strength, advice = signal_assessment(getattr(overview, "signal", ""))
    lines.append(f"Signal: {getattr(overview, 'signal', '') or 'Unknown'} ({strength}). {advice}")
    channel = getattr(overview, "channel", "")
    observation = channel_observations(channel, nearby_networks, ssid)
    lines.append(f"Radio: {getattr(overview, 'radio_type', '') or 'Unknown'}; channel: {channel or 'Unknown'} ({observation['band']}).")
    if observation["same_channel"] is None:
        lines.append(str(observation["note"]))
    else:
        nearby_label = (
            "nearby 2.4 GHz channels" if observation["band"] == "2.4 GHz"
            else "additional nearby channels (not assessed)"
        )
        lines.append(
            f"Nearby scan: {observation['same_channel']} other visible network(s) on the same channel; "
            f"{observation['nearby_channels']} on {nearby_label}."
        )
        lines.append(str(observation["note"]))
    lines.append(
        f"Link rates reported by Windows: receive {getattr(overview, 'receive_rate', '') or 'Unknown'} Mbps; "
        f"transmit {getattr(overview, 'transmit_rate', '') or 'Unknown'} Mbps. These are link rates, not an internet speed test."
    )
    import site_wifi
    security = " ".join(site_wifi.wifi_security_advice(
        getattr(overview, "authentication", ""), getattr(overview, "cipher", "")
    ))
    lines.append(f"Security guidance: {security}")
    lines.append(
        "If internet is slow: compare another device, run a separate internet speed test near the router, "
        "then repeat farther away. If all devices are slow, check the ISP/router; if only this PC is affected, "
        "update its Wi-Fi driver and forget/rejoin the network only if you know the password."
    )
    lines.append(
        "This tool reads local connection details and nearby broadcast metadata only. It does not scan traffic, "
        "measure interference, change router settings, or connect to other networks."
    )
    return lines
