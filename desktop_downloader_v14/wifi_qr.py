"""Build Wi-Fi QR payloads for networks the user is authorized to share.

The payload contains credentials when a secured network is selected. Callers
must keep it local and explain that anyone scanning the QR can join the Wi-Fi.
"""
from __future__ import annotations

import qrcode


def _escape_field(value: str) -> str:
    """Escape characters reserved by the common WIFI: QR payload format."""
    return "".join("\\" + char if char in "\\\\;,:\"" else char for char in value)


def build_wifi_qr_payload(ssid: str, password: str | None, authentication: str) -> str:
    """Return a standards-compatible WIFI: payload without storing credentials."""
    if not isinstance(ssid, str) or not ssid:
        raise ValueError("A non-empty Wi-Fi network name is required.")
    auth = (authentication or "").strip().casefold()
    if any(token in auth for token in ("open", "none")):
        if password:
            raise ValueError("An open network must not include a password.")
        security, secret = "nopass", ""
    elif "wep" in auth:
        if not password:
            raise ValueError("The selected WEP profile has no saved password.")
        security, secret = "WEP", password
    elif "wpa" in auth and "enterprise" not in auth:
        if not password:
            raise ValueError("The selected network has no saved password.")
        security, secret = "WPA", password
    else:
        raise ValueError(
            "This network uses an unsupported or enterprise security mode; "
            "a standard Wi-Fi QR code cannot safely represent it."
        )
    return f"WIFI:T:{security};S:{_escape_field(ssid)};P:{_escape_field(secret)};;"


def make_wifi_qr_image(payload: str):
    """Create an in-memory QR image; callers decide how and where to display it."""
    if not isinstance(payload, str) or not payload.startswith("WIFI:"):
        raise ValueError("A valid Wi-Fi QR payload is required.")
    return qrcode.make(payload)
