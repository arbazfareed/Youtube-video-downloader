"""Remember which audio track, subtitle choice, volume and playback speed a person last picked
for each video, so the Smart Player can restore them the next time that same file is opened -
instead of always falling back to whatever VLC picks by default.

Tracks are remembered by their label (the name VLC itself reports, such as a language name), not
by their numeric index, because the same video can report its tracks in a different order between
plays. A label that no longer matches any track in the file (the file changed, or this is a
different file that happens to share a path) is simply not applied; it never stops the video from
playing with VLC's own default track.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

MAX_ENTRIES = 500


def default_path() -> Path:
    root = (
        os.environ.get("LOCALAPPDATA")
        or os.environ.get("XDG_DATA_HOME")
        or str(Path.home() / ".local" / "share")
    )
    return Path(root) / "SmartDownloader14" / "track_preferences.json"


class TrackPreferenceStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else default_path()
        self._lock = threading.Lock()

    @staticmethod
    def _key(media: Path | str) -> str:
        try:
            return str(Path(media).resolve())
        except OSError:
            return str(media)

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, data: dict) -> None:
        if len(data) > MAX_ENTRIES:
            newest = sorted(data.items(), key=lambda item: item[1].get("saved", 0), reverse=True)
            data = dict(newest[:MAX_ENTRIES])
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data), encoding="utf-8")
        os.replace(temporary, self.path)

    def get_audio(self, media: Path | str) -> str | None:
        """The last audio track label chosen for this file, or None if none was ever saved."""
        entry = self._read().get(self._key(media))
        if not isinstance(entry, dict):
            return None
        value = entry.get("audio")
        return value if isinstance(value, str) and value else None

    def get_subtitle(self, media: Path | str) -> str | None:
        """The last subtitle track label chosen, "" for "turned off", or None if nothing was
        ever saved for this file (so the player's own default should be left alone)."""
        entry = self._read().get(self._key(media))
        if not isinstance(entry, dict) or "subtitle" not in entry:
            return None
        value = entry.get("subtitle")
        return value if isinstance(value, str) else ""

    def save_audio(self, media: Path | str, label: str) -> None:
        if not label:
            return
        with self._lock:
            data = self._read()
            entry = data.setdefault(self._key(media), {})
            entry["audio"] = label
            entry["saved"] = time.time()
            self._write(data)

    def save_subtitle(self, media: Path | str, label: str | None) -> None:
        """``label`` is the chosen subtitle track's name, or "" (or None) for "turned off"."""
        with self._lock:
            data = self._read()
            entry = data.setdefault(self._key(media), {})
            entry["subtitle"] = label or ""
            entry["saved"] = time.time()
            self._write(data)

    def get_volume(self, media: Path | str) -> int | None:
        """The last preview volume (0-100) chosen for this file, or None if none was ever saved."""
        entry = self._read().get(self._key(media))
        if not isinstance(entry, dict):
            return None
        value = entry.get("volume")
        if not isinstance(value, int) or isinstance(value, bool):
            return None
        if value < 0 or value > 100:
            return None
        return value

    def get_speed(self, media: Path | str) -> str | None:
        """The last playback speed label (such as "1.0x") chosen, or None if none was ever saved."""
        entry = self._read().get(self._key(media))
        if not isinstance(entry, dict):
            return None
        value = entry.get("speed")
        return value if isinstance(value, str) and value else None

    def save_volume(self, media: Path | str, volume: int) -> None:
        try:
            volume = int(volume)
        except (TypeError, ValueError):
            return
        if volume < 0 or volume > 100:
            return
        with self._lock:
            data = self._read()
            entry = data.setdefault(self._key(media), {})
            entry["volume"] = volume
            entry["saved"] = time.time()
            self._write(data)

    def save_speed(self, media: Path | str, speed: str) -> None:
        if not speed:
            return
        with self._lock:
            data = self._read()
            entry = data.setdefault(self._key(media), {})
            entry["speed"] = speed
            entry["saved"] = time.time()
            self._write(data)
