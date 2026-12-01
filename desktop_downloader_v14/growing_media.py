"""Play a video while it is still downloading.

The player never opens the half-written ``.part`` file itself (on Windows that
would stop the downloader from renaming it when it finishes, and the player would
hit the end of the file whenever it catches up with the download).  Instead it
reads from a tiny local web server that streams the file, waits for more bytes
when playback catches up, and carries on with the finished file once the download
is done.
"""
from __future__ import annotations

import http.server
import json
import re
import secrets
import struct
import threading
import time
from pathlib import Path
from typing import Callable

MP4_LIKE = {".mp4", ".m4v", ".mov", ".m4a"}
_CHUNK = 256 * 1024


def partial_meta_total(part: Path) -> int | None:
    """Final size recorded by the downloader next to a .part file, if known."""
    try:
        data = json.loads(part.with_name(part.name + ".meta").read_text(encoding="utf-8"))
        total = int(data.get("total") or 0)
        return total if total > 0 else None
    except (OSError, ValueError, TypeError):
        return None


def final_path_for(part: Path) -> Path:
    name = part.name[:-5] if part.name.casefold().endswith(".part") else part.name
    return part.with_name(name)


def current_path(part: Path) -> Path | None:
    """The file to read right now: the .part while downloading, the real file after."""
    if part.is_file():
        return part
    final = final_path_for(part)
    return final if final.is_file() else None


AUDIO_SUFFIXES = {".m4a", ".mp3", ".opus", ".aac", ".ogg", ".weba", ".webm", ".mka"}
VIDEO_SUFFIXES = (".mp4", ".mkv", ".webm", ".mov")
_SPLIT_NAME = re.compile(r"^(?P<stem>.+)\.f[\w-]+\.\w+$")


def split_stem(part: Path) -> str | None:
    """"clip" for "clip.f137.mp4.part": a stream that will be merged with another."""
    match = _SPLIT_NAME.match(final_path_for(part).name)
    return match["stem"] if match else None


def companion_audio(part: Path) -> Path | None:
    """The finished audio stream saved next to a video-only .part, if there is one."""
    stem = split_stem(part)
    if stem is None:
        return None
    own = final_path_for(part).name
    try:
        found = [
            p for p in part.parent.iterdir()
            if p.name != own and p.name.startswith(stem + ".f") and p.is_file()
            and not p.name.casefold().endswith(".part")
            and p.suffix.casefold() in AUDIO_SUFFIXES and p.stat().st_size > 0
        ]
    except OSError:
        return None
    return max(found, key=lambda p: p.stat().st_size) if found else None


def merged_file_for(part: Path) -> Path | None:
    stem = split_stem(part)
    if stem is None:
        return None
    for suffix in VIDEO_SUFFIXES:
        candidate = part.with_name(stem + suffix)
        try:
            if candidate.is_file() and candidate.stat().st_size > 0:
                return candidate
        except OSError:
            continue
    return None


def handoff_state(part: Path, active: Callable[[], bool], ended: bool = False) -> tuple[str, Path | None]:
    """After a video+audio download: keep going, wait for the merge, or switch to the merged file."""
    if split_stem(part) is None:
        return "none", None
    merged = merged_file_for(part)
    gone = not part.is_file() and not final_path_for(part).is_file()
    if (gone or ended) and merged is not None:
        return "go", merged
    if (gone or ended) and active():
        return "wait", None
    return "none", None


def check_ready(path: Path) -> tuple[str, str]:
    """Can the start of this growing file be played yet?

    Returns ("ready" | "not_yet" | "unsupported", short reason for the user).
    """
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            head = handle.read(64 * 1024)
    except OSError:
        return "not_yet", "Buffering the start of the video…"   # not there yet, or briefly locked: just retry
    name = final_path_for(path).name.casefold()
    suffix = "." + name.rsplit(".", 1)[-1] if "." in name else ""
    if suffix in MP4_LIKE:
        return _check_mp4(path, size)
    if suffix in {".mkv", ".webm", ".mka"}:
        if not head.startswith(b"\x1a\x45\xdf\xa3"):
            return ("not_yet", "Waiting for the start of the video.") if size < 4096 else ("unsupported", "Unrecognised video header.")
        return ("ready", "") if size >= 256 * 1024 else ("not_yet", "Buffering the start of the video…")
    if size < 512 * 1024:
        return "not_yet", "Buffering the start of the video…"
    return "ready", ""


