"""Manage auto-connect behavior for saved Wi-Fi profiles on Windows.

Only the selected saved profile's connection mode is changed. No credentials are
read, displayed, exported, or transmitted.
"""
from __future__ import annotations

import platform
import subprocess
from dataclasses import dataclass

import site_wifi


@dataclass(frozen=True)
class AutoConnectProfile:
    name: str
    mode: str


class AutoConnectManagerError(RuntimeError):
    """Raised when profile auto-connect settings cannot be read or changed."""


def normalize_mode(value: str) -> str:
    text = str(value or "").strip().casefold()
    if text in {"auto", "automatic", "automatically"} or "automatically" in text:
        return "auto"
    if text in {"manual", "user"} or "manually" in text:
        return "manual"
    return "unknown"


def validate_profile_name(name: str) -> str:
    if not isinstance(name, str):
        raise ValueError("Choose a valid saved Wi-Fi profile.")
    value = name.strip()
    if not value or len(value) > 256 or any(ord(char) < 32 for char in value):
        raise ValueError("Choose a valid saved Wi-Fi profile.")
    return value


def list_profiles() -> list[AutoConnectProfile]:
    if platform.system() != "Windows":
        raise AutoConnectManagerError("Saved Wi-Fi profiles can only be managed on Windows.")
    try:
        overview = site_wifi.get_network_overview()
    except Exception as error:
        raise AutoConnectManagerError(f"Could not read saved Wi-Fi profiles: {error}") from error
    return [
        AutoConnectProfile(name=item.name, mode=normalize_mode(item.connection_mode))
        for item in overview.networks
    ]


def _run_netsh(args: list[str]) -> str:
    try:
        result = subprocess.run(
            ["netsh.exe", *args], capture_output=True, text=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise AutoConnectManagerError(f"Could not run Windows Wi-Fi profile command: {error}") from error
    if result.returncode:
        detail = (result.stderr or result.stdout or "Windows rejected the profile change.").strip()
        raise AutoConnectManagerError(detail)
    return result.stdout


def set_auto_connect(profile_name: str, enabled: bool) -> None:
    """Set one profile to automatic or manual connection; never connects immediately."""
    if platform.system() != "Windows":
        raise AutoConnectManagerError("Saved Wi-Fi profiles can only be managed on Windows.")
    if not isinstance(enabled, bool):
        raise ValueError("Auto-connect setting must be enabled or disabled.")
    name = validate_profile_name(profile_name)
    # Verify the target is an existing saved profile before changing it.
    try:
        names = site_wifi.list_profile_names()
    except Exception as error:
        raise AutoConnectManagerError(f"Could not verify the saved profile: {error}") from error
    if not any(existing.casefold() == name.casefold() for existing in names):
        raise AutoConnectManagerError("That profile is not saved on this computer.")
    mode = "auto" if enabled else "manual"
    _run_netsh([
        "wlan", "set", "profileparameter", f"name={name}",
        f"connectionmode={mode}",
    ])
