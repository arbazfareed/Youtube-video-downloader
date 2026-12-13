"""A minimal Chrome DevTools Protocol client, used only to drive scrolling in the website
scraper's JavaScript-rendering mode.

Until now, JavaScript mode loaded a page exactly once (Chrome's own ``--dump-dom`` headless
flag: load, wait a fixed budget, dump the DOM, exit) and could never see content that only
appears after the page itself scrolls further down - the common "infinite scroll" pattern used
by social feeds, product listings and the like. Reading that content back out needs an actual
back-and-forth with the running browser: scroll, wait, check whether anything new arrived, and
repeat - which the one-shot ``--dump-dom`` flag cannot do.

This module is deliberately small. It is not a general browser-automation library (that job
belongs to something like Selenium or Playwright, which this project does not depend on): it
implements only the handful of DevTools Protocol commands the scroll loop in
:func:`site_scraper.render_with_browser` needs - navigate, evaluate a JavaScript expression, and
nothing else. Everything still goes through the same :mod:`site_render_proxy` safe-network proxy
as the one-shot path; this module only talks to Chrome's own local debugging port on
``127.0.0.1``, never to the page's own network traffic.
"""
from __future__ import annotations

import itertools
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

from websockets.exceptions import WebSocketException
from websockets.sync.client import ClientConnection, connect as _ws_connect


class CDPError(Exception):
    """Raised when the DevTools Protocol connection, or a command sent over it, fails."""


def read_devtools_port(profile_dir: str, timeout: float) -> int:
    """Wait for Chrome to write its ``DevToolsActivePort`` file in ``profile_dir`` and return the
    port number from it.

    Chrome writes this file itself, the moment its debugging port is actually open and ready -
    there is no race with a port chosen by us and handed to Chrome, and nothing to parse out of
    its stdout/stderr (which ``--headless=new`` otherwise gives no reliable, documented format for).
    """
    path = Path(profile_dir) / "DevToolsActivePort"
    deadline = time.monotonic() + max(0.1, timeout)
    last_contents = ""
    while time.monotonic() < deadline:
        try:
            last_contents = path.read_text(encoding="utf-8")
        except OSError:
            time.sleep(0.05)
            continue
        first_line = last_contents.splitlines()[0].strip() if last_contents.splitlines() else ""
        if first_line.isdigit():
            return int(first_line)
        time.sleep(0.05)
    raise CDPError("The browser never opened its DevTools debugging port in time.")


def _first_page_target(port: int, timeout: float) -> str:
    """The ``webSocketDebuggerUrl`` of Chrome's initial page target."""
    deadline = time.monotonic() + max(0.1, timeout)
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=1) as response:
                targets = json.loads(response.read().decode("utf-8", errors="replace"))
            for target in targets:
                if target.get("type") == "page" and target.get("webSocketDebuggerUrl"):
                    return target["webSocketDebuggerUrl"]
        except (urllib.error.URLError, OSError, ValueError) as error:
            last_error = error
        time.sleep(0.05)
    raise CDPError(f"The browser never reported a page to control: {last_error}")


class CDPSession:
    """A connection to one Chrome page target: enough to navigate it and run JavaScript in it."""

    def __init__(self, port: int, timeout: float = 10.0) -> None:
        ws_url = _first_page_target(port, timeout)
        try:
            # proxy=None: this is strictly local control-plane traffic to the browser's own
            # debugging port, never the page's own network traffic, so it must never be routed
            # through a user's configured HTTP(S) proxy even if their environment doesn't exempt
            # localhost from it. (Deliberately not passing legacy=True here: that flag isn't
            # recognized by every websockets version in our supported range, and omitting it is
            # harmless - at worst a cosmetic deprecation warning on the newest versions - since we
            # always close the connection ourselves in close() below rather than relying on a
            # context manager.)
            self._socket: ClientConnection = _ws_connect(ws_url, open_timeout=timeout, proxy=None)
        except (WebSocketException, OSError, TimeoutError) as error:
            raise CDPError(f"Could not connect to the browser's debugging port: {error}") from None
        self._next_id = itertools.count(1)
        self._send("Page.enable", timeout=timeout)
        self._send("Runtime.enable", timeout=timeout)

    def close(self) -> None:
        try:
            self._socket.close()
        except (WebSocketException, OSError):
            pass

    def _send(self, method: str, params: dict | None = None, timeout: float = 10.0) -> dict:
        """Send one command and wait for its matching reply, ignoring unrelated event messages
        that arrive on the same connection in the meantime."""
        message_id = next(self._next_id)
        try:
            self._socket.send(json.dumps({"id": message_id, "method": method, "params": params or {}}))
            deadline = time.monotonic() + max(0.1, timeout)
            while time.monotonic() < deadline:
                remaining = max(0.05, deadline - time.monotonic())
                raw = self._socket.recv(timeout=remaining)
                message = json.loads(raw)
                if message.get("id") == message_id:
                    if "error" in message:
                        raise CDPError(f"{method} failed: {message['error']}")
                    return message.get("result", {})
        except (WebSocketException, OSError, TimeoutError) as error:
            raise CDPError(f"{method} did not complete: {error}") from None
        raise CDPError(f"{method} timed out waiting for a reply.")

    def navigate(self, url: str, timeout: float = 30.0) -> None:
        self._send("Page.navigate", {"url": url}, timeout=timeout)

    def evaluate(self, expression: str, timeout: float = 10.0):
        """Run a JavaScript expression in the page and return its value. Raises :class:`CDPError`
        if the expression itself throws, so a caller never silently treats a script error as a
        real (e.g. ``None`` or ``0``) result."""
        result = self._send(
            "Runtime.evaluate", {"expression": expression, "returnByValue": True}, timeout=timeout)
        if result.get("exceptionDetails"):
            description = result["exceptionDetails"].get("text", "the script raised an error")
            raise CDPError(f"The page's own script failed: {description}")
        return result.get("result", {}).get("value")
