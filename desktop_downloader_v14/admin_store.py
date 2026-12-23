"""SQLite-backed records for the private license administration dashboard."""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
import re
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable


SESSION_SECRET_KEY = "admin_session_secret"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=2**14,
        r=8,
        p=1,
    )
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, salt_hex, digest_hex = stored.split("$", 2)
        if algorithm != "scrypt":
            return False
        expected = bytes.fromhex(digest_hex)
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=bytes.fromhex(salt_hex),
            n=2**14,
            r=8,
            p=1,
        )
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


class AdminStore:
    def __init__(self, database_path: Path) -> None:
        self.database_path = Path(database_path).expanduser()
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def _initialize(self) -> None:
        with self._lock, closing(self._connect()) as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS admins (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS customers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS licenses (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE RESTRICT,
                    device_id TEXT NOT NULL,
                    code TEXT NOT NULL,
                    expires TEXT NOT NULL,
                    features TEXT NOT NULL,
                    duration_days INTEGER NOT NULL DEFAULT 0,
                    duration_seconds INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'active',
                    issued_at TEXT NOT NULL,
                    revoked_at TEXT,
                    first_activated_at TEXT,
                    last_activated_at TEXT,
                    activation_count INTEGER NOT NULL DEFAULT 0,
                    issued_by TEXT NOT NULL DEFAULT '',
                    superseded_by INTEGER REFERENCES licenses(id)
                );
                CREATE TABLE IF NOT EXISTS audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    at TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    action TEXT NOT NULL,
                    target TEXT NOT NULL,
                    details TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_licenses_customer ON licenses(customer_id);
                CREATE INDEX IF NOT EXISTS idx_licenses_device ON licenses(device_id);
                CREATE INDEX IF NOT EXISTS idx_audit_at ON audit(at);
                """
            )
            connection.commit()
            columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(licenses)").fetchall()
            }
            if "duration_days" not in columns:
                connection.execute(
                    "ALTER TABLE licenses ADD COLUMN duration_days INTEGER NOT NULL DEFAULT 0"
                )
                connection.commit()
            columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(licenses)").fetchall()
            }
            if "duration_seconds" not in columns:
                connection.execute(
                    "ALTER TABLE licenses ADD COLUMN duration_seconds INTEGER NOT NULL DEFAULT 0"
                )
                connection.commit()
            columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(licenses)").fetchall()
            }
            if "tier" not in columns:
                connection.execute(
                    "ALTER TABLE licenses ADD COLUMN tier TEXT NOT NULL DEFAULT 'standard'"
                )
            if "price" not in columns:
                connection.execute(
                    "ALTER TABLE licenses ADD COLUMN price REAL NOT NULL DEFAULT 0"
                )
            connection.commit()

    def ensure_session_secret(self) -> str:
        with self._lock, closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT value FROM settings WHERE key = ?",
                (SESSION_SECRET_KEY,),
            ).fetchone()
            if row:
                return str(row["value"])
            secret = secrets.token_hex(32)
            connection.execute(
                "INSERT INTO settings(key, value) VALUES(?, ?)",
                (SESSION_SECRET_KEY, secret),
            )
            connection.commit()
            return secret

    def set_setting(self, key: str, value: str) -> None:
        with self._lock, closing(self._connect()) as connection:
            connection.execute(
                """
                INSERT INTO settings(key, value) VALUES(?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )
            connection.commit()

    def get_setting(self, key: str, default: str = "") -> str:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT value FROM settings WHERE key = ?",
                (key,),
            ).fetchone()
            return str(row["value"]) if row else default

    def create_admin(self, username: str, password: str) -> None:
        username = username.strip()
        if not username or len(username) > 100:
            raise ValueError("Enter a valid administrator username.")
        if len(password) < 12:
            raise ValueError("Administrator password must be at least 12 characters.")
        with self._lock, closing(self._connect()) as connection:
            exists = connection.execute(
                "SELECT 1 FROM admins WHERE username = ?",
                (username,),
            ).fetchone()
            if exists:
                raise ValueError("That administrator username already exists.")
            connection.execute(
                "INSERT INTO admins(username, password_hash, created_at) VALUES(?, ?, ?)",
                (username, hash_password(password), _utc_now()),
            )
            connection.commit()

    def reset_admin_password(self, username: str, password: str) -> None:
        if len(password) < 12:
            raise ValueError("Administrator password must be at least 12 characters.")
        with self._lock, closing(self._connect()) as connection:
            cursor = connection.execute(
                "UPDATE admins SET password_hash = ? WHERE username = ?",
                (hash_password(password), username.strip()),
            )
            connection.commit()
            if cursor.rowcount != 1:
                raise ValueError("Administrator username was not found.")

    def authenticate(self, username: str, password: str) -> bool:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT password_hash FROM admins WHERE username = ?",
                (username.strip(),),
            ).fetchone()
        return bool(row and verify_password(password, str(row["password_hash"])))

    def create_customer(self, name: str, email: str = "", notes: str = "") -> int:
        name = name.strip()
        if not name or len(name) > 200:
            raise ValueError("Enter a valid customer name.")
        now = _utc_now()
        with self._lock, closing(self._connect()) as connection:
            cursor = connection.execute(
                """
                INSERT INTO customers(name, email, notes, created_at, updated_at)
                VALUES(?, ?, ?, ?, ?)
                """,
                (name, email.strip()[:300], notes.strip()[:4000], now, now),
            )
            connection.commit()
            return int(cursor.lastrowid)

    def customers(self) -> list[dict]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """
                SELECT c.*, COUNT(l.id) AS license_count,
                       SUM(CASE WHEN l.status = 'active' THEN 1 ELSE 0 END) AS active_count
                FROM customers c
                LEFT JOIN licenses l ON l.customer_id = c.id
                GROUP BY c.id
                ORDER BY c.created_at DESC, c.id DESC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def customer(self, customer_id: int) -> dict | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM customers WHERE id = ?",
                (customer_id,),
            ).fetchone()
        return dict(row) if row else None

    def create_license(
        self,
        *,
        customer_id: int,
        device_id: str,
        code: str,
        expires: str,
        features: Iterable[str],
        issued_by: str,
        duration_days: int = 0,
        duration_seconds: int = 0,
        tier: str = "standard",
        price: float = 0,
    ) -> int:
        if not self.customer(customer_id):
            raise ValueError("Customer was not found.")
        now = _utc_now()
        feature_json = json.dumps(sorted(set(feature for feature in features if feature)))
        with self._lock, closing(self._connect()) as connection:
            cursor = connection.execute(
                """
                INSERT INTO licenses(
                    customer_id, device_id, code, expires, features, duration_days, duration_seconds,
                    status, issued_at, issued_by, tier, price
                ) VALUES(?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)
                """,
                (
                    customer_id,
                    device_id,
                    code,
                    expires,
                    feature_json,
                    max(0, int(duration_days)),
                    max(0, int(duration_seconds)),
                    now,
                    issued_by,
                    str(tier).strip()[:80] or "standard",
                    max(0.0, float(price)),
                ),
            )
            connection.commit()
            return int(cursor.lastrowid)

    def licenses(self) -> list[dict]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """
                SELECT l.*, c.name AS customer_name, c.email AS customer_email
                FROM licenses l
                JOIN customers c ON c.id = l.customer_id
                ORDER BY l.issued_at DESC, l.id DESC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def license(self, license_id: int) -> dict | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                """
                SELECT l.*, c.name AS customer_name, c.email AS customer_email
                FROM licenses l
                JOIN customers c ON c.id = l.customer_id
                WHERE l.id = ?
                """,
                (license_id,),
            ).fetchone()
        return dict(row) if row else None

    def analytics(self, expiring_days: int = 30) -> dict:
        expiring_days = max(1, min(expiring_days, 365))
        today = date.today()
        deadline = today + timedelta(days=expiring_days)
        with closing(self._connect()) as connection:
            licenses = connection.execute(
                "SELECT status, expires, tier, price FROM licenses"
            ).fetchall()
        active = 0
        expiring = 0
        revenue_by_tier: dict[str, float] = {}
        for row in licenses:
            tier = str(row["tier"] or "standard")
            price = float(row["price"] or 0)
            revenue_by_tier[tier] = revenue_by_tier.get(tier, 0.0) + price
            if str(row["status"]) != "active":
                continue
            expires = str(row["expires"] or "")
            if expires in {"", "On activation"}:
                active += 1
                continue
            try:
                expiry = date.fromisoformat(expires[:10])
            except ValueError:
                continue
            if expiry >= today:
                active += 1
                if expiry <= deadline:
                    expiring += 1
        return {
            "active": active,
            "expiring": expiring,
            "revoked": sum(1 for row in licenses if str(row["status"]) == "revoked"),
            "revenue_by_tier": dict(sorted(revenue_by_tier.items())),
        }

    def transfer_license(
        self,
        old_license_id: int,
        *,
        new_device_id: str,
        code: str,
        expires: str,
        features: Iterable[str],
        issued_by: str,
        duration_days: int = 0,
        duration_seconds: int = 0,
        tier: str = "standard",
        price: float = 0,
    ) -> int:
        old = self.license(old_license_id)
        if old is None:
            raise ValueError("License was not found.")
        new_device_id = new_device_id.strip().casefold()
        if not re.fullmatch(r"[0-9a-f]{32}", new_device_id):
            raise ValueError("The new device ID must be 32 hexadecimal characters.")
        new_id = self.create_license(
            customer_id=int(old["customer_id"]),
            device_id=new_device_id,
            code=code,
            expires=expires,
            features=features,
            issued_by=issued_by,
            duration_days=duration_days,
            duration_seconds=duration_seconds,
            tier=tier or str(old.get("tier") or "standard"),
            price=price if price >= 0 else float(old.get("price") or 0),
        )
        now = _utc_now()
        with self._lock, closing(self._connect()) as connection:
            connection.execute(
                "UPDATE licenses SET status='superseded', superseded_by=? WHERE id=?",
                (new_id, old_license_id),
            )
            connection.execute(
                "INSERT INTO audit(at, actor, action, target, details) VALUES(?, ?, ?, ?, ?)",
                (now, issued_by, "license_transferred", str(new_id),
                 f"old_license={old_license_id}; new_device={new_device_id}"),
            )
            connection.commit()
        return new_id

    def revoke_license(self, license_id: int) -> None:
        with self._lock, closing(self._connect()) as connection:
            cursor = connection.execute(
                """
                UPDATE licenses
                SET status = 'revoked', revoked_at = ?
                WHERE id = ? AND status = 'active'
                """,
                (_utc_now(), license_id),
            )
            connection.commit()
            if cursor.rowcount != 1:
                raise ValueError("The license is not active or was not found.")

    def renew_license(
        self,
        old_license_id: int,
        *,
        code: str,
        expires: str,
        features: Iterable[str],
        issued_by: str,
        duration_days: int = 0,
        duration_seconds: int = 0,
    ) -> int:
        old = self.license(old_license_id)
        if old is None:
            raise ValueError("License was not found.")
        new_id = self.create_license(
            customer_id=int(old["customer_id"]),
            device_id=str(old["device_id"]),
            code=code,
            expires=expires,
            features=features,
            issued_by=issued_by,
            duration_days=duration_days,
            duration_seconds=duration_seconds,
        )
        now = _utc_now()
        with self._lock, closing(self._connect()) as connection:
            connection.execute(
                "UPDATE licenses SET status = 'superseded', superseded_by = ? WHERE id = ?",
                (new_id, old_license_id),
            )
            connection.commit()
        return new_id

    def record_activation(self, code: str, device_id: str, customer_name: str = "") -> bool:
        now = _utc_now()
        with self._lock, closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT id, status, duration_days, duration_seconds, expires FROM licenses WHERE code = ?",
                (code,),
            ).fetchone()
            if row is None:
                connection.execute(
                    "INSERT INTO audit(at, actor, action, target, details) VALUES(?, ?, ?, ?, ?)",
                    (now, "activation-api", "unknown_activation", device_id, "Unknown license code"),
                )
                connection.commit()
                return False
            license_id = int(row["id"])
            if str(row["status"]) != "active":
                connection.execute(
                    "INSERT INTO audit(at, actor, action, target, details) VALUES(?, ?, ?, ?, ?)",
                    (now, "activation-api", "inactive_activation", str(license_id), str(row["status"])),
                )
                connection.commit()
                return False
            connection.execute(
                """
                UPDATE licenses
                SET first_activated_at = COALESCE(first_activated_at, ?),
                    last_activated_at = ?,
                    activation_count = activation_count + 1,
                    expires = CASE
                        WHEN (duration_seconds > 0 OR duration_days > 0)
                             AND first_activated_at IS NULL
                            THEN ?
                        ELSE expires
                    END
                WHERE id = ?
                """,
                (
                    now,
                    now,
                    (
                        datetime.fromisoformat(now)
                        + timedelta(
                            seconds=(
                                int(row["duration_seconds"] or 0)
                                or int(row["duration_days"] or 0) * 86400
                            )
                        )
                    ).isoformat(timespec="seconds")
                    if (
                        int(row["duration_seconds"] or 0) > 0
                        or int(row["duration_days"] or 0) > 0
                    )
                    else str(row["expires"] or "On activation"),
                    license_id,
                ),
            )
            connection.execute(
                "INSERT INTO audit(at, actor, action, target, details) VALUES(?, ?, ?, ?, ?)",
                (now, customer_name or "activation-api", "activated", str(license_id), device_id),
            )
            connection.commit()
            return True

    def audit(self, limit: int = 100) -> list[dict]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT * FROM audit ORDER BY id DESC LIMIT ?",
                (max(1, min(limit, 500)),),
            ).fetchall()
        return [dict(row) for row in rows]

    def add_audit(self, actor: str, action: str, target: str, details: str = "") -> None:
        with self._lock, closing(self._connect()) as connection:
            connection.execute(
                "INSERT INTO audit(at, actor, action, target, details) VALUES(?, ?, ?, ?, ?)",
                (_utc_now(), actor[:200], action[:100], target[:200], details[:4000]),
            )
            connection.commit()
