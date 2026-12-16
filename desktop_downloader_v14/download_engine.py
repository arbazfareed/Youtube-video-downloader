from __future__ import annotations

import email.message
import hashlib
import json
import math
import os
import re
import shutil
import threading
import time
from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Callable
from urllib.parse import unquote, urljoin, urlsplit

from bandwidth import GlobalBandwidthLimiter
from cookies import (
    cookie_file_path,
    cookie_source_error,
    is_cookie_file,
    load_cookies,
    normalize_cookie_source,
)
from plugins import emit as emit_plugin_event
from proxy import ProxyRotator
import requests

from usage_meter import METER as USAGE_METER
import yt_dlp
from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor


ProgressCallback = Callable[[str, float | None, str], None]
DIRECT_CHUNK_SIZE = 1024 * 1024
WATCHABLE_CHUNK_SIZE = 64 * 1024   # in-order mode: write often so the file can be played while it grows
FRAGMENT_WORKERS = {"balanced": 4, "fast": 8, "maximum": 16, "in order": 1}
PARALLEL_MIN_SIZE = 4 * 1024 * 1024
PARALLEL_RETRIES = 5
DELTA_MANIFEST_HEADER = "X-Chunk-Hash-Manifest"
MAX_DELTA_CHUNK_SIZE = 64 * 1024 * 1024
DIRECT_FILE_EXTENSIONS = {
    ".7z", ".aac", ".apk", ".avi", ".csv", ".dmg", ".doc", ".docx", ".exe",
    ".flac", ".gif", ".gz", ".iso", ".jpeg", ".jpg", ".m2ts", ".m4a", ".m4v",
    ".mkv", ".mov", ".mp3", ".mp4", ".mpeg", ".mpg", ".msi", ".ods", ".odt",
    ".ogg", ".opus", ".pdf", ".png", ".ppt", ".pptx", ".rar", ".tar", ".ts",
    ".txt", ".wav", ".webm", ".webp", ".wmv", ".xls", ".xlsx", ".zip",
    # Archives, packages and disk images. Without these, yt-dlp's generic
    # extractor accepted the binary and saved it as "<name>.unknown_video".
    ".bin", ".bz2", ".deb", ".img", ".jar", ".pkg", ".rpm", ".tgz", ".whl",
    ".xz", ".zst",
    # Documents, data and common image/audio formats.
    ".bmp", ".epub", ".json", ".mobi", ".rtf", ".svg", ".tif", ".tiff",
    ".wma", ".xml",
    # Every format the Smart Player can open must also download as a plain file.
    ".3gp", ".flv", ".mka", ".mts", ".ogv", ".weba",
}
FFMPEG_LANGUAGE_TAGS = {
    "ar": "ara",
    "bn": "ben",
    "de": "deu",
    "en": "eng",
    "es": "spa",
    "fr": "fra",
    "gu": "guj",
    "hi": "hin",
    "id": "ind",
    "it": "ita",
    "ja": "jpn",
    "kn": "kan",
    "ko": "kor",
    "ml": "mal",
    "mr": "mar",
    "nl": "nld",
    "pa": "pan",
    "pl": "pol",
    "pt": "por",
    "ru": "rus",
    "ta": "tam",
    "te": "tel",
    "tr": "tur",
    "uk": "ukr",
    "ur": "urd",
    "vi": "vie",
    "zh": "zho",
}
LANGUAGE_DISPLAY_TITLES = {
    "ara": "Arabic", "ar": "Arabic",
    "ben": "Bangla", "bn": "Bangla",
    "deu": "German", "de": "German",
    "eng": "English", "en": "English",
    "spa": "Spanish", "es": "Spanish",
    "fra": "French", "fr": "French",
    "guj": "Gujarati", "gu": "Gujarati",
    "hin": "Hindi", "hi": "Hindi",
    "ind": "Indonesian", "id": "Indonesian",
    "ita": "Italian", "it": "Italian",
    "jpn": "Japanese", "ja": "Japanese",
    "kan": "Kannada", "kn": "Kannada",
    "kor": "Korean", "ko": "Korean",
    "mal": "Malayalam", "ml": "Malayalam",
    "mar": "Marathi", "mr": "Marathi",
    "nld": "Dutch", "nl": "Dutch",
    "pan": "Punjabi", "pa": "Punjabi",
    "pol": "Polish", "pl": "Polish",
    "por": "Portuguese", "pt": "Portuguese",
    "rus": "Russian", "ru": "Russian",
    "tam": "Tamil", "ta": "Tamil",
    "tel": "Telugu", "te": "Telugu",
    "tur": "Turkish", "tr": "Turkish",
    "ukr": "Ukrainian", "uk": "Ukrainian",
    "urd": "Urdu", "ur": "Urdu",
    "vie": "Vietnamese", "vi": "Vietnamese",
    "zho": "Chinese", "zh": "Chinese",
}
INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
CONTENT_RANGE = re.compile(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", re.IGNORECASE)
ANSI_ESCAPE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")
TRANSIENT_NETWORK_ERRORS = (
    "failed to resolve",
    "getaddrinfo failed",
    "temporary failure in name resolution",
    "name or service not known",
    "network is unreachable",
    "connection reset",
    "connection aborted",
    "connection refused",
    "connection broken",
    "remote end closed connection",
    "read timed out",
    "connect timeout",
    "timed out",
    "temporary failure",
    "incomplete read",
    "content too short",
    "chunkedencodingerror",
    "unexpected_eof",
    "violation of protocol",
    "ssl: unexpected_eof",
    "remote disconnected",
    "connection was closed",
    "broken pipe",
    "sslerror",
    "http error 429",
    "http error 502",
    "http error 503",
    "http error 504",
)
ACTIVE_TARGETS: set[str] = set()
TARGET_LOCK = threading.Lock()
QUALITY_HEIGHTS = {
    "4320p": 4320,
    "8K (4320p)": 4320,
    "8k": 4320,
    "2880p": 2880,
    "5K (2880p)": 2880,
    "5k": 2880,
    "2160p": 2160,
    "4K (2160p)": 2160,
    "4k": 2160,
    "1440p": 1440,
    "1440p (2K)": 1440,
    "2k": 1440,
    "1080p": 1080,
    "1080p (Full HD)": 1080,
    "720p": 720,
    "720p (HD)": 720,
    "480p": 480,
    "360p": 360,
    "240p": 240,
    "144p": 144,
}


class DownloadCancelled(Exception):
    pass


class WebPageResponseError(ValueError):
    """The URL returned an HTML page instead of the media or file itself."""


@dataclass(frozen=True)

class RetryPolicy:
    attempts: int = 10
    base_delay: float = 1.0
    max_delay: float = 30.0

    def __post_init__(self) -> None:
        if isinstance(self.attempts, bool) or not isinstance(self.attempts, int):
            raise ValueError("Retry attempts must be a whole number from 1 to 20.")
        if not 1 <= self.attempts <= 20:
            raise ValueError("Retry attempts must be between 1 and 20.")
        if (
            not math.isfinite(self.base_delay)
            or not 0 <= self.base_delay <= 60
        ):
            raise ValueError("Retry base delay must be between 0 and 60 seconds.")
        if (
            not math.isfinite(self.max_delay)
            or not self.base_delay <= self.max_delay <= 300
        ):
            raise ValueError(
                "Retry maximum delay must be at least the base delay and no more than 300 seconds."
            )

    def delay(self, retry_number: int) -> float:
        return min(self.base_delay * (2 ** max(0, retry_number - 1)), self.max_delay)


def parse_custom_headers(
    headers: Mapping[str, str] | Iterable[str] | None,
) -> dict[str, str]:
    if headers is None:
        return {}
    if isinstance(headers, Mapping):
        entries = headers.items()
    else:
        entries = []
        for entry in headers:
            if not isinstance(entry, str) or ":" not in entry:
                raise ValueError("Enter each custom header as 'Name: value'.")
            entries.append(entry.split(":", 1))
    parsed: dict[str, str] = {}
    seen: set[str] = set()
    total_size = 0
    token = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")
    reserved = {"connection", "content-length", "cookie", "host", "range", "transfer-encoding"}
    for name, value in entries:
        if not isinstance(name, str) or not isinstance(value, str):
            raise ValueError("HTTP header names and values must be text.")
        name, value = name.strip(), value.strip()
        if not token.fullmatch(name):
            raise ValueError(f"Invalid HTTP header name: {name!r}.")
        if name.casefold() in reserved:
            raise ValueError(f"The {name} header is managed by Smart Downloader.")
        if not value or any(ord(character) < 32 and character != "\t" for character in value) or "\x7f" in value:
            raise ValueError(f"Invalid value for the {name} header.")
        normalized = name.casefold()
        if normalized in seen:
            raise ValueError(f"HTTP header {name} is specified more than once.")
        if len(name) + len(value) > 8192:
            raise ValueError(f"HTTP header {name} exceeds the supported size.")
        total_size += len(name) + len(value)
        seen.add(normalized)
        parsed[name] = value
    if len(parsed) > 100 or total_size > 65536:
        raise ValueError("Custom HTTP headers exceed the supported count or total size.")
    return parsed


def _clean_terminal_text(value: object) -> str:
    text = ANSI_ESCAPE.sub("", str(value))
    text = "".join(
        character
        for character in text
        if character in "\t\n\r" or ord(character) >= 32
    )
    return re.sub(
        r"(?i)(https?://)[^/@\s]+@",
        r"\1[redacted]@",
        text,
    )


def _geo_restriction_countries(error: BaseException) -> tuple[str, ...]:
    """Find yt-dlp's GeoRestrictedError through DownloadError wrappers."""
    pending: list[BaseException] = [error]
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if type(current).__name__ == "GeoRestrictedError":
            raw_countries = getattr(current, "countries", None)
            if isinstance(raw_countries, (list, tuple, set)):
                countries = tuple(sorted({
                    country.strip().upper()
                    for country in raw_countries
                    if isinstance(country, str) and re.fullmatch(r"[A-Za-z]{2}", country.strip())
                }))
                if countries:
                    return countries
        for attribute in ("__cause__", "__context__", "cause"):
            nested = getattr(current, attribute, None)
            if isinstance(nested, BaseException):
                pending.append(nested)
        exc_info = getattr(current, "exc_info", None)
        if isinstance(exc_info, tuple):
            pending.extend(item for item in exc_info if isinstance(item, BaseException))
    return ()


_PERMANENT_REQUEST_ERRORS = (
    requests.exceptions.TooManyRedirects,
    requests.exceptions.InvalidURL,
    requests.exceptions.InvalidSchema,
    requests.exceptions.MissingSchema,
    requests.exceptions.InvalidHeader,
)


def _permanent_error_text(error: Exception) -> str:
    if isinstance(error, requests.exceptions.TooManyRedirects):
        return "the link redirects in a loop (too many redirects) and never reaches a file"
    return str(error)


def _is_transient_network_error(error: Exception) -> bool:
    message = _clean_terminal_text(error).casefold()
    return any(phrase in message for phrase in TRANSIENT_NETWORK_ERRORS)


def _retry_after_seconds(response) -> float | None:
    """How long a 429 response asked us to wait, honoring RFC 7231's ``Retry-After``.

    Returns ``None`` when the header is absent, unparsable, or already in the past -
    callers then fall back to the normal exponential backoff."""
    if response is None:
        return None
    value = (response.headers.get("Retry-After") or "").strip()
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            parsed = email.utils.parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        seconds = (parsed - datetime.now(timezone.utc)).total_seconds()
    if not math.isfinite(seconds) or seconds <= 0:
        return None
    return min(seconds, 300.0)   # never wait longer than a retry policy's own absolute ceiling


_SITE_ERROR_ADVICE: tuple[tuple[tuple[str, ...], str], ...] = (
    (
        (
            "sign in to confirm",
            "login required",
            "confirm your age",
            "age-restricted",
            "age restricted",
        ),
        "This site is asking you to sign in. Under More settings > Connection > "
        "Browser cookies, select the browser where you are signed in to that "
        "site, then retry this download.",
    ),
    (
        ("private video", "this video is private", "private account"),
        "This media is private. It can only be downloaded if its owner makes "
        "it public.",
    ),
    (
        ("not available in your country", "geo-restricted", "geo blocked", "geo-blocked"),
        "This content is restricted by region. A proxy for your region may "
        "help (More settings > Connection > Proxy).",
    ),
    (
        ("drm", "drm protection", "drm-protected"),
        "This media is protected by DRM (Digital Rights Management) encryption. "
        "Subscription services (such as Netflix, Amazon Prime Video, Disney+, Apple TV+, "
        "and Hulu) encrypt their streams with Widevine DRM. Third-party tools cannot "
        "decrypt or download DRM-protected streams. To download for offline viewing, "
        "please use the official service application.",
    ),
    (
        ("instagram", "checkpoint_required", "please log in"),
        "Instagram requires authentication for private reels, stories, or rate-limited sessions. "
        "Under More settings > Connection > Browser cookies, select the browser where you are "
        "logged into Instagram (e.g. Chrome, Edge, Firefox), then retry.",
    ),
    (
        ("unsupported url",),
        "If this is a video page, copy the address shown in the browser "
        "address bar and paste that instead of a direct media link.",
    ),
    (
        ("http error 403", "403: forbidden"),
        "The server denied access (HTTP 403 Forbidden). For YouTube, this can "
        "occur when a temporary session token expires or when anti-bot checks trigger. "
        "Try selecting your browser under More settings > Connection > Browser cookies, "
        "or retry in a few moments.",
    ),
    (
        ("members-only", "channel members", "members only"),
        "This video is exclusive to channel members. Under More settings > Connection > "
        "Browser cookies, select the browser where you are signed in to an account with an "
        "active channel membership.",
    ),
    (
        ("upcoming", "premiere", "live event will begin"),
        "This video is a scheduled premiere or upcoming livestream that has not started yet. "
        "Try downloading again after the stream begins.",
    ),
)


def _site_error_advice(message: str) -> str | None:
    lowered = message.casefold()
    for patterns, advice in _SITE_ERROR_ADVICE:
        if any(pattern in lowered for pattern in patterns):
            return advice
    return None


_DRM_STREAMING_SERVICES: dict[str, str] = {
    "netflix.com": "Netflix",
    "primevideo.com": "Amazon Prime Video",
    "disneyplus.com": "Disney+",
    "hulu.com": "Hulu",
    "tv.apple.com": "Apple TV+",
    "hbomax.com": "HBO Max",
    "max.com": "Max",
    "peacocktv.com": "Peacock",
}


def _check_drm_service(url: str) -> str | None:
    try:
        hostname = (urlsplit(url).hostname or "").lower()
    except Exception:
        return None
    for domain, name in _DRM_STREAMING_SERVICES.items():
        if hostname == domain or hostname.endswith(f".{domain}"):
            return name
    if "amazon." in hostname and ("/video/" in url.lower() or "/gp/video/" in url.lower()):
        return "Amazon Prime Video"
    return None


def _wait_for_network_retry(
    cancel_event: threading.Event,
    resume_event: threading.Event | None,
    delay: float,
) -> bool:
    deadline = time.monotonic() + delay
    while True:
        _wait_until_resumed(cancel_event, resume_event)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return True
        if cancel_event.wait(min(remaining, 0.25)):
            return False


def _check_cancelled(cancel_event: threading.Event) -> None:
    if cancel_event.is_set():
        raise DownloadCancelled("Download cancelled.")


def _wait_until_resumed(
    cancel_event: threading.Event,
    resume_event: threading.Event | None,
) -> None:
    while resume_event is not None and not resume_event.is_set():
        _check_cancelled(cancel_event)
        resume_event.wait(0.25)
    _check_cancelled(cancel_event)


def _fragment_workers(speed_mode: str) -> int:
    return FRAGMENT_WORKERS.get(speed_mode, FRAGMENT_WORKERS["fast"])


def _wait_for_retry(cancel_event: threading.Event, delay: int) -> bool:
    return cancel_event.wait(delay)


def _limit_chunk_rate(
    chunk_size: int,
    max_speed: int | None,
    cancel_event: threading.Event,
    resume_event: threading.Event | None,
) -> None:
    if max_speed is None or max_speed <= 0:
        return

    remaining = chunk_size / max_speed
    while remaining > 0:
        _wait_until_resumed(cancel_event, resume_event)
        wait_for = min(remaining, 0.25)
        started = time.monotonic()
        if cancel_event.wait(wait_for):
            raise DownloadCancelled("Download cancelled.")
        remaining -= min(wait_for, time.monotonic() - started)


def _ffmpeg_directory() -> Path | None:
    executable = shutil.which("ffmpeg")
    if executable:
        return Path(executable).parent

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        package_root = Path(local_app_data) / "Microsoft" / "WinGet" / "Packages"
        for executable_path in package_root.glob("Gyan.FFmpeg.Shared*/*/bin/ffmpeg.exe"):
            if executable_path.is_file():
                return executable_path.parent
    return None


def _is_direct_file_url(url: str) -> bool:
    suffix = PurePosixPath(unquote(urlsplit(url).path)).suffix.lower()
    return suffix in DIRECT_FILE_EXTENSIONS


_MEDIA_EXTRACTORS: list | None = None
_MEDIA_EXTRACTORS_LOCK = threading.Lock()
_IP_HOST = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}")


