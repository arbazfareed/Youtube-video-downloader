"""Which one-click fixes to offer for a failed download (pure, no GUI)."""
from __future__ import annotations

from dataclasses import dataclass

from failure_explainer import classify_failure


@dataclass(frozen=True)
class FixAction:
    key: str      # retry | cookies | folder | fresh_link | update
    label: str


_RETRY = FixAction("retry", "Retry now")
_COOKIES = FixAction("cookies", "Choose cookies.txt and retry…")
_FOLDER = FixAction("folder", "Choose another folder and retry…")
_FRESH = FixAction("fresh_link", "Paste a fresh link")
_UPDATE = FixAction("update", "Update yt-dlp and retry")

_BY_CATEGORY: dict[str, tuple[FixAction, ...]] = {
    "login": (_COOKIES,),
    "expired": (_FRESH, _RETRY),
    "rate_limit": (_RETRY,),
    "disk": (_FOLDER,),
    "network": (_RETRY,),
    "redirect_loop": (_FRESH,),
    "no_video": (_FRESH, _UPDATE),
    "unsupported": (_UPDATE, _FRESH),
    "html": (_UPDATE, _FRESH),
    "unknown": (_RETRY, _UPDATE),
    "ffmpeg": (_RETRY,),
    "gone": (_FRESH,),
}


def fix_actions(message: str, *, can_update: bool = True) -> tuple[str, list[FixAction]]:
    """Return (category, buttons) for an error message.

    ``can_update`` is False in the packaged app, which cannot upgrade yt-dlp in place.
    """
    category = classify_failure(message)
    actions = [a for a in _BY_CATEGORY.get(category, ()) if can_update or a.key != "update"]
    return category, actions
