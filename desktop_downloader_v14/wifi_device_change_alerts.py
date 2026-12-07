"""Session-only change alerts for snapshots of this PC's existing ARP cache.

An ARP cache is incomplete and volatile. Changes are observations, not proof of
an intruder or a complete list of devices on the router.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping


def _normalize_mac(value: str) -> str:
    return str(value or "").strip().replace("-", ":").upper()


def normalize_snapshot(devices: Iterable[Mapping]) -> dict[str, dict]:
    """Index valid device records by normalized MAC address."""
    result = {}
    for item in devices or ():
        if not isinstance(item, Mapping):
            continue
        mac = _normalize_mac(item.get("mac_address", ""))
        parts = mac.split(":")
        if len(parts) != 6 or any(len(part) != 2 or any(c not in "0123456789ABCDEF" for c in part) for part in parts):
            continue
        ip = str(item.get("ip_address", "")).strip()
        if not ip:
            continue
        result[mac] = {
            "mac_address": mac,
            "ip_address": ip,
            "entry_type": str(item.get("entry_type", "unknown")).lower(),
        }
    return result


def compare_snapshots(baseline: Iterable[Mapping], current: Iterable[Mapping]) -> dict:
    """Return devices newly seen, no longer visible, and IP changes."""
    before = normalize_snapshot(baseline).copy()
    after = normalize_snapshot(current).copy()
    newly_seen = [after[key] for key in sorted(after.keys() - before.keys())]
    no_longer_seen = [before[key] for key in sorted(before.keys() - after.keys())]
    ip_changes = []
    for mac in sorted(before.keys() & after.keys()):
        if before[mac]["ip_address"] != after[mac]["ip_address"]:
            ip_changes.append({
                "mac_address": mac,
                "old_ip": before[mac]["ip_address"],
                "new_ip": after[mac]["ip_address"],
            })
    return {
        "newly_seen": newly_seen,
        "no_longer_seen": no_longer_seen,
        "ip_changes": ip_changes,
        "baseline_count": len(before),
        "current_count": len(after),
    }


def build_report(result: Mapping) -> list[str]:
    lines = [
        "Local Network Device Change Report",
        f"Baseline ARP entries: {int(result.get('baseline_count', 0))}",
        f"Current ARP entries: {int(result.get('current_count', 0))}",
        f"Newly observed: {len(result.get('newly_seen', []))}",
        f"No longer visible: {len(result.get('no_longer_seen', []))}",
        f"IP address changes: {len(result.get('ip_changes', []))}",
    ]
    for item in result.get("newly_seen", []):
        lines.append(f"NEWLY OBSERVED: {item['ip_address']} | {item['mac_address']} | {item['entry_type']}")
    for item in result.get("no_longer_seen", []):
        lines.append(f"NO LONGER VISIBLE: {item['ip_address']} | {item['mac_address']}")
    for item in result.get("ip_changes", []):
        lines.append(f"IP CHANGED: {item['mac_address']} | {item['old_ip']} -> {item['new_ip']}")
    if not any(result.get(key) for key in ("newly_seen", "no_longer_seen", "ip_changes")):
        lines.append("No changes were found between these two ARP-cache snapshots.")
    lines.extend([
        "A newly observed device is not proof of an intruder. It may be a household device, guest, randomized MAC address, or normal cache refresh.",
        "A device no longer visible may be asleep, disconnected, or simply absent from this PC's ARP cache.",
        "This compares only two snapshots of this computer's existing ARP cache; it is not a complete router client list or continuous monitor.",
        "No devices are probed, ports scanned, traffic inspected, or credentials accessed. The baseline exists only while this window is open.",
    ])
    return lines
