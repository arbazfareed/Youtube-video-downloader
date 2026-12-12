"""Read Wi-Fi profiles and connection details from Windows netsh.

This module only reads local Windows WLAN metadata. Passwords are never included
in the overview; the existing reveal_password() function is the only password path.
"""
from __future__ import annotations

import platform
import re
import subprocess
from dataclasses import dataclass

_PROFILE_LINE = re.compile(r"^\s*All User Profile\s*:\s*(.+?)\s*$", re.MULTILINE)
_KEY_LINE = re.compile(r"^\s*Key Content\s*:\s*(.+?)\s*$", re.MULTILINE)
_FIELD_LINE = re.compile(r"^\s*([^:\r\n]+?)\s*:\s*(.*?)\s*$", re.MULTILINE)


@dataclass
class WifiNetwork:
    name: str
    password: str | None
    authentication: str = ""
    cipher: str = ""
    connected: bool = False
    connection_mode: str = ""
    network_broadcast: str = ""
    auto_switch: str = ""


@dataclass
class WifiOverview:
    networks: list[WifiNetwork]
    state: str = "disconnected"
    connected_ssid: str = ""
    bssid: str = ""
    signal: str = ""
    radio_type: str = ""
    channel: str = ""
    receive_rate: str = ""
    transmit_rate: str = ""
    authentication: str = ""
    cipher: str = ""


class WifiUnavailable(Exception):
    """Raised when this is not a Windows computer, or netsh could not be run."""


def is_supported() -> bool:
    return platform.system() == "Windows"


