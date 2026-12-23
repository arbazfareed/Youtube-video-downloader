"""Offline, device-bound signed license verification."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib import request

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

LICENSE_SETTING_KEY = "premium_license"
LICENSE_ACTIVATED_AT_KEY = "premium_license_activated_at"
LICENSE_ACTIVATED_CODE_KEY = "premium_license_activated_code"
TRIAL_STARTED_AT_KEY = "premium_trial_started_at"
TRIAL_DAYS_KEY = "premium_trial_days"
TRIAL_ENDED_AT_KEY = "premium_trial_ended_at"
LICENSE_GRACE_DAYS_KEY = "premium_license_grace_days"
DEFAULT_TRIAL_DAYS = 14
DEFAULT_LICENSE_GRACE_DAYS = 3
DEVICE_LICENSE_FEATURE = "*"
KNOWN_FEATURES = (
    "premium_monitoring",
    "advanced_exports",
    "advanced_extraction",
    "professional_exports",
    "download_productivity",
    "unattended_scheduler",
    "licensing",
    "api_team_usage",
    "large_scale_batch",
    "ocr_document_workflows",
)

APP_PUBLIC_KEY_PEM = b"""-----BEGIN PUBLIC KEY-----
MCowBQYDK2VwAyEAa+tnMkX2jtAYK1A1fkJ1MI8pMPGCXstNeDaHRJ1hD0U=
-----END PUBLIC KEY-----
"""


class LicenseError(ValueError):
    """A license code cannot be parsed or accepted."""


@dataclass(frozen=True)
class LicenseStatus:
    valid: bool
    device_id: str
    customer: str = ""
    expires: str = ""
    features: tuple[str, ...] = ()
    message: str = ""
    days_remaining: int = 0
    in_grace: bool = False
    trial: bool = False

    def has_feature(self, feature: str) -> bool:
        return self.valid and (
            DEVICE_LICENSE_FEATURE in self.features or feature in self.features
        )


def _base64url_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _base64url_decode(value: str) -> bytes:
    if not value or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise LicenseError("The license code contains invalid characters.")
    padded = value + "=" * ((4 - len(value) % 4) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except ValueError as error:
        raise LicenseError("The license code is not valid base64.") from error


def device_id() -> str:
    """Return a stable, hashed device identifier for this app installation."""
    candidates: list[str] = []
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Cryptography",
            ) as key:
                machine_guid, _kind = winreg.QueryValueEx(key, "MachineGuid")
                candidates.append(str(machine_guid))
        except (OSError, ImportError):
            pass
    for path_text in (
        "/etc/machine-id",
        "/var/lib/dbus/machine-id",
        "/sys/class/dmi/id/product_uuid",
    ):
        path = Path(path_text)
        try:
            value = path.read_text(encoding="ascii").strip()
            if value:
                candidates.append(value)
                break
        except (OSError, UnicodeError):
            pass
    if not candidates:
        candidates.append(str(uuid.getnode()))
        candidates.append(platform.node())
    raw = "\n".join(part.strip().casefold() for part in candidates if part.strip())
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def generate_private_key() -> Ed25519PrivateKey:
    return Ed25519PrivateKey.generate()


def private_key_pem(private_key: Ed25519PrivateKey) -> bytes:
    return private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def public_key_pem(private_key: Ed25519PrivateKey) -> bytes:
    return private_key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )


def issue_license(
    private_key_pem: bytes,
    *,
    target_device: str,
    expires: str,
    features: list[str] | tuple[str, ...] = (),
    customer: str = "",
    issued_at: str | None = None,
) -> str:
    """Create a signed license code using the private issuer key."""
    try:
        private_key = serialization.load_pem_private_key(
            private_key_pem,
            password=None,
        )
    except (TypeError, ValueError) as error:
        raise LicenseError("The issuer private key is invalid.") from error
    if not isinstance(private_key, Ed25519PrivateKey):
        raise LicenseError("The issuer key must be an Ed25519 private key.")
    normalized_device = target_device.strip().casefold()
    if not re.fullmatch(r"[0-9a-f]{32}", normalized_device):
        raise LicenseError("Target device must be a 32-character lowercase SHA-256 identifier.")
    try:
        parsed_expiry = date.fromisoformat(expires)
    except ValueError as error:
        raise LicenseError("Expiry must use YYYY-MM-DD format.") from error
    if parsed_expiry < date.today():
        raise LicenseError("Expiry cannot be in the past.")
    normalized_features = tuple(
        sorted({str(feature).strip() for feature in features if str(feature).strip()})
    )
    payload = {
        "schema": 1,
        "device": normalized_device,
        "expires": parsed_expiry.isoformat(),
        "features": list(normalized_features),
        "customer": customer.strip()[:200],
        "issued_at": issued_at
        or datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    encoded_payload = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    signature = private_key.sign(encoded_payload)
    return (
        _base64url_encode(encoded_payload)
        + "."
        + _base64url_encode(signature)
    )


def issue_subscription(
    private_key_pem: bytes,
    *,
    target_device: str,
    duration_days: int | None = None,
    duration_seconds: int | None = None,
    features: list[str] | tuple[str, ...] = (),
    customer: str = "",
    issued_at: str | None = None,
) -> str:
    """Create a code that starts when it is first activated on the device."""
    try:
        private_key = serialization.load_pem_private_key(
            private_key_pem,
            password=None,
        )
    except (TypeError, ValueError) as error:
        raise LicenseError("The issuer private key is invalid.") from error
    if not isinstance(private_key, Ed25519PrivateKey):
        raise LicenseError("The issuer key must be an Ed25519 private key.")
    normalized_device = target_device.strip().casefold()
    if not re.fullmatch(r"[0-9a-f]{32}", normalized_device):
        raise LicenseError("Target device must be a 32-character lowercase SHA-256 identifier.")
    if duration_seconds is None:
        try:
            duration_seconds = int(duration_days or 0) * 86400
        except (TypeError, ValueError) as error:
            raise LicenseError("Subscription duration must be a whole number.") from error
    try:
        duration = int(duration_seconds)
    except (TypeError, ValueError) as error:
        raise LicenseError("Subscription duration must be a whole number of seconds.") from error
    if duration < 60 or duration > 36500 * 86400:
        raise LicenseError("Subscription duration must be at least 60 seconds and at most 36500 days.")
    normalized_features = tuple(
        sorted({str(feature).strip() for feature in features if str(feature).strip()})
    )
    payload = {
        "schema": 2,
        "device": normalized_device,
        "duration_seconds": duration,
        "features": list(normalized_features),
        "customer": customer.strip()[:200],
        "issued_at": issued_at
        or datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    encoded_payload = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    signature = private_key.sign(encoded_payload)
    return (
        _base64url_encode(encoded_payload)
        + "."
        + _base64url_encode(signature)
    )


def verify_license(
    code: str,
    *,
    target_device: str | None = None,
    public_key_pem: bytes | None = None,
    now: date | datetime | None = None,
    activated_at: str | None = None,
    grace_days: int = 0,
) -> LicenseStatus:
    """Verify signature, device binding, expiry, and features locally."""
    public_key_pem = public_key_pem or APP_PUBLIC_KEY_PEM
    cleaned = "".join(str(code).split())
    try:
        encoded_payload, encoded_signature = cleaned.rsplit(".", 1)
        payload_bytes = _base64url_decode(encoded_payload)
        signature = _base64url_decode(encoded_signature)
    except (LicenseError, ValueError) as error:
        return LicenseStatus(
            valid=False,
            device_id=target_device or device_id(),
            message=str(error),
        )
    try:
        public_key = serialization.load_pem_public_key(public_key_pem)
        if not isinstance(public_key, Ed25519PublicKey):
            raise LicenseError("The app license public key is not Ed25519.")
        public_key.verify(signature, payload_bytes)
        payload = json.loads(payload_bytes.decode("utf-8"))
    except (InvalidSignature, LicenseError, json.JSONDecodeError, UnicodeDecodeError, TypeError, ValueError) as error:
        return LicenseStatus(
            valid=False,
            device_id=target_device or device_id(),
            message="Invalid or untrusted license signature.",
        )
    current_device = (target_device or device_id()).strip().casefold()
    licensed_device = str(payload.get("device", "")).strip().casefold()
    if licensed_device != current_device:
        return LicenseStatus(
            valid=False,
            device_id=current_device,
            message="This license belongs to another computer.",
        )
    schema = payload.get("schema")
    if schema not in {1, 2}:
        return LicenseStatus(
            valid=False,
            device_id=current_device,
            message="The license format is not supported.",
        )
    if schema == 2:
        try:
            duration = int(payload.get("duration_seconds", payload.get("duration_days", 0)))
            if "duration_seconds" not in payload:
                duration *= 86400
        except (TypeError, ValueError):
            duration = 0
        if duration < 60:
            return LicenseStatus(
                valid=False,
                device_id=current_device,
                message="The subscription duration is invalid.",
            )
        if not activated_at:
            return LicenseStatus(
                valid=False,
                device_id=current_device,
                customer=str(payload.get("customer", "")),
                features=tuple(str(value) for value in payload.get("features", [])),
                message="Activate this code first; its subscription starts on activation.",
            )
        try:
            start_text = str(activated_at).strip()
            if "T" in start_text:
                start = datetime.fromisoformat(start_text.replace("Z", "+00:00"))
            else:
                start = datetime.combine(
                    date.fromisoformat(start_text[:10]),
                    datetime.min.time(),
                )
        except (ValueError, TypeError):
            return LicenseStatus(
                valid=False,
                device_id=current_device,
                message="The activation date is invalid.",
            )
        expires_at = start + timedelta(seconds=duration)
        expires = expires_at.date()
    else:
        try:
            expires = date.fromisoformat(str(payload.get("expires", "")))
        except ValueError:
            return LicenseStatus(
                valid=False,
                device_id=current_device,
                message="The license has an invalid expiry date.",
            )
    if schema == 2:
        current_time = now or datetime.now(timezone.utc)
        if isinstance(current_time, date) and not isinstance(current_time, datetime):
            current_time = datetime.combine(current_time, datetime.min.time())
        if expires_at.tzinfo is not None and current_time.tzinfo is None:
            current_time = current_time.replace(tzinfo=timezone.utc)
        elif expires_at.tzinfo is None and current_time.tzinfo is not None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        expired = expires_at <= current_time
    else:
        current_date = now.date() if isinstance(now, datetime) else (now or date.today())
        expired = expires < current_date
    if expired:
        grace = max(0, min(30, int(grace_days or 0)))
        in_grace = False
        if grace:
            grace_now = now or (datetime.now(timezone.utc) if schema == 2 else date.today())
            if schema == 2:
                if isinstance(grace_now, date) and not isinstance(grace_now, datetime):
                    grace_now = datetime.combine(grace_now, datetime.min.time())
                grace_deadline = expires_at + timedelta(days=grace)
                in_grace = grace_now < grace_deadline
            else:
                grace_deadline = expires + timedelta(days=grace)
                current_date = grace_now.date() if isinstance(grace_now, datetime) else grace_now
                in_grace = current_date < grace_deadline
        if in_grace:
            return LicenseStatus(
                valid=True,
                device_id=current_device,
                customer=str(payload.get("customer", "")),
                expires=expires_at.isoformat(timespec="seconds") if schema == 2 else expires.isoformat(),
                features=tuple(str(value) for value in payload.get("features", [])),
                message="License expired; offline grace period is active.",
                in_grace=True,
                days_remaining=0,
            )
        return LicenseStatus(
            valid=False,
            device_id=current_device,
            customer=str(payload.get("customer", "")),
            expires=expires_at.isoformat(timespec="seconds") if schema == 2 else expires.isoformat(),
            features=tuple(str(value) for value in payload.get("features", [])),
            message=f"The license expired on {expires.isoformat()}.",
        )
    if schema == 2:
        remaining_now = now if isinstance(now, datetime) else datetime.now(timezone.utc)
        if remaining_now.tzinfo is None:
            remaining_now = remaining_now.replace(tzinfo=timezone.utc)
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        remaining_days = max(0, (expires_at - remaining_now).days)
    else:
        remaining_date = now if isinstance(now, date) and not isinstance(now, datetime) else (
            now.date() if isinstance(now, datetime) else date.today()
        )
        remaining_days = max(0, (expires - remaining_date).days)
    return LicenseStatus(
        valid=True,
        device_id=current_device,
        customer=str(payload.get("customer", "")),
        expires=expires_at.isoformat(timespec="seconds") if schema == 2 else expires.isoformat(),
        features=tuple(str(value) for value in payload.get("features", [])),
        message="Premium license is active.",
        days_remaining=remaining_days,
    )


def start_trial(history, trial_days: int | None = None) -> LicenseStatus:
    configured = int(trial_days if trial_days is not None else DEFAULT_TRIAL_DAYS)
    configured = max(1, min(configured, 365))
    started = history.get_setting(TRIAL_STARTED_AT_KEY, "")
    if not started:
        start = datetime.now(timezone.utc)
        history.set_setting(TRIAL_STARTED_AT_KEY, start.isoformat(timespec="seconds"))
    else:
        try:
            start = datetime.fromisoformat(started)
            if start.tzinfo is None:
                start = start.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            start = datetime.now(timezone.utc)
            history.set_setting(TRIAL_STARTED_AT_KEY, start.isoformat(timespec="seconds"))
    history.set_setting(TRIAL_DAYS_KEY, str(configured))
    expires = start + timedelta(days=configured)
    remaining = expires - datetime.now(timezone.utc)
    if remaining.total_seconds() <= 0:
        return LicenseStatus(
            valid=False,
            device_id=device_id(),
            expires=expires.isoformat(timespec="seconds"),
            features=(),
            message="The free trial ended.",
            days_remaining=0,
        )
    return LicenseStatus(
        valid=True,
        device_id=device_id(),
        customer="Free trial",
        expires=expires.isoformat(timespec="seconds"),
        features=(DEVICE_LICENSE_FEATURE,),
        message="Free trial is active.",
        days_remaining=max(0, remaining.days),
        trial=True,
    )


def expiry_warning(status: LicenseStatus, warning_days: int = 7) -> str:
    if not status.valid or status.trial:
        return ""
    if status.in_grace:
        return "Your premium license is in the offline grace period. Renew or activate a license soon."
    if status.days_remaining <= 0:
        return ""
    if status.days_remaining <= max(1, warning_days):
        return f"Your premium license expires in {status.days_remaining} day(s)."
    return ""


def read_status(
    history,
    public_key_pem: bytes | None = None,
    target_device: str | None = None,
) -> LicenseStatus:
    code = history.get_setting(LICENSE_SETTING_KEY, "")
    if not code:
        if history.get_setting(TRIAL_ENDED_AT_KEY, ""):
            return LicenseStatus(
                valid=False,
                device_id=device_id(),
                message="Premium trial or license is not active.",
            )
        trial_days = int(
            history.get_setting(TRIAL_DAYS_KEY, str(DEFAULT_TRIAL_DAYS))
            or DEFAULT_TRIAL_DAYS
        )
        return start_trial(history, trial_days)
    activated_code = history.get_setting(LICENSE_ACTIVATED_CODE_KEY, "")
    activated_at = (
        history.get_setting(LICENSE_ACTIVATED_AT_KEY, "")
        if activated_code == code
        else None
    )
    grace_days = int(
        history.get_setting(LICENSE_GRACE_DAYS_KEY, str(DEFAULT_LICENSE_GRACE_DAYS))
        or DEFAULT_LICENSE_GRACE_DAYS
    )
    return verify_license(
        code,
        target_device=target_device,
        public_key_pem=public_key_pem,
        activated_at=activated_at,
        grace_days=max(0, min(30, grace_days)),
    )


def activate_license(
    history,
    code: str,
    public_key_pem: bytes | None = None,
    target_device: str | None = None,
) -> LicenseStatus:
    cleaned = "".join(str(code).split())
    activation_date = None
    try:
        encoded_payload, _signature = cleaned.rsplit(".", 1)
        payload = json.loads(_base64url_decode(encoded_payload).decode("utf-8"))
    except (LicenseError, json.JSONDecodeError, UnicodeDecodeError, ValueError):
        payload = {}
    if payload.get("schema") == 2:
        previous_code = history.get_setting(LICENSE_ACTIVATED_CODE_KEY, "")
        if previous_code == cleaned:
            activation_date = history.get_setting(LICENSE_ACTIVATED_AT_KEY, "")
        if not activation_date:
            activation_date = datetime.now(timezone.utc).isoformat(timespec="seconds")
        status = verify_license(
            cleaned,
            target_device=target_device,
            public_key_pem=public_key_pem,
            activated_at=activation_date,
        )
    else:
        status = verify_license(
            cleaned,
            target_device=target_device,
            public_key_pem=public_key_pem,
        )
    if not status.valid:
        return status
    history.set_setting(LICENSE_SETTING_KEY, cleaned)
    if payload.get("schema") == 2 and activation_date:
        history.set_setting(LICENSE_ACTIVATED_CODE_KEY, cleaned)
        history.set_setting(LICENSE_ACTIVATED_AT_KEY, activation_date)
    activation_url = os.environ.get("SMART_DOWNLOADER_LICENSE_ACTIVATION_URL", "").strip()
    activation_token = os.environ.get("SMART_DOWNLOADER_LICENSE_ACTIVATION_TOKEN", "").strip()
    if not activation_url or not activation_token:
        try:
            admin_dir = (
                Path(os.environ.get("LOCALAPPDATA") or Path.home())
                / "SmartDownloader14"
                / "Admin"
            )
            config = json.loads(
                (admin_dir / "admin-dashboard.json").read_text(encoding="utf-8")
            )
            activation_url = activation_url or str(config.get("activation_url", "")).strip()
            activation_token = activation_token or str(config.get("activation_token", "")).strip()
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            activation_url = activation_url or ""
            activation_token = activation_token or ""
    if activation_url and activation_token:
        try:
            body = json.dumps({
                "code": "".join(str(code).split()),
                "device_id": status.device_id,
            }).encode("utf-8")
            report = request.Request(
                activation_url,
                data=body,
                headers={
                    "Content-Type": "application/json",
                    "X-Admin-Token": activation_token,
                    "User-Agent": "SmartDownloader14-License",
                },
                method="POST",
            )
            with request.urlopen(report, timeout=3):
                pass
        except Exception:
            # Activation remains fully usable offline. Reporting to an optional
            # private dashboard is best-effort and must not change license validity.
            pass
    return status


def remove_license(history) -> None:
    history.set_setting(LICENSE_SETTING_KEY, "")
    history.set_setting(LICENSE_ACTIVATED_CODE_KEY, "")
    history.set_setting(LICENSE_ACTIVATED_AT_KEY, "")
    history.set_setting(
        TRIAL_ENDED_AT_KEY,
        datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )


def has_premium_feature(history, feature: str) -> bool:
    return read_status(history).has_feature(feature)
