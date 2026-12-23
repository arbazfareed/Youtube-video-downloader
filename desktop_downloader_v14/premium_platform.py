"""Premium API/team usage metering and platform capability helpers."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import hmac
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass(frozen=True)
class TeamKey:
    name: str
    key: str
    monthly_limit: int


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def team_keys() -> list[TeamKey]:
    raw = os.environ.get("SMART_DOWNLOADER_TEAM_KEYS", "").strip()
    if not raw:
        return []
    try:
        items = json.loads(raw)
    except json.JSONDecodeError as error:
        raise ValueError("SMART_DOWNLOADER_TEAM_KEYS must contain valid JSON.") from error
    if not isinstance(items, list):
        raise ValueError("SMART_DOWNLOADER_TEAM_KEYS must be a JSON list.")
    result = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "")).strip()[:80]
        key = str(item.get("key", "")).strip()
        try:
            monthly_limit = int(item.get("monthly_limit", 1000))
        except (TypeError, ValueError):
            monthly_limit = 1000
        monthly_limit = max(1, min(monthly_limit, 10_000_000))
        if name and key:
            result.append(TeamKey(name, key, monthly_limit))
    return result


class TeamUsageStore:
    def __init__(self, database_path: Path | None = None) -> None:
        if database_path is None:
            configured = os.environ.get("SMART_DOWNLOADER_USAGE_DB", "").strip()
            if configured:
                database_path = Path(configured).expanduser()
            else:
                data_root = (
                    os.environ.get("LOCALAPPDATA")
                    or os.environ.get("XDG_DATA_HOME")
                    or str(Path.home() / ".local" / "share")
                )
                database_path = Path(data_root) / "SmartDownloader14" / "team_usage.sqlite3"
        self.database_path = Path(database_path).expanduser()
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._lock, closing(self._connect()) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS team_usage (
                    team_name TEXT NOT NULL,
                    month TEXT NOT NULL,
                    api_calls INTEGER NOT NULL DEFAULT 0,
                    jobs INTEGER NOT NULL DEFAULT 0,
                    bytes_used INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(team_name, month)
                )
                """
            )
            connection.commit()

    @staticmethod
    def month() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m")

    def add_call(self, team_name: str, job_created: bool = False) -> dict:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        month = self.month()
        with self._lock, closing(self._connect()) as connection:
            connection.execute(
                """
                INSERT INTO team_usage(team_name, month, api_calls, jobs, bytes_used, updated_at)
                VALUES(?, ?, 1, ?, 0, ?)
                ON CONFLICT(team_name, month) DO UPDATE SET
                    api_calls = team_usage.api_calls + 1,
                    jobs = team_usage.jobs + excluded.jobs,
                    updated_at = excluded.updated_at
                """,
                (team_name, month, 1 if job_created else 0, now),
            )
            connection.commit()
            row = connection.execute(
                "SELECT api_calls, jobs, bytes_used FROM team_usage WHERE team_name=? AND month=?",
                (team_name, month),
            ).fetchone()
        return {
            "team": team_name,
            "month": month,
            "api_calls": int(row["api_calls"]),
            "jobs": int(row["jobs"]),
            "bytes_used": int(row["bytes_used"]),
        }

    def add_job(self, team_name: str) -> dict:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        month = self.month()
        with self._lock, closing(self._connect()) as connection:
            connection.execute(
                """
                INSERT INTO team_usage(team_name, month, api_calls, jobs, bytes_used, updated_at)
                VALUES(?, ?, 0, 1, 0, ?)
                ON CONFLICT(team_name, month) DO UPDATE SET
                    jobs = team_usage.jobs + 1,
                    updated_at = excluded.updated_at
                """,
                (team_name, month, now),
            )
            connection.commit()
            row = connection.execute(
                "SELECT api_calls, jobs, bytes_used FROM team_usage WHERE team_name=? AND month=?",
                (team_name, month),
            ).fetchone()
        return {
            "team": team_name,
            "month": month,
            "api_calls": int(row["api_calls"]),
            "jobs": int(row["jobs"]),
            "bytes_used": int(row["bytes_used"]),
        }

    def reserve_job(self, team_name: str, monthly_limit: int) -> tuple[bool, dict]:
        """Atomically reserve one job under a monthly quota."""
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        month = self.month()
        with self._lock, closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT jobs FROM team_usage WHERE team_name=? AND month=?",
                (team_name, month),
            ).fetchone()
            used = int(row["jobs"]) if row else 0
            if used >= monthly_limit:
                snapshot = self.snapshot(team_name)
                return False, snapshot
            connection.execute(
                """
                INSERT INTO team_usage(team_name, month, api_calls, jobs, bytes_used, updated_at)
                VALUES(?, ?, 0, 1, 0, ?)
                ON CONFLICT(team_name, month) DO UPDATE SET
                    jobs = team_usage.jobs + 1,
                    updated_at = excluded.updated_at
                """,
                (team_name, month, now),
            )
            connection.commit()
            row = connection.execute(
                "SELECT api_calls, jobs, bytes_used FROM team_usage WHERE team_name=? AND month=?",
                (team_name, month),
            ).fetchone()
        return True, {
            "team": team_name,
            "month": month,
            "api_calls": int(row["api_calls"]),
            "jobs": int(row["jobs"]),
            "bytes_used": int(row["bytes_used"]),
        }

    def add_bytes(self, team_name: str, byte_count: int) -> dict:
        month = self.month()
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._lock, closing(self._connect()) as connection:
            connection.execute(
                """
                INSERT INTO team_usage(team_name, month, api_calls, jobs, bytes_used, updated_at)
                VALUES(?, ?, 0, 0, ?, ?)
                ON CONFLICT(team_name, month) DO UPDATE SET
                    bytes_used = team_usage.bytes_used + excluded.bytes_used,
                    updated_at = excluded.updated_at
                """,
                (team_name, month, max(0, int(byte_count)), now),
            )
            connection.commit()
            row = connection.execute(
                "SELECT api_calls, jobs, bytes_used FROM team_usage WHERE team_name=? AND month=?",
                (team_name, month),
            ).fetchone()
        return {
            "team": team_name,
            "month": month,
            "api_calls": int(row["api_calls"]),
            "jobs": int(row["jobs"]),
            "bytes_used": int(row["bytes_used"]),
        }

    def snapshot(self, team_name: str) -> dict:
        month = self.month()
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT api_calls, jobs, bytes_used FROM team_usage WHERE team_name=? AND month=?",
                (team_name, month),
            ).fetchone()
        return {
            "team": team_name,
            "month": month,
            "api_calls": int(row["api_calls"]) if row else 0,
            "jobs": int(row["jobs"]) if row else 0,
            "bytes_used": int(row["bytes_used"]) if row else 0,
        }

    def snapshots(self) -> list[dict]:
        month = self.month()
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT team_name, api_calls, jobs, bytes_used FROM team_usage "
                "WHERE month=? ORDER BY team_name",
                (month,),
            ).fetchall()
        return [
            {
                "team": row["team_name"],
                "month": month,
                "api_calls": int(row["api_calls"]),
                "jobs": int(row["jobs"]),
                "bytes_used": int(row["bytes_used"]),
            }
            for row in rows
        ]


def authorize_team_key(store: TeamUsageStore, supplied: str) -> tuple[str | None, str | None]:
    """Return (team name, error). Quota is measured in API jobs, not read calls."""
    for team in team_keys():
        supplied_digest = hashlib.sha256(supplied.encode("utf-8")).hexdigest()
        if hmac.compare_digest(supplied_digest, _digest(team.key)):
            snapshot = store.snapshot(team.name)
            if snapshot["jobs"] >= team.monthly_limit:
                return None, f"Monthly job quota reached for team '{team.name}'."
            return team.name, None
    return None, "Unknown team API key."


def reserve_team_job(store: TeamUsageStore, team_name: str) -> tuple[bool, str]:
    team = next((item for item in team_keys() if item.name == team_name), None)
    if team is None:
        return False, f"Unknown team '{team_name}'."
    reserved, snapshot = store.reserve_job(team.name, team.monthly_limit)
    if not reserved:
        return False, f"Monthly job quota reached for team '{team.name}'."
    return True, ""
