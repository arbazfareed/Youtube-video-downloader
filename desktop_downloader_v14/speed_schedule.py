"""Automatically throttles (or lifts the throttle on) the download speed cap at chosen
times of day, so downloads can run slower - or not at all - during hours you choose
(work hours, say) and go back to normal the rest of the time, without you remembering
to change the speed cap by hand.

A schedule is a list of time-of-day windows, each with its own speed cap. At any given
moment, the first enabled window whose hours contain that moment wins; outside every
window, whatever speed cap is currently set by hand applies, exactly as it always has.
This is time-of-day only (the same every day of the week) - there is no day-of-week
rule here, to keep what a window means easy to see at a glance.
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import asdict, dataclass, field

SETTING_KEY = "speed_schedule_windows"
MINUTES_PER_DAY = 24 * 60


@dataclass
class SpeedWindow:
    start_minutes: int             # minutes since local midnight, 0-1439
    end_minutes: int                # minutes since local midnight, 0-1439
    limit: int | None               # bytes/second cap during this window, or None for unlimited
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    enabled: bool = True


def parse_time(value: str) -> int:
    """Parse a 24-hour "HH:MM" time into minutes since midnight."""
    match = re.fullmatch(r"([0-9]{1,2}):([0-5][0-9])", value.strip())
    if not match:
        raise ValueError('Use a 24-hour time such as "09:00" or "22:30".')
    hour = int(match.group(1))
    if not 0 <= hour <= 23:
        raise ValueError("Hour must be between 0 and 23.")
    return hour * 60 + int(match.group(2))


def format_time(minutes: int) -> str:
    minutes = minutes % MINUTES_PER_DAY
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def contains(window: SpeedWindow, now_minutes: int) -> bool:
    """Whether ``now_minutes`` falls inside ``window``, including a window that spans
    midnight (e.g. 22:00 to 06:00, covering the overnight hours)."""
    start, end = window.start_minutes % MINUTES_PER_DAY, window.end_minutes % MINUTES_PER_DAY
    if start == end:
        return True                 # a window with equal start and end covers the full day
    if start < end:
        return start <= now_minutes < end
    return now_minutes >= start or now_minutes < end


def active_limit(windows: list[SpeedWindow], now_minutes: int, default_limit: int | None) -> int | None:
    """The speed cap that should be in effect right now.

    Returns the first enabled window's cap whose hours contain ``now_minutes``, in list
    order, or ``default_limit`` (whatever speed cap is currently set by hand) if no
    window currently applies.
    """
    for window in windows:
        if window.enabled and contains(window, now_minutes):
            return window.limit
    return default_limit


def load(raw: str) -> list[SpeedWindow]:
    try:
        items = json.loads(raw or "[]")
        return [SpeedWindow(**item) for item in items if isinstance(item, dict)]
    except (ValueError, TypeError):
        return []


def dump(windows: list[SpeedWindow]) -> str:
    return json.dumps([asdict(window) for window in windows])


def work_hours_window(
    work_start: str = "09:00",
    work_end: str = "18:00",
    work_limit: int | None = 1 * 1024 * 1024,
) -> SpeedWindow:
    """Convenience preset for the common 09:00–18:00 work-hours case."""
    return SpeedWindow(
        start_minutes=parse_time(work_start),
        end_minutes=parse_time(work_end),
        limit=work_limit,
    )
