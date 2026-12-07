"""Passive snapshot of IPv4 devices already present in the local ARP cache."""
from __future__ import annotations
import re, subprocess
_ROW=re.compile(r"(?P<ip>(?:\d{1,3}\.){3}\d{1,3})\s+(?P<mac>(?:[0-9a-fA-F]{2}[-:]){5}[0-9a-fA-F]{2})\s+(?P<kind>dynamic|static)",re.I)
def parse_arp_table(output: str) -> list[dict[str,str]]:
    devices={}
    for m in _ROW.finditer(output or ""):
        ip=m.group("ip"); parts=ip.split(".")
        if not all(p.isdigit() and 0<=int(p)<=255 for p in parts) or ip.startswith(("0.","224.","239.","255.")): continue
        devices[ip]={"ip_address":ip,"mac_address":m.group("mac").replace("-",":").upper(),"entry_type":m.group("kind").lower()}
    return sorted(devices.values(),key=lambda d:tuple(map(int,d["ip_address"].split("."))))
def read_local_arp_cache() -> list[dict[str,str]]:
    result=subprocess.run(["arp","-a"],capture_output=True,text=True,timeout=10,check=False,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    if result.returncode: raise RuntimeError(result.stderr.strip() or "Could not read local ARP cache.")
    return parse_arp_table(result.stdout)
def build_report(devices: list[dict[str,str]]) -> list[str]:
    lines=["Local Network Device Inventory",f"Recently observed devices in this PC's ARP cache: {len(devices)}"]
    if not devices: lines.append("No recently observed IPv4 devices were found.")
    for d in devices: lines.append(f"IP: {d['ip_address']} | MAC: {d['mac_address']} | Entry: {d['entry_type']}")
    return lines+["This is not a complete router client list; sleeping or unobserved devices may be absent.","A MAC address alone does not reliably identify a device owner or manufacturer.","No devices were probed, no ports were scanned, and no traffic or passwords were inspected."]