def _check_mp4(path: Path, size: int) -> tuple[str, str]:
    """MP4 files can only play early if their index ('moov') comes before the picture data."""
    position = 0
    seen_mdat = False
    try:
        with path.open("rb") as handle:
            while position + 8 <= size:
                handle.seek(position)
                header = handle.read(16)
                length, kind = struct.unpack(">I4s", header[:8])
                if length == 1 and len(header) >= 16:
                    length = struct.unpack(">Q", header[8:16])[0]
                if kind == b"moov":
                    return (("ready", "") if position + length <= size
                            else ("not_yet", "Buffering the start of the video…"))
                if kind == b"mdat":
                    seen_mdat = True
                if length < 8:
                    break
                position += length
    except (OSError, struct.error):
        return "not_yet", "Buffering the start of the video…"
    if seen_mdat:
        return ("unsupported",
                "This video stores its index at the end of the file, so it can only "
                "play once the download has finished.")
    return "not_yet", "Buffering the start of the video…"


class GrowingServer:
    """Serves one growing file on 127.0.0.1 for the player to read."""

    def __init__(self, part: Path, active: Callable[[], bool], wait_seconds: float = 45.0) -> None:
        self.part = Path(part)
        self.active = active
        self.wait_seconds = wait_seconds
        self.token = secrets.token_urlsafe(12)
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_HEAD(self):
                outer._serve(self, False)

            def do_GET(self):
                outer._serve(self, True)

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._stopped = threading.Event()
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        suffix = final_path_for(self.part).suffix or ".mp4"
        return f"http://127.0.0.1:{self._server.server_address[1]}/{self.token}/video{suffix}"

    def stop(self) -> None:
        self._stopped.set()
        try:
            self._server.shutdown()
            self._server.server_close()
        except OSError:
            pass

    # -- internals ---------------------------------------------------------
    def _total(self) -> int | None:
        live = self.part
        if live.is_file():
            return partial_meta_total(live)
        final = final_path_for(self.part)
        try:
            return final.stat().st_size if final.is_file() else None
        except OSError:
            return None

    def _read(self, offset: int, count: int) -> bytes:
        path = current_path(self.part)
        if path is None:
            return b""
        try:
            with path.open("rb") as handle:   # opened and closed per read: never blocks a rename
                handle.seek(offset)
                return handle.read(count)
        except OSError:
            return b""

    def _serve(self, request, send_body: bool) -> None:
        if request.path.split("?")[0].split("/")[1:2] != [self.token]:
            request.send_response(404)
            request.send_header("Content-Length", "0")
            request.end_headers()
            return
        total = self._total()
        start, end = 0, (total - 1 if total else None)
        status = 200
        range_header = request.headers.get("Range", "")
        if range_header.startswith("bytes="):
            first, _, last = range_header[6:].partition("-")
            try:
                start = int(first)
                if last:
                    end = min(int(last), end) if end is not None else int(last)
                status = 206
            except ValueError:
                start = 0
        if total is not None and start >= total:
            request.send_response(416)
            request.send_header("Content-Range", f"bytes */{total}")
            request.send_header("Content-Length", "0")
            request.end_headers()
            return
        request.send_response(status)
        request.send_header("Content-Type", "video/mp4" if final_path_for(self.part).suffix.casefold() in MP4_LIKE else "application/octet-stream")
        request.send_header("Cache-Control", "no-store")
        if total is not None:
            request.send_header("Accept-Ranges", "bytes")
            request.send_header("Content-Length", str(end - start + 1))
            if status == 206:
                request.send_header("Content-Range", f"bytes {start}-{end}/{total}")
        else:
            request.send_header("Accept-Ranges", "none")
            request.send_header("Connection", "close")
            request.close_connection = True
        request.end_headers()
        if not send_body:
            return
        position, deadline = start, time.monotonic() + self.wait_seconds
        try:
            while not self._stopped.is_set() and (end is None or position <= end):
                want = _CHUNK if end is None else min(_CHUNK, end - position + 1)
                chunk = self._read(position, want)
                if chunk:
                    request.wfile.write(chunk)
                    position += len(chunk)
                    deadline = time.monotonic() + self.wait_seconds
                    continue
                if end is None and not self.active() and current_path(self.part) is not None and not self.part.is_file():
                    break           # unknown length and the download has finished: done
                if time.monotonic() > deadline:
                    break
                time.sleep(0.15)
        except (OSError, ValueError):
            pass
