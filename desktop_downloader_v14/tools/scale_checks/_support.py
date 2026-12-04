"""Shared helpers for the scale checks: a local test website and resource measurements."""
import http.server
import os
import re
import resource
import sys
import threading
from pathlib import Path
from unittest import mock

APP_DIR = Path(__file__).resolve().parents[2]
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import site_render_proxy
import site_scraper


def local_site(pages: int, kind: str = "ok", fanout: int = 5):
    """Start a local website with ``pages`` linked pages (a tree: page i links to i*fanout+1 .. i*fanout+fanout)."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, code, body=b"", content_type="text/html"):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.partition("?")[0]
            if path == "/robots.txt":
                if kind == "blocked":
                    return self.send(200, b"User-agent: *\nDisallow: /\n", "text/plain")
                return self.send(404)
            if kind == "error":
                return self.send(500, b"boom")
            if kind == "pdf":
                return self.send(200, b"%PDF-1.4 x", "application/pdf")
            match = re.fullmatch(r"/p(\d+)", path)
            if path != "/" and not match:
                return self.send(404)
            i = int(match.group(1)) if match else 0
            if i >= pages:
                return self.send(404)
            links = "".join(f'<a href="/p{j}">n{j}</a>' for j in range(i * fanout + 1, i * fanout + fanout + 1) if j < pages)
            body = (f"<html><head><title>Site {self.server.server_port} page {i}</title></head><body><main>"
                    f"<h1>Item {i}</h1><p>{'Words about the item. ' * 30}</p>"
                    f"<table><tr><th>Item</th><th>Price</th></tr><tr><td>Thing {i}</td><td>${i}.99</td></tr>"
                    f"<tr><td>Other {i}</td><td>$2</td></tr></table>{links}</main></body></html>").encode()
            return self.send(200, body)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}/", server


def allow_local():
    """Let the scraper reach the loopback test sites (the real safety checks stay on for everything else)."""
    return [mock.patch.object(site_scraper, "_validate_public_url", side_effect=lambda u: u),
            mock.patch.object(site_render_proxy, "is_allowed", lambda address, port: True)]


def usage() -> dict:
    return {"max_memory_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024,
            "threads": threading.active_count(), "open_files": len(os.listdir("/proc/self/fd"))}


def report(name: str, ok: bool, **numbers) -> bool:
    print(("PASS " if ok else "FAIL ") + name + "  " + "  ".join(f"{k}={v}" for k, v in numbers.items()), flush=True)
    return ok
