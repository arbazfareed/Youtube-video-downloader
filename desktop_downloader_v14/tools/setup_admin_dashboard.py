"""One-command local setup for the private Smart Downloader administration dashboard."""
from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from admin_store import AdminStore
from license_manager import public_key_pem, private_key_pem
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


DEFAULT_ADMIN_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "SmartDownloader14" / "Admin"


def _load_or_create_private_key(private_path: Path) -> Ed25519PrivateKey:
    if private_path.is_file():
        key = serialization.load_pem_private_key(
            private_path.read_bytes(),
            password=None,
        )
        if not isinstance(key, Ed25519PrivateKey):
            raise ValueError("The existing private key is not an Ed25519 key.")
        return key
    private_path.parent.mkdir(parents=True, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    private_path.write_bytes(private_key_pem(key))
    try:
        private_path.chmod(0o600)
    except OSError:
        pass
    return key


def _install_public_key(public_pem: bytes) -> None:
    license_file = ROOT / "license_manager.py"
    text = license_file.read_text(encoding="utf-8")
    start_marker = "APP_PUBLIC_KEY_PEM = b\"\"\""
    end_marker = "\"\"\"\n\n\nclass LicenseError"
    start = text.find(start_marker)
    end = text.find(end_marker, start)
    if start < 0 or end < 0:
        raise RuntimeError("Could not locate the app public-key block.")
    body = public_pem.decode("ascii").rstrip()
    replacement = 'APP_PUBLIC_KEY_PEM = b"""' + body + '\n"""'
    text = text[:start] + replacement + text[end + len('"""'):]
    license_file.write_text(text, encoding="utf-8")


def setup(
    *,
    username: str,
    password: str,
    admin_dir: Path,
    port: int,
    start: bool,
    open_browser: bool,
) -> dict[str, str]:
    admin_dir.mkdir(parents=True, exist_ok=True)
    database = admin_dir / "admin.sqlite3"
    private_key_path = admin_dir / "license-private-key.pem"
    public_key_path = admin_dir / "license-public-key.pem"
    activation_token = secrets.token_urlsafe(32)

    private_key = _load_or_create_private_key(private_key_path)
    public_pem = public_key_pem(private_key)
    public_key_path.write_bytes(public_pem)
    _install_public_key(public_pem)

    store = AdminStore(database)
    try:
        store.create_admin(username, password)
    except ValueError as error:
        if "already exists" not in str(error):
            raise
        store.reset_admin_password(username, password)
    store.ensure_session_secret()

    config = {
        "database": str(database),
        "private_key": str(private_key_path),
        "public_key": str(public_key_path),
        "host": "127.0.0.1",
        "port": str(port),
        "activation_url": f"http://127.0.0.1:{port}/api/v1/activations",
        "activation_token": activation_token,
    }
    config_path = admin_dir / "admin-dashboard.json"
    config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        config_path.chmod(0o600)
    except OSError:
        pass

    if start:
        environment = os.environ.copy()
        environment["SMART_DOWNLOADER_ADMIN_DB"] = str(database)
        environment["SMART_DOWNLOADER_LICENSE_PRIVATE_KEY"] = str(private_key_path)
        environment["SMART_DOWNLOADER_ADMIN_ACTIVATION_TOKEN"] = activation_token
        environment["SMART_DOWNLOADER_ADMIN_SECURE_COOKIE"] = "0"
        command = [
            sys.executable,
            str(ROOT / "tools" / "admin_dashboard.py"),
            "run",
            "--db",
            str(database),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ]
        subprocess.Popen(
            command,
            cwd=str(ROOT),
            env=environment,
            creationflags=subprocess.CREATE_NEW_CONSOLE if os.name == "nt" else 0,
        )
        if open_browser:
            webbrowser.open(f"http://127.0.0.1:{port}/admin/login")

    return {
        "database": str(database),
        "private_key": str(private_key_path),
        "public_key": str(public_key_path),
        "config": str(config_path),
        "url": f"http://127.0.0.1:{port}/admin/login",
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Set up and optionally start the local private dashboard.",
    )
    parser.add_argument("--username", default="arbaz")
    parser.add_argument("--password", default="")
    parser.add_argument("--admin-dir", type=Path, default=DEFAULT_ADMIN_DIR)
    parser.add_argument("--port", type=int, default=8091)
    parser.add_argument("--no-start", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    password = args.password
    if not password:
        import getpass

        password = getpass.getpass("Administrator password (12+ characters): ")
    if len(password) < 12:
        parser.error("Administrator password must be at least 12 characters.")

    try:
        result = setup(
            username=args.username,
            password=password,
            admin_dir=args.admin_dir.expanduser(),
            port=args.port,
            start=not args.no_start,
            open_browser=not args.no_browser,
        )
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Setup failed: {error}", file=sys.stderr)
        return 1

    print("Admin dashboard setup complete.")
    print(f"Username: {args.username}")
    print(f"URL: {result['url']}")
    print(f"Database: {result['database']}")
    print(f"Private key: {result['private_key']}")
    print(f"Public key: {result['public_key']}")
    print(f"Config: {result['config']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
