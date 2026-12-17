"""Flags pages that answered with a real HTTP 200 status but are, in substance, a failure: a
"page not found" page the site chose to answer with 200 instead of 404, an access-denied/blocked
response, an anti-bot challenge screen (Cloudflare, reCAPTCHA and the like), or an empty shell with
no title and almost no visible text.

This is a confirmed gap from the website scraper audit: "In JavaScript mode a 404 or error page
counts as a good page" and, from the follow-up suggestions, "Flag fake 200 'not found' pages, thin
shells, or anti-bot challenge screens early so they do not pollute datasets or waste retries."

The checks look only at a page's own title and visible text - exactly what ``parse_page()`` in
site_scraper.py has already extracted - and are deliberately conservative: each category needs a
recognisable, specific phrase (or, for a thin page, that phrase within a short page rather than
anywhere in a long one), so an ordinary short page, or a long article that happens to mention one
of these words once in passing, is never mistaken for an actual failure.
"""

from __future__ import annotations

from dataclasses import dataclass

# Longest / most specific phrases first within each list purely for readability; matching itself
# just looks for any of them, so order has no effect on the result.
_NOT_FOUND_PHRASES = (
    "page not found", "404 not found", "404 error", "this page could not be found",
    "we couldn't find that page", "we could not find that page",
    "the page you are looking for", "the page you're looking for",
    "page does not exist", "page doesn't exist", "no longer available",
    "content not found", "this page is no longer here", "oops! that page can't be found",
)
_BLOCKED_PHRASES = (
    "access denied", "403 forbidden", "you don't have permission to access",
    "you do not have permission to access", "request blocked", "this request was blocked",
    "blocked due to automated", "ip has been blocked", "your access to this site has been limited",
)
_CHALLENGE_PHRASES = (
    "checking your browser before accessing", "attention required! | cloudflare",
    "please enable javascript and cookies", "verify you are human",
    "verify that you are a human", "are you a robot",
    "unusual traffic from your computer network", "complete the security check",
    "enable javascript and cookies to continue",
)
# "captcha" alone is too generic to trust in a title (an article titled "How CAPTCHA Works" is not
# a challenge screen), so it only ever counts on a genuinely short page, never against the title.
_CHALLENGE_BODY_ONLY_PHRASES = ("captcha",)
_EMPTY_SHELL_MAX_CHARS = 60

# For bodies: a phrase only counts when the whole visible text is this short or shorter, so a
# genuine page that merely discusses "access denied" or "captcha" at length is never flagged.
_NOT_FOUND_BODY_MAX_CHARS = 600
_BLOCKED_BODY_MAX_CHARS = 1000
_CHALLENGE_BODY_MAX_CHARS = 1500

LABELS = {
    "": "",
    "soft_404": "Soft 404",
    "blocked": "Blocked",
    "challenge": "Challenge",
    "empty_shell": "Empty shell",
}


@dataclass(frozen=True)
class SoftFailure:
    category: str           # "soft_404" | "blocked" | "challenge" | "empty_shell"
    note: str                # ready-to-show explanation, in the same voice as parse_page()'s other notes


def _find_phrase(haystack: str, phrases: tuple[str, ...]) -> str | None:
    lowered = haystack.casefold()
    for phrase in phrases:
        if phrase in lowered:
            return phrase
    return None


def _matches(title: str, visible_text: str, phrases: tuple[str, ...], body_max_chars: int) -> str | None:
    phrase = _find_phrase(title, phrases)
    if phrase:
        return phrase
    if len(visible_text) <= body_max_chars:
        return _find_phrase(visible_text, phrases)
    return None


def classify(title: str, text: str, status: int) -> SoftFailure | None:
    """Return the page's soft-failure verdict, or ``None`` if it looks like a genuine page.

    Only meaningful for a page that already answered with a real HTTP 200 - a page that returned a
    real error status is already handled as a failure elsewhere and needs no guessing here.
    """
    if status != 200:
        return None
    title = (title or "").strip()
    visible = " ".join((text or "").split())

    phrase = _matches(title, visible, _NOT_FOUND_PHRASES, _NOT_FOUND_BODY_MAX_CHARS)
    if phrase:
        return SoftFailure(
            "soft_404",
            f'This page answered with status 200 but reads like a "page not found" page '
            f'(matched "{phrase}"); treated as not found rather than real data.',
        )

    phrase = _matches(title, visible, _BLOCKED_PHRASES, _BLOCKED_BODY_MAX_CHARS)
    if phrase:
        return SoftFailure(
            "blocked",
            f'This page answered with status 200 but reads like an access-denied or blocked page '
            f'(matched "{phrase}"); treated as blocked rather than real data.',
        )

    phrase = _matches(title, visible, _CHALLENGE_PHRASES, _CHALLENGE_BODY_MAX_CHARS) or (
        _find_phrase(visible, _CHALLENGE_BODY_ONLY_PHRASES)
        if len(visible) <= _CHALLENGE_BODY_MAX_CHARS else None
    )
    if phrase:
        return SoftFailure(
            "challenge",
            f'This page answered with status 200 but reads like an anti-bot challenge screen '
            f'(matched "{phrase}"); treated as a challenge page rather than real data.',
        )

    if not title and len(visible) <= _EMPTY_SHELL_MAX_CHARS:
        return SoftFailure(
            "empty_shell",
            f"This page answered with status 200 but has no title and only {len(visible)} "
            f"character{'s' if len(visible) != 1 else ''} of visible text; treated as an empty "
            f"shell rather than real data.",
        )
    return None
