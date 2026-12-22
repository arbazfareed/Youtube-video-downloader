from __future__ import annotations

import json
import os
import shutil
import sqlite3
import threading
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit


@dataclass(frozen=True)
class DownloadRecord:
    id: int
    url: str
    status: str
    progress: str
    details: str
    destination: str
    created_at: str
    hidden: bool
    options: dict = field(default_factory=dict)


def normalize_url(url: str) -> str:
    """Canonicalize host/default ports without changing credentials or IPv6 syntax."""
    raw_url = url.strip()
    parsed = urlsplit(raw_url)
    scheme = parsed.scheme.lower()
    hostname = (parsed.hostname or "").lower()
    try:
        port = parsed.port
    except ValueError:
        return raw_url.casefold()

    # Credentials are case-sensitive and can identify different protected
    # resources, so retain their original spelling for history matching.
    userinfo = ""
    if "@" in parsed.netloc:
        userinfo = parsed.netloc.rsplit("@", 1)[0] + "@"

    # urlsplit().hostname strips IPv6 brackets; restore them in netloc.
    if ":" in hostname and not hostname.startswith("["):
        hostname = f"[{hostname}]"
    if port and not (scheme == "http" and port == 80) and not (scheme == "https" and port == 443):
        hostname = f"{hostname}:{port}"

    return parsed._replace(
        scheme=scheme,
        netloc=f"{userinfo}{hostname}",
        path=parsed.path or ("/" if scheme in {"http", "https"} and hostname else ""),
        fragment="",
    ).geturl()


