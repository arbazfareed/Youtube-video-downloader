"""Counts the bytes the app downloads (thread-safe), so the UI can show data used."""
from __future__ import annotations

import threading
from datetime import date


class UsageMeter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending = 0

    def add(self, nbytes: int) -> None:
        if nbytes > 0:
            with self._lock:
                self._pending += int(nbytes)

    def drain(self) -> int:
        """Return the bytes counted since the last call and reset to zero."""
        with self._lock:
            pending, self._pending = self._pending, 0
        return pending


METER = UsageMeter()


def usage_text(today: int, month: int) -> str:
    from download_engine import format_size
    return f"Data used: {format_size(today)} today · {format_size(month)} this month"


def today_key() -> str:
    return date.today().isoformat()