def _media_site_extractors() -> list:
    global _MEDIA_EXTRACTORS
    if _MEDIA_EXTRACTORS is None:
        with _MEDIA_EXTRACTORS_LOCK:
            if _MEDIA_EXTRACTORS is None:
                try:
                    from yt_dlp.extractor import gen_extractors

                    _MEDIA_EXTRACTORS = [
                        extractor
                        for extractor in gen_extractors()
                        if extractor.IE_NAME != "generic"
                    ]
                except Exception:
                    _MEDIA_EXTRACTORS = []
    return _MEDIA_EXTRACTORS


def _is_supported_media_site_url(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    if not host or host == "localhost" or _IP_HOST.fullmatch(host):
        return False
    for extractor in _media_site_extractors():
        try:
            if extractor.suitable(url):
                return True
        except Exception:
            continue
    return False


def _is_unsupported_url_error(error: BaseException) -> bool:
    text = _clean_terminal_text(error).casefold()
    return "unsupported url" in text or "extracted extension" in text


def _safe_filename(filename: str) -> str:
    filename = PurePosixPath(filename.replace("\\", "/")).name
    filename = INVALID_FILENAME_CHARS.sub("_", filename).strip(" .")
    if not filename:
        filename = "download"
    base_name, separator, extension = filename.partition(".")
    if not separator:
        base_name, separator, extension = filename, "", ""
    base_name = base_name.rstrip(" .")
    if base_name.upper() in {
        "CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }:
        base_name = f"_{base_name}"
    extension = f"{separator}{extension}" if separator else ""
    if len(extension) >= 180:
        extension = extension[-179:]
    base_name = base_name[: max(1, 180 - len(extension))].rstrip(" .")
    return f"{base_name or 'download'}{extension}".rstrip(" .") or "download"


def _video_format_selector(quality: str) -> str:
    presets = {
        "balanced": "bestvideo[height<=1080]+bestaudio/best[height<=1080]",
        "small": "bestvideo[height<=720]+bestaudio/best[height<=720]",
        "compatible": "bestvideo[ext=mp4][height<=1080]+bestaudio[ext=m4a]/best[ext=mp4][height<=1080]",
        "fast": "best[height<=720]",
    }
    if quality in presets:
        return presets[quality]
    height = QUALITY_HEIGHTS.get(quality)
    if height is None:
        match = re.search(r"(\d{3,4})p?", str(quality))
        if match:
            num = int(match.group(1))
            if num in QUALITY_HEIGHTS.values():
                height = num
    if height is None:
        return "bestvideo+bestaudio/best"
    return (
        f"(bestvideo[height<={height}]/bestvideo[width<={height}])+bestaudio/"
        f"(best[height<={height}]/best[width<={height}]/best)"
    )


def _extract_format_language(media_format: dict) -> str:
    lang = media_format.get("language")
    if isinstance(lang, str) and lang.strip() and lang.strip().lower() != "und":
        return lang.strip().lower().replace("_", "-").split("-", 1)[0]
    note = str(media_format.get("format_note") or "").lower()
    fid = str(media_format.get("format_id") or "").lower()
    text = f"{note} {fid}"
    lang_keywords = (
        ("hindi", "hi"),
        ("english", "en"),
        ("urdu", "ur"),
        ("spanish", "es"),
        ("french", "fr"),
        ("german", "de"),
        ("arabic", "ar"),
        ("bangla", "bn"),
        ("bengali", "bn"),
        ("russian", "ru"),
        ("japanese", "ja"),
        ("korean", "ko"),
        ("portuguese", "pt"),
        ("italian", "it"),
        ("chinese", "zh"),
        ("punjabi", "pa"),
        ("tamil", "ta"),
        ("telugu", "te"),
        ("gujarati", "gu"),
        ("indonesian", "id"),
        ("kannada", "kn"),
        ("malayalam", "ml"),
        ("marathi", "mr"),
        ("dutch", "nl"),
        ("polish", "pl"),
        ("turkish", "tr"),
        ("ukrainian", "uk"),
        ("vietnamese", "vi"),
    )
    for keyword, code in lang_keywords:
        if keyword in text:
            return code
    for code in (
        "hi", "en", "ur", "es", "fr", "de", "ar", "bn", "ru", "ja", "ko",
        "pt", "it", "zh", "pa", "ta", "te", "tr", "id", "vi", "mr", "gu",
    ):
        if (
            f"-{code}-" in text
            or f"_{code}_" in text
            or f"_{code}" in text
            or f"-{code}" in text
            or f"[{code}]" in text
        ):
            return code
    return "und"


def _audio_language_format_ids(formats: list[dict]) -> list[tuple[str, str]]:
    tracks: dict[str, dict] = {}
    for media_format in formats:
        if media_format.get("vcodec") != "none" or media_format.get("acodec") in {
            None,
            "none",
        }:
            continue
        language = _extract_format_language(media_format)
        format_id = media_format.get("format_id")
        if not isinstance(format_id, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", format_id):
            continue
        current = tracks.get(language)
        rank = (
            media_format.get("quality") or 0,
            media_format.get("source_preference") or 0,
            media_format.get("abr") or 0,
            media_format.get("tbr") or 0,
        )
        current_rank = (
            (current.get("quality") or 0),
            (current.get("source_preference") or 0),
            (current.get("abr") or 0),
            (current.get("tbr") or 0),
        ) if current else None
        if current_rank is None or rank > current_rank:
            tracks[language] = media_format
    return [
        (language, media_format["format_id"])
        for language, media_format in sorted(tracks.items())
    ]


_AUDIO_LAST = re.compile(r"^(?P<video>.+?)\+bestaudio(?P<filter>\[[^\]]*\])?(?P<rest>/.*)?$")


def _audio_first(selector: str) -> str:
    """Make yt-dlp fetch the (small) audio stream before the video stream.

    In "in order" mode this lets the player attach the finished audio to the
    video while that is still downloading.  The merged result is identical.
    """
    match = _AUDIO_LAST.match(selector)
    if not match:
        return selector
    return f"bestaudio{match['filter'] or ''}+{match['video']}{match['rest'] or ''}"


def _all_audio_tracks_selector(
    downloader, quality: str, audio_languages: str = "all", audio_first: bool = False,
    on_fallback: Callable[[], None] | None = None,
):
    default_selector = downloader.build_format_selector(
        _audio_first(_video_format_selector(quality)) if audio_first else _video_format_selector(quality)
    )
    height = QUALITY_HEIGHTS.get(quality)
    if height is None:
        match = re.search(r"(\d{3,4})p?", str(quality))
        if match:
            num = int(match.group(1))
            if num in QUALITY_HEIGHTS.values():
                height = num
    if height is None:
        video_selector = "bestvideo"
        fallback_selector = "best"
    else:
        video_selector = f"(bestvideo[height<={height}]/bestvideo[width<={height}])"
        fallback_selector = f"(best[height<={height}]/best[width<={height}]/best)"
    # The requested preset (for example "Compatible (MP4)") can rule out every format a
    # particular video actually has - some sites only ever serve WebM or MKV, for
    # instance. default_selector alone would then match nothing and fail the whole
    # download, even though the same quality is available in another container. This
    # unconstrained-container selector at the same quality is the fallback for that case.
    safe_selector = downloader.build_format_selector(
        _audio_first(f"{video_selector}+bestaudio/{fallback_selector}")
        if audio_first else f"{video_selector}+bestaudio/{fallback_selector}"
    )

    def _default_with_fallback(context):
        results = list(default_selector(context))
        if results:
            return results
        if on_fallback is not None:
            on_fallback()
        return safe_selector(context)

    def select_formats(context):
        tracks = _audio_language_format_ids(context["formats"])
        pref = audio_languages.strip().lower()
        if pref not in {"", "all", "auto", "all languages"}:
            if pref in {"original", "original only", "default", "none"}:
                downloader.params["merge_output_format"] = "mp4/mkv"
                return _default_with_fallback(context)
            wanted = _requested_audio_languages(audio_languages)
            filtered = [
                (lang, fid)
                for lang, fid in tracks
                if _audio_language_matches(lang, wanted)
            ]
            if filtered:
                tracks = filtered

        if len(tracks) < 2:
            downloader.params["merge_output_format"] = "mp4/mkv"
            if len(tracks) == 1:
                selector = downloader.build_format_selector(
                    f"{tracks[0][1]}+{video_selector}/{fallback_selector}"
                    if audio_first else f"{video_selector}+{tracks[0][1]}/{fallback_selector}"
                )
                return selector(context)
            return _default_with_fallback(context)
        downloader.params["merge_output_format"] = "mkv"
        audio_selectors = "+".join(format_id for _, format_id in tracks)
        selector = downloader.build_format_selector(
            f"{audio_selectors}+{video_selector}/{fallback_selector}"
            if audio_first else f"{video_selector}+{audio_selectors}/{fallback_selector}"
        )
        return selector(context)

    return select_formats


AUDIO_LANGUAGE_ALIASES = {
        "english": "en", "eng": "en", "en": "en",
        "hindi": "hi", "hin": "hi", "hi": "hi",
        "urdu": "ur", "urd": "ur", "ur": "ur",
        "spanish": "es", "spa": "es", "es": "es",
        "french": "fr", "fra": "fr", "fre": "fr", "fr": "fr",
        "german": "de", "deu": "de", "ger": "de", "de": "de",
        "arabic": "ar", "ara": "ar", "ar": "ar",
        "bengali": "bn", "bangla": "bn", "ben": "bn", "bn": "bn",
        "japanese": "ja", "jpn": "ja", "ja": "ja",
        "korean": "ko", "kor": "ko", "ko": "ko",
        "portuguese": "pt", "por": "pt", "pt": "pt",
        "italian": "it", "ita": "it", "it": "it",
        "chinese": "zh", "zho": "zh", "chi": "zh", "zh": "zh",
        "russian": "ru", "rus": "ru", "ru": "ru",
        "punjabi": "pa", "pan": "pa", "pa": "pa",
        "tamil": "ta", "tam": "ta", "ta": "ta",
        "telugu": "te", "tel": "te", "te": "te",
        "gujarati": "gu", "guj": "gu", "gu": "gu",
        "indonesian": "id", "ind": "id", "id": "id",
        "kannada": "kn", "kan": "kn", "kn": "kn",
        "malayalam": "ml", "mal": "ml", "ml": "ml",
        "marathi": "mr", "mar": "mr", "mr": "mr",
        "dutch": "nl", "nld": "nl", "dut": "nl", "nl": "nl",
        "polish": "pl", "pol": "pl", "pl": "pl",
        "turkish": "tr", "tur": "tr", "tr": "tr",
        "ukrainian": "uk", "ukr": "uk", "uk": "uk",
        "vietnamese": "vi", "vie": "vi", "vi": "vi",
}

def _normalize_audio_language_code(language: str) -> str:
    """Normalize language names and ISO 639-1/639-2 codes to one selector code."""
    value = str(language or "").strip().lower().replace("_", "-").split("-", 1)[0]
    return AUDIO_LANGUAGE_ALIASES.get(value, value)


def _requested_audio_languages(audio_languages: str) -> set[str]:
    """Parse the UI's language preference using the same aliases everywhere."""
    pref = str(audio_languages or "").strip().lower()
    if pref in {"", "all", "auto", "all languages", "original", "original only", "default", "none"}:
        return set()
    tokens = (
        token.strip()
        for token in pref.replace(";", ",").replace("+", ",").replace("&", ",").split(",")
    )
    requested = set()
    for token in tokens:
        cleaned = token.removesuffix(" only").strip()
        if cleaned.startswith("only "):
            cleaned = cleaned[5:].strip()
        if cleaned:
            code = _normalize_audio_language_code(cleaned)
            if re.fullmatch(r"[a-z]{2,3}", code):
                requested.add(code)
    return requested


def _audio_language_matches(language: str, requested: set[str]) -> bool:
    if not requested:
        return True
    normalized = _normalize_audio_language_code(language)
    return normalized in requested


def _audio_format_selector(audio_languages: str = "all") -> str:
    pref = audio_languages.strip().lower()
    if pref in {"", "all", "auto", "all languages", "original", "original only", "default", "none"}:
        return "bestaudio/best"

    # Match whole language tokens, not substrings: "French" contains "en",
    # which previously caused French requests to select English audio.
    aliases = AUDIO_LANGUAGE_ALIASES
    tokens = [
        token.strip().replace("only", "").strip()
        for token in pref.replace(";", ",").replace("+", ",").replace("&", ",").split(",")
        if token.strip()
    ]
    languages = []
    for token in tokens:
        code = aliases.get(token, token if re.fullmatch(r"[a-z]{2,3}", token) else "")
        if code and code not in languages:
            languages.append(code)
    if not languages:
        return "bestaudio/best"
    selectors = [f"bestaudio[language^={code}]" for code in languages]
    return "/".join(selectors + ["bestaudio/best"])


def _single_audio_track_selector(downloader, audio_languages: str = "all"):
    default_selector = downloader.build_format_selector("bestaudio/best")

    def select_formats(context):
        pref = audio_languages.strip().lower()
        if pref in {"", "all", "auto", "all languages", "original", "original only", "default", "none"}:
            return default_selector(context)
        tracks = _audio_language_format_ids(context.get("formats", []))
        if not tracks:
            return default_selector(context)

        wanted = _requested_audio_languages(audio_languages)
        for lang, fid in tracks:
            if _audio_language_matches(lang, wanted):
                selector = downloader.build_format_selector(fid)
                return selector(context)
        return default_selector(context)

    return select_formats


def _ffmpeg_language_tag(language: str) -> str:
    language_code = language.lower().replace("_", "-").split("-", 1)[0]
    return FFMPEG_LANGUAGE_TAGS.get(language_code, language_code)


class _AudioLanguageMetadataPP(FFmpegPostProcessor):
    def __init__(self, downloader=None, preferred_language: str = "all"):
        super().__init__(downloader)
        self.preferred_language = preferred_language

    def run(self, info: dict) -> tuple[list[str], dict]:
        requested_formats = info.get("requested_formats") or []
        languages = []
        for media_format in requested_formats:
            if media_format.get("acodec") in {None, "none"}:
                continue
            lang = _extract_format_language(media_format)
            languages.append(lang if lang != "und" else None)
        filepath = info.get("filepath") or info.get("_filename")
        if (
            len(languages) < 2
            or not filepath
            or Path(filepath).suffix.lower() not in {".mkv", ".mp4"}
        ):
            return [], info

        source = Path(filepath)
        pref = (getattr(self, "preferred_language", "") or "").lower()
        reorder = pref not in {"", "all", "all languages", "auto"}
        if "hin" in pref or "hi" in pref:
            default_index = next(
                (index for index, lang in enumerate(languages) if lang and (lang.startswith("hi") or lang.startswith("hin"))),
                0,
            )
        elif "eng" in pref or "en" in pref:
            default_index = next(
                (index for index, lang in enumerate(languages) if lang and (lang.startswith("en") or lang.startswith("eng"))),
                0,
            )
        else:
            default_index = next(
                (index for index, lang in enumerate(languages) if lang and lang.startswith("en")),
                0,
            )
        if reorder and default_index != 0:
            stream_order = [default_index] + [i for i in range(len(languages)) if i != default_index]
            options = ["-map", "0:v"]
            for new_idx, orig_idx in enumerate(stream_order):
                options.extend(["-map", f"0:a:{orig_idx}"])
            options.extend(["-map", "0:s?", "-map", "0:d?", "-c", "copy"])
            for new_idx, orig_idx in enumerate(stream_order):
                language = languages[orig_idx]
                if language and language.lower() != "und":
                    lang_tag = _ffmpeg_language_tag(language)
                    title = LANGUAGE_DISPLAY_TITLES.get(language.lower()) or LANGUAGE_DISPLAY_TITLES.get(lang_tag) or language.capitalize()
                    options.extend([
                        f"-metadata:s:a:{new_idx}", f"language={lang_tag}",
                        f"-metadata:s:a:{new_idx}", f"title={title}",
                    ])
                options.extend([
                    f"-disposition:a:{new_idx}", "default" if new_idx == 0 else "0",
                ])
        else:
            options = ["-map", "0", "-c", "copy"]
            for index, language in enumerate(languages):
                if language and language.lower() != "und":
                    lang_tag = _ffmpeg_language_tag(language)
                    title = LANGUAGE_DISPLAY_TITLES.get(language.lower()) or LANGUAGE_DISPLAY_TITLES.get(lang_tag) or language.capitalize()
                    options.extend([
                        f"-metadata:s:a:{index}", f"language={lang_tag}",
                        f"-metadata:s:a:{index}", f"title={title}",
                    ])
                options.extend([
                    f"-disposition:a:{index}", "default" if index == default_index else "0",
                ])

        temporary = source.with_name(f"{source.stem}.language-tags{source.suffix}")
        try:
            self.run_ffmpeg(str(source), str(temporary), options)
            for attempt in range(5):
                try:
                    os.replace(temporary, source)
                    break
                except OSError:
                    if attempt == 4:
                        raise
                    time.sleep(0.15)
        except Exception:
            return [], info
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
        return [], info


def _progress_details(
    filename: str | None,
    downloaded: int | None,
    total: int | None,
    speed: float | None = None,
    eta: float | None = None,
) -> str:
    parts = [PurePosixPath(filename.replace("\\", "/")).name] if filename else []
    if downloaded is not None:
        downloaded_mb = downloaded / (1024 * 1024)
        if total:
            parts.append(f"{downloaded_mb:.1f} / {total / (1024 * 1024):.1f} MB")
        else:
            parts.append(f"{downloaded_mb:.1f} MB downloaded")
    if speed is not None and speed > 0:
        speed_mb = speed / (1024 * 1024)
        parts.append(f"{speed_mb:.2f} MB/s" if speed_mb >= 1 else f"{speed / 1024:.0f} KB/s")
    if eta is not None and eta >= 0:
        seconds = int(eta)
        parts.append(f"ETA {seconds // 60}:{seconds % 60:02d}")
    return " | ".join(parts)


def format_size(size_bytes: float) -> str:
    """1536 -> '1.5 KB', 3_500_000_000 -> '3.26 GB' (the way people read file sizes)."""
    size = float(max(0, size_bytes))
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            if unit == "bytes":
                return f"{int(size)} bytes"
            return f"{size:.1f} {unit}" if size < 100 or unit in ("KB", "MB") else f"{size:.0f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def _ensure_disk_space(directory: Path, required_bytes: int) -> None:
    if required_bytes <= 0:
        return
    free_bytes = shutil.disk_usage(directory).free
    if free_bytes < required_bytes:
        raise OSError(
            "Insufficient disk space: this download needs about "
            f"{format_size(required_bytes)} but only {format_size(free_bytes)} is free "
            f"where it is being saved ({directory}). Free some space, choose another "
            "folder, or pick a smaller quality."
        )


def _check_stream_fits(directory: Path, data: dict, checked: set) -> None:
    """Site downloads (yt-dlp): stop early, with a clear message, when the file cannot fit.

    Runs once per downloaded stream. Only a certain shortfall stops the download (the bytes
    still to come versus the free space), so it never blocks a download that would work.
    """
    name = data.get("filename") or data.get("tmpfilename") or ""
    total = data.get("total_bytes") or data.get("total_bytes_estimate")
    if not total or name in checked:
        return
    checked.add(name)
    remaining = int(total) - int(data.get("downloaded_bytes") or 0)
    try:
        _ensure_disk_space(directory, remaining)
    except OSError as error:
        if str(error).startswith("Insufficient disk space"):
            raise
        # The drive could not be read (network share, permissions): do not block.


_ONE_GIB = 1024 ** 3


def size_note(directory: Path, total: int, downloaded: int = 0) -> str:
    """'Size 4.2 GB · 18 GB free' for big downloads, with a warning when space gets tight."""
    if not total:
        return ""
    try:
        free = shutil.disk_usage(directory).free
    except OSError:
        return ""
    left = free - max(0, int(total) - int(downloaded))
    if left < 2 * _ONE_GIB:
        return (f"Low space: {format_size(total)} download, {format_size(free)} free "
                f"(about {format_size(max(0, left))} left afterwards)")
    if total >= _ONE_GIB:
        return f"Size {format_size(total)} · {format_size(free)} free here"
    return ""


def _response_filename(response: requests.Response) -> str:
    disposition = response.headers.get("Content-Disposition", "")
    message = email.message.Message()
    message["Content-Disposition"] = disposition
    filename = message.get_filename()
    if filename:
        return _safe_filename(filename)

    response_path = unquote(urlsplit(response.url).path)
    path_name = PurePosixPath(response_path).name
    if not path_name or response_path.endswith("/"):
        path_name = "index.html"
    return _safe_filename(path_name)


def _delta_sync_existing_file(
    session: requests.Session,
    url: str,
    target: Path,
    total: int,
    manifest_url: str,
    cancel_event: threading.Event,
    resume_event: threading.Event | None,
    progress: ProgressCallback,
    max_speed: int | None,
    bandwidth_limiter: GlobalBandwidthLimiter | None,
    proxy_rotator: ProxyRotator,
    validator: str,
) -> str | None:
    if not target.is_file():
        return None

    target_key = _target_key(target)
    with TARGET_LOCK:
        if target_key in ACTIVE_TARGETS:
            return None
        ACTIVE_TARGETS.add(target_key)

    partial = target.with_name(target.name + ".delta.part")
    try:
        with session.get(
            manifest_url,
            timeout=(15, 60),
            allow_redirects=True,
            proxies=proxy_rotator.next_requests_proxy(),
        ) as response:
            response.raise_for_status()
            try:
                manifest = response.json()
            except ValueError as error:
                raise RuntimeError("The chunk-hash manifest is not valid JSON.") from error

        if not isinstance(manifest, dict):
            raise RuntimeError("The chunk-hash manifest must be a JSON object.")
        chunk_size = manifest.get("chunk_size")
        manifest_size = manifest.get("size")
        algorithm = manifest.get("algorithm")
        chunk_hashes = manifest.get("chunks")
        if (
            not isinstance(chunk_size, int)
            or isinstance(chunk_size, bool)
            or chunk_size <= 0
            or chunk_size > MAX_DELTA_CHUNK_SIZE
            or not isinstance(manifest_size, int)
            or isinstance(manifest_size, bool)
            or manifest_size != total
            or algorithm not in {"sha256", "sha512"}
            or not isinstance(chunk_hashes, list)
        ):
            raise RuntimeError("The chunk-hash manifest has invalid size, algorithm, or chunks.")

        chunk_count = (total + chunk_size - 1) // chunk_size
        digest_length = hashlib.new(algorithm).digest_size * 2
        if len(chunk_hashes) != chunk_count or any(
            not isinstance(chunk_hash, str)
            or len(chunk_hash) != digest_length
            or not re.fullmatch(r"[0-9a-fA-F]+", chunk_hash)
            for chunk_hash in chunk_hashes
        ):
            raise RuntimeError("The chunk-hash manifest contains invalid chunk hashes.")

        unchanged: set[int] = set()
        with target.open("rb") as existing:
            for index, expected_hash in enumerate(chunk_hashes):
                _wait_until_resumed(cancel_event, resume_event)
                local_chunk = existing.read(min(chunk_size, total - index * chunk_size))
                if hashlib.new(algorithm, local_chunk).hexdigest() == expected_hash.lower():
                    unchanged.add(index)
        changed_count = chunk_count - len(unchanged)
        completed_bytes = 0
        progress(
            "Synchronizing changed chunks",
            100.0 if total == 0 else 0.0,
            f"{target.name} | {changed_count} of {chunk_count} chunks need updating",
        )

        with target.open("rb") as existing, partial.open("wb") as output:
            for index, expected_hash in enumerate(chunk_hashes):
                _wait_until_resumed(cancel_event, resume_event)
                start = index * chunk_size
                length = min(chunk_size, total - start)
                local_chunk = existing.read(length)
                if index in unchanged:
                    chunk = local_chunk
                else:
                    end = start + length - 1
                    headers = {"Range": f"bytes={start}-{end}"}
                    if validator.startswith("etag:") and not validator[5:].lstrip().startswith("W/"):
                        headers["If-Match"] = validator[5:]
                    elif validator.startswith("last-modified:"):
                        headers["If-Unmodified-Since"] = validator[14:]
                    with session.get(
                        url,
                        headers=headers,
                        timeout=(15, 60),
                        allow_redirects=True,
                        proxies=proxy_rotator.next_requests_proxy(),
                    ) as response:
                        if response.status_code != 206:
                            raise RuntimeError(
                                "The server did not return the requested changed chunk."
                            )
                        match = CONTENT_RANGE.match(response.headers.get("Content-Range", ""))
                        if (
                            not match
                            or int(match.group(1)) != start
                            or int(match.group(2)) != end
                            or match.group(3) == "*"
                            or int(match.group(3)) != total
                        ):
                            raise RuntimeError("The server returned an invalid changed chunk range.")
                        chunk = response.content
                    if (
                        len(chunk) != length
                        or hashlib.new(algorithm, chunk).hexdigest() != expected_hash.lower()
                    ):
                        raise RuntimeError(
                            f"Changed chunk {index + 1} did not match its manifest hash."
                        )
                    _limit_chunk_rate(len(chunk), max_speed, cancel_event, resume_event)
                    if bandwidth_limiter and not bandwidth_limiter.acquire(
                        len(chunk), cancel_event, resume_event
                    ):
                        raise DownloadCancelled("Download cancelled.")
                output.write(chunk)
                completed_bytes += length
                percent = completed_bytes * 100 / total if total else 100.0
                progress(
                    "Synchronizing changed chunks",
                    percent,
                    f"{target.name} | {completed_bytes / (1024 * 1024):.1f} / "
                    f"{total / (1024 * 1024):.1f} MB",
                )

        _check_cancelled(cancel_event)
        target = _replace_with_retry(
            partial, target, cancel_event, resume_event, allow_replace=True
        )
        progress("Download complete", 100.0, str(target))
        return str(target)
    except Exception as error:
        try:
            partial.unlink(missing_ok=True)
        except OSError as cleanup_error:
            raise RuntimeError(
                f"{error} (could not remove temporary delta file {partial}: {cleanup_error})"
            ) from error
        raise
    finally:
        _release_target(target)


def _target_key(target: Path) -> str:
    return str(target.resolve()).casefold()


def _claim_target(directory: Path, filename: str) -> Path:
    stem, suffix = Path(filename).stem, Path(filename).suffix
    with TARGET_LOCK:
        counter = 0
        while True:
            name = filename if counter == 0 else f"{stem} ({counter}){suffix}"
            candidate = directory / name
            key = _target_key(candidate)
            if not candidate.exists() and key not in ACTIVE_TARGETS:
                ACTIVE_TARGETS.add(key)
                return candidate
            counter += 1


def _release_target(target: Path | None) -> None:
    if target is None:
        return
    with TARGET_LOCK:
        ACTIVE_TARGETS.discard(_target_key(target))


def _final_target(target: Path) -> Path:
    with TARGET_LOCK:
        if not target.exists():
            return target

        ACTIVE_TARGETS.discard(_target_key(target))
        stem, suffix = target.stem, target.suffix
        counter = 1
        while True:
            candidate = target.with_name(f"{stem} ({counter}){suffix}")
            if (
                not candidate.exists()
                and not candidate.with_name(candidate.name + ".part").exists()
                and _target_key(candidate) not in ACTIVE_TARGETS
            ):
                ACTIVE_TARGETS.add(_target_key(candidate))
                return candidate
            counter += 1


def _replace_with_retry(
    source: Path,
    destination: Path,
    cancel_event: threading.Event,
    resume_event: threading.Event | None = None,
    *,
    allow_replace: bool = False,
) -> Path:
    """Publish a completed download, refusing to clobber unrelated files."""
    for attempt in range(5):
        try:
            if allow_replace:
                # Delta synchronization intentionally updates the file that
                # was selected and validated as its existing destination.
                source.replace(destination)
            else:
                # Atomic same-filesystem creation fails if another process
                # has created the destination since the filename check.
                os.link(source, destination)
                source.unlink()
            return destination
        except FileExistsError:
            # Drop our own reservation before looking for the next free name;
            # otherwise _final_target would mistake it for another downloader.
            _release_target(destination)
            destination = _final_target(destination)
        except PermissionError:
            if attempt == 4:
                raise
            _wait_until_resumed(cancel_event, resume_event)
            if cancel_event.wait(min(0.1 * (2**attempt), 1.0)):
                raise DownloadCancelled("Download cancelled during file assembly.")
    raise RuntimeError("Could not publish the completed download safely.")


def _parallel_metadata_path(target: Path) -> Path:
    return target.with_name(target.name + ".segments.json")


def _parallel_segment_path(target: Path, index: int) -> Path:
    return target.with_name(f"{target.name}.part.segment-{index:02d}")


def _parallel_range_download(
    url: str,
    target: Path,
    total: int,
    preferred_workers: int,
    validator: str,
    cancel_event: threading.Event,
    resume_event: threading.Event | None,
    progress: ProgressCallback,
    bandwidth_limiter: GlobalBandwidthLimiter | None = None,
    proxy_rotator: ProxyRotator | None = None,
    cookies=None,
    request_headers: Mapping[str, str] | None = None,
) -> str:
    segment_target = target
    partial = target.with_name(target.name + ".part")
    metadata_path = _parallel_metadata_path(target)
    metadata: dict = {}
    try:
        if metadata_path.exists():
            try:
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                metadata = {}

        expected = {
            "url": url,
            "total": total,
            "validator": validator,
        }
        if any(metadata.get(key) != value for key, value in expected.items()):
            for path in target.parent.glob(f"{target.name}.part.segment-*"):
                path.unlink(missing_ok=True)
            partial.unlink(missing_ok=True)
            metadata = {}

        if not metadata.get("segments"):
            worker_count = max(1, min(preferred_workers, total))
            segments = []
            for index in range(worker_count):
                start = total * index // worker_count
                end = total * (index + 1) // worker_count - 1
                segments.append({"index": index, "start": start, "end": end})
            metadata = {**expected, "segments": segments}
            temporary_metadata = metadata_path.with_name(metadata_path.name + ".tmp")
            temporary_metadata.write_text(json.dumps(metadata), encoding="utf-8")
            temporary_metadata.replace(metadata_path)

        segments = metadata["segments"]
        completed_bytes = 0
        progress_lock = threading.Lock()
        for segment in segments:
            segment_path = _parallel_segment_path(target, segment["index"])
            if segment_path.exists():
                completed_bytes += min(
                    segment_path.stat().st_size,
                    segment["end"] - segment["start"] + 1,
                )

        progress(
            "Downloading direct file (parallel ranges)",
            completed_bytes * 100 / total,
            _progress_details(str(target), completed_bytes, total),
        )

        def download_segment(segment: dict) -> None:
            start = segment["start"]
            end = segment["end"]
            expected_length = end - start + 1
            segment_path = _parallel_segment_path(target, segment["index"])
            for attempt in range(PARALLEL_RETRIES):
                _wait_until_resumed(cancel_event, resume_event)
                existing = segment_path.stat().st_size if segment_path.exists() else 0
                if existing > expected_length:
                    # The initial progress estimate counted this segment up to
                    # its expected length. Remove that stale contribution before
                    # redownloading, or progress can exceed 100%.
                    with progress_lock:
                        nonlocal_completed[0] = max(
                            0, nonlocal_completed[0] - expected_length
                        )
                    segment_path.unlink()
                    existing = 0
                if existing == expected_length:
                    return

                range_start = start + existing
                headers = dict(request_headers or {})
                headers["Range"] = f"bytes={range_start}-{end}"
                if validator:
                    if validator.startswith("etag:"):
                        headers["If-Range"] = validator[5:]
                    elif validator.startswith("last-modified:"):
                        headers["If-Range"] = validator[14:]

                try:
                    with requests.get(
                        url,
                        headers=headers,
                        stream=True,
                        timeout=(15, 60),
                        allow_redirects=True,
                        proxies=proxy_rotator.next_requests_proxy() if proxy_rotator else None,
                        cookies=cookies,
                    ) as response:
                        if response.status_code != 206:
                            raise RuntimeError(
                                "The server stopped honoring range requests during parallel download."
                            )
                        range_header = response.headers.get("Content-Range", "")
                        match = CONTENT_RANGE.match(range_header)
                        if (
                            not match
                            or int(match.group(1)) != range_start
                            or int(match.group(2)) != end
                            or match.group(3) == "*"
                            or int(match.group(3)) != total
                        ):
                            raise RuntimeError("The server returned an invalid range segment.")

                        mode = "ab" if existing else "wb"
                        with segment_path.open(mode) as output:
                            for chunk in response.iter_content(chunk_size=DIRECT_CHUNK_SIZE):
                                _wait_until_resumed(cancel_event, resume_event)
                                if not chunk:
                                    continue
                                USAGE_METER.add(len(chunk))
                                if output.tell() + len(chunk) > expected_length:
                                    raise RuntimeError("The server sent more bytes than requested.")
                                if bandwidth_limiter and not bandwidth_limiter.acquire(
                                    len(chunk), cancel_event, resume_event
                                ):
                                    raise DownloadCancelled("Download cancelled.")
                                output.write(chunk)
                                with progress_lock:
                                    nonlocal_completed[0] += len(chunk)
                                    progress(
                                        "Downloading direct file (parallel ranges)",
                                        nonlocal_completed[0] * 100 / total,
                                        _progress_details(
                                            str(target), nonlocal_completed[0], total
                                        ),
                                    )

                    if segment_path.stat().st_size != expected_length:
                        raise requests.ConnectionError(
                            "The server closed before this range completed."
                        )
                    return
                except requests.RequestException:
                    if attempt + 1 >= PARALLEL_RETRIES:
                        raise
                    _wait_until_resumed(cancel_event, resume_event)
                    if cancel_event.wait(min(2**attempt, 8)):
                        raise DownloadCancelled("Download cancelled.")

        nonlocal_completed = [completed_bytes]
        with ThreadPoolExecutor(max_workers=len(segments)) as executor:
            futures = [executor.submit(download_segment, segment) for segment in segments]
            for future in as_completed(futures):
                future.result()

        _wait_until_resumed(cancel_event, resume_event)
        with partial.open("wb") as output:
            for segment in segments:
                segment_path = _parallel_segment_path(target, segment["index"])
                with segment_path.open("rb") as input_file:
                    while True:
                        _wait_until_resumed(cancel_event, resume_event)
                        chunk = input_file.read(DIRECT_CHUNK_SIZE)
                        if not chunk:
                            break
                        output.write(chunk)
        if partial.stat().st_size != total:
            partial.unlink(missing_ok=True)
            raise RuntimeError("Parallel download did not produce the expected file size.")

        final_target = _final_target(target)
        target = final_target
        final_target = _replace_with_retry(partial, final_target, cancel_event, resume_event)
        target = final_target
        for segment in segments:
            _parallel_segment_path(segment_target, segment["index"]).unlink(missing_ok=True)
        metadata_path.unlink(missing_ok=True)
        progress("Download complete", 100.0, str(final_target))
        return str(final_target)
    except DownloadCancelled:
        partial.unlink(missing_ok=True)
        raise
    finally:
        _release_target(target)


_AUDIO_CODEC_EXTENSIONS = {
    "aac": ".m4a", "alac": ".m4a", "mp3": ".mp3", "opus": ".opus",
    "vorbis": ".ogg", "flac": ".flac", "ac3": ".ac3", "eac3": ".eac3",
}


def _extract_best_audio(target: Path) -> Path:
    """"Best audio" on a plain video file: keep only the sound, without re-encoding.

    Best effort: if FFmpeg/FFprobe are missing, the file has no video, or anything
    fails, the original download is returned untouched so nothing is ever lost.
    """
    import subprocess

    ffmpeg_dir = _ffmpeg_directory()
    if not ffmpeg_dir or not target.is_file():
        return target
    exe = ".exe" if os.name == "nt" else ""
    ffmpeg_bin, ffprobe_bin = ffmpeg_dir / f"ffmpeg{exe}", ffmpeg_dir / f"ffprobe{exe}"
    if not ffprobe_bin.is_file():
        found = shutil.which("ffprobe")
        if not found:
            return target
        ffprobe_bin = Path(found)
    try:
        probe = subprocess.run(
            [str(ffprobe_bin), "-v", "error", "-show_entries", "stream=codec_type,codec_name",
             "-of", "json", str(target)],
            capture_output=True, text=True, check=True, timeout=60,
        )
        streams = json.loads(probe.stdout or "{}").get("streams", [])
        has_video = any(
            item.get("codec_type") == "video"
            and item.get("codec_name") not in {"mjpeg", "png", "bmp"}  # cover art only
            for item in streams
        )
        audio = next((item for item in streams if item.get("codec_type") == "audio"), None)
        if not has_video or audio is None:
            return target
        extension = _AUDIO_CODEC_EXTENSIONS.get(audio.get("codec_name", ""), ".mka")
        audio_target = _claim_target(target.parent, target.stem + extension)
    except Exception:
        return target
    try:
        import tempfile

        with tempfile.TemporaryDirectory(
            prefix=f".{target.stem}.audio-", dir=target.parent
        ) as temporary_directory:
            temporary = Path(temporary_directory) / f"audio{extension}"
            subprocess.run(
                [str(ffmpeg_bin), "-n", "-i", str(target), "-vn", "-map", "0:a:0",
                 "-c:a", "copy", str(temporary)],
                capture_output=True, text=True, check=True, timeout=600,
            )
            if not temporary.is_file() or temporary.stat().st_size == 0:
                return target
            while True:
                try:
                    os.link(temporary, audio_target)
                    break
                except FileExistsError:
                    _release_target(audio_target)
                    audio_target = _final_target(audio_target)
        target.unlink(missing_ok=True)
        return audio_target
    except Exception:
        return target
    finally:
        _release_target(audio_target)


def _convert_to_mp3_if_needed(target: Path, mode: str) -> Path:
    if mode == "best audio":
        return _extract_best_audio(target)
    if mode != "mp3 audio" or target.suffix.lower() == ".mp3":
        return target
    ffmpeg_dir = _ffmpeg_directory()
    if not ffmpeg_dir:
        raise RuntimeError(
            "MP3 conversion requires FFmpeg, but FFmpeg was not found. "
            "Install or bundle FFmpeg and retry; the original download was kept."
        )
    ffmpeg_bin = ffmpeg_dir / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    # Reserve the final name for this process, but let FFmpeg write only into
    # a private temporary directory. A competing process can still create the
    # reserved final path, so publish with an atomic no-overwrite hard link.
    mp3_target = _claim_target(target.parent, target.stem + ".mp3")
    try:
        import subprocess
        import tempfile

        with tempfile.TemporaryDirectory(
            prefix=f".{target.stem}.mp3-convert-",
            dir=target.parent,
        ) as temporary_directory:
            temporary_mp3 = Path(temporary_directory) / "converted.mp3"
            try:
                subprocess.run(
                    [
                        str(ffmpeg_bin), "-n", "-i", str(target), "-vn",
                        "-acodec", "libmp3lame", "-q:a", "2", str(temporary_mp3),
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                )
                if not temporary_mp3.is_file() or temporary_mp3.stat().st_size == 0:
                    raise RuntimeError("FFmpeg completed without creating a valid MP3 file.")
            except Exception as error:
                detail = getattr(error, "stderr", None)
                if isinstance(detail, bytes):
                    detail = detail.decode("utf-8", errors="replace")
                detail = (detail or str(error)).strip()
                raise RuntimeError(
                    f"MP3 conversion failed; the original download was kept. {detail}"
                ) from error

            while True:
                try:
                    # Atomic publication fails rather than replacing a file
                    # created by another process after our reservation check.
                    os.link(temporary_mp3, mp3_target)
                    break
                except FileExistsError:
                    _release_target(mp3_target)
                    mp3_target = _final_target(mp3_target)

        target.unlink(missing_ok=True)
        return mp3_target
    finally:
        _release_target(mp3_target)

def _partial_meta_path(partial: Path) -> Path:
    return partial.with_name(partial.name + ".meta")


def _read_partial_meta(partial: Path) -> dict:
    try:
        data = json.loads(_partial_meta_path(partial).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_partial_meta(partial: Path, validator: str, total: int | None) -> None:
    """Remember which version of the file a partial download belongs to."""
    try:
        _partial_meta_path(partial).write_text(
            json.dumps({"validator": validator, "total": total}), encoding="utf-8")
    except OSError:
        pass


def _discard_partial(partial: Path) -> None:
    partial.unlink(missing_ok=True)
    _partial_meta_path(partial).unlink(missing_ok=True)


def _if_range_value(validator: str) -> str:
    if validator.startswith("etag:"):
        return validator[5:]
    if validator.startswith("last-modified:"):
        return validator[14:]
    return ""


def _range_download_validator(headers: Mapping[str, str]) -> str:
    etag = headers.get("ETag", "").strip()
    if etag and not etag.lstrip().startswith("W/"):
        return "etag:" + etag
    last_modified = headers.get("Last-Modified", "").strip()
    if last_modified:
        return "last-modified:" + last_modified
    return ""


def _strip_custom_headers_on_cross_origin_redirect(
    prepared_request: requests.PreparedRequest,
    response: requests.Response,
    custom_headers: Mapping[str, str],
) -> None:
    """Keep user credentials scoped to the origin they were configured for."""
    previous_url = getattr(getattr(response, "request", None), "url", "")
    next_url = prepared_request.url or ""

    def origin(url: str) -> tuple[str, str, int | None]:
        parsed = urlsplit(url)
        scheme = parsed.scheme.lower()
        hostname = (parsed.hostname or "").lower()
        try:
            port = parsed.port
        except ValueError:
            return scheme, hostname, None
        if port is None:
            port = 443 if scheme == "https" else 80 if scheme == "http" else None
        return scheme, hostname, port

    if origin(previous_url) != origin(next_url):
        for name in custom_headers:
            prepared_request.headers.pop(name, None)


def _download_direct(
    url: str,
    directory: Path,
    cancel_event: threading.Event,
    progress: ProgressCallback,
    resume_event: threading.Event | None = None,
    max_speed: int | None = None,
    speed_mode: str = "fast",
    bandwidth_limiter: GlobalBandwidthLimiter | None = None,
    proxy: str = "",
    browser_cookies: str = "none",
    custom_headers: Mapping[str, str] | None = None,
    retry_policy: RetryPolicy = RetryPolicy(),
    mode: str = "video",
) -> str:
    directory.mkdir(parents=True, exist_ok=True)
    cookie_jar = load_cookies(browser_cookies)
    session = requests.Session()
    if custom_headers:
        original_rebuild_auth = getattr(
            session, "rebuild_auth", requests.Session.rebuild_auth
        )

        def rebuild_auth_without_cross_origin_custom_headers(
            prepared_request, response
        ) -> None:
            original_rebuild_auth(prepared_request, response)
            _strip_custom_headers_on_cross_origin_redirect(
                prepared_request, response, custom_headers
            )

        session.rebuild_auth = rebuild_auth_without_cross_origin_custom_headers
    session_headers = getattr(session, "headers", None)
    if cookie_jar:
        session.cookies.update(cookie_jar)
    if session_headers is not None:
        session_headers.update({
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/126.0.0.0 Safari/537.36"
            ),
            "Accept": "*/*",
            "Accept-Encoding": "identity",
        })
        if custom_headers:
            session_headers.update(custom_headers)
    proxy_rotator = ProxyRotator(proxy)
    target: Path | None = None
    reserved_target: Path | None = None
    last_error: Exception | None = None
    required_space: int | None = None
    suggested_name = PurePosixPath(unquote(urlsplit(url).path)).name
    if suggested_name:
        suggested_name = _safe_filename(suggested_name)
        suggested_target = directory / suggested_name
        suggested_partial = suggested_target.with_name(suggested_target.name + ".part")
        if not suggested_target.exists() and suggested_partial.exists():
            target = _claim_target(directory, suggested_name)
            reserved_target = target

    try:
        parallel_enabled = (
            target is None
            and max_speed is None
            and not proxy_rotator.enabled
            and not custom_headers
            and _fragment_workers(speed_mode) > 1
        )
        parallel_info: tuple[str, int, str] | None = None
        delta_info: tuple[Path, int, str, str] | None = None
        if target is None:
            try:
                with session.get(
                    url,
                    headers={"Range": "bytes=0-0"},
                    stream=True,
                    timeout=(15, 60),
                    allow_redirects=True,
                    proxies=proxy_rotator.current_requests_proxy(),
                ) as probe:
                    match = CONTENT_RANGE.match(probe.headers.get("Content-Range", ""))
                    if (
                        probe.status_code == 206
                        and match
                        and int(match.group(1)) == 0
                        and int(match.group(2)) == 0
                        and match.group(3) != "*"
                        and "text/html" not in probe.headers.get("Content-Type", "").lower()
                    ):
                        total = int(match.group(3))
                        candidate_name = _response_filename(probe)
                        candidate = directory / candidate_name
                        validator = _range_download_validator(probe.headers)
                        manifest_path = probe.headers.get(DELTA_MANIFEST_HEADER, "").strip()
                        if manifest_path and candidate.is_file():
                            delta_info = (
                                candidate,
                                total,
                                urljoin(probe.url, manifest_path),
                                validator,
                            )
                        partial = candidate.with_name(candidate.name + ".part")
                        existing = partial.stat().st_size if partial.is_file() else 0
                        required_space = max(0, total - existing)
                        metadata_path = _parallel_metadata_path(candidate)
                        partial = candidate.with_name(candidate.name + ".part")
                        if (
                            parallel_enabled
                            and total >= PARALLEL_MIN_SIZE
                            and validator
                            and (metadata_path.exists() or not partial.exists())
                        ):
                            parallel_info = (candidate_name, total, validator)
            except requests.RequestException:
                parallel_info = None
                delta_info = None

        if delta_info:
            delta_target, total, manifest_url, validator = delta_info
            delta_result = _delta_sync_existing_file(
                session,
                url,
                delta_target,
                total,
                manifest_url,
                cancel_event,
                resume_event,
                progress,
                max_speed,
                bandwidth_limiter,
                proxy_rotator,
                validator,
            )
            if delta_result:
                converted = _convert_to_mp3_if_needed(Path(delta_result), mode)
                progress("Download complete", 100.0, str(converted))
                return str(converted)

        if required_space is not None:
            _ensure_disk_space(directory, required_space)

        if parallel_info:
            candidate_name, total, validator = parallel_info
            downloaded_result = None
            lost_connections = 0
            while downloaded_result is None:
                target = _claim_target(directory, candidate_name)
                reserved_target = target
                try:
                    downloaded_result = _parallel_range_download(
                        url,
                        target,
                        total,
                        _fragment_workers(speed_mode),
                        validator,
                        cancel_event,
                        resume_event,
                        progress,
                        bandwidth_limiter,
                        proxy_rotator,
                        cookie_jar,
                        dict(getattr(session, "headers", None) or custom_headers or {}),
                    )
                except DownloadCancelled:
                    raise
                except requests.RequestException as error:
                    # The connection dropped. Every finished piece stays on disk, so
                    # retrying now - or pressing Resume days later - only fetches what
                    # is still missing.
                    lost_connections += 1
                    if lost_connections >= retry_policy.attempts:
                        raise RuntimeError(
                            "The connection was lost and the download is paused with its "
                            "progress saved. Retry it later to continue from where it "
                            f"stopped. Details: {_clean_terminal_text(error)}"
                        ) from error
                    delay = retry_policy.delay(lost_connections)
                    progress(
                        f"Connection lost - retry {lost_connections}/{retry_policy.attempts} in {delay:g}s",
                        None,
                        "Finished parts are kept; only the missing parts will be fetched.",
                    )
                    if _wait_for_retry(cancel_event, delay):
                        raise DownloadCancelled("Download cancelled.") from error
                except Exception as parallel_error:
                    # A server can advertise byte ranges in the probe but reject
                    # them on subsequent requests. Discard range fragments and let
                    # the established single-stream retry/resume path take over.
                    for segment_path in directory.glob(f"{target.name}.part.segment-*"):
                        segment_path.unlink(missing_ok=True)
                    _parallel_metadata_path(target).unlink(missing_ok=True)
                    target.with_name(target.name + ".part").unlink(missing_ok=True)
                    progress(
                        "Parallel download unavailable; retrying normally",
                        None,
                        _clean_terminal_text(parallel_error),
                    )
                    break
            if downloaded_result is not None:
                return str(_convert_to_mp3_if_needed(Path(downloaded_result), mode))

        consecutive_failures = 0
        while True:
            _wait_until_resumed(cancel_event, resume_event)
            headers = {}
            partial = target.with_name(target.name + ".part") if target else None
            existing = partial.stat().st_size if partial and partial.exists() else 0
            saved_meta = _read_partial_meta(partial) if partial and existing else {}
            if existing:
                headers["Range"] = f"bytes={existing}-"
                if_range = _if_range_value(str(saved_meta.get("validator") or ""))
                if if_range:
                    # If the file changed since we started, the server answers with the
                    # whole new file instead of a range, and we start over cleanly.
                    headers["If-Range"] = if_range

            try:
                with session.get(
                    url,
                    headers=headers,
                    stream=True,
                    timeout=(15, 60),
                    allow_redirects=True,
                    proxies=proxy_rotator.next_requests_proxy(),
                ) as response:
                    if response.status_code == 416 and partial and partial.exists():
                        content_range = response.headers.get("Content-Range", "")
                        match = re.fullmatch(r"bytes \*/(\d+)", content_range, re.IGNORECASE)
                        if match and int(match.group(1)) == existing:
                            target = _final_target(target)
                            reserved_target = target
                            target = _replace_with_retry(
                                partial, target, cancel_event, resume_event
                            )
                            _partial_meta_path(partial).unlink(missing_ok=True)
                            reserved_target = target
                            target = _convert_to_mp3_if_needed(target, mode)
                            progress("Download complete", 100.0, str(target))
                            return str(target)
                    response.raise_for_status()

                    content_type = response.headers.get("Content-Type", "").lower()
                    if "text/html" in content_type:
                        raise WebPageResponseError(
                            "This link returned a web page, not a direct file."
                        )

                    if target is None:
                        target = _claim_target(directory, _response_filename(response))
                        reserved_target = target
                        partial = target.with_name(target.name + ".part")

                    append = existing > 0 and response.status_code == 206
                    expected_response_bytes: int | None = None
                    if append:
                        content_range = response.headers.get("Content-Range", "")
                        match = CONTENT_RANGE.match(content_range)
                        if not match or int(match.group(1)) != existing:
                            raise ValueError("The server returned an invalid range for resume.")
                        range_end = int(match.group(2))
                        range_total = match.group(3)
                        if range_total == "*" or range_end >= int(range_total):
                            raise ValueError(
                                "The server returned an invalid range for resume."
                            )
                        expected_response_bytes = range_end - existing + 1
                        if expected_response_bytes <= 0:
                            raise ValueError("The server returned an invalid range for resume.")
                        total = int(range_total)
                        if (
                            content_length := response.headers.get("Content-Length")
                        ) and content_length.isdigit() and int(content_length) != expected_response_bytes:
                            raise ValueError(
                                "The server returned a mismatched content length for resume."
                            )
                    else:
                        existing = 0
                        if response.status_code == 206:
                            content_range = response.headers.get("Content-Range", "")
                            match = CONTENT_RANGE.match(content_range)
                            if (
                                not match
                                or int(match.group(1)) != 0
                                or match.group(3) == "*"
                                or int(match.group(2)) + 1 != int(match.group(3))
                            ):
                                raise ValueError(
                                    "The server returned an incomplete range for a new download."
                                )
                            expected_response_bytes = (
                                int(match.group(2)) - int(match.group(1)) + 1
                            )
                            total = int(match.group(3))
                        else:
                            expected_response_bytes = None

                    if append and saved_meta.get("total") and total and int(saved_meta["total"]) != int(total):
                        # Same address, different size: not the file we were saving.
                        _discard_partial(partial)
                        raise requests.ConnectionError(
                            "The file on the server changed while the download was paused; starting it again."
                        )
                    content_length = response.headers.get("Content-Length")
                    if response.headers.get("Content-Encoding", "identity").strip().lower() not in ("", "identity"):
                        # Content-Length counts the compressed bytes, but requests
                        # hands us the decoded ones, so it cannot be used to check.
                        content_length = None
                    if not append and response.status_code != 206:
                        total = (
                            existing + int(content_length)
                            if content_length and content_length.isdigit()
                            else None
                        )
                    if content_length and content_length.isdigit():
                        _ensure_disk_space(
                            directory,
                            int(content_length),
                        )
                    downloaded = existing
                    if partial is not None:
                        if not append:
                            _discard_partial(partial)   # nothing from an older version stays behind
                        if not append or not saved_meta:
                            _write_partial_meta(partial, _range_download_validator(response.headers), total)
                    direct_note = size_note(Path(directory), int(total), existing) if total else ""
                    direct_note = f" | {direct_note}" if direct_note else ""
                    progress(
                        "Downloading direct file",
                        0.0 if total else None,
                        _progress_details(str(target), downloaded, total) + direct_note,
                    )
                    write_mode = "ab" if append else "wb"
                    with partial.open(write_mode) as output:
                        for chunk in response.iter_content(
                            chunk_size=WATCHABLE_CHUNK_SIZE if speed_mode == "in order" else DIRECT_CHUNK_SIZE
                        ):
                            _wait_until_resumed(cancel_event, resume_event)
                            if chunk:
                                USAGE_METER.add(len(chunk))
                                _limit_chunk_rate(
                                    len(chunk),
                                    max_speed,
                                    cancel_event,
                                    resume_event,
                                )
                                if bandwidth_limiter and not bandwidth_limiter.acquire(
                                    len(chunk), cancel_event, resume_event
                                ):
                                    raise DownloadCancelled("Download cancelled.")
                                output.write(chunk)
                                downloaded += len(chunk)
                                percent = downloaded * 100 / total if total else None
                                progress(
                                    "Downloading direct file",
                                    percent,
                                    _progress_details(str(target), downloaded, total) + direct_note,
                                )

                    if content_length and content_length.isdigit():
                        received = downloaded - existing
                        expected = int(content_length)
                        if received != expected:
                            raise requests.ConnectionError(
                                "Response ended with an incorrect byte count: "
                                f"received {received} of {expected} bytes."
                            )
                    if (
                        expected_response_bytes is not None
                        and downloaded - existing != expected_response_bytes
                    ):
                        raise requests.ConnectionError(
                            "The resumed range ended with an incorrect byte count: "
                            f"received {downloaded - existing} of "
                            f"{expected_response_bytes} bytes."
                        )
                    if append and total is not None and downloaded < total:
                        raise requests.ConnectionError(
                            "The server returned a valid partial range; continuing resume."
                        )
                    if total is not None and downloaded > total:
                        raise requests.ConnectionError(
                            "The download exceeded the declared resource size."
                        )
                    _check_cancelled(cancel_event)
                    target = _final_target(target)
                    target = _replace_with_retry(partial, target, cancel_event, resume_event)
                    _partial_meta_path(partial).unlink(missing_ok=True)
                    target = _convert_to_mp3_if_needed(target, mode)
                    progress("Download complete", 100.0, str(target))
                    return str(target)
            except requests.RequestException as error:
                last_error = error
                if isinstance(error, _PERMANENT_REQUEST_ERRORS):
                    # Retrying cannot fix these, so do not make the user wait.
                    raise RuntimeError(f"Direct download was rejected: {_permanent_error_text(error)}") from error
                if (
                    error.response is not None
                    and 400 <= error.response.status_code < 500
                    and error.response.status_code != 429
                ):
                    raise RuntimeError(f"Direct download was rejected: {error}") from error
                # A retry that actually grew the partial file before dropping again is a
                # flaky-but-progressing connection, not a dead one: do not let it eat into
                # the same fixed budget as a retry that made no progress at all, or a big
                # file over a bad connection could be abandoned while still inching along.
                new_size = partial.stat().st_size if partial and partial.exists() else 0
                consecutive_failures = 1 if new_size > existing else consecutive_failures + 1
                if consecutive_failures >= retry_policy.attempts:
                    break
                delay = retry_policy.delay(consecutive_failures)
                if error.response is not None and error.response.status_code == 429:
                    # The server told us how long to wait; respecting that (when it
                    # asks for longer than our own backoff) avoids hammering a
                    # rate-limited server and getting throttled even harder.
                    retry_after = _retry_after_seconds(error.response)
                    if retry_after is not None:
                        delay = max(delay, retry_after)
                progress(
                    f"Connection lost - retry {consecutive_failures}/{retry_policy.attempts} in {delay:g}s",
                    None,
                    _progress_details(
                        str(target) if target else suggested_name,
                        new_size,
                        None,
                    ),
                )
                if _wait_for_retry(cancel_event, delay):
                    raise DownloadCancelled("Download cancelled.") from error

        if last_error:
            raise RuntimeError(
                f"Direct download failed after {retry_policy.attempts} attempts: {last_error}"
            ) from last_error
        raise RuntimeError("Direct download failed.")
    finally:
        try:
            session.close()
        finally:
            _release_target(reserved_target)


def _download_with_ytdlp(
    url: str,
    directory: Path,
    mode: str,
    quality: str,
    playlist_scope: str,
    cancel_event: threading.Event,
    progress: ProgressCallback,
    speed_mode: str = "fast",
    resume_event: threading.Event | None = None,
    max_speed: int | None = None,
    bandwidth_limiter: GlobalBandwidthLimiter | None = None,
    proxy: str | None = None,
    browser_cookies: str = "none",
    custom_headers: Mapping[str, str] | None = None,
    retry_policy: RetryPolicy = RetryPolicy(),
    audio_languages: str = "all",
    download_subtitles: bool = False,
    subtitle_languages: str = "en,hi",
    playlist_items: str = "",
    geo_bypass_country: str = "",
    filename_template: str = "",
) -> str:
    geo_bypass_country = geo_bypass_country.strip().upper()
    if geo_bypass_country and not re.fullmatch(r"[A-Z]{2}", geo_bypass_country):
        raise ValueError("Geo-bypass country must be a two-letter ISO country code, such as US or GB.")
    ffmpeg_directory = _ffmpeg_directory()
    if mode == "mp3 audio" and ffmpeg_directory is None:
        raise RuntimeError(
            "MP3 conversion needs FFmpeg. Install FFmpeg and reopen the app; "
            "see README.md for instructions."
        )

    last_downloaded = [0]
    last_download_identity: list[tuple[object, object] | None] = [None]
    live_started_at: float | None = None
    downloaded_playlist_items: set[str] = set()
    space_checked: set = set()
    size_notes: dict = {}
    meta_written: set = set()

    def progress_hook(data: dict) -> None:
        nonlocal live_started_at
        _wait_until_resumed(cancel_event, resume_event)
        temp_name = data.get("tmpfilename")
        if temp_name:
            if data.get("status") == "finished":
                _partial_meta_path(Path(temp_name)).unlink(missing_ok=True)
            elif data.get("total_bytes") and temp_name not in meta_written:
                # lets the player know the final size, so it can show a timeline and seek
                meta_written.add(temp_name)
                _write_partial_meta(Path(temp_name), "", int(data["total_bytes"]))
        if data.get("status") == "downloading":
            downloaded = data.get("downloaded_bytes")
            info_dict = data.get("info_dict") or {}
            if downloaded is not None:
                # A new playlist item may start with a counter larger than the
                # previous item's final counter. Track item identity so its
                # first bytes are charged in full; still detect resets on retry.
                item_identity = (
                    info_dict.get("playlist_index"),
                    info_dict.get("id"),
                )
                identity_available = any(value is not None for value in item_identity)
                item_changed = (
                    identity_available
                    and last_download_identity[0] is not None
                    and item_identity != last_download_identity[0]
                )
                delta = (
                    downloaded
                    if item_changed or downloaded < last_downloaded[0]
                    else downloaded - last_downloaded[0]
                )
                last_downloaded[0] = downloaded
                USAGE_METER.add(delta)
                if identity_available:
                    last_download_identity[0] = item_identity
                if bandwidth_limiter and not bandwidth_limiter.acquire(
                    delta, cancel_event, resume_event
                ):
                    raise DownloadCancelled("Download cancelled.")
            total = data.get("total_bytes") or data.get("total_bytes_estimate")
            _check_stream_fits(Path(directory), data, space_checked)
            percent = downloaded * 100 / total if downloaded and total else None
            is_live = (
                info_dict.get("is_live") is True
                or info_dict.get("live_status") == "is_live"
            )
            if is_live:
                live_started_at = live_started_at or time.monotonic()
                elapsed = int(time.monotonic() - live_started_at)
                details = _progress_details(
                    data.get("filename"),
                    downloaded,
                    total,
                    data.get("speed"),
                )
                details = f"{details} | " if details else ""
                details += f"Recorded {elapsed // 60}:{elapsed % 60:02d}"
                progress("Recording live stream", None, details)
                return
            stream = data.get("filename") or data.get("tmpfilename") or ""
            if total and stream not in size_notes:
                size_notes[stream] = size_note(Path(directory), int(total), int(downloaded or 0))
            note = size_notes.get(stream, "")
            progress(
                "Downloading media",
                percent,
                _progress_details(
                    data.get("filename"),
                    downloaded,
                    total,
                    data.get("speed"),
                    data.get("eta"),
                ) + (f" | {note}" if note else ""),
            )
        elif data.get("status") == "finished":
            info_dict = data.get("info_dict") or {}
            playlist_index = info_dict.get("playlist_index")
            item_id = info_dict.get("id")
            if playlist_index is not None or item_id:
                downloaded_playlist_items.add(
                    str(playlist_index if playlist_index is not None else item_id)
                )
            progress(
                "Processing media",
                None,
                _progress_details(data.get("filename"), data.get("downloaded_bytes"), None),
            )

    from filename_template import render_outtmpl

    options: dict = {
        "paths": {"home": str(directory)},
        "outtmpl": render_outtmpl(filename_template),
        "trim_file_name": 100,
        "windowsfilenames": True,
        "noplaylist": playlist_scope == "single video",
        "continuedl": True,
        "overwrites": False,
        "retries": retry_policy.attempts,
        "fragment_retries": retry_policy.attempts,
        "extractor_retries": retry_policy.attempts,
        "file_access_retries": retry_policy.attempts,
        "socket_timeout": 60,
        "concurrent_fragment_downloads": _fragment_workers(speed_mode),
        "progress_hooks": [progress_hook],
        "quiet": True,
        "no_warnings": False,
        # Do not enable yt-dlp's wait_for_video option here. With (0, 0) it re-requests any
        # page that has no formats (for example YouTube's "Sign in to confirm you're
        # not a bot" answer) with no delay and no cancel check, forever, until the
        # site rate-limits the user. Without it yt-dlp reports the real reason once.
    }
    if shutil.which("node"):
        options["js_runtimes"] = {"node": {}}
    playlist_errors: list[str] = []
    if playlist_scope != "single video":
        if playlist_items:
            options["playlist_items"] = playlist_items
        # Playlist entry extraction can fail after a browser cookie/session
        # expires. Ignore per-entry extraction AND download errors so yt-dlp
        # continues processing later entries instead of aborting the playlist.
        options["ignoreerrors"] = True
        options["skip_playlist_after_errors"] = 0
        options["lazy_playlist"] = True

        class PlaylistLogger:
            def debug(self, _message: str) -> None:
                pass

            def warning(self, _message: str) -> None:
                pass

            def error(self, message: str) -> None:
                playlist_errors.append(message)
                lowered = message.casefold()
                if any(
                    marker in lowered
                    for marker in (
                        "sign in", "login", "logged in", "cookie",
                        "authentication", "not a bot", "session expired",
                    )
                ):
                    details = (
                        "A playlist item needs a refreshed sign-in session; "
                        "it was skipped. Continuing with remaining entries."
                    )
                else:
                    details = (
                        "A playlist item is unavailable; it was skipped. "
                        "Continuing with remaining entries."
                    )
                progress(
                    "Downloading",
                    None,
                    f"Skipping unavailable playlist entry: {details}",
                )

        options["logger"] = PlaylistLogger()
    # yt-dlp uses this country code for its X-Forwarded-For geo-bypass hint.
    # It does not change the real network exit region; use a regional proxy if needed.
    options["geo_bypass"] = True
    if geo_bypass_country:
        options["geo_bypass_country"] = geo_bypass_country
    if custom_headers:
        options["http_headers"] = dict(custom_headers)
    if proxy:
        options["proxy"] = proxy
    cookie_source = normalize_cookie_source(browser_cookies)
    if is_cookie_file(cookie_source):
        options["cookiefile"] = str(Path(cookie_file_path(cookie_source)).expanduser())
    elif cookie_source != "none":
        options["cookiesfrombrowser"] = (cookie_source, None, None, None)
    if max_speed is not None and max_speed > 0:
        options["ratelimit"] = max_speed
    if ffmpeg_directory:
        options["ffmpeg_location"] = str(ffmpeg_directory)
    if mode == "mp3 audio":
        options["format"] = _audio_format_selector(audio_languages)
        options["postprocessors"] = [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "192",
        }]
    elif mode == "best audio":
        options["format"] = _audio_format_selector(audio_languages)
    else:
        options["format"] = _video_format_selector(quality)
        options["merge_output_format"] = "mp4/mkv"
        options["allow_multiple_audio_streams"] = True
    if download_subtitles:
        options["writesubtitles"] = True
        options["writeautomaticsub"] = True
        options["subtitlesformat"] = "srt/best"
        options["convertsubtitles"] = "srt"
        raw_langs = [
            lang.strip().lower()
            for lang in subtitle_languages.replace(";", ",").split(",")
            if lang.strip()
        ]
        if not raw_langs or "all" in raw_langs:
            options["subtitleslangs"] = ["all"]
        else:
            lang_patterns = []
            for lang in raw_langs:
                lang_patterns.extend([lang, f"{lang}.*"])
            options["subtitleslangs"] = lang_patterns

    _wait_until_resumed(cancel_event, resume_event)
    directory.mkdir(parents=True, exist_ok=True)
    try:
        with yt_dlp.YoutubeDL(options) as downloader:
            if mode in {"mp3 audio", "best audio"}:
                downloader.format_selector = _single_audio_track_selector(
                    downloader, audio_languages=audio_languages
                )
            else:
                fallback_reported = []

                def _report_format_fallback() -> None:
                    if not fallback_reported:
                        fallback_reported.append(True)
                        progress(
                            "Using an alternative format",
                            None,
                            "The preferred format for this quality isn't available for this "
                            "video; downloading the same quality in a different format instead.",
                        )

                downloader.format_selector = _all_audio_tracks_selector(
                    downloader, quality, audio_languages=audio_languages,
                    audio_first=speed_mode == "in order",
                    on_fallback=_report_format_fallback,
                )
                downloader.add_post_processor(
                    _AudioLanguageMetadataPP(downloader, preferred_language=audio_languages)
                )
            if playlist_scope != "single video":
                progress(
                    "Reading playlist",
                    None,
                    "Getting playlist entries; failed entries will be skipped.",
                )
            info = downloader.extract_info(url, download=True)
    except Exception as error:
        if cancel_event.is_set():
            raise DownloadCancelled("Download cancelled.") from error
        raise
    _check_cancelled(cancel_event)

    if not info:
        if playlist_errors:
            err_msg = _clean_terminal_text(playlist_errors[0])
            advice = _site_error_advice(err_msg)
            if advice:
                raise RuntimeError(advice)
            host = (urlsplit(url).hostname or "").lower()
            site = "YouTube" if "youtube" in host or "youtu.be" in host else ("Facebook" if "facebook" in host or "fb.watch" in host else "this site")
            raise RuntimeError(
                f"Download failed: {err_msg}. If {site} requires sign-in or private access, "
                f"select your signed-in browser under More settings > Connection > Browser cookies, then retry."
            )
        return str(directory)
    if (
        playlist_errors
        and not downloaded_playlist_items
        and playlist_scope != "single video"
    ):
        err_msg = _clean_terminal_text(playlist_errors[0])
        advice = _site_error_advice(err_msg)
        if advice:
            raise RuntimeError(advice)
        host = (urlsplit(url).hostname or "").lower()
        site = "YouTube" if "youtube" in host or "youtu.be" in host else ("Facebook" if "facebook" in host or "fb.watch" in host else "this site")
        raise RuntimeError(
            f"No entries could be downloaded: {err_msg}. If {site} requires "
            f"sign-in or cookies, select your signed-in browser under "
            f"More settings > Connection > Browser cookies, then retry."
        )
    playlist_partial_summary = ""
    if playlist_scope != "single video":
        entries = info.get("entries") if isinstance(info, dict) else None
        try:
            total_entries = (
                len(entries)
                if entries is not None
                and not isinstance(entries, (str, bytes, Mapping))
                else 0
            )
        except (TypeError, ValueError):
            total_entries = 0
        if total_entries:
            successful_entries = min(total_entries, len(downloaded_playlist_items))
            skipped_entries = total_entries - successful_entries
            if successful_entries > 0 and skipped_entries > 0:
                playlist_partial_summary = (
                    f"Downloaded {successful_entries} of {total_entries} playlist "
                    f"items; skipped {skipped_entries}."
                )
                cookie_related = any(
                    any(
                        marker in error.casefold()
                        for marker in (
                            "sign in", "login", "cookie", "authentication",
                            "not a bot", "session expired",
                        )
                    )
                    for error in playlist_errors
                )
                if cookie_related:
                    playlist_partial_summary += (
                        " Some skipped items may need refreshed Browser cookies."
                    )
                progress(
                    "Playlist partially complete",
                    None,
                    playlist_partial_summary,
                )
        elif playlist_errors and downloaded_playlist_items:
            playlist_partial_summary = (
                f"Downloaded {len(downloaded_playlist_items)} playlist item(s); "
                "some entries were skipped (the playlist total was unavailable)."
            )
            progress(
                "Playlist partially complete",
                None,
                playlist_partial_summary,
            )

    requested_downloads = info.get("requested_downloads") or []
    filepath = next(
        (item.get("filepath") for item in requested_downloads if item.get("filepath")),
        info.get("_filename"),
    )
    if not filepath:
        return str(directory.resolve())
    result_path = Path(filepath)
    if not result_path.is_absolute():
        result_path = directory / result_path
    return str(resolve_saved_file(result_path).resolve())


def resolve_saved_file(reported: str | Path) -> Path:
    """Return the file that really exists for the path an extractor reported.

    Some sites report a name whose letters differ in case from the file written
    (for example "E2E tests [id].mp4" reported, "e2e tests [id].mp4" saved). That
    is invisible on Windows and macOS, but on Linux the reported name does not
    exist, so a finished download was shown as failed. A single case-insensitive
    match in the same folder is used; with none or several, the reported path is
    returned unchanged.
    """
    expected = Path(reported)
    if expected.exists() or not expected.parent.is_dir():
        return expected
    try:
        matches = [
            item for item in expected.parent.iterdir()
            if item.is_file() and item.name.casefold() == expected.name.casefold()
        ]
    except OSError:
        return expected
    return matches[0] if len(matches) == 1 else expected


def _uses_direct_download(source: str, url: str, mode: str) -> bool:
    from github_links import is_github_archive_download

    if source == "direct file":
        return True
    if source != "auto":
        return False
    if is_github_archive_download(url):
        return True
    if not _is_direct_file_url(url):
        return False
    return not _is_supported_media_site_url(url)


_scan_state = threading.local()


def _download_from_page_scan(url, directory, source, mode, quality, playlist_scope,
                             cancel_event, report, speed_mode, resume_event, max_speed,
                             bandwidth_limiter, job_id, proxy, browser_cookies,
                             custom_headers, retry_policy, audio_languages,
                             download_subtitles, subtitle_languages, geo_bypass_country) -> str:
    """No extractor knows this page: look inside it for the video and download that."""
    from page_scanner import fetch_page, find_media_candidates

    depth = getattr(_scan_state, "depth", 0)
    if depth >= 2:
        raise RuntimeError("No video link could be found inside this web page.")
    report("Scanning the page for a video", None, "No site extractor matched; looking inside the page.")
    try:
        page = fetch_page(url, dict(custom_headers or {}), proxy or None)
    except Exception as error:
        raise RuntimeError(f"The page could not be opened to look for a video: {_clean_terminal_text(error)}") from error
    media, frames = find_media_candidates(page, url)
    candidates = media + frames
    if not candidates:
        raise RuntimeError(
            "No video was found in this web page. The video may need you to sign in, "
            "may only start after you press play in a browser, or may be protected."
        )
    last_error: Exception | None = None
    _scan_state.depth = depth + 1
    try:
        for candidate in candidates:
            _check_cancelled(cancel_event)
            report("Trying a video found in the page", None, candidate)
            try:
                return download_url(
                    candidate, directory, source, mode, quality, playlist_scope,
                    cancel_event, report, speed_mode, resume_event, max_speed,
                    bandwidth_limiter, job_id, proxy, browser_cookies, custom_headers,
                    retry_policy, audio_languages, download_subtitles, subtitle_languages,
                    "", geo_bypass_country,
                )
            except DownloadCancelled:
                raise
            except Exception as error:
                last_error = error
    finally:
        _scan_state.depth = depth
    raise RuntimeError(
        f"Found {len(candidates)} possible video link(s) in the page, but none could be "
        f"downloaded. Last error: {_clean_terminal_text(last_error)}"
    )


def download_url(
    url: str,
    directory: Path,
    source: str,
    mode: str,
    quality: str,
    playlist_scope: str,
    cancel_event: threading.Event,
    progress: ProgressCallback,
    speed_mode: str = "fast",
    resume_event: threading.Event | None = None,
    max_speed: int | None = None,
    bandwidth_limiter: GlobalBandwidthLimiter | None = None,
    job_id: str = "",
    proxy: str = "",
    browser_cookies: str = "none",
    custom_headers: Mapping[str, str] | Iterable[str] | None = None,
    retry_policy: RetryPolicy = RetryPolicy(),
    audio_languages: str = "all",
    download_subtitles: bool = False,
    subtitle_languages: str = "en,hi",
    playlist_items: str = "",
    geo_bypass_country: str = "",
    filename_template: str = "",
) -> str:
    geo_bypass_country = geo_bypass_country.strip().upper()
    if geo_bypass_country and not re.fullmatch(r"[A-Z]{2}", geo_bypass_country):
        raise ValueError("Geo-bypass country must be a two-letter ISO country code, such as US or GB.")
    from playlist_selection import normalize_playlist_items

    playlist_items = normalize_playlist_items(playlist_items)
    custom_headers = parse_custom_headers(custom_headers)
    if not isinstance(retry_policy, RetryPolicy):
        raise ValueError("Retry policy must be a RetryPolicy instance.")
    from github_links import analyze_github_link

    github_link = analyze_github_link(url)
    if github_link is not None and github_link.download_url:
        # GitHub repository/branch archives and blob files use their real file
        # endpoints; preserve all non-GitHub and informational page URLs.
        url = github_link.download_url
    parsed = urlsplit(url)
    selected_source = source.lower()
    if github_link is not None and github_link.download_url:
        selected_source = "direct file"
    torrent_selected = selected_source in {"torrent/magnet", "torrent"}
    if torrent_selected or selected_source == "auto":
        from torrent_engine import download_torrent, is_torrent_url

        torrent_link = is_torrent_url(url)
    else:
        torrent_link = False
    if torrent_selected or (selected_source == "auto" and torrent_link):
        if not torrent_link:
            raise ValueError("Enter a magnet URI or a direct HTTP(S) .torrent link.")
        if proxy or browser_cookies.lower() not in {"", "none", "off"} or custom_headers:
            raise ValueError(
                "Proxies, browser cookies, and custom headers are not supported for torrent links."
            )
    elif parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Enter a valid HTTP or HTTPS URL.")
    drm_service = _check_drm_service(url)
    if drm_service:
        raise ValueError(
            f"{drm_service} uses Widevine DRM (Digital Rights Management) encryption. "
            f"Third-party downloaders cannot legally decrypt or download DRM-protected streams. "
            f"To download videos from {drm_service} for offline viewing, please use the official {drm_service} app."
        )

    def report(status: str, percent: float | None, details: str) -> None:
        if job_id:
            emit_plugin_event("on_progress", job_id, percent)
        progress(status, percent, _clean_terminal_text(details))

    try:
        cookie_problem = cookie_source_error(browser_cookies)
        if cookie_problem:
            raise ValueError(cookie_problem)
        proxy_rotator = ProxyRotator(proxy)
        if job_id:
            emit_plugin_event("on_start", job_id, url)
        if torrent_selected or (selected_source == "auto" and torrent_link):
            result = download_torrent(
                url, directory, cancel_event, report, resume_event, max_speed,
                bandwidth_limiter,
            )
        network_attempt = 0
        while not (
            torrent_selected or (selected_source == "auto" and torrent_link)
        ):
            _wait_until_resumed(cancel_event, resume_event)
            try:
                if _uses_direct_download(selected_source, url, mode):
                    try:
                        active_direct_proxy = proxy_rotator.next_url() or proxy
                        result = _download_direct(
                            url, directory, cancel_event, report, resume_event, max_speed,
                            speed_mode, bandwidth_limiter, active_direct_proxy, browser_cookies,
                            custom_headers=custom_headers,
                            retry_policy=retry_policy,
                            mode=mode,
                        )
                    except WebPageResponseError as error:
                        if selected_source != "auto":
                            raise WebPageResponseError(
                                f"{error} Choose 'Supported site' if yt-dlp supports "
                                "that site."
                            ) from error
                        report(
                            "Retrying as a supported-site download",
                            None,
                            "This link returned a web page; retrying with the "
                            "supported-site downloader.",
                        )
                        result = _download_with_ytdlp(
                            url,
                            directory,
                            mode,
                            quality,
                            playlist_scope,
                            cancel_event,
                            report,
                            speed_mode,
                            resume_event,
                            max_speed,
                            bandwidth_limiter,
                            proxy_rotator.next_url(),
                            browser_cookies,
                            custom_headers=custom_headers,
                            retry_policy=retry_policy,
                            audio_languages=audio_languages,
                            download_subtitles=download_subtitles,
                            subtitle_languages=subtitle_languages,
                            playlist_items=playlist_items,
                            geo_bypass_country=geo_bypass_country,
                            filename_template=filename_template,
                        )
                else:
                    try:
                        result = ""
                        proxy_candidates = proxy_rotator.ordered_urls()
                        if not proxy_candidates:
                            # yt-dlp still gets one attempt and can perform its own
                            # extractor-provided XFF country fallback without a proxy.
                            proxy_candidates = [None]
                        attempted_proxies: set[str | None] = set()
                        while proxy_candidates:
                            active_proxy = proxy_candidates.pop(0)
                            attempted_proxies.add(active_proxy)
                            try:
                                result = _download_with_ytdlp(
                                    url,
                                    directory,
                                    mode,
                                    quality,
                                    playlist_scope,
                                    cancel_event,
                                    report,
                                    speed_mode,
                                    resume_event,
                                    max_speed,
                                    bandwidth_limiter,
                                    active_proxy,
                                    browser_cookies,
                                    custom_headers=custom_headers,
                                    retry_policy=retry_policy,
                                    audio_languages=audio_languages,
                                    download_subtitles=download_subtitles,
                                    subtitle_languages=subtitle_languages,
                                    playlist_items=playlist_items,
                                    geo_bypass_country=geo_bypass_country,
                                    filename_template=filename_template,
                                )
                                break
                            except DownloadCancelled:
                                raise
                            except Exception as attempt_error:
                                allowed_countries = _geo_restriction_countries(attempt_error)
                                if allowed_countries:
                                    prioritized = proxy_rotator.ordered_urls(allowed_countries)
                                    remaining = [
                                        candidate for candidate in prioritized
                                        if candidate not in attempted_proxies
                                    ]
                                    remaining.extend(
                                        candidate for candidate in proxy_candidates
                                        if candidate not in attempted_proxies
                                        and candidate not in remaining
                                    )
                                    proxy_candidates = remaining
                                    if proxy_candidates:
                                        report(
                                            "Automatic geo-restriction retry",
                                            None,
                                            "yt-dlp reported allowed countries "
                                            f"{', '.join(allowed_countries)}; "
                                            "trying a matching proxy automatically "
                                            f"(attempt {len(attempted_proxies) + 1}).",
                                        )
                                if not proxy_candidates:
                                    raise
    
                    except DownloadCancelled:
                        raise
                    except Exception as error:
                        if not (
                            selected_source == "auto"
                            and _is_unsupported_url_error(error)
                        ):
                            raise
                        report(
                            "Retrying as a direct download",
                            None,
                            "No supported-site extractor matched this link; "
                            "retrying as a direct file.",
                        )
                        try:
                            result = _download_direct(
                                url, directory, cancel_event, report, resume_event, max_speed,
                                speed_mode, bandwidth_limiter, proxy_rotator.next_url() or proxy, browser_cookies,
                                custom_headers=custom_headers,
                                retry_policy=retry_policy,
                                mode=mode,
                            )
                        except WebPageResponseError:
                            result = _download_from_page_scan(
                                url, directory, source, mode, quality, playlist_scope,
                                cancel_event, report, speed_mode, resume_event, max_speed,
                                bandwidth_limiter, job_id, proxy, browser_cookies,
                                custom_headers, retry_policy, audio_languages,
                                download_subtitles, subtitle_languages, geo_bypass_country,
                            )
                break
            except DownloadCancelled:
                raise
            except Exception as error:
                if cancel_event.is_set():
                    raise DownloadCancelled("Download cancelled.") from error
                if not _is_transient_network_error(error):
                    message = _clean_terminal_text(error)
                    advice = _site_error_advice(message)
                    if advice:
                        message = f"{message}\n\n{advice}"
                    raise RuntimeError(message) from error
                network_attempt += 1
                if network_attempt >= retry_policy.attempts:
                    raise RuntimeError(
                        f"Download failed after {retry_policy.attempts} network attempts: "
                        f"{_clean_terminal_text(error)}"
                    ) from error
                delay = retry_policy.delay(network_attempt)
                detail = _clean_terminal_text(error)
                if proxy_rotator.enabled:
                    detail = f"{detail} (rotating to next proxy)"
                report(
                    "Waiting for connection",
                    None,
                    f"Network unavailable: {detail}. Retrying in {delay}s "
                    f"(attempt {network_attempt}).",
                )
                if not _wait_for_network_retry(cancel_event, resume_event, delay):
                    raise DownloadCancelled("Download cancelled while waiting for the network.")
        if job_id:
            replacement = emit_plugin_event("on_complete", job_id, result)
            if replacement is not None:
                result = str(replacement)
        return result
    except DownloadCancelled:
        if job_id:
            emit_plugin_event("on_cancel", job_id)
        raise
    except Exception as error:
        if job_id:
            emit_plugin_event("on_error", job_id, error)
        raise
