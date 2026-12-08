"""Safe management of Windows saved Wi-Fi profile priority."""
from __future__ import annotations
import platform
import re
import subprocess
from collections.abc import Sequence

class WifiProfilePriorityError(RuntimeError):
    """Raised when Windows cannot read or update saved Wi-Fi profile order."""

_INTERFACE_LINE = re.compile(r"^\s*Name\s*:\s*(.+?)\s*$", re.MULTILINE | re.IGNORECASE)
_PROFILE_LINE = re.compile(r"^\s*All User Profile\s*:\s*(.+?)\s*$", re.MULTILINE | re.IGNORECASE)

def _run(args: list[str]) -> str:
    if platform.system() != "Windows":
        raise WifiProfilePriorityError("Saved Wi-Fi profile priority is only available on Windows.")
    try:
        result = subprocess.run(["netsh", *args], capture_output=True, text=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as error:
        raise WifiProfilePriorityError(f"Could not run the Windows Wi-Fi tool: {error}") from error
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise WifiProfilePriorityError(detail or "Windows could not update Wi-Fi profile priority.")
    return result.stdout

def _validate_name(value: str, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be text.")
    value = value.strip()
    if not value or len(value) > 256 or any(ord(char) < 32 for char in value):
        raise ValueError(f"{label} is empty, too long, or contains control characters.")
    return value

def parse_interfaces(output: str) -> list[str]:
    names, seen = [], set()
    for raw in _INTERFACE_LINE.findall(output):
        name, key = raw.strip(), raw.strip().casefold()
        if name and key not in seen:
            names.append(name)
            seen.add(key)
    return names

def parse_profile_order(output: str) -> list[str]:
    names, seen = [], set()
    for raw in _PROFILE_LINE.findall(output):
        name, key = raw.strip(), raw.strip().casefold()
        if name and key not in seen:
            names.append(name)
            seen.add(key)
    return names

def list_interfaces() -> list[str]:
    return parse_interfaces(_run(["wlan", "show", "interfaces"]))

def list_profiles(interface: str) -> list[str]:
    interface = _validate_name(interface, "Interface name")
    return parse_profile_order(_run(["wlan", "show", "profiles", f"interface={interface}"]))

def _apply_order(interface: str, names: Sequence[str]) -> None:
    for priority, name in enumerate(names, start=1):
        _run(["wlan", "set", "profileorder", f"name={name}", f"interface={interface}", f"priority={priority}"])

def set_profile_order(interface: str, ordered_names: Sequence[str]) -> list[str]:
    """Set a complete permutation of saved profiles; best-effort rollback on failure."""
    interface = _validate_name(interface, "Interface name")
    if isinstance(ordered_names, (str, bytes)) or not isinstance(ordered_names, Sequence):
        raise ValueError("Profile order must be a sequence of saved profile names.")
    requested = [_validate_name(name, "Profile name") for name in ordered_names]
    folded = [name.casefold() for name in requested]
    if len(set(folded)) != len(folded):
        raise ValueError("Profile order contains duplicate network names.")
    current = list_profiles(interface)
    if len(requested) != len(current) or set(folded) != {name.casefold() for name in current}:
        raise ValueError("The new order must contain every saved profile for this adapter exactly once.")
    if requested == current:
        return current
    try:
        _apply_order(interface, requested)
    except Exception as error:
        try:
            _apply_order(interface, current)
        except Exception as rollback_error:
            raise WifiProfilePriorityError(
                f"Could not apply the new order ({error}); restoring the previous order also failed "
                f"({rollback_error}). Refresh the profile list and check Windows Wi-Fi settings."
            ) from error
        raise WifiProfilePriorityError(
            f"Could not apply the new order; the previous order was restored: {error}"
        ) from error
    return requested