def _run(args: list[str]) -> str:
    try:
        result = subprocess.run(
            ["netsh", *args], capture_output=True, text=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as error:
        raise WifiUnavailable(f"Could not run the Windows network tool: {error}") from error
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        detail = detail[:500] if detail else "Windows provided no diagnostic text."
        raise WifiUnavailable(
            f"netsh exited with code {result.returncode}. {detail}"
        )
    return result.stdout


def _fields(output: str) -> dict[str, str]:
    return {key.strip().casefold(): value.strip()
            for key, value in _FIELD_LINE.findall(output)}


def list_profile_names() -> list[str]:
    """Every Wi-Fi network name (profile) Windows remembers on this computer."""
    if not is_supported():
        raise WifiUnavailable("Saved Wi-Fi networks can only be read on Windows.")
    return _PROFILE_LINE.findall(_run(["wlan", "show", "profiles"]))


def reveal_password(name: str) -> WifiNetwork:
    """The saved password for one network, read only when the person asks for it."""
    if not is_supported():
        raise WifiUnavailable("Saved Wi-Fi passwords can only be read on Windows.")
    output = _run(["wlan", "show", "profile", f"name={name}", "key=clear"])
    match = _KEY_LINE.search(output)
    return WifiNetwork(name=name, password=match.group(1) if match else None)


def get_network_overview() -> WifiOverview:
    """Return saved profile metadata and current link details, never password material."""
    if not is_supported():
        raise WifiUnavailable("Wi-Fi network details are currently available on Windows only.")

    interface = _fields(_run(["wlan", "show", "interfaces"]))
    state = interface.get("state", "disconnected")
    connected = state.casefold() == "connected"
    ssid = interface.get("ssid", "") if connected else ""
    names = list_profile_names()
    networks: list[WifiNetwork] = []

    for name in names:
        profile = _fields(_run(["wlan", "show", "profile", f"name={name}"]))
        networks.append(WifiNetwork(
            name=name,
            password=None,
            authentication=profile.get("authentication", ""),
            cipher=profile.get("cipher", ""),
            connected=connected and name.casefold() == ssid.casefold(),
            connection_mode=profile.get("connection mode", ""),
            network_broadcast=profile.get("network broadcast", ""),
            auto_switch=profile.get("autoswitch", profile.get("auto switch", "")),
        ))

    return WifiOverview(
        networks=networks,
        state=state,
        connected_ssid=ssid,
        bssid=interface.get("bssid", "") if connected else "",
        signal=interface.get("signal", "") if connected else "",
        radio_type=interface.get("radio type", "") if connected else "",
        channel=interface.get("channel", "") if connected else "",
        receive_rate=interface.get("receive rate (mbps)", "") if connected else "",
        transmit_rate=interface.get("transmit rate (mbps)", "") if connected else "",
        authentication=interface.get("authentication", "") if connected else "",
        cipher=interface.get("cipher", "") if connected else "",
    )


@dataclass
class WifiNearbyNetwork:
    """Read-only details broadcast by a nearby access point."""
    name: str
    authentication: str = ""
    encryption: str = ""
    signal: str = ""
    radio_type: str = ""
    channel: str = ""
    bssids: tuple[str, ...] = ()
    saved_on_this_pc: bool = False
    saved_password_available: bool | None = None
    hidden: bool = False


def parse_nearby_networks(
    output: str, saved_profile_names: tuple[str, ...] | list[str] = ()
) -> list[WifiNearbyNetwork]:
    """Parse 'netsh wlan show networks mode=bssid' without touching credentials."""
    blocks = re.split(r"(?=^[ \t]*SSID[ \t]+\d+[ \t]*:)", output, flags=re.MULTILINE)
    saved = {name.strip().casefold() for name in saved_profile_names if name.strip()}
    networks: list[WifiNearbyNetwork] = []

    for block in blocks:
        ssid_match = re.search(r"^[ \t]*SSID[ \t]+\d+[ \t]*:[ \t]*(.*?)[ \t]*$", block, re.MULTILINE)
        if not ssid_match:
            continue
        raw_name = ssid_match.group(1).strip()
        name = raw_name or "<Hidden network>"
        fields = _FIELD_LINE.findall(block)
        values: dict[str, str] = {}
        bssids: list[str] = []
        for key, value in fields:
            normalized = key.strip().casefold()
            value = value.strip()
            if normalized == "bssid" or normalized.startswith("bssid "):
                bssids.append(value)
            elif normalized not in values and value:
                values[normalized] = value

        networks.append(WifiNearbyNetwork(
            name=name,
            authentication=values.get("authentication", ""),
            encryption=values.get("encryption", ""),
            signal=values.get("signal", ""),
            radio_type=values.get("radio type", ""),
            channel=values.get("channel", ""),
            bssids=tuple(bssids),
            saved_on_this_pc=bool(raw_name and raw_name.casefold() in saved),
            hidden=not bool(raw_name),
        ))

    return networks


def scan_broadcast_networks(
    saved_profile_names: tuple[str, ...] | list[str] = (),
) -> list[WifiNearbyNetwork]:
    """Scan visible Wi-Fi broadcasts, retrying without BSSID detail if needed.

    This deliberately does not enumerate saved profiles or inspect credentials.
    The fallback still returns SSID/security metadata when a driver cannot
    provide per-access-point BSSID details.
    """
    if not is_supported():
        raise WifiUnavailable("Nearby Wi-Fi scanning is currently available on Windows only.")

    errors: list[str] = []
    commands = (
        ["wlan", "show", "networks", "mode=bssid"],
        ["wlan", "show", "networks"],
    )
    for args in commands:
        try:
            output = _run(args)
        except WifiUnavailable as error:
            errors.append(f"{' '.join(args)}: {error}")
            continue

        networks = parse_nearby_networks(output, saved_profile_names=saved_profile_names)
        if networks:
            return networks
        # A successful empty result from the simpler command is a valid
        # observation: Windows currently reports no visible SSIDs.
        if args == commands[-1]:
            return []

    details = " | ".join(errors) or "Windows returned no scan details."
    raise WifiUnavailable(
        "Windows could not scan nearby Wi-Fi networks. Check that the Wi-Fi "
        "adapter is enabled, Airplane mode is off, and the WLAN AutoConfig "
        "service is running. You can also try scanning from Windows Wi-Fi "
        f"settings. Diagnostic details: {details}"
    )


def has_saved_password(name: str) -> bool:
    """Check only whether this PC has a stored key for a named saved profile.

    netsh briefly returns the local key in its process output; this function
    reduces that output to a boolean and never returns, logs, or persists it.
    It is only called for SSIDs matching profiles already saved on this PC.
    """
    if not is_supported():
        raise WifiUnavailable("Saved Wi-Fi credentials can only be checked on Windows.")
    output = _run(["wlan", "show", "profile", f"name={name}", "key=clear"])
    return _KEY_LINE.search(output) is not None


def scan_nearby_networks() -> list[WifiNearbyNetwork]:
    """List nearby broadcasts using the resilient scanner and check local keys only.

    The shared scanner first requests BSSID details and retries with the
    simpler SSID/security scan when drivers reject detailed output. Password
    availability refers exclusively to a credential already stored on this PC.
    No nearby network is connected to, probed, guessed, or attacked.
    """
    if not is_supported():
        raise WifiUnavailable("Nearby Wi-Fi scanning is currently available on Windows only.")

    saved_names = list_profile_names()
    networks = scan_broadcast_networks(saved_profile_names=saved_names)
    for network in networks:
        if network.saved_on_this_pc:
            try:
                network.saved_password_available = has_saved_password(network.name)
            except WifiUnavailable:
                # Preserve the distinction between an absent local profile key
                # and a local check that Windows could not complete.
                network.saved_password_available = None
        else:
            network.saved_password_available = False
    return networks



def audit_wifi_password(password: str) -> dict[str, object]:
    """Return local password-quality metrics without returning or retaining the secret.

    This is a heuristic quality check, not a password-cracking or router test.
    """
    if not isinstance(password, str):
        raise TypeError("password must be text")
    length = len(password)
    upper = sum(ch.isupper() for ch in password)
    lower = sum(ch.islower() for ch in password)
    digits = sum(ch.isdigit() for ch in password)
    whitespace = sum(ch.isspace() for ch in password)
    symbols = sum(not ch.isalnum() and not ch.isspace() for ch in password)
    pool = (26 if upper else 0) + (26 if lower else 0) + (10 if digits else 0)
    if symbols:
        pool += 32
    if whitespace:
        pool += 1
    entropy = round(length * __import__("math").log2(pool), 1) if length and pool else 0.0

    warnings: list[str] = []
    folded = password.casefold()
    if length < 12:
        warnings.append("Use at least 12 characters; 16 or more is better.")
    if not upper or not lower or not digits or not symbols:
        warnings.append("A mix of character types can help, but length and uniqueness matter most.")
    if any(token in folded for token in ("password", "qwerty", "admin", "welcome", "123456")):
        warnings.append("Avoid common words and predictable sequences.")
    if length >= 4 and len(set(password)) == 1:
        warnings.append("Avoid repeating the same character.")
    if any(all(ch in "0123456789" for ch in password[i:i + 3]) and
           int(password[i + 1:i + 3]) == int(password[i:i + 2]) + 1 and
           int(password[i + 2]) == (int(password[i + 1]) + 1) % 10
           for i in range(max(0, length - 2))):
        warnings.append("Avoid sequential number patterns.")

    if length >= 16 and entropy >= 90 and not warnings:
        strength = "Strong"
    elif length >= 12 and entropy >= 60:
        strength = "Fair"
    else:
        strength = "Weak"

    return {
        "length": length,
        "uppercase": upper,
        "lowercase": lower,
        "digits": digits,
        "symbols": symbols,
        "whitespace": whitespace,
        "estimated_entropy_bits": entropy,
        "strength": strength,
        "warnings": warnings,
    }


def wifi_security_advice(authentication: str, encryption: str) -> list[str]:
    """Give cautious advice from broadcast security labels only."""
    auth = (authentication or "").casefold()
    cipher = (encryption or "").casefold()
    if not auth or not cipher:
        return ["Security details are incomplete; check the router's wireless security settings."]
    if "open" in auth or cipher in {"none", ""}:
        return [
            "This network appears open or unencrypted. Enable WPA3-Personal, or WPA2-Personal with AES/CCMP.",
            "Use a separate guest network for visitors and avoid sharing the main network password.",
        ]
    if "wep" in auth or "wep" in cipher or auth == "wpa":
        return [
            "This network advertises legacy security. Upgrade the router to WPA3-Personal or WPA2-Personal with AES/CCMP.",
            "Check for router firmware updates and disable WPS if it is not needed.",
        ]
    if "wpa3" in auth:
        return [
            "WPA3-Personal is a modern choice. Keep router firmware updated and use a long, unique passphrase.",
            "Secure the router administrator password separately and use a guest network for visitors.",
        ]
    if "wpa2" in auth and ("ccmp" in cipher or "aes" in cipher):
        return [
            "WPA2-Personal with AES/CCMP is a reasonable baseline. Use a long, unique passphrase (16+ characters recommended).",
            "Keep router firmware updated, disable WPS if unused, and use a guest network for visitors.",
        ]
    return [
        "Review the router's security mode. Prefer WPA3-Personal, or WPA2-Personal with AES/CCMP.",
        "Keep firmware updated and use a long, unique Wi-Fi passphrase.",
    ]
