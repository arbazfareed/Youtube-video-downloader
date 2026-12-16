"""Lets a person choose their own filename pattern for downloaded files.

Smart Downloader used to name every downloaded file with one fixed, hardcoded
pattern (``playlist folder / index - title [id].ext``). This module lets a
person replace that with a pattern of their own, built only from a small set
of reviewed tokens - never from raw yt-dlp output-template syntax and never
from a literal path that could climb out of the chosen destination folder.

A person writes something like ``{uploader}/{title} [{id}]`` and this module
turns it into the yt-dlp ``outtmpl`` option. Because every token expands to a
fixed, safe yt-dlp field expression that this module controls, a person's
input can never itself become a yt-dlp expression, however it is worded.
"""

from __future__ import annotations

import re

SETTING_KEY = "filename_template"

# Token name -> the yt-dlp output-template expression it expands to. This is
# a closed, reviewed mapping: a custom pattern can only ever select among
# these tokens plus literal text, so it can never smuggle in arbitrary
# yt-dlp field syntax of its own.
TOKENS: dict[str, str] = {
    "title": "%(title).80B",
    "id": "%(id)s",
    "uploader": "%(uploader,channel|Unknown uploader)s",
    "upload_date": "%(upload_date>%Y-%m-%d,|)s",
    "resolution": "%(resolution|)s",
    "ext": "%(ext)s",
    "playlist_title": "%(playlist_title,playlist|Single Videos)s",
    "playlist_index": "%(playlist_index&{} - |)s",
}

TOKEN_DESCRIPTIONS: dict[str, str] = {
    "title": "The video's title",
    "id": "The site's unique video ID",
    "uploader": "The channel or uploader's name",
    "upload_date": "The upload date (YYYY-MM-DD), when the site provides one",
    "resolution": "The downloaded resolution, such as 1920x1080",
    "ext": "The file extension, such as mp4",
    "playlist_title": 'The playlist\'s name, or "Single Videos" outside a playlist',
    "playlist_index": 'The video\'s position in the playlist, followed by " - "',
}

# Sample values used only to show a person a human-readable preview of what
# their pattern will produce; never passed to yt-dlp.
_SAMPLE_VALUES: dict[str, str] = {
    "title": "My Video Title",
    "id": "dQw4w9WgXcQ",
    "uploader": "Example Channel",
    "upload_date": "2026-01-15",
    "resolution": "1920x1080",
    "ext": "mp4",
    "playlist_title": "Single Videos",
    "playlist_index": "",
}

# Matches the current fixed layout exactly, so a person who never opens the
# naming preference keeps getting exactly what they always got.
DEFAULT_TEMPLATE = "{playlist_title}/{playlist_index}{title} [{id}]"

_TOKEN_PATTERN = re.compile(r"\{([a-zA-Z_]+)\}")


class InvalidFilenameTemplate(ValueError):
    """Raised when a naming pattern is not safe or not understood."""


def available_tokens() -> list[str]:
    return sorted(TOKENS)


def validate_template(template: str | None) -> None:
    """Raise :class:`InvalidFilenameTemplate` if ``template`` can't be used.

    A valid pattern: is not empty, never contains a raw ``%`` (which would
    otherwise reach yt-dlp as output-template syntax), never starts with a
    slash or a drive letter, only references known tokens, and never
    contains a literal ``.`` or ``..`` path segment that could climb out of
    the chosen destination folder.
    """
    text = (template or "").strip()
    if not text:
        raise InvalidFilenameTemplate("The naming pattern can't be empty.")
    if "%" in text:
        raise InvalidFilenameTemplate('The naming pattern can\'t contain a "%" character.')
    normalized = text.replace("\\", "/")
    if normalized.startswith("/"):
        raise InvalidFilenameTemplate("The naming pattern can't start with a slash.")
    if re.match(r"^[A-Za-z]:", normalized):
        raise InvalidFilenameTemplate("The naming pattern can't start with a drive letter.")
    for token in _TOKEN_PATTERN.findall(text):
        if token not in TOKENS:
            raise InvalidFilenameTemplate(
                f'Unknown token "{{{token}}}". Use one of: ' + ", ".join(available_tokens())
            )
    for segment in normalized.split("/"):
        literal = _TOKEN_PATTERN.sub("", segment).strip()
        if literal in (".", ".."):
            raise InvalidFilenameTemplate(
                'The naming pattern can\'t contain a "." or ".." path segment.'
            )


def render_outtmpl(template: str | None) -> dict:
    """Build the yt-dlp ``outtmpl`` option from a (possibly saved) template.

    Falls back to :data:`DEFAULT_TEMPLATE` whenever ``template`` is blank or
    fails :func:`validate_template`, so a bad or stale saved preference can
    never break a download outright.
    """
    text = (template or "").strip() or DEFAULT_TEMPLATE
    try:
        validate_template(text)
    except InvalidFilenameTemplate:
        text = DEFAULT_TEMPLATE
    expanded = _TOKEN_PATTERN.sub(lambda match: TOKENS[match.group(1)], text)
    return {"default": f"{expanded}.%(ext)s"}


def preview(template: str | None) -> str:
    """Return a human-readable sample filename, or the validation error text."""
    text = (template or "").strip() or DEFAULT_TEMPLATE
    try:
        validate_template(text)
    except InvalidFilenameTemplate as error:
        return str(error)
    rendered = _TOKEN_PATTERN.sub(lambda match: _SAMPLE_VALUES[match.group(1)], text)
    return f"{rendered}.{_SAMPLE_VALUES['ext']}"
