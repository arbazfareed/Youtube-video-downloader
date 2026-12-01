"""'Will it fit?': sizes, time and disk room for each quality of a link, before downloading."""
from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

_GIB = 1024 ** 3
_MARGIN = _GIB // 2          # keep this much free after the download

QUALITY_LABELS = {
    4320: "8K (4320p)", 2880: "5K (2880p)", 2160: "4K (2160p)", 1440: "1440p (2K)", 1080: "1080p (Full HD)",
    720: "720p (HD)", 480: "480p", 360: "360p", 240: "240p", 144: "144p",
}


@dataclass
class Option:
    label: str                  # what the Resolution box accepts, or "Audio only"
    height: int
    size: int | None            # bytes
    estimated: bool
    seconds: float | None
    fits: bool | None
    free_after: int | None

    @property
    def selectable(self) -> bool:
        return self.height > 0


@dataclass
class Plan:
    title: str
    duration: float | None
    count: int
    free: int | None
    speed: float | None
    options: list[Option]
    recommended: Option | None
    message: str


def human_size(value: float | None) -> str:
    if value is None:
        return "unknown"
    value = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit in {"B", "KB"} else f"{value:.1f} {unit}"
        value /= 1024
    return "unknown"


def human_time(seconds: float | None) -> str:
    if seconds is None:
        return "unknown speed"
    seconds = int(seconds)
    if seconds < 60:
        return f"{max(seconds, 1)} s"
    if seconds < 3600:
        return f"{seconds // 60} min"
    return f"{seconds // 3600} h {seconds % 3600 // 60} min"


def _size_of(fmt: dict, duration: float | None) -> tuple[int | None, bool]:
    exact = fmt.get("filesize")
    if exact:
        return int(exact), False
    approx = fmt.get("filesize_approx")
    if approx:
        return int(approx), True
    rate = fmt.get("tbr") or ((fmt.get("vbr") or 0) + (fmt.get("abr") or 0)) or fmt.get("abr")
    if rate and duration:
        return int(rate * 1000 / 8 * duration), True
    return None, True


def _has_video(fmt: dict) -> bool:
    return (fmt.get("vcodec") or "none") != "none" and bool(fmt.get("height"))


def _has_audio(fmt: dict) -> bool:
    return (fmt.get("acodec") or "none") != "none"


def label_for(height: int) -> str:
    for known in sorted(QUALITY_LABELS, reverse=True):
        if height >= known:
            return QUALITY_LABELS[known]
    return f"{height}p"


def build_plan(info: dict, free: int | None, speed: float | None) -> Plan:
    entries = info.get("entries")
    count = 1
    if entries:
        count = int(info.get("playlist_count") or len(entries) or 1)
        first = next((e for e in entries if e), None)
        info = {**(first or {}), "title": info.get("title") or (first or {}).get("title", "")}
    duration = info.get("duration")
    formats = [f for f in info.get("formats") or [] if f.get("format_note") != "storyboard"]
    audio_only = [f for f in formats if _has_audio(f) and not _has_video(f)]
    best_audio = max(audio_only, key=lambda f: (f.get("abr") or 0, f.get("filesize") or 0), default=None)
    audio_size, audio_est = _size_of(best_audio, duration) if best_audio else (None, True)

    rows: dict[int, tuple[int | None, bool]] = {}
    for fmt in formats:
        if not _has_video(fmt):
            continue
        height = int(fmt["height"])
        size, estimated = _size_of(fmt, duration)
        if not _has_audio(fmt):
            if size is not None and audio_size is not None:
                size, estimated = size + audio_size, estimated or audio_est
            elif size is not None:
                estimated = True
        current = rows.get(height)
        if current is None or (size is not None and (current[0] is None or size > current[0])):
            rows[height] = (size, estimated)
    direct = info.get("direct_size")
    if direct and not rows:
        rows[0] = (int(direct), False)

    def make(label: str, height: int, size: int | None, estimated: bool) -> Option:
        total = size * count if size is not None else None
        seconds = total / speed if total is not None and speed else None
        free_after = free - total if free is not None and total is not None else None
        fits = None if free_after is None else free_after >= _MARGIN
        return Option(label, height, total, estimated or count > 1, seconds, fits, free_after)

    options = [make(label_for(h) if h else "This file", h, *rows[h]) for h in sorted(rows, reverse=True)]
    if best_audio is not None and audio_size is not None:
        options.append(make("Audio only", -1, audio_size, audio_est))
    video_options = [o for o in options if o.height != -1]
    recommended = next((o for o in video_options if o.fits), None) or next((o for o in options if o.fits), None)
    title = info.get("title") or ""
    message = _message(recommended, options, free, speed, count)
    return Plan(title, duration, count, free, speed, options, recommended, message)


def _message(recommended: Option | None, options: list[Option], free: int | None, speed: float | None, count: int) -> str:
    if not options:
        return "Could not find any sizes for this link."
    where = f"{human_size(free)} free" if free is not None else "free space unknown"
    extra = f" (about {count} videos)" if count > 1 else ""
    if recommended is None:
        if all(o.size is None for o in options):
            return "The site does not say how big the files are, so the planner cannot tell if it will fit."
        smallest = min((o for o in options if o.size is not None), key=lambda o: o.size)
        return (f"Nothing fits in {where}. The smallest is {smallest.label}, {human_size(smallest.size)}{extra}. "
                "Free up space or choose another folder.")
    best_overall = options[0]
    when = f", about {human_time(recommended.seconds)} at your current speed" if recommended.seconds else ""
    if recommended is best_overall or not best_overall.size:
        return f"Best quality fits: {recommended.label}, {human_size(recommended.size)}{extra}{when}. {where}."
    return (f"{best_overall.label} ({human_size(best_overall.size)}) will not fit in {where}. "
            f"Best that fits: {recommended.label}, {human_size(recommended.size)}{extra}{when}.")


def free_space(folder: str | Path) -> int | None:
    path = Path(folder).expanduser()
    while not path.exists() and path != path.parent:
        path = path.parent
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


def average_speed(samples: list[float]) -> float | None:
    recent = [s for s in samples[-30:] if s > 0]
    return sum(recent) / len(recent) if len(recent) >= 3 else None


def _lacks_sizes(info: dict) -> bool:
    if info.get("entries"):
        return False
    return not any(_size_of(f, info.get("duration"))[0] for f in info.get("formats") or [])


class _Quiet:
    def debug(self, *_a): pass
    def info(self, *_a): pass
    def warning(self, *_a): pass
    def error(self, *_a): pass


def fetch_info(url: str, headers: dict | None = None, proxy: str = "") -> dict:
    """Ask the site what it offers, without downloading anything."""
    import requests
    import yt_dlp

    options = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": False,
               "playlistend": 1, "socket_timeout": 20, "extract_flat": False, "logger": _Quiet()}
    if headers:
        options["http_headers"] = dict(headers)
    if proxy:
        options["proxy"] = proxy
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=False)
        if info and not _lacks_sizes(info):
            return info
    except yt_dlp.utils.DownloadError as error:
        message = str(error)
        if "Unsupported URL" not in message and "generic" not in message.casefold():
            raise
    response = requests.head(url, allow_redirects=True, timeout=20, headers=headers or {})
    size = int(response.headers.get("Content-Length") or 0)
    if response.status_code >= 400 or not size:
        raise RuntimeError("The site did not say how large this link is.")
    return {"title": Path(response.url.split("?")[0]).name or url, "direct_size": size, "formats": []}
