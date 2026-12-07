"""Read-only snapshots and comparisons of local Windows gateway/DNS settings."""
from __future__ import annotations
import json
import platform
import subprocess
from collections.abc import Mapping

def parse_configuration(payload: str) -> list[dict[str, object]]:
    """Parse Get-NetIPConfiguration JSON into stable interface records."""
    if not payload or not payload.strip():
        return []
    raw=json.loads(payload)
    records=raw if isinstance(raw,list) else [raw]
    result=[]
    for item in records:
        if not isinstance(item,Mapping): continue
        alias=str(item.get("InterfaceAlias") or "").strip()
        if not alias: continue
        gateway=item.get("IPv4DefaultGateway") or []
        if isinstance(gateway,Mapping): gateway=[gateway]
        gateways=sorted({str(x.get("NextHop") or "").strip() for x in gateway if isinstance(x,Mapping) and x.get("NextHop")})
        dns=item.get("DNSServer") or {}
        servers=dns.get("ServerAddresses") or [] if isinstance(dns,Mapping) else dns
        if isinstance(servers,str): servers=[servers]
        dns_servers=sorted({str(x).strip() for x in servers if str(x).strip()})
        addresses=item.get("IPv4Address") or []
        if isinstance(addresses,Mapping): addresses=[addresses]
        ipv4=sorted({str(x.get("IPAddress") or "").strip() for x in addresses if isinstance(x,Mapping) and x.get("IPAddress")})
        result.append({"interface":alias,"ipv4_addresses":ipv4,"gateways":gateways,"dns_servers":dns_servers})
    return sorted(result,key=lambda x:str(x["interface"]).casefold())

def read_network_configuration() -> list[dict[str,object]]:
    """Read active adapter IP, gateway and DNS metadata; never changes settings."""
    if platform.system()!="Windows": raise RuntimeError("Gateway and DNS snapshots are currently supported on Windows only.")
    script=("Get-NetIPConfiguration -ErrorAction Stop | Where-Object { $_.NetAdapter.Status -eq 'Up' } | "
    "ForEach-Object { [pscustomobject]@{ InterfaceAlias=$_.InterfaceAlias; "
    "IPv4Address=@($_.IPv4Address | ForEach-Object { [pscustomobject]@{ IPAddress=$_.IPAddress } }); "
    "IPv4DefaultGateway=@($_.IPv4DefaultGateway | ForEach-Object { [pscustomobject]@{ NextHop=$_.NextHop } }); "
    "DNSServer=[pscustomobject]@{ ServerAddresses=@($_.DNSServer.ServerAddresses) } } } | ConvertTo-Json -Depth 5 -Compress")
    completed=subprocess.run(["powershell","-NoProfile","-NonInteractive","-Command",script],capture_output=True,text=True,timeout=12,check=False,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    if completed.returncode: raise RuntimeError(completed.stderr.strip() or "Windows could not read network configuration.")
    return parse_configuration(completed.stdout)

def compare_configurations(before:list[Mapping],after:list[Mapping])->dict:
    """Compare interfaces and identify gateway, DNS, or address changes."""
    old={str(x.get("interface","")).casefold():x for x in before if x.get("interface")}
    new={str(x.get("interface","")).casefold():x for x in after if x.get("interface")}
    changes=[]
    for key in sorted(old.keys()|new.keys()):
        a,b=old.get(key),new.get(key)
        if a is None: changes.append({"interface":b["interface"],"kind":"interface_added"}); continue
        if b is None: changes.append({"interface":a["interface"],"kind":"interface_removed"}); continue
        for field,kind in (("gateways","gateway_changed"),("dns_servers","dns_changed"),("ipv4_addresses","address_changed")):
            av=sorted(str(v) for v in a.get(field,[])); bv=sorted(str(v) for v in b.get(field,[]))
            if av!=bv: changes.append({"interface":b["interface"],"kind":kind,"before":av,"after":bv})
    return {"changes":changes,"baseline_interfaces":len(old),"current_interfaces":len(new)}

def build_report(result:Mapping)->list[str]:
    changes=result.get("changes",[])
    lines=["Gateway & DNS Change Report",f"Baseline interfaces: {int(result.get('baseline_interfaces',0))}",f"Current interfaces: {int(result.get('current_interfaces',0))}",f"Changes detected: {len(changes)}"]
    labels={"gateway_changed":"DEFAULT GATEWAY CHANGED","dns_changed":"DNS SERVER LIST CHANGED","address_changed":"LOCAL IP ADDRESS CHANGED","interface_added":"INTERFACE APPEARED","interface_removed":"INTERFACE DISAPPEARED"}
    for item in changes:
        lines.append(f"{labels.get(item['kind'],item['kind'])}: {item['interface']}")
        if "before" in item: lines.extend([f"  Before: {', '.join(item['before']) or '(none)'}",f"  After: {', '.join(item['after']) or '(none)'}"])
    if not changes: lines.append("No gateway, DNS, address, or interface changes were found.")
    return lines+["A changed gateway or DNS server is an observation, not proof of an attack; DHCP renewals, VPNs, adapter changes, and router updates can cause changes.","Compare only after confirming network and VPN state. If a change is unexpected, check router and Windows adapter settings.","This reads local adapter configuration only. It does not inspect traffic, contact DNS servers, change settings, or verify whether a server is trustworthy.","Snapshots are held in memory only while this window is open."]
