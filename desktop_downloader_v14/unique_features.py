"""Download fingerprinting, smart bandwidth, page diffs, and feature previews."""
from __future__ import annotations

import base64
import binascii
import difflib
import hashlib
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import requests


@dataclass(frozen=True)
class DownloadFingerprint:
    sha256: str
    path: str
    size: int
    url: str = ""


def file_fingerprint(path: Path, url: str = "") -> DownloadFingerprint:
    path = Path(path).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"Downloaded file not found: {path}")
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return DownloadFingerprint(
        sha256=digest.hexdigest(),
        path=str(path.resolve()),
        size=path.stat().st_size,
        url=url,
    )


def sha256_from_headers(headers: dict[str, str]) -> str:
    """Read only explicit SHA-256 checksum headers, not weak ETag/length hints."""
    normalized = {str(name).casefold(): str(value).strip() for name, value in headers.items()}
    for name in ("x-checksum-sha256", "x-sha256"):
        value = re.sub(r"^sha-?256\s*[:=]\s*", "", normalized.get(name, ""), flags=re.IGNORECASE)
        if re.fullmatch(r"[0-9a-fA-F]{64}", value):
            return value.lower()

    for name in ("content-digest", "digest"):
        match = re.search(
            r"(?:^|,)\s*sha-256\s*=\s*:?(?P<digest>[A-Za-z0-9+/]+={0,2}):?",
            normalized.get(name, ""),
            flags=re.IGNORECASE,
        )
        if match:
            try:
                decoded = base64.b64decode(match.group("digest"), validate=True)
            except (binascii.Error, ValueError):
                continue
            if len(decoded) == hashlib.sha256().digest_size:
                return decoded.hex()
    return ""


def probe_remote_sha256(url: str, headers: dict[str, str] | None = None) -> str:
    """Return a server-declared SHA-256 when a quick HEAD request supplies one."""
    try:
        with requests.head(
            url, headers=headers or {}, allow_redirects=True, timeout=(1, 1)
        ) as response:
            if not 200 <= response.status_code < 300:
                return ""
            return sha256_from_headers(response.headers)
    except requests.RequestException:
        return ""


def find_remote_sha256_duplicates(
    sha256: str,
    history_records: list,
) -> list[DownloadFingerprint]:
    """Match a trusted remote digest to unchanged completed local downloads."""
    if not re.fullmatch(r"[0-9a-fA-F]{64}", sha256):
        return []
    expected = sha256.casefold()
    matches = []
    for record in history_records:
        if getattr(record, "status", "") != "Complete":
            continue
        options = getattr(record, "options", {}) or {}
        if str(options.get("integrity_sha256") or "").casefold() != expected:
            continue
        path_text = options.get("integrity_path") or options.get("output_path")
        if not path_text:
            continue
        path = Path(str(path_text)).expanduser()
        if not path.is_file():
            continue
        try:
            current = file_fingerprint(path, getattr(record, "url", ""))
        except OSError:
            continue
        if current.sha256 == expected:
            matches.append(current)
    return matches


def fingerprint_history(
    records: list,
    expected_sha256: str | None = None,
) -> list[DownloadFingerprint]:
    """Index completed local history records that already have a SHA-256 integrity value."""
    result = []
    expected = expected_sha256.casefold() if expected_sha256 else ""
    for record in records:
        if getattr(record, "status", "") not in {"Complete", "Partial"}:
            continue
        options = getattr(record, "options", {}) or {}
        path_text = options.get("integrity_path") or options.get("output_path")
        digest = options.get("integrity_sha256")
        if not path_text or not digest or (expected and str(digest).casefold() != expected):
            continue
        path = Path(str(path_text)).expanduser()
        if not path.is_file():
            continue
        try:
            current = file_fingerprint(path, getattr(record, "url", ""))
        except OSError:
            continue
        if digest.casefold() == current.sha256:
            result.append(current)
    return result


def find_fingerprint_duplicates(
    candidate_path: Path,
    history_records: list,
    url: str = "",
) -> list[DownloadFingerprint]:
    candidate = file_fingerprint(candidate_path, url)
    return fingerprint_history(history_records, candidate.sha256)


def work_hours_limit(
    now: datetime,
    start_hour: int,
    start_minute: int,
    end_hour: int,
    end_minute: int,
    limit_bytes: int | None,
    outside_limit: int | None,
) -> int | None:
    """Return the bandwidth limit for a local work-hours window."""
    if not 0 <= start_hour <= 23 or not 0 <= end_hour <= 23:
        raise ValueError("Hours must be between 0 and 23.")
    if not 0 <= start_minute <= 59 or not 0 <= end_minute <= 59:
        raise ValueError("Minutes must be between 0 and 59.")
    start = start_hour * 60 + start_minute
    end = end_hour * 60 + end_minute
    now_minutes = now.hour * 60 + now.minute
    if start == end:
        active = True
    elif start < end:
        active = start <= now_minutes < end
    else:
        active = now_minutes >= start or now_minutes < end
    return limit_bytes if active else outside_limit


PREMIUM_PREVIEW = {
    "paid automation": (
        "Scheduled website checks",
        "Demo: a site is checked every hour; changed rows are highlighted and an alert is sent.",
    ),
    "professional exports": (
        "Branded reports",
        "Demo: export a customer dashboard to PDF or DOCX with logo, color, footer, and charts.",
    ),
    "advanced extraction": (
        "Reusable extraction templates",
        "Demo: choose a marketplace rule, test it on a page, and save selectors for later.",
    ),
    "download productivity": (
        "Download presets",
        "Demo: apply a work destination, organize files by uploader, and set queue priority.",
    ),
    "advanced monitoring": (
        "Change-history diff",
        "Demo: compare this page with the last cached page and show added, removed, and changed text.",
    ),
}


def preview_license_feature(feature: str) -> tuple[str, str]:
    key = feature.strip().casefold()
    for name, preview in PREMIUM_PREVIEW.items():
        if name.casefold() == key:
            return preview
    return ("Premium feature", "This feature preview is a static demonstration.")


def page_diff(previous: dict, current: dict) -> dict:
    """Return a simple visible text diff for a cached and newly read page."""
    def lines(page: dict) -> list[str]:
        values = [
            str(page.get("title") or ""),
            str(page.get("description") or ""),
            str(page.get("text") or ""),
        ]
        for heading in page.get("headings", []):
            if isinstance(heading, dict):
                values.append(str(heading.get("text") or ""))
            elif isinstance(heading, (tuple, list)) and len(heading) >= 2:
                values.append(str(heading[1]))
        return [re.sub(r"\s+", " ", value).strip() for value in values if str(value).strip()]

    before = lines(previous)
    after = lines(current)
    matcher = difflib.SequenceMatcher(a=before, b=after)
    unified = list(difflib.unified_diff(before, after, fromfile="last check", tofile="this check", lineterm=""))
    return {
        "added": sum(opcode[0] == "insert" for opcode in matcher.get_opcodes()),
        "removed": sum(opcode[0] == "delete" for opcode in matcher.get_opcodes()),
        "changed": sum(opcode[0] == "replace" for opcode in matcher.get_opcodes()),
        "unchanged": sum(opcode[0] == "equal" for opcode in matcher.get_opcodes()),
        "diff": "\n".join(unified),
    }
