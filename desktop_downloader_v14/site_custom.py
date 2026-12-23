"""Custom extraction rules: tell the scraper exactly which parts of a page you want.

Plain-text format (blank line or ``---`` between rules)::

    table: Products
    items: .product-card
    Title: h3 a
    Link: h3 a @href
    Price: .price
    Photo: img @src

"table:" names the result, "items" gives one row per match (leave it out for one row per page). "@attribute" reads an
attribute (href, src…) instead of the text. Lines starting with # are comments. Selectors are
CSS selectors, the kind you copy from the browser's "Inspect" panel.
Separate fallback selectors with ``||``; the first selector with a non-empty value wins.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from urllib.parse import urljoin

MAX_RULES = 10
MAX_FIELDS = 30
MAX_SELECTOR = 300
MAX_ROWS = 20000
_LINK_ATTRS = {"href", "src", "data-src", "data-href", "poster", "action"}

EXAMPLE = """table: Products
items: .product-card
Title: h3 a
Link: h3 a @href
Price: .price
Image: img @src
"""


class RuleError(ValueError):
    """A rule could not be understood; the message says which line and why."""


@dataclass
class Field:
    name: str
    selector: str
    attr: str = ""              # "" = the text


@dataclass
class Rule:
    name: str = "Custom data"
    items: str = ""
    fields: list[Field] = field(default_factory=list)


def _check_selector(selector: str, line_no: int) -> None:
    from bs4 import BeautifulSoup
    if len(selector) > MAX_SELECTOR:
        raise RuleError(f"Line {line_no}: the selector is too long.")
    candidates = [candidate.strip() for candidate in selector.split("||")]
    if any(not candidate for candidate in candidates):
        raise RuleError(f"Line {line_no}: fallback selectors cannot be empty.")
    for candidate in candidates:
        try:
            BeautifulSoup("<div></div>", "html.parser").select(candidate)
        except Exception as error:            # soupsieve raises several error types
            raise RuleError(
                f"Line {line_no}: '{candidate}' is not a valid CSS selector "
                f"({str(error).splitlines()[0][:80]})."
            ) from error


def parse_rules(text: str) -> list[Rule]:
    """Parse the text format; raises RuleError with a plain message on any mistake."""
    rules: list[Rule] = []
    current = Rule()
    started = False
    named = False

    def close() -> None:
        nonlocal current, started, named
        if started:
            if not current.fields:
                raise RuleError(f"The rule '{current.name}' has no fields. Add a line like  Title: h3 a")
            rules.append(current)
        current, started, named = Rule(), False, False

    for line_no, raw in enumerate((text or "").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line == "---":
            close()
            continue
        if ":" not in line:
            raise RuleError(f"Line {line_no}: expected  Name: selector  but found '{line[:40]}'.")
        key, _, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if not key or not value:
            raise RuleError(f"Line {line_no}: both a name and a selector are needed.")
        started = True
        lowered = key.casefold()
        if lowered in {"table", "rule"}:
            if named:
                raise RuleError(f"Line {line_no}: '{key}:' names the result and was already used here. "
                                f"To collect a column called {key}, call it something else, for example '{key} name'.")
            named = True
            current.name = value[:60]
        elif lowered in {"items", "item"}:
            _check_selector(value, line_no)
            current.items = value
        else:
            attr = ""
            if value == "@" or value.endswith(" @"):
                raise RuleError(f"Line {line_no}: name an attribute after @, for example  @href  or  @src.")
            match = re.search(r"(?:^|\s)@([A-Za-z][\w:-]*)$", value)
            if match:
                attr = match.group(1).casefold()
                value = value[:match.start()].strip()
            if not value:                      # "Link: @href" = the item element itself
                value = ":scope"
            else:
                _check_selector(value, line_no)
            if len(current.fields) >= MAX_FIELDS:
                raise RuleError(f"Line {line_no}: at most {MAX_FIELDS} fields per rule.")
            if key.casefold() in {f.name.casefold() for f in current.fields}:
                raise RuleError(f"Line {line_no}: the field name '{key}' is used twice.")
            current.fields.append(Field(key[:60], value, attr))
        if len(rules) >= MAX_RULES:
            raise RuleError(f"At most {MAX_RULES} rules at a time.")
    close()
    return rules


def signature(rules: list[Rule]) -> str:
    """Stable fingerprint, so a saved crawl is not resumed with different rules."""
    blob = repr([(r.name, r.items, [(f.name, f.selector, f.attr) for f in r.fields]) for r in rules])
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16] if rules else ""


def _value(node, spec: Field, base_url: str) -> tuple[str, int]:
    for index, selector in enumerate(spec.selector.split("||")):
        selector = selector.strip()
        target = node if selector == ":scope" else node.select_one(selector)
        if target is None:
            continue
        if spec.attr:
            raw = target.get(spec.attr, "")
            raw = " ".join(raw) if isinstance(raw, list) else str(raw or "")
            raw = raw.strip()
            value = (
                urljoin(base_url, raw)
                if spec.attr in _LINK_ATTRS and raw and not raw.startswith(("javascript:", "data:"))
                else raw
            )
        else:
            value = re.sub(r"\s+", " ", target.get_text(" ", strip=True))
        if value:
            return value, index
    return "", -1


def apply_rules(soup, base_url: str, rules: list[Rule]):
    """Yield ``(Dataset, note)`` for every rule; ``note`` explains an empty or weak result."""
    from site_scraper import Dataset, score_dataset
    out = []
    for rule in rules:
        try:
            nodes = soup.select(rule.items) if rule.items else [soup]
        except Exception:                           # already validated; belt and braces
            nodes = []
        headers = [f.name for f in rule.fields]
        rows = []
        fallback_fields: set[str] = set()
        for node in nodes[:MAX_ROWS]:
            row = []
            for field_spec in rule.fields:
                value, selector_index = _value(node, field_spec, base_url)
                row.append(value)
                if selector_index > 0:
                    fallback_fields.add(field_spec.name)
            if any(row):
                rows.append(row)
        if not rows:
            reason = (
                f"your selector '{rule.items}' matched nothing"
                if rule.items and not nodes
                else "none of the field selectors found anything"
            )
            out.append((None, f"Selector/schema drift: rule '{rule.name}' found no data on this page: {reason}."))
            continue
        dataset = Dataset(rule.name, "custom", headers, rows)
        score_dataset(dataset)
        empty = [h for i, h in enumerate(headers) if not any(r[i] for r in rows)]
        notes = []
        if empty:
            notes.append(
                f"Selector/schema drift: rule '{rule.name}' field(s) {', '.join(empty)} were always empty. "
                "Check their selector candidates."
            )
        if fallback_fields:
            notes.append(f"Fallback selector used: {', '.join(sorted(fallback_fields))}.")
        note = " ".join(notes)
        out.append((dataset, note))
    return out


def test_rules(html: str, url: str, rules: list[Rule], sample: int = 5) -> str:
    """Plain-language result of trying the rules on one page (for the 'Test' button)."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    lines = []
    for dataset, note in apply_rules(soup, url, rules):
        if dataset is None:
            lines.append(note)
            continue
        lines.append(f"{dataset.name}: {len(dataset.rows)} row(s), confidence {round(dataset.confidence * 100)}%")
        lines.append("  " + " | ".join(dataset.headers))
        for row in dataset.rows[:sample]:
            lines.append("  " + " | ".join(cell[:40] for cell in row))
        if note:
            lines.append("  ! " + note)
    return "\n".join(lines) or "No rules."
