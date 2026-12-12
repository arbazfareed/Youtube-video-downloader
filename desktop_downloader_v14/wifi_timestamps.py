"""A single, shared way to turn an optional ``datetime`` into the ISO-8601 timestamp string several
Wi-Fi monitoring tools (coverage survey, problem predictor, roaming monitor) record a sample under.

Each of those tools used to do this inline, as ``(timestamp or datetime.now().astimezone()).astimezone()``
- which looks like it simply attaches a timezone, but ``astimezone()`` with no argument actually
*converts* an already timezone-aware datetime to the system's local offset. For the default case
(``timestamp=None``) that is harmless, since ``datetime.now().astimezone()`` is already in the local
zone and converting it to the local zone again is a no-op. But a caller that passes an *explicit*
timestamp in another zone (say, a UTC timestamp from a recorded log) would silently have it rewritten
to the local zone instead of kept as given - a real difference, not just a formatting detail, and the
reason three tests for these tools only pass when the machine's own clock happens to be UTC.
"""

from __future__ import annotations

from datetime import datetime


def normalize_timestamp(timestamp: datetime | None) -> str:
    """The ISO-8601 (seconds precision) form of ``timestamp``, or of "now" when ``timestamp`` is
    None. A timestamp that already carries a timezone is recorded exactly as given, in its own
    offset; only a timestamp with no timezone at all (naive) gets the system's local offset
    attached, the same way ``datetime.now()`` would need it attached to be meaningfully compared
    across machines."""
    moment = timestamp if timestamp is not None else datetime.now().astimezone()
    if moment.tzinfo is None:
        moment = moment.astimezone()
    return moment.isoformat(timespec="seconds")
