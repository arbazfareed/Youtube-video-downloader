"""A tiny local proxy that makes JavaScript (browser) mode safe.

The browser is started with ``--proxy-server`` pointing here and with loopback *not* bypassed, so every
request it makes (the page, scripts, images, fetch/XHR calls, redirects, web sockets) arrives here.  For each
one the proxy resolves the host itself, refuses the connection unless **every** address is a public internet
address, and then connects to the exact address it checked.  Checking and connecting with the same answer means
a hostname that changes its DNS reply between the check and the connection ("DNS rebinding") cannot reach a
private network.

Nothing here reads or changes the content that passes through; the proxy only decides where it may go and
counts the bytes.
"""
from __future__ import annotations

import ipaddress
import select
import socket
import socketserver
import threading
import time
from urllib.parse import urlsplit

MAX_HEAD_BYTES = 65536
CONNECT_TIMEOUT = 15.0


def is_allowed(address: str, port: int) -> bool:
    """True only for globally routable internet addresses.  Tests replace this to reach a local test site."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    return bool(ip.is_global) and not ip.is_multicast


class _Blocked(Exception):
    pass


class _UpstreamConnectError(Exception):
    """A permitted public destination could not accept a TCP connection."""
    pass


class SafeProxy:
    """Start with :meth:`start` (returns the port), stop with :meth:`stop`; usable as a context manager."""

    def __init__(self, max_bytes: int | None = 60 * 1024 * 1024, deadline_seconds: float | None = 120.0) -> None:
        """``max_bytes`` / ``deadline_seconds`` cap one browser page; pass ``None`` for a proxy that serves a whole
        crawl (the crawler enforces its own size and time limits)."""
        self.max_bytes = max_bytes
        self.deadline = None if deadline_seconds is None else time.monotonic() + deadline_seconds
        self.port = 0
        self.blocked: list[str] = []
        self.bytes = 0
        self._lock = threading.Lock()
        self._server: socketserver.ThreadingTCPServer | None = None
        self._thread: threading.Thread | None = None

    # -- lifecycle
    def start(self) -> int:
        proxy = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:           # one connection from the browser
                try:
                    proxy._serve(self.request)
                except Exception:               # noqa: BLE001 - a broken connection must never kill the proxy
                    pass

        class Server(socketserver.ThreadingTCPServer):
            daemon_threads = True
            allow_reuse_address = True
            request_queue_size = 64

        self._server = Server(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self._thread.start()
        self.port = self._server.server_address[1]
        return self.port

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def __enter__(self) -> "SafeProxy":
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()

    # -- bookkeeping
    def _block(self, target: str) -> None:
        with self._lock:
            if len(self.blocked) < 200:
                self.blocked.append(target)

    def _count(self, size: int) -> None:
        with self._lock:
            self.bytes += size

    # -- one connection
    @staticmethod
    def _read_head(client: socket.socket) -> tuple[bytes, bytes]:
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = client.recv(8192)
            if not chunk:
                break
            data += chunk
            if len(data) > MAX_HEAD_BYTES:
                raise _Blocked("request header too large")
        head, _, rest = data.partition(b"\r\n\r\n")
        return head, rest

    def _connect(self, host: str, port: int) -> socket.socket:
        """Resolve, require a public address for every answer, then connect to the one that was checked."""
        host = host.strip("[]").rstrip(".")
        if not host or not 1 <= port <= 65535:
            raise _Blocked("bad destination")
        try:
            records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except (socket.gaierror, UnicodeError):
            raise _UpstreamConnectError("DNS resolution failed") from None
        addresses = [record[4][0] for record in records]
        if not addresses:
            raise _UpstreamConnectError("DNS returned no addresses")
        if not all(is_allowed(address, port) for address in addresses):
            raise _Blocked("private or local address")
        last: Exception | None = None
        for family, kind, proto, _canon, sockaddr in records:
            upstream = None
            try:
                upstream = socket.socket(family, kind, proto)
                upstream.settimeout(CONNECT_TIMEOUT)
                upstream.connect(sockaddr)                    # the exact address that was just checked
                upstream.settimeout(None)
                return upstream
            except OSError as error:
                last = error
                if upstream is not None:
                    try:
                        upstream.close()
                    except OSError:
                        pass
        raise _UpstreamConnectError(f"public destination connection failed: {last}")

    def _serve(self, client: socket.socket) -> None:
        client.settimeout(30)
        try:
            head, rest = self._read_head(client)
            lines = head.split(b"\r\n")
            method, target, version = (lines[0].decode("latin-1").split(" ", 2) + ["", ""])[:3]
            if method.upper() == "CONNECT":
                host, _, port_text = target.rpartition(":")
                destination = (host, int(port_text or 443))
                label = target
                path_head = None
            else:
                parts = urlsplit(target)
                if parts.scheme != "http" or not parts.hostname:
                    raise _Blocked("only http:// and CONNECT requests are accepted")
                destination = (parts.hostname, parts.port or 80)
                label = target
                origin_form = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
                kept = [ln for ln in lines[1:]
                        if ln and not ln.lower().startswith((b"proxy-", b"connection:", b"keep-alive:"))]
                path_head = b"\r\n".join([f"{method} {origin_form} {version}".encode("latin-1"), *kept,
                                          b"Connection: close"]) + b"\r\n\r\n"
            try:
                upstream = self._connect(*destination)
            except _UpstreamConnectError:
                # The destination passed the address policy; this is an upstream transport
                # failure, not a security-policy block. Keep the distinction visible to callers.
                client.sendall(b"HTTP/1.1 502 Bad Gateway\r\nX-SafeProxy-Error: upstream-connect\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                return
            except _Blocked as error:
                self._block(f"{label} ({error})")
                client.sendall(b"HTTP/1.1 403 Blocked by safe-network mode\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                return
            try:
                if path_head is None:
                    client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                else:
                    upstream.sendall(path_head)
                if rest:
                    upstream.sendall(rest)
                self._pipe(client, upstream)
            finally:
                upstream.close()
        except _Blocked as error:
            self._block(str(error))
            try:
                client.sendall(b"HTTP/1.1 400 Bad request\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            except OSError:
                pass
        except (OSError, ValueError):
            pass
        finally:
            try:
                client.close()
            except OSError:
                pass

    def _pipe(self, a: socket.socket, b: socket.socket) -> None:
        sockets = [a, b]
        while True:
            if (self.deadline is not None and time.monotonic() > self.deadline) or \
                    (self.max_bytes is not None and self.bytes > self.max_bytes):
                return
            readable, _, broken = select.select(sockets, [], sockets, 0.5)
            if broken:
                return
            for source in readable:
                data = source.recv(65536)
                if not data:
                    return
                self._count(len(data))
                (b if source is a else a).sendall(data)
