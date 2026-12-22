"""Run the already-configured private dashboard using its local JSON configuration."""
from __future__ import annotations

import json
import os
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from admin_dashboard import create_app


def main() -> int:
    admin_dir = (
        Path(os.environ.get("LOCALAPPDATA") or Path.home())
        / "SmartDownloader14"
        / "Admin"
    )
    config_path = admin_dir / "admin-dashboard.json"
    if not config_path.is_file():
        fallback = Path.home() / ".smart-downloader-admin" / "admin-dashboard.json"
        if fallback.is_file():
            config_path = fallback
    if not config_path.is_file():
        print(
            "Dashboard is not configured yet. Run "
            "'Setup Admin Dashboard.bat' once.",
            file=sys.stderr,
        )
        return 1

    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        print(f"Could not read dashboard configuration: {error}", file=sys.stderr)
        return 1

    os.environ["SMART_DOWNLOADER_ADMIN_DB"] = str(config["database"])
    os.environ["SMART_DOWNLOADER_LICENSE_PRIVATE_KEY"] = str(config["private_key"])
    os.environ["SMART_DOWNLOADER_ADMIN_ACTIVATION_TOKEN"] = str(config["activation_token"])
    os.environ["SMART_DOWNLOADER_ADMIN_SECURE_COOKIE"] = "0"

    host = str(config.get("host", "127.0.0.1"))
    port = int(config.get("port", 8091))
    webbrowser.open(f"http://{host}:{port}/admin/login")

    import uvicorn

    uvicorn.run(create_app(), host=host, port=port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
