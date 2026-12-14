"""Periodically check a saved channel or playlist link for videos it hasn't seen before.

Without this, keeping up with a channel means remembering to revisit it and paste in
any new links by hand. A "watch" instead remembers which videos were already there the
last time it looked, checks again on a timer, and reports only what's new so the caller
can queue just those videos - never the whole back-catalog, and never the same video twice.

This module only ever reads a channel or playlist's own public listing (the same metadata
a visitor's browser would see) to find video ids and titles. It never signs in, never
bypasses an access control, and never downloads any media itself - it hands back a plain
list of newly-seen videos for the caller to queue through the normal download path.
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field

import yt_dlp

EVERY = {
    "Every hour": 60,
    "Every 6 hours": 6 * 60,
    "Every day": 24 * 60,
    "Every week": 7 * 24 * 60,
}
SETTING_KEY = "channel_watches"

# Keep the saved "already seen" list from growing without bound on a channel with a huge
# back-catalog; only recent ids are ever useful for telling "new" from "already queued".
MAX_KNOWN_IDS = 2000


@dataclass
class ChannelWatch:
    url: str
    folder: str
    every_minutes: int
    known_ids: list[str] = field(default_factory=list)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    next_run: float = 0.0
    last_run: float = 0.0
    last_result: str = "Not checked yet"


def load(raw: str) -> list[ChannelWatch]:
    try:
        items = json.loads(raw or "[]")
        return [ChannelWatch(**item) for item in items if isinstance(item, dict)]
    except (ValueError, TypeError):
        return []


def dump(watches: list[ChannelWatch]) -> str:
    return json.dumps([asdict(watch) for watch in watches])


def due(watches: list[ChannelWatch], now: float | None = None) -> list[ChannelWatch]:
    now = time.time() if now is None else now
    return [watch for watch in watches if watch.next_run <= now]


def mark_checked(
    watch: ChannelWatch,
    result: str,
    known_ids: list[str] | None = None,
    now: float | None = None,
) -> None:
    now = time.time() if now is None else now
    watch.last_run = now
    # A missed check (app closed, computer asleep) happens once when the app comes back,
    # not once per interval that was missed while it was gone.
    watch.next_run = now + watch.every_minutes * 60
    watch.last_result = result
    if known_ids is not None:
        watch.known_ids = known_ids[-MAX_KNOWN_IDS:]


class ChannelWatchError(Exception):
    """Raised when a channel or playlist's current listing could not be read."""


def list_entries(url: str, timeout: float = 60.0) -> list[dict]:
    """Return every video currently listed at ``url``, without downloading anything.

    Each item is ``{"id": ..., "url": ..., "title": ...}``. yt-dlp's "flat" extraction
    reads only the listing page itself (titles and ids), not each video's own page, so
    checking even a large channel stays fast and light. The order yt-dlp reports is kept
    as given, since a channel or playlist's new uploads are usually near the start of its
    listing rather than scattered through it.
    """
    options = {
        "extract_flat": True,
        "skip_download": True,
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": timeout,
    }
    try:
        with yt_dlp.YoutubeDL(options) as downloader:
            info = downloader.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError as error:
        raise ChannelWatchError(str(error)) from error
    if not info:
        return []
    entries = info.get("entries")
    if entries is None:
        entries = [info]       # a single video link, not a playlist or channel

    result = []
    for entry in entries:
        if not entry:
            continue
        video_id = entry.get("id")
        if not video_id:
            continue
        entry_url = entry.get("webpage_url") or entry.get("url") or ""
        if entry_url and "://" not in entry_url:
            # Flat extraction for some sites (YouTube included) reports a bare video id
            # here instead of a full link; build the watch link that id refers to.
            entry_url = f"https://www.youtube.com/watch?v={entry_url}"
        if not entry_url:
            continue
        result.append({
            "id": str(video_id),
            "url": entry_url,
            "title": entry.get("title") or entry_url,
        })
    return result


def find_new_entries(entries: list[dict], known_ids: list[str]) -> list[dict]:
    """The entries not already in ``known_ids``, in the order ``entries`` was given."""
    known = set(known_ids)
    return [entry for entry in entries if entry["id"] not in known]
