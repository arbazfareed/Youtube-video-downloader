"""Owner-authorized Wi-Fi credential recovery workflow.

This module identifies a target from broadcast metadata and tracks explicit owner
authorization and available recovery sources. It never guesses, cracks, probes, or
stores a Wi-Fi password. BSSID/channel data cannot reveal a credential.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum


_BSSID_RE = re.compile(r"^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$", re.IGNORECASE)


class RecoveryStatus(str, Enum):
    NEEDS_AUTHORIZATION = "Needs owner authorization"
    TARGET_NOT_FOUND = "Target not found nearby"
    TARGET_AMBIGUOUS = "Multiple matching access points"
    SOURCE_REQUIRED = "Owner recovery source required"
    CREDENTIAL_AVAILABLE = "Credential available from an authorized source"
    VERIFICATION_REQUIRED = "Credential found; verification required"
    VERIFIED = "Verification successful"
    UNAVAILABLE = "Recovery unavailable"


@dataclass(frozen=True)
class WifiRecoveryTarget:
    ssid: str = ""
    bssid: str = ""
    channel: str = ""

    def normalized(self) -> "WifiRecoveryTarget":
        ssid = self.ssid.strip()
        bssid = self.bssid.strip().lower().replace("-", ":")
        channel = self.channel.strip()
        if bssid and not _BSSID_RE.fullmatch(bssid):
            raise ValueError("Enter a valid BSSID (for example 10:20:30:40:50:60).")
        if channel and (not channel.isdigit() or not 1 <= int(channel) <= 233):
            raise ValueError("Enter a valid Wi-Fi channel from 1 to 233.")
        if not (ssid or bssid or channel):
            raise ValueError("Enter an SSID, BSSID, or channel.")
        return WifiRecoveryTarget(ssid=ssid, bssid=bssid, channel=channel)


@dataclass(frozen=True)
class TargetMatch:
    ssid: str
    bssid: str
    channel: str
    authentication: str
    signal: str


@dataclass
class RecoverySession:
    target: WifiRecoveryTarget
    owner_name: str
    owner_authorized: bool
    authorization_note: str = ""
    source_status: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.target = self.target.normalized()
        self.owner_name = self.owner_name.strip()
        if not self.owner_authorized:
            raise ValueError("The network owner must explicitly authorize recovery.")
        if not self.owner_name:
            raise ValueError("Enter the network owner's name or identifying label.")
        self.authorization_note = self.authorization_note.strip()


def match_nearby_target(target: WifiRecoveryTarget, networks) -> list[TargetMatch]:
    """Match only supplied scan metadata; never initiate a connection."""
    target = target.normalized()
    matches: list[TargetMatch] = []
    for network in networks:
        ssid_ok = not target.ssid or network.name.casefold() == target.ssid.casefold()
        bssids = tuple(str(value).lower().replace("-", ":") for value in network.bssids)
        bssid_ok = not target.bssid or target.bssid in bssids
        channel_ok = not target.channel or str(network.channel).strip() == target.channel
        if ssid_ok and bssid_ok and channel_ok:
            for bssid in (bssids or ("",)):
                if target.bssid and bssid != target.bssid:
                    continue
                matches.append(TargetMatch(
                    ssid=network.name,
                    bssid=bssid,
                    channel=str(network.channel or ""),
                    authentication=str(network.authentication or ""),
                    signal=str(network.signal or ""),
                ))
    return matches


def local_profile_source_status(target: WifiRecoveryTarget, saved_profile_names) -> str:
    """Report only whether this PC has a matching profile; never read key material."""
    if not target.ssid:
        return "SSID required to check this computer's saved profiles"
    found = any(str(name).strip().casefold() == target.ssid.casefold()
                for name in saved_profile_names)
    return ("Saved profile exists on this computer (password remains hidden)"
            if found else "No matching saved profile on this computer")


def recovery_status(
    *,
    authorized: bool,
    match_count: int,
    source_available: bool = False,
    credential_found: bool = False,
    verified: bool = False,
    credential_retrieved_by_owner: bool = False,
    connection_verified_by_owner: bool = False,
) -> RecoveryStatus:
    """Return a status based on observed matches and explicit owner attestations.

    The owner-confirmation flags are statements made by the owner in the UI;
    they are not independently verified by this application. No credential is
    accepted, retained, displayed, or transmitted by this workflow.
    """
    if not authorized:
        return RecoveryStatus.NEEDS_AUTHORIZATION
    if match_count == 0:
        return RecoveryStatus.TARGET_NOT_FOUND
    if match_count > 1:
        return RecoveryStatus.TARGET_AMBIGUOUS
    # Keep the original programmatic flags compatible for existing callers.
    if verified:
        return RecoveryStatus.VERIFIED
    if credential_found:
        return RecoveryStatus.VERIFICATION_REQUIRED
    if credential_retrieved_by_owner:
        return (
            RecoveryStatus.VERIFIED
            if connection_verified_by_owner
            else RecoveryStatus.VERIFICATION_REQUIRED
        )
    # A connection-confirmation checkbox alone must never imply success.
    if source_available:
        return RecoveryStatus.CREDENTIAL_AVAILABLE
    return RecoveryStatus.SOURCE_REQUIRED