class DownloadHistory:
    def __init__(self, database_path: Path | None = None) -> None:
        if database_path is None:
            data_root = (
                os.environ.get("LOCALAPPDATA")
                or os.environ.get("XDG_DATA_HOME")
                or str(Path.home() / ".local" / "share")
            )
            database_path = Path(data_root) / "SmartDownloader14" / "history.sqlite3"
        self.database_path = database_path
        # Protect writes when worker threads share this history instance.
        self._write_lock = threading.RLock()
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.recovery_backup_path: Path | None = None
        try:
            self._initialize_database()
        except sqlite3.DatabaseError as error:
            if not self._is_corrupt_database_error(error):
                raise
            self.recovery_backup_path = self._backup_corrupt_database()
            self._initialize_database()

    @staticmethod
    def _is_corrupt_database_error(error: sqlite3.DatabaseError) -> bool:
        message = str(error).casefold()
        return any(
            marker in message
            for marker in ("database disk image is malformed", "file is not a database")
        )

    def _backup_corrupt_database(self) -> Path:
        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_path = self.database_path.with_suffix(
            f".{timestamp}.corrupt.bak"
        )
        suffix = 1
        while backup_path.exists() or any(
            Path(f"{backup_path}{sidecar_suffix}").exists()
            for sidecar_suffix in ("-wal", "-shm")
        ):
            backup_path = self.database_path.with_suffix(
                f".{timestamp}.{suffix}.corrupt.bak"
            )
            suffix += 1
        shutil.copy2(self.database_path, backup_path)
        sidecars: list[tuple[Path, Path]] = []
        for sidecar_suffix in ("-wal", "-shm"):
            original_sidecar = Path(f"{self.database_path}{sidecar_suffix}")
            if original_sidecar.exists():
                backup_sidecar = Path(f"{backup_path}{sidecar_suffix}")
                shutil.copy2(original_sidecar, backup_sidecar)
                sidecars.append((original_sidecar, backup_sidecar))
        self.database_path.unlink()
        for original_sidecar, _backup_sidecar in sidecars:
            original_sidecar.unlink()
        return backup_path

    def _initialize_database(self) -> None:
        with closing(self._connect()) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS downloads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    url TEXT NOT NULL,
                    status TEXT NOT NULL,
                    progress TEXT NOT NULL DEFAULT '—',
                    details TEXT NOT NULL DEFAULT '',
                    destination TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    hidden INTEGER NOT NULL DEFAULT 0,
                    options_json TEXT NOT NULL DEFAULT '{}'
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS data_usage (
                    day TEXT PRIMARY KEY,
                    bytes INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(downloads)")
            }
            if "hidden" not in columns:
                connection.execute(
                    "ALTER TABLE downloads ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0"
                )
            if "options_json" not in columns:
                connection.execute(
                    "ALTER TABLE downloads ADD COLUMN options_json TEXT NOT NULL DEFAULT '{}'"
                )
            connection.commit()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def add(
        self,
        url: str,
        status: str,
        destination: str,
        options: dict | None = None,
    ) -> int:
        with self._write_lock:
            now = datetime.now().astimezone().isoformat(timespec="seconds")
            with closing(self._connect()) as connection:
                cursor = connection.execute(
                    """
                    INSERT INTO downloads
                        (url, status, destination, created_at, updated_at, options_json)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (url, status, destination, now, now, json.dumps(options or {})),
                )
                connection.commit()
                return int(cursor.lastrowid)

    def update(
        self,
        record_id: int,
        status: str,
        progress: str,
        details: str,
        destination: str,
        options: dict | None = None,
    ) -> None:
        with self._write_lock:
            now = datetime.now().astimezone().isoformat(timespec="seconds")
            with closing(self._connect()) as connection:
                connection.execute(
                    """
                    UPDATE downloads
                    SET status = ?, progress = ?, details = ?, destination = ?,
                        updated_at = ?,
                        options_json = COALESCE(?, options_json)
                    WHERE id = ?
                    """,
                    (
                        status,
                        progress,
                        details,
                        destination,
                        now,
                        json.dumps(options) if options is not None else None,
                        record_id,
                    ),
                )
                connection.commit()

    def list_records(self, include_hidden: bool = False) -> list[DownloadRecord]:
        where_clause = "" if include_hidden else "WHERE hidden = 0"
        with closing(self._connect()) as connection:
            rows = connection.execute(
                f"""
                SELECT id, url, status, progress, details, destination, created_at,
                    hidden, options_json
                FROM downloads {where_clause} ORDER BY id DESC
                """
            ).fetchall()
        return [self._record_from_row(row) for row in rows]

    def find_by_url(self, url: str) -> DownloadRecord | None:
        normalized = normalize_url(url)
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """
                SELECT id, url, status, progress, details, destination, created_at,
                    hidden, options_json
                FROM downloads
                WHERE status = 'Complete'
                ORDER BY id DESC
                """
            ).fetchall()
        for row in rows:
            if normalize_url(row["url"]) == normalized:
                return self._record_from_row(row)
        return None

    @staticmethod
    def _record_from_row(row: sqlite3.Row) -> DownloadRecord:
        values = dict(row)
        try:
            options = json.loads(values.pop("options_json", "{}"))
        except json.JSONDecodeError as error:
            raise sqlite3.DatabaseError(
                f"Invalid saved options for download {values.get('id')}: {error}"
            ) from error
        if not isinstance(options, dict):
            raise sqlite3.DatabaseError(
                f"Saved options for download {values.get('id')} must be a JSON object."
            )
        values["hidden"] = bool(values["hidden"])
        values["options"] = options
        return DownloadRecord(**values)

    def add_usage(self, day: str, nbytes: int) -> None:
        """Add downloaded bytes to a day (ISO date, e.g. 2026-11-30)."""
        if nbytes <= 0:
            return
        with closing(self._connect()) as connection:
            connection.execute(
                """
                INSERT INTO data_usage (day, bytes) VALUES (?, ?)
                ON CONFLICT(day) DO UPDATE SET bytes = bytes + excluded.bytes
                """,
                (day, int(nbytes)),
            )
            connection.commit()

    def usage_totals(self, day: str) -> tuple[int, int, int]:
        """Return (bytes on `day`, bytes in that day's month, bytes ever)."""
        month = day[:7]
        with closing(self._connect()) as connection:
            today = connection.execute(
                "SELECT COALESCE(SUM(bytes), 0) FROM data_usage WHERE day = ?", (day,)
            ).fetchone()[0]
            this_month = connection.execute(
                "SELECT COALESCE(SUM(bytes), 0) FROM data_usage WHERE substr(day, 1, 7) = ?", (month,)
            ).fetchone()[0]
            ever = connection.execute("SELECT COALESCE(SUM(bytes), 0) FROM data_usage").fetchone()[0]
        return int(today), int(this_month), int(ever)

    def get_setting(self, key: str, default: str = "") -> str:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT value FROM settings WHERE key = ?",
                (key,),
            ).fetchone()
        return row["value"] if row is not None else default

    def set_setting(self, key: str, value: str) -> None:
        with self._write_lock:
            with closing(self._connect()) as connection:
                connection.execute(
                    """
                    INSERT INTO settings (key, value)
                    VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (key, value),
                )
                connection.commit()

    def update_setting(
        self, key: str, update: Callable[[str], str], default: str = "",
    ) -> str:
        """Apply a read/modify/write callback while holding a SQLite write transaction."""
        with self._write_lock:
            with closing(self._connect()) as connection:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT value FROM settings WHERE key = ?",
                    (key,),
                ).fetchone()
                value = update(row["value"] if row is not None else default)
                if not isinstance(value, str):
                    raise TypeError("A setting update must return a string.")
                connection.execute(
                    """
                    INSERT INTO settings (key, value)
                    VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (key, value),
                )
                connection.commit()
        return value

    def mark_unfinished_interrupted(self) -> None:
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        with closing(self._connect()) as connection:
            connection.execute(
                """
                UPDATE downloads
                SET status = 'Interrupted', updated_at = ?
                WHERE status NOT IN ('Complete', 'Failed', 'Cancelled', 'Interrupted')
                """,
                (now,),
            )
            connection.commit()

    def set_hidden(self, record_id: int, hidden: bool) -> None:
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        with closing(self._connect()) as connection:
            connection.execute(
                "UPDATE downloads SET hidden = ?, updated_at = ? WHERE id = ?",
                (int(hidden), now, record_id),
            )
            connection.commit()

    def delete(self, record_id: int) -> None:
        self.set_hidden(record_id, True)

    def export_to_csv(self, file_path: Path) -> int:
        import csv
        records = self.list_records(include_hidden=True)
        file_path.parent.mkdir(parents=True, exist_ok=True)
        with file_path.open("w", newline="", encoding="utf-8-sig") as file:
            writer = csv.writer(file)
            writer.writerow(["ID", "Status", "Progress", "Details", "Destination", "URL", "Created At"])
            for record in records:
                writer.writerow([
                    record.id,
                    record.status,
                    record.progress,
                    record.details,
                    record.destination,
                    record.url,
                    record.created_at,
                ])
        return len(records)
