"""Read the Wi-Fi networks and passwords Windows has already saved on this computer.

This only ever reads what Windows itself stores for networks this computer has connected to and
remembered; it cannot retrieve a password for a network nobody on this computer has joined, and it
only works on Windows (``netsh`` is a Windows tool). Nothing is sent anywhere; every password stays
on this computer.
"""
from __future__ import annotations

import platform
import re
import subprocess
from dataclasses import dataclass

_PROFILE_LINE = re.compile(r"^\s*All User Profile\s*:\s*(.+?)\s*$", re.MULTILINE)
_KEY_LINE = re.compile(r"^\s*Key Content\s*:\s*(.+?)\s*$", re.MULTILINE)


@dataclass
class WifiNetwork:
    name: str
    password: str | None       # None if Windows has the profile but no saved password (an open network)


class WifiUnavailable(Exception):
    """Raised when this is not a Windows computer, or ``netsh`` could not be run."""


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


def list_profile_names() -> list[str]:
    """Every Wi-Fi network name (profile) Windows remembers on this computer."""
    if not is_supported():
        raise WifiUnavailable("Saved Wi-Fi passwords can only be read on Windows.")
    return _PROFILE_LINE.findall(_run(["wlan", "show", "profiles"]))


def reveal_password(name: str) -> WifiNetwork:
    """The saved password for one network, read only when the person asks for that one network."""
    if not is_supported():
        raise WifiUnavailable("Saved Wi-Fi passwords can only be read on Windows.")
    output = _run(["wlan", "show", "profile", f"name={name}", "key=clear"])
    match = _KEY_LINE.search(output)
    return WifiNetwork(name=name, password=match.group(1) if match else None)
