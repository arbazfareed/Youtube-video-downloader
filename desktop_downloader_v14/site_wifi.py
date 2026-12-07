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


@dataclass
class WifiOverview:
    networks: list[WifiNetwork]
    state: str = "disconnected"
    connected_ssid: str = ""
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
        raise WifiUnavailable(result.stderr.strip() or "The Windows network tool returned an error.")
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
        ))

    return WifiOverview(
        networks=networks,
        state=state,
        connected_ssid=ssid,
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


def scan_nearby_networks() -> list[WifiNearbyNetwork]:
    """List nearby broadcast SSIDs and security metadata; never probes or joins them."""
    if not is_supported():
        raise WifiUnavailable("Nearby Wi-Fi scanning is currently available on Windows only.")
    saved_names = list_profile_names()
    output = _run(["wlan", "show", "networks", "mode=bssid"])
    return parse_nearby_networks(output, saved_names)
