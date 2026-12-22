"""Setup and launch commands for the private license administration dashboard."""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Set up or run the private Smart Downloader admin dashboard.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    setup = subparsers.add_parser("setup")
    setup.add_argument("--db", type=Path)
    setup.add_argument("--username", default="admin")
    setup.add_argument("--password", default="")

    run = subparsers.add_parser("run")
    run.add_argument("--db", type=Path)
    run.add_argument("--host", default="127.0.0.1")
    run.add_argument("--port", type=int, default=8091)

    args = parser.parse_args()
    if args.command == "setup":
        from admin_store import AdminStore

        database = args.db or (
            Path.home() / ".smart-downloader-admin" / "admin.sqlite3"
        )
        password = args.password or getpass.getpass("Administrator password (12+ characters): ")
        store = AdminStore(database)
        store.create_admin(args.username, password)
        store.ensure_session_secret()
        print(f"Admin database: {database}")
        print(f"Administrator: {args.username}")
        print(
            "Set SMART_DOWNLOADER_LICENSE_PRIVATE_KEY to the private Ed25519 PEM "
            "used with the app's public key."
        )
        print(
            "Set SMART_DOWNLOADER_ADMIN_ACTIVATION_TOKEN for authenticated "
            "desktop activation reporting."
        )
        return 0

    from admin_dashboard import create_app
    import uvicorn

    os_db = args.db
    if os_db is not None:
        import os

        os.environ["SMART_DOWNLOADER_ADMIN_DB"] = str(os_db)
    app = create_app()
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
