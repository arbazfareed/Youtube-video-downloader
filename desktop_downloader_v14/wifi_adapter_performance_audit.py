"""Read-only audit of Windows network-adapter performance settings."""
from __future__ import annotations

import json
import subprocess


def _rows(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def parse_adapter_settings(output: str) -> list[dict[str, object]]:
    if not output or not output.strip():
        return []
    payload = json.loads(output)
    if not isinstance(payload, dict):
        raise ValueError("Unexpected adapter settings format.")
    advanced = _rows(payload.get("Advanced"))
    power = _rows(payload.get("Power"))
    by_name = {}
    for item in power:
        if isinstance(item, dict):
            name = str(item.get("Name") or "").strip()
            if name:
                by_name[name.casefold()] = item
    result = []
    for item in advanced:
        if not isinstance(item, dict):
            continue
        name = str(item.get("Name") or "").strip()
        display = str(item.get("DisplayName") or "").strip()
        value = str(item.get("DisplayValue") or "").strip()
        keyword = str(item.get("RegistryKeyword") or "").strip()
        if not name:
            continue
        row = next((entry for entry in result if entry["name"].casefold() == name.casefold()), None)
        if row is None:
            power_row = by_name.get(name.casefold(), {})
            row = {
                "name": name,
                "power_management": str(power_row.get("AllowComputerToTurnOffDevice") or "Not reported"),
                "selective_suspend": str(power_row.get("SelectiveSuspend") or "Not reported"),
                "properties": [],
            }
            result.append(row)
        row["properties"].append({
            "name": display or keyword or "Unlabelled setting",
            "keyword": keyword,
            "value": value or "Not reported",
        })
    for name, item in by_name.items():
        if not any(row["name"].casefold() == name for row in result):
            result.append({
                "name": str(item.get("Name") or "Unknown"),
                "power_management": str(item.get("AllowComputerToTurnOffDevice") or "Not reported"),
                "selective_suspend": str(item.get("SelectiveSuspend") or "Not reported"),
                "properties": [],
            })
    return sorted(result, key=lambda row: str(row["name"]).casefold())


def read_adapter_settings() -> list[dict[str, object]]:
    """Read adapter power and advanced properties; never changes device settings."""
    script = (
        "$w = @(Get-NetAdapter -Physical -ErrorAction Stop | "
        "Where-Object {$_.NdisPhysicalMedium -eq 9 -or $_.Name -match 'Wi-?Fi|Wireless|WLAN' "
        "-or $_.InterfaceDescription -match 'Wi-?Fi|Wireless|WLAN'}); "
        "$n = @($w | ForEach-Object {$_.Name}); "
        "$a = @(); $p = @(); "
        "if ($n.Count -gt 0) { "
        "$a = @(Get-NetAdapterAdvancedProperty -Name $n -ErrorAction Stop | "
        "Select-Object Name,DisplayName,DisplayValue,RegistryKeyword); "
        "$p = @(Get-NetAdapterPowerManagement -Name $n -ErrorAction SilentlyContinue | "
        "Select-Object Name,AllowComputerToTurnOffDevice,SelectiveSuspend,DeviceSleepOnDisconnect) "
        "}; @{Advanced=$a;Power=$p} | ConvertTo-Json -Depth 5 -Compress"
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, text=True, timeout=20, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "Could not read adapter performance settings.")
    return parse_adapter_settings(result.stdout)


def _classify_power(value: str) -> str:
    folded = value.casefold()
    if folded in {"disabled", "false", "no", "0"}:
        return "Windows is not allowed to power down this adapter through this setting."
    if folded in {"enabled", "true", "yes", "1"}:
        return "Windows may power down this adapter to save energy; this can affect wake-up responsiveness on some systems."
    return "Power-management state was not reported clearly."


def build_report(adapters: list[dict[str, object]]) -> list[str]:
    lines = ["Wi-Fi Adapter Performance Audit", f"Network adapters assessed: {len(adapters)}"]
    if not adapters:
        lines.append("Windows did not return adapter settings. Some drivers do not expose advanced properties.")
    for adapter in adapters:
        name = str(adapter.get("name") or "Unknown")
        power = str(adapter.get("power_management") or "Not reported")
        lines.append(
            f"{name}\nAllow Windows to power down adapter: {power}\n{_classify_power(power)}"
        )
        selective = str(adapter.get("selective_suspend") or "Not reported")
        if selective != "Not reported":
            lines.append(f"Selective suspend: {selective}")
        properties = adapter.get("properties") or []
        if properties:
            lines.append("Driver-exposed advanced settings:")
            for prop in properties:
                if isinstance(prop, dict):
                    lines.append(f"  {prop.get('name', 'Setting')}: {prop.get('value', 'Not reported')}")
        else:
            lines.append("No advanced driver properties were exposed for this adapter.")
    lines.extend([
        "Review roaming, preferred-band, transmit-power, and power-saving values against the adapter manufacturer's guidance and your needs.",
        "This report is read-only. It does not modify registry values, power plans, drivers, or adapter settings.",
        "Available settings vary by adapter model, driver, and Windows version; missing values are reported as unavailable.",
    ])
    return lines
