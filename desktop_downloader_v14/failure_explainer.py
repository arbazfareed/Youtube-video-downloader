from __future__ import annotations

import re

# (category, regex, explanation, next step).  Order matters: the most specific
# causes come first so a DRM or login message is not mistaken for a plain 403.
_CASES = (
    ("drm", r"\bdrm\b|widevine|fairplay|playready|sample-aes",
     "This video is copy-protected (DRM). It cannot be saved by any downloader.",
     "Use the service's own app for offline viewing."),
    ("disk", r"insufficient disk space|no space left|disk full|enospc",
     "The destination drive ran out of free space.",
     "Free disk space or choose a destination with more room."),
    ("redirect_loop", r"redirects? in a loop|too many redirects",
     "The link keeps redirecting and never reaches a video file.",
     "Open the link in a browser, then copy the address of the page that actually plays the video."),
    ("login", r"\b401\b|unauthori[sz]ed|login required|log in|sign in|members-only|members only|private video|this video is private|age[- ]restricted|confirm your age|not a bot|checkpoint",
     "This video needs you to be signed in (or it is private / age-restricted).",
     "Pick the browser you are signed in with under Browser cookies, or use a cookies.txt file, then retry."),
    ("geo", r"not available in your country|geo[- ]?(?:restrict|block)|your region|not made available in your",
     "The provider restricts this media by location.",
     "Use the provider's official access options; do not attempt to bypass legal or account restrictions."),
    ("rate_limit", r"\b429\b|too many requests|rate[- ]?limit",
     "The website is temporarily limiting requests.",
     "Wait, reduce simultaneous downloads or speed, and retry later."),
    ("expired", r"\b403\b|forbidden",
     "The server refused this request. Download links often expire or only work from the original page.",
     "Open the video page again, copy a fresh link (or pick your browser under Browser cookies) and retry."),
    ("gone", r"\b404\b|\b410\b|not found|removed|no longer available|video unavailable|content unavailable",
     "The media page or its stream is no longer available at this address.",
     "Open the link in a browser and check whether the media still exists."),
    ("live", r"live event will begin|premiere|upcoming|is live|live stream",
     "This is a live stream or a premiere that has not finished.",
     "Wait until it ends, or stop the recording when you have enough."),
    ("no_video", r"no video was found|no video link|found \d+ possible video",
     "No downloadable video could be found in this web page.",
     "The video may need a sign-in or only load after pressing play. Open the page in a browser, start the video, and copy the address of the page that plays it."),
    ("unsupported", r"unsupported url|no suitable extractor|not a valid url|extracted extension",
     "The URL was not recognized as a supported media page.",
     "Try Auto source, update yt-dlp, or use Direct file only for a direct media URL."),
    ("ffmpeg", r"ffmpeg|postprocess|merging formats|ffprobe",
     "The downloaded streams could not be converted or merged.",
     "Install/update FFmpeg and retry; check that the selected format supports merging."),
    ("network", r"timed out|http error 5\d\d|service unavailable|bad gateway|giving up after|connection (?:reset|aborted|broken)|network is unreachable|name resolution|incomplete ?read|incorrect byte count|remote(?:disconnected| end closed)",
     "The network connection failed during transfer.",
     "Check your network and retry; resumable partial data may be reused."),
    ("empty_playlist", r"empty playlist|no entries|playlist is empty",
     "The playlist returned no downloadable entries.",
     "Check playlist visibility, selection indices, and whether its items are still available."),
    ("html", r"\bhtml\b|webpage|web page|content-type text/html",
     "The response appears to be a web page rather than media bytes.",
     "Use Supported site/Auto for extractor pages; direct file links must point to the actual media resource."),
)


def classify_failure(message: str) -> str:
    """Short category key for an error message ("drm", "login", "expired", ...)."""
    text = (message or "").casefold()
    for category, pattern, _explanation, _action in _CASES:
        if re.search(pattern, text):
            return category
    return "unknown"


def explain_failure(message: str) -> tuple[str, str]:
    """Map common downloader errors to a human explanation and next action."""
    text = (message or "").casefold()
    for _category, pattern, explanation, action in _CASES:
        if re.search(pattern, text):
            return explanation, action
    return (
        "The downloader could not map this error to a specific cause.",
        "Review the raw details, check the URL and destination, update yt-dlp, then retry. If it persists, attach a sanitized diagnostic report.",
    )
