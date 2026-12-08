"""Encrypted, local backup and restore for Windows WLAN profile XML files.

The archive uses scrypt key derivation and AES-256-GCM authentication. Plaintext
profile XML exists only in a temporary directory during import/export and is
removed automatically. Restoring imports profiles; it never connects to them.
"""
from __future__ import annotations

import json
import os
import platform
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Iterable

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

_MAGIC = b"SWIFIBK1"
_SALT_SIZE = 16
_NONCE_SIZE = 12
_KEY_SIZE = 32
_MAX_PROFILES = 100
_MAX_XML_BYTES = 1_000_000
_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1


def _derive_key(passphrase: str, salt: bytes) -> bytes:
    if not isinstance(passphrase, str) or len(passphrase) < 12:
        raise ValueError("Backup passphrase must contain at least 12 characters.")
    return Scrypt(salt=salt, length=_KEY_SIZE, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P).derive(
        passphrase.encode("utf-8")
    )


def _validate_profiles(profiles: Iterable[dict[str, str]]) -> list[dict[str, str]]:
    validated = []
    for item in profiles:
        if not isinstance(item, dict):
            raise ValueError("Invalid profile entry.")
        name, xml_text = item.get("name"), item.get("xml")
        if not isinstance(name, str) or not name.strip() or len(name) > 256:
            raise ValueError("Invalid Wi-Fi profile name.")
        if not isinstance(xml_text, str) or not xml_text.strip():
            raise ValueError("Missing Wi-Fi profile XML.")
        raw = xml_text.encode("utf-8")
        if len(raw) > _MAX_XML_BYTES or b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
            raise ValueError("Wi-Fi profile XML is invalid or too large.")
        try:
            root = ET.fromstring(raw)
        except ET.ParseError as error:
            raise ValueError("Wi-Fi profile XML is malformed.") from error
        if root.tag.split("}")[-1] != "WLANProfile":
            raise ValueError("The file does not contain a Windows WLAN profile.")
        validated.append({"name": name, "xml": xml_text})
        if len(validated) > _MAX_PROFILES:
            raise ValueError("A backup may contain at most 100 profiles.")
    if not validated:
        raise ValueError("The backup contains no Wi-Fi profiles.")
    return validated


def encrypt_profiles(profiles: Iterable[dict[str, str]], passphrase: str) -> bytes:
    """Serialize and encrypt profiles; output contains no plaintext profile XML."""
    validated = _validate_profiles(profiles)
    salt, nonce = os.urandom(_SALT_SIZE), os.urandom(_NONCE_SIZE)
    key = _derive_key(passphrase, salt)
    plaintext = json.dumps(
        {"version": 1, "profiles": validated}, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, _MAGIC)
    return _MAGIC + salt + nonce + ciphertext


def decrypt_profiles(blob: bytes, passphrase: str) -> list[dict[str, str]]:
    """Authenticate, decrypt, and validate an encrypted Wi-Fi profile archive."""
    header_size = len(_MAGIC) + _SALT_SIZE + _NONCE_SIZE
    if not isinstance(blob, bytes) or len(blob) <= header_size + 16 or not blob.startswith(_MAGIC):
        raise ValueError("This is not a supported encrypted Wi-Fi backup.")
    offset = len(_MAGIC)
    salt = blob[offset:offset + _SALT_SIZE]
    nonce = blob[offset + _SALT_SIZE:header_size]
    key = _derive_key(passphrase, salt)
    try:
        plaintext = AESGCM(key).decrypt(nonce, blob[header_size:], _MAGIC)
        document = json.loads(plaintext.decode("utf-8"))
    except Exception as error:
        raise ValueError("The passphrase is incorrect or the backup has been damaged.") from error
    if not isinstance(document, dict) or document.get("version") != 1:
        raise ValueError("Unsupported Wi-Fi backup version.")
    return _validate_profiles(document.get("profiles", []))


def inspect_backup(path: str | os.PathLike[str], passphrase: str) -> dict[str, object]:
    profiles = decrypt_profiles(Path(path).read_bytes(), passphrase)
    return {"count": len(profiles), "profile_names": [item["name"] for item in profiles]}


def _run_netsh(args: list[str]) -> str:
    if platform.system() != "Windows":
        raise RuntimeError("Wi-Fi profile backup and restore is available on Windows only.")
    result = subprocess.run(
        ["netsh", *args], capture_output=True, text=True, timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "Windows netsh returned an error.").strip()
        raise RuntimeError(detail)
    return result.stdout


def backup_profiles(
    profile_names: Iterable[str], passphrase: str, destination: str | os.PathLike[str]
) -> dict[str, object]:
    """Export selected profiles with keys into a temp folder, then encrypt them."""
    if platform.system() != "Windows":
        raise RuntimeError("Wi-Fi profile backup is available on Windows only.")
    names = list(dict.fromkeys(profile_names))
    if not names or len(names) > _MAX_PROFILES:
        raise ValueError("Select between 1 and 100 saved Wi-Fi profiles.")
    if any(not isinstance(name, str) or not name.strip() or len(name) > 256 for name in names):
        raise ValueError("A selected Wi-Fi profile name is invalid.")
    _derive_key(passphrase, b"\0" * _SALT_SIZE)

    destination_path = Path(destination).expanduser().resolve()
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    exported: list[dict[str, str]] = []
    with tempfile.TemporaryDirectory(prefix="smart-wifi-export-") as temp_dir:
        folder = Path(temp_dir)
        for name in names:
            before = set(folder.glob("*.xml"))
            _run_netsh(["wlan", "export", "profile", f"name={name}", f"folder={folder}", "key=clear"])
            created = [path for path in folder.glob("*.xml") if path not in before]
            if len(created) != 1:
                raise RuntimeError(f"Windows did not export exactly one profile for {name!r}.")
            xml_text = created[0].read_text(encoding="utf-8-sig")
            exported.append({"name": name, "xml": xml_text})
            created[0].unlink(missing_ok=True)

    encrypted = encrypt_profiles(exported, passphrase)
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", prefix=".wifi-backup-", suffix=".tmp",
            dir=destination_path.parent, delete=False,
        ) as handle:
            temp_name = handle.name
            handle.write(encrypted)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, destination_path)
    finally:
        if temp_name and os.path.exists(temp_name):
            os.unlink(temp_name)
    return {"count": len(exported), "path": str(destination_path)}


def restore_profiles(path: str | os.PathLike[str], passphrase: str) -> dict[str, object]:
    """Import decrypted profiles from a private temp folder; never auto-connect."""
    profiles = decrypt_profiles(Path(path).read_bytes(), passphrase)
    restored: list[str] = []
    with tempfile.TemporaryDirectory(prefix="smart-wifi-restore-") as temp_dir:
        folder = Path(temp_dir)
        for index, item in enumerate(profiles, start=1):
            profile_path = folder / f"profile-{index:03d}.xml"
            profile_path.write_text(item["xml"], encoding="utf-8")
            _run_netsh(["wlan", "add", "profile", f"filename={profile_path}", "user=current"])
            restored.append(item["name"])
            profile_path.unlink(missing_ok=True)
    return {"count": len(restored), "profile_names": restored}
