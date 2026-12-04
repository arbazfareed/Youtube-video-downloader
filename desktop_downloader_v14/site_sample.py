"""Sample mode: read just a few pages first, to check the rules and settings before a big run.

A sample must never leave anything behind that a real run could trip over: it is not saved as a repeating job,
it uses its own resume file (so it cannot pick up, or remove, the checkpoint of an unfinished full run), and
because the page limit differs it is never compared with full runs in the history.
"""
from __future__ import annotations

SAMPLE_PAGES = 10


def apply_sample_mode(settings: dict) -> dict:
    """Return a copy of ``settings`` limited to a sample of pages."""
    sample = dict(settings)
    sample["max_pages"] = max(1, min(int(settings.get("max_pages", 1)), SAMPLE_PAGES))
    sample["repeat"] = "Don't repeat"
    sample["sample"] = True
    return sample


def checkpoint_name(url_hash: str, settings: dict) -> str:
    """File name for the resume file; samples get their own."""
    return f"{url_hash}-sample.json" if settings.get("sample") else f"{url_hash}.json"
