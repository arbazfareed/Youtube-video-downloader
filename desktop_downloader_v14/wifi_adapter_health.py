"""Read-only local network adapter and signed-driver inventory for Windows."""
from __future__ import annotations

import json
import subprocess


def _as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def parse_adapter_inventory(output: str) -> list[dict[str, str]]:
    if not output or not output.strip():
        return []
    payload = json.loads(output)
    if not isinstance(payload, dict):
        raise ValueError("Unexpected adapter inventory format.")
    adapters = _as_list(payload.get("Adapters"))
    drivers = _as_list(payload.get("Drivers"))
    normalized_drivers = []
    for driver in drivers:
        if isinstance(driver, dict):
            normalized_drivers.append({
                "name": str(driver.get("DeviceName") or "").strip(),
                "version": str(driver.get("DriverVersion") or "").strip(),
                "date": str(driver.get("DriverDate") or "").strip(),
                "manufacturer": str(driver.get("Manufacturer") or "").strip(),
            })
    result = []
    for adapter in adapters:
        if not isinstance(adapter, dict):
            continue
        name = str(adapter.get("Name") or "").strip()
        description = str(adapter.get("InterfaceDescription") or "").strip()
        if not name:
            continue
        match = next((d for d in normalized_drivers
                      if d["name"] and (d["name"].casefold() == description.casefold()
                      or d["name"].casefold() in description.casefold()
                      or description.casefold() in d["name"].casefold())), {})
        result.append({
            "name": name,
            "description": description,
            "status": str(adapter.get("Status") or "Unknown").strip(),
            "link_speed": str(adapter.get("LinkSpeed") or "Not reported").strip(),
            "mac_address": str(adapter.get("MacAddress") or "Not reported").strip(),
            "driver_version": match.get("version", "Not matched"),
            "driver_date": match.get("date", "Not matched"),
            "manufacturer": match.get("manufacturer", "Not matched"),
        })
    return sorted(result, key=lambda row: row["name"].casefold())


def read_adapter_inventory() -> list[dict[str, str]]:
    """Read local physical adapter and signed driver metadata; no settings changed."""
    script = (
        "$a = @(Get-NetAdapter -Physical -ErrorAction Stop | "
        "Select-Object Name,InterfaceDescription,Status,LinkSpeed,MacAddress); "
        "$d = @(Get-CimInstance Win32_PnPSignedDriver -ErrorAction Stop | "
        "Where-Object {$_.DeviceClass -eq 'NET'} | "
        "Select-Object DeviceName,DriverVersion,DriverDate,Manufacturer); "
        "@{Adapters=$a;Drivers=$d} | ConvertTo-Json -Depth 4 -Compress"
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, text=True, timeout=15, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "Could not read adapter details.")
    return parse_adapter_inventory(result.stdout)


def build_report(adapters: list[dict[str, str]]) -> list[str]:
    lines = ["Network Adapter & Driver Details", f"Physical adapters found: {len(adapters)}"]
    if not adapters:
        lines.append("Windows returned no physical network adapters.")
    for item in adapters:
        status = item.get("status", "Unknown")
        advice = ("Adapter is reported as Up." if status.casefold() == "up"
                  else "Adapter is not reported as Up; check cable, Wi-Fi switch, or Device Manager.")
        lines.append(
            f"{item.get('name', 'Unknown')} ({status})\n"
            f"Device: {item.get('description', 'Not reported')}\n"
            f"Link speed: {item.get('link_speed', 'Not reported')} | "
            f"MAC: {item.get('mac_address', 'Not reported')}\n"
            f"Driver: {item.get('driver_version', 'Not matched')} | "
            f"Date: {item.get('driver_date', 'Not matched')}\n"
            f"Manufacturer: {item.get('manufacturer', 'Not matched')}\n{advice}"
        )
    lines.extend([
        "Driver dates and versions are reported by Windows; this tool does not decide whether a driver is the latest.",
        "This is read-only local metadata. No driver is installed, updated, disabled, or modified.",
        "MAC addresses are local identifiers and do not reliably identify a device owner.",
    ])
    return lines
