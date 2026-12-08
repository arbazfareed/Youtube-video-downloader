"""Safe Windows Wi-Fi DNS profile switching for IPv4 adapters."""
from __future__ import annotations

import base64
import ipaddress
import json
import platform
import socket
import subprocess
from collections.abc import Sequence


class WifiDnsProfileError(RuntimeError):
    """Raised when Windows DNS settings cannot be read or changed."""


PRESETS: dict[str, tuple[str, ...]] = {
    "Automatic (DHCP)": (),
    "Cloudflare": ("1.1.1.1", "1.0.0.1"),
    "Google": ("8.8.8.8", "8.8.4.4"),
    "Quad9": ("9.9.9.9", "149.112.112.112"),
    "OpenDNS": ("208.67.222.222", "208.67.220.220"),
}


def _require_windows() -> None:
    if platform.system() != "Windows":
        raise WifiDnsProfileError("Wi-Fi DNS profiles are currently available on Windows only.")


def _run_powershell(script: str) -> str:
    _require_windows()
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            capture_output=True, text=True, timeout=20, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise WifiDnsProfileError(f"Could not run the Windows DNS tool: {error}") from error
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise WifiDnsProfileError(detail or "Windows could not update DNS settings. Administrator permission may be required.")
    return result.stdout.strip()


def _payload_script(payload: dict[str, object], command: str) -> str:
    raw = base64.b64encode(json.dumps(payload).encode("utf-8")).decode("ascii")
    return (
        "$ErrorActionPreference = 'Stop'; "
        f"$cfg = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{raw}')) | ConvertFrom-Json; "
        + command
    )


def _validate_interface(interface: str) -> str:
    if not isinstance(interface, str):
        raise ValueError("Wi-Fi adapter name must be text.")
    value = interface.strip()
    if not value or len(value) > 256 or any(ord(char) < 32 for char in value):
        raise ValueError("Wi-Fi adapter name is empty, too long, or contains control characters.")
    return value


def validate_dns_servers(servers: Sequence[str]) -> list[str]:
    if isinstance(servers, (str, bytes)) or not isinstance(servers, Sequence):
        raise ValueError("DNS servers must be a list of IPv4 addresses.")
    values: list[str] = []
    for raw in servers:
        if not isinstance(raw, str):
            raise ValueError("Each DNS server must be an IPv4 address.")
        try:
            address = ipaddress.ip_address(raw.strip())
        except ValueError as error:
            raise ValueError(f"Invalid DNS server address: {raw}") from error
        if address.version != 4:
            raise ValueError("Only IPv4 DNS servers are supported by this manager.")
        normalized = str(address)
        if normalized in values:
            raise ValueError("Duplicate DNS server addresses are not allowed.")
        values.append(normalized)
    if len(values) > 4:
        raise ValueError("Choose no more than four DNS servers.")
    return values


def parse_interfaces(payload: str) -> list[str]:
    if not payload or not payload.strip():
        return []
    raw = json.loads(payload)
    values = raw if isinstance(raw, list) else [raw]
    result: list[str] = []
    seen: set[str] = set()
    for item in values:
        value = str(item or "").strip()
        key = value.casefold()
        if value and key not in seen:
            result.append(value)
            seen.add(key)
    return result


def parse_dns_settings(payload: str) -> dict[str, object]:
    if not payload or not payload.strip():
        return {"interface": "", "servers": []}
    raw = json.loads(payload)
    if not isinstance(raw, dict):
        raise ValueError("Windows returned an invalid DNS settings response.")
    interface = str(raw.get("interface") or "").strip()
    servers = validate_dns_servers(raw.get("servers") or [])
    return {"interface": interface, "servers": servers}


def list_wifi_interfaces() -> list[str]:
    script = (
        "$items = @(Get-NetAdapter -ErrorAction Stop | "
        "Where-Object { $_.Status -eq 'Up' -and $_.NdisPhysicalMedium -eq 9 } | "
        "Select-Object -ExpandProperty Name); "
        "$items | ConvertTo-Json -Compress"
    )
    return parse_interfaces(_run_powershell(script))


def read_dns_settings(interface: str) -> dict[str, object]:
    name = _validate_interface(interface)
    script = _payload_script(
        {"interface": name},
        "$adapter = Get-NetAdapter -ErrorAction Stop | Where-Object { $_.Name -ceq $cfg.interface } | Select-Object -First 1; "
        "if (-not $adapter) { throw 'Wi-Fi adapter was not found.' }; "
        "$registryPath = 'HKLM:\\SYSTEM\\CurrentControlSet\\Services\\Tcpip\\Parameters\\Interfaces\\' + $adapter.InterfaceGuid; "
        "$entry = Get-ItemProperty -LiteralPath $registryPath -Name NameServer -ErrorAction SilentlyContinue; "
        "$servers = @(); if ($entry -and $entry.NameServer) { "
        "$servers = @(Get-DnsClientServerAddress -InterfaceAlias $cfg.interface -AddressFamily IPv4 -ErrorAction Stop | "
        "Select-Object -First 1 -ExpandProperty ServerAddresses) }; "
        "[pscustomobject]@{ interface = $cfg.interface; servers = @($servers) } | ConvertTo-Json -Compress",
    )
    return parse_dns_settings(_run_powershell(script))


def _write_dns_settings(interface: str, servers: Sequence[str]) -> None:
    payload = {"interface": interface, "servers": list(servers)}
    if servers:
        command = (
            "Set-DnsClientServerAddress -InterfaceAlias $cfg.interface "
            "-ServerAddresses @($cfg.servers) -ErrorAction Stop; "
        )
    else:
        command = (
            "Set-DnsClientServerAddress -InterfaceAlias $cfg.interface "
            "-ResetServerAddresses -ErrorAction Stop; "
        )
    command += "'DNS settings updated.'"
    _run_powershell(_payload_script(payload, command))


def apply_dns_profile(interface: str, servers: Sequence[str]) -> dict[str, object]:
    """Apply static IPv4 DNS or restore DHCP DNS; rollback on failure."""
    name = _validate_interface(interface)
    requested = validate_dns_servers(servers)
    previous = read_dns_settings(name)
    if requested == previous["servers"]:
        return previous
    try:
        _write_dns_settings(name, requested)
        return read_dns_settings(name)
    except Exception as error:
        try:
            _write_dns_settings(name, previous["servers"])
        except Exception as rollback_error:
            raise WifiDnsProfileError(
                f"DNS update failed ({error}) and automatic rollback also failed ({rollback_error}). "
                "Check Windows adapter DNS settings before retrying."
            ) from error
        raise WifiDnsProfileError(
            f"DNS update failed; the previous IPv4 DNS configuration was restored: {error}"
        ) from error


def test_dns_resolution(hostname: str = "example.com") -> list[str]:
    """Check whether the system resolver can resolve a fixed safe test hostname."""
    if hostname != "example.com":
        raise ValueError("Only the built-in example.com DNS test is supported.")
    try:
        results = socket.getaddrinfo(hostname, None, family=socket.AF_INET, type=socket.SOCK_STREAM)
    except OSError as error:
        raise WifiDnsProfileError(f"DNS resolution failed for {hostname}: {error}") from error
    return sorted({item[4][0] for item in results})
