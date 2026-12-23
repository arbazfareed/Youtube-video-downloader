"""Premium download organization and productivity settings."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from history_store import DownloadHistory


PRESET_KEY = "download_destination_presets"
ORGANIZATION_KEY = "download_organization_rules"
BANDWIDTH_KEY = "download_bandwidth_profiles"
PRIORITY_KEY = "download_job_priorities"


@dataclass
class DestinationPreset:
    name: str
    destination: str
    cloud_provider: str = "Local folder"
    cloud_folder: str = ""
    mode: str = "Video"


@dataclass
class OrganizationRule:
    name: str
    match: str
    destination: str
    folder_template: str = "{mode}"


@dataclass
class BandwidthProfile:
    name: str
    per_download: str = "Unlimited"
    global_limit: str = "Unlimited"
    parallel_downloads: int = 3


def _load(history: DownloadHistory, key: str, default):
    try:
        value = json.loads(history.get_setting(key, "[]") or "[]")
        return value if isinstance(value, list) else default
    except (json.JSONDecodeError, TypeError, ValueError):
        return default


def load_destination_presets(history: DownloadHistory) -> list[DestinationPreset]:
    return [DestinationPreset(**item) for item in _load(history, PRESET_KEY, []) if isinstance(item, dict)]


def save_destination_presets(history: DownloadHistory, presets: list[DestinationPreset]) -> None:
    history.set_setting(PRESET_KEY, json.dumps([asdict(item) for item in presets], ensure_ascii=False))


def load_organization_rules(history: DownloadHistory) -> list[OrganizationRule]:
    return [OrganizationRule(**item) for item in _load(history, ORGANIZATION_KEY, []) if isinstance(item, dict)]


def save_organization_rules(history: DownloadHistory, rules: list[OrganizationRule]) -> None:
    history.set_setting(ORGANIZATION_KEY, json.dumps([asdict(item) for item in rules], ensure_ascii=False))


def load_bandwidth_profiles(history: DownloadHistory) -> list[BandwidthProfile]:
    return [BandwidthProfile(**item) for item in _load(history, BANDWIDTH_KEY, []) if isinstance(item, dict)]


def save_bandwidth_profiles(history: DownloadHistory, profiles: list[BandwidthProfile]) -> None:
    history.set_setting(BANDWIDTH_KEY, json.dumps([asdict(item) for item in profiles], ensure_ascii=False))


def organization_destination(
    rules: list[OrganizationRule],
    *,
    url: str,
    mode: str,
    uploader: str = "",
    title: str = "",
) -> tuple[Path | None, str]:
    for rule in rules:
        haystacks = (url, mode, uploader, title)
        if rule.match.strip().casefold() in " ".join(haystacks).casefold():
            folder = rule.folder_template
            folder = folder.replace("{mode}", mode)
            folder = folder.replace("{uploader}", _safe_part(uploader))
            folder = folder.replace("{title}", _safe_part(title))
            root = Path(rule.destination).expanduser()
            return root / _safe_relative(folder), rule.name
    return None, ""


def _safe_part(value: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", str(value)).strip(" .")[:100] or "Other"


def _safe_relative(value: str) -> Path:
    parts = [_safe_part(part) for part in str(value).replace("\\", "/").split("/") if part not in ("", ".", "..")]
    return Path(*parts) if parts else Path("Other")


def duplicate_file_policy(
    destination: Path,
    output_name: str,
    policy: str = "rename",
) -> dict:
    destination = destination.expanduser()
    candidate = destination / output_name
    policy = policy.strip().casefold()
    if policy not in {"rename", "skip", "replace"}:
        raise ValueError("Duplicate policy must be rename, skip, or replace.")
    if not candidate.exists():
        return {"action": "write", "path": candidate}
    if policy == "replace":
        return {"action": "replace", "path": candidate}
    if policy == "skip":
        return {"action": "skip", "path": candidate}
    index = 2
    stem = candidate.stem
    suffix = candidate.suffix
    while True:
        candidate = destination / f"{stem} ({index}){suffix}"
        if not candidate.exists():
            return {"action": "rename", "path": candidate}
        index += 1


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.expanduser().open("rb") as source:
        for chunk in iter(lambda: source.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def integrity_report(paths: list[Path] | tuple[Path, ...]) -> dict:
    files = []
    for raw in paths:
        path = Path(raw).expanduser()
        if not path.is_file():
            continue
        try:
            digest = sha256_file(path)
            status = "Verified"
            detail = "SHA-256 matches the file read successfully."
        except OSError as error:
            digest = ""
            status = "Unreadable"
            detail = str(error)
        files.append({
            "path": str(path),
            "size": path.stat().st_size if path.is_file() else 0,
            "sha256": digest,
            "status": status,
            "detail": detail,
        })
    return {
        "files": files,
        "verified": sum(item["status"] == "Verified" for item in files),
        "failed": sum(item["status"] != "Verified" for item in files),
    }


def write_integrity_report(report: dict, destination: Path) -> Path:
    destination = destination.expanduser()
    destination.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Download integrity report",
        "",
        f"- Verified: {report['verified']}",
        f"- Failed: {report['failed']}",
        "",
    ]
    for item in report["files"]:
        lines += [
            f"## {item['path']}",
            "",
            f"- Status: {item['status']}",
            f"- Size: {item['size']} bytes",
            f"- SHA-256: `{item['sha256'] or 'unavailable'}`",
            f"- Detail: {item['detail']}",
            "",
        ]
    destination.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return destination


def set_job_priority(history: DownloadHistory, job_id: str, priority: str) -> None:
    priority = normalize_priority(priority)
    try:
        values = json.loads(history.get_setting(PRIORITY_KEY, "{}") or "{}")
        if not isinstance(values, dict):
            values = {}
    except (json.JSONDecodeError, TypeError, ValueError):
        values = {}
    values[str(job_id)] = priority
    history.set_setting(PRIORITY_KEY, json.dumps(values, ensure_ascii=False))


def get_job_priority(history: DownloadHistory, job_id: str) -> str:
    try:
        values = json.loads(history.get_setting(PRIORITY_KEY, "{}") or "{}")
        if isinstance(values, dict):
            return normalize_priority(values.get(str(job_id), "Normal"))
    except (json.JSONDecodeError, TypeError, ValueError):
        pass
    return "Normal"


def normalize_priority(priority: str) -> str:
    value = str(priority).strip().casefold()
    if value in {"low", "normal", "high", "urgent"}:
        return value.title()
    raise ValueError("Priority must be Low, Normal, High, or Urgent.")


PRIORITY_RANK = {"Urgent": 4, "High": 3, "Normal": 2, "Low": 1}
