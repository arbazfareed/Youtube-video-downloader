"""robots.txt matching as specified by RFC 9309 (what Google and other crawlers follow).

Python's built-in parser ignores the ``*`` and ``$`` wildcards, uses the first matching rule instead
of the longest one, and fails on a byte-order mark; real sites rely on all three.
"""
from __future__ import annotations

import re
from functools import lru_cache
from urllib.parse import unquote, urlsplit

MAX_BYTES = 512 * 1024              # RFC 9309: crawlers must parse at least 500 KiB, may ignore the rest
MAX_RULES_PER_GROUP = 10_000


@lru_cache(maxsize=4096)
def _pattern(pattern: str) -> re.Pattern[str]:
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    regex = "".join(".*" if ch == "*" else re.escape(ch) for ch in body)
    return re.compile(regex + ("$" if anchored else ""), re.DOTALL)


class Robots:
    def __init__(self, text: str) -> None:
        self.groups: list[dict] = []
        text = (text or "")[:MAX_BYTES].lstrip("﻿")
        current: dict | None = None
        collecting_agents = False
        for raw in re.split(r"\r\n|\r|\n", text):
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            field, _, value = line.partition(":")
            field, value = field.strip().casefold(), value.strip()
            if field == "user-agent":
                if not collecting_agents or current is None:
                    current = {"agents": [], "rules": {}, "delay": None}
                    self.groups.append(current)
                current["agents"].append(value.casefold())
                collecting_agents = True
                continue
            collecting_agents = False
            if current is None:
                continue
            if field in {"allow", "disallow"}:
                if value and len(current["rules"]) < MAX_RULES_PER_GROUP:
                    current["rules"][(field == "allow", value)] = None       # dict: de-duplicates repeated rules
            elif field == "crawl-delay":
                try:
                    current["delay"] = float(value)
                except ValueError:
                    pass

    def _rules_for(self, agent: str) -> tuple[list[tuple[bool, str]], float | None]:
        agent = agent.casefold()
        picked = [g for g in self.groups if agent in g["agents"]] or [g for g in self.groups if "*" in g["agents"]]
        rules: list[tuple[bool, str]] = []
        delay = None
        for group in picked:
            rules.extend(group["rules"])
            delay = group["delay"] if group["delay"] is not None else delay
        return rules, delay

    def allowed(self, agent: str, url: str) -> bool:
        parts = urlsplit(url)
        path = unquote((parts.path or "/") + (f"?{parts.query}" if parts.query else ""))
        if parts.path == "/robots.txt":
            return True
        rules, _ = self._rules_for(agent)
        best_length, best_allow = -1, True
        for allow, pattern in rules:
            if _pattern(unquote(pattern)).match(path):
                length = len(pattern)
                if length > best_length or (length == best_length and allow):
                    best_length, best_allow = length, allow
        return best_allow

    def crawl_delay(self, agent: str) -> float | None:
        return self._rules_for(agent)[1]
