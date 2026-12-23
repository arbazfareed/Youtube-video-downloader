"""Premium advanced website extraction helpers.

This module adds local rule-marketplace support, reusable selectors, form/API
discovery, duplicate-row analysis, cleaning suggestions, and structured change
summaries. It does not send page data to an external AI service.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from history_store import DownloadHistory


SELECTOR_SETTING_KEY = "advanced_extraction_selectors"
MARKETPLACE_SETTING_KEY = "advanced_extraction_marketplace"


@dataclass
class ReusableSelector:
    name: str
    css: str
    attribute: str = ""
    description: str = ""


@dataclass
class MarketplaceRule:
    id: str
    name: str
    category: str
    description: str
    rules_text: str


BUILTIN_MARKETPLACE: tuple[MarketplaceRule, ...] = (
    MarketplaceRule(
        id="ecommerce-products",
        name="Products and prices",
        category="ecommerce",
        description="Collect product titles, links, prices, and images.",
        rules_text="table: Products\nitems: .product-card, .product, [data-product]\nTitle: h2, h3, [itemprop='name']\nLink: a @href\nPrice: .price, [itemprop='price']\nImage: img @src\n",
    ),
    MarketplaceRule(
        id="article-list",
        name="Article list",
        category="content",
        description="Collect article headlines, links, summaries, and dates.",
        rules_text="table: Articles\nitems: article, .article, .post\nTitle: h1, h2, h3\nLink: a @href\nSummary: .summary, .excerpt, p\nDate: time @datetime, time\n",
    ),
    MarketplaceRule(
        id="directory-list",
        name="People and organizations",
        category="directory",
        description="Collect names, roles, links, email, and phone fields.",
        rules_text="table: Directory\nitems: .person, .member, .team-member, .organization\nName: h1, h2, h3, h4, [itemprop='name']\nRole: .role, [itemprop='jobTitle']\nLink: a @href\nEmail: a[href^='mailto:'] @href\nPhone: a[href^='tel:'] @href\n",
    ),
)


def load_selectors(history: DownloadHistory) -> list[ReusableSelector]:
    try:
        data = json.loads(history.get_setting(SELECTOR_SETTING_KEY, "[]") or "[]")
        if not isinstance(data, list):
            return []
        result = []
        for item in data:
            if isinstance(item, dict):
                result.append(ReusableSelector(
                    name=str(item.get("name", ""))[:60],
                    css=str(item.get("css", ""))[:300],
                    attribute=str(item.get("attribute", ""))[:80],
                    description=str(item.get("description", ""))[:300],
                ))
        return [item for item in result if item.name and item.css]
    except (json.JSONDecodeError, TypeError, ValueError):
        return []


def save_selectors(history: DownloadHistory, selectors: list[ReusableSelector]) -> None:
    history.set_setting(
        SELECTOR_SETTING_KEY,
        json.dumps([asdict(selector) for selector in selectors], ensure_ascii=False),
    )


def upsert_selector(
    history: DownloadHistory,
    name: str,
    css: str,
    attribute: str = "",
    description: str = "",
) -> ReusableSelector:
    name = name.strip()
    css = css.strip()
    if not name or len(name) > 60:
        raise ValueError("Selector names must contain 1 to 60 characters.")
    if not css or len(css) > 300:
        raise ValueError("CSS selectors must contain 1 to 300 characters.")
    soup = BeautifulSoup("<div></div>", "html.parser")
    try:
        soup.select(css)
    except Exception as error:
        raise ValueError(f"Invalid CSS selector: {str(error).splitlines()[0][:120]}") from error
    selector = ReusableSelector(
        name=name,
        css=css,
        attribute=attribute.strip()[:80],
        description=description.strip()[:300],
    )
    selectors = [item for item in load_selectors(history) if item.name.casefold() != name.casefold()]
    selectors.append(selector)
    save_selectors(history, selectors)
    return selector


def load_marketplace(history: DownloadHistory) -> list[MarketplaceRule]:
    result = list(BUILTIN_MARKETPLACE)
    try:
        data = json.loads(history.get_setting(MARKETPLACE_SETTING_KEY, "[]") or "[]")
        if not isinstance(data, list):
            return result
        for item in data:
            if not isinstance(item, dict):
                continue
            rule = MarketplaceRule(
                id=str(item.get("id", ""))[:80],
                name=str(item.get("name", ""))[:80],
                category=str(item.get("category", "custom"))[:40],
                description=str(item.get("description", ""))[:300],
                rules_text=str(item.get("rules_text", ""))[:20000],
            )
            if rule.id and rule.name and rule.rules_text:
                result = [existing for existing in result if existing.id != rule.id]
                result.append(rule)
    except (json.JSONDecodeError, TypeError, ValueError):
        pass
    return result


def install_marketplace_rule(history: DownloadHistory, rule: MarketplaceRule) -> MarketplaceRule:
    if not rule.id or not rule.name or not rule.rules_text:
        raise ValueError("A marketplace rule needs an ID, name, and rules.")
    rule.id = re.sub(r"[^a-zA-Z0-9_-]+", "-", rule.id).strip("-")[:80].casefold()
    rule.name = rule.name.strip()[:80]
    rule.category = rule.category.strip()[:40] or "custom"
    rule.description = rule.description.strip()[:300]
    rule.rules_text = rule.rules_text.strip()[:20000]
    if not rule.id or not rule.name or not rule.rules_text:
        raise ValueError("A marketplace rule needs valid ID, name, and rules.")
    from site_custom import parse_rules
    parse_rules(rule.rules_text)
    try:
        data = json.loads(history.get_setting(MARKETPLACE_SETTING_KEY, "[]") or "[]")
        if not isinstance(data, list):
            data = []
    except (json.JSONDecodeError, TypeError, ValueError):
        data = []
    data = [item for item in data if not (isinstance(item, dict) and str(item.get("id", "")) == rule.id)]
    data.append(asdict(rule))
    history.set_setting(MARKETPLACE_SETTING_KEY, json.dumps(data, ensure_ascii=False))
    return rule


def export_marketplace(history: DownloadHistory, path: Path) -> Path:
    destination = Path(path).expanduser()
    rules = [
        rule for rule in load_marketplace(history)
        if rule.id not in {builtin.id for builtin in BUILTIN_MARKETPLACE}
    ]
    destination.write_text(json.dumps([asdict(rule) for rule in rules], ensure_ascii=False, indent=2), encoding="utf-8")
    return destination


def import_marketplace(history: DownloadHistory, path: Path) -> int:
    source = Path(path).expanduser()
    data = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("Marketplace files must contain a JSON list.")
    imported = 0
    for item in data:
        if not isinstance(item, dict):
            continue
        install_marketplace_rule(history, MarketplaceRule(
            id=str(item.get("id", "")),
            name=str(item.get("name", "")),
            category=str(item.get("category", "custom")),
            description=str(item.get("description", "")),
            rules_text=str(item.get("rules_text", "")),
        ))
        imported += 1
    return imported


def discover_forms_and_apis(html: str, url: str) -> dict:
    """Discover public form fields and likely API endpoints without submitting forms."""
    soup = BeautifulSoup(html or "", "html.parser")
    forms = []
    for form in soup.select("form"):
        fields = []
        for field in form.select("input, select, textarea"):
            name = str(field.get("name") or field.get("id") or "").strip()
            if not name:
                continue
            fields.append({
                "name": name,
                "kind": field.name,
                "type": str(field.get("type") or ""),
                "required": field.has_attr("required"),
                "values": [str(option.get("value") or option.get_text(" ", strip=True))
                           for option in field.select("option")][:100],
            })
        action = str(form.get("action") or "").strip()
        forms.append({
            "method": str(form.get("method") or "get").strip().casefold(),
            "action": urljoin(url, action) if action else url,
            "fields": fields,
        })

    endpoints: dict[str, str] = {}
    patterns = (
        r"https?://[^\s\"'<>]+",
        r"(?:/|https?://)[A-Za-z0-9_.~:/?#\[\]@!$&'()*+,;=%-]*(?:api|graphql|rest)[A-Za-z0-9_.~:/?#\[\]@!$&'()*+,;=%-]*",
    )
    for script in soup.select("script"):
        text = script.string or script.get_text("", strip=True)
        if not text:
            continue
        for pattern in patterns:
            for match in re.findall(pattern, text):
                candidate = match.rstrip("\\,;)]}")
                if len(candidate) <= 1000:
                    resolved = urljoin(url, candidate)
                    endpoints[resolved] = "script"
        if script.get("type") == "application/ld+json":
            try:
                json.loads(text)
                endpoints[url] = "json-ld"
            except json.JSONDecodeError:
                pass
    for link in soup.select("a[href]"):
        href = str(link.get("href") or "")
        if re.search(r"/(?:api|graphql|rest)(?:/|$)", href, re.I):
            endpoints[urljoin(url, href)] = "link"
    return {"forms": forms, "endpoints": [
        {"url": endpoint, "source": source} for endpoint, source in sorted(endpoints.items())
    ]}


def row_fingerprint(row: list[str], headers: list[str], key_fields: list[str] | tuple[str, ...] | None = None) -> str:
    normalized_headers = [header.strip().casefold() for header in headers]
    wanted = {field.strip().casefold() for field in (key_fields or []) if field.strip()}
    selected = []
    for index, header in enumerate(normalized_headers):
        if wanted and header not in wanted:
            continue
        if index < len(row):
            selected.append(re.sub(r"\s+", " ", str(row[index] or "").strip()).casefold())
    if not selected:
        selected = [re.sub(r"\s+", " ", str(value or "").strip()).casefold() for value in row]
    return hashlib.sha256("\x1f".join(selected).encode("utf-8")).hexdigest()


def duplicate_rows(
    headers: list[str],
    rows: list[list[str]],
    key_fields: list[str] | tuple[str, ...] | None = None,
) -> dict:
    """Find exact normalized duplicates and a suggested identity key."""
    key_fields = list(key_fields or [])
    if not key_fields:
        key_candidates = ("id", "sku", "isbn", "url", "link", "title", "name", "email", "phone")
        lowered = [header.strip().casefold() for header in headers]
        key_fields = [header for header in headers
                      if header.strip().casefold() in key_candidates][:2]
    seen: dict[str, list[int]] = {}
    for index, row in enumerate(rows, start=1):
        fingerprint = row_fingerprint(row, headers, key_fields)
        seen.setdefault(fingerprint, []).append(index)
    duplicates = [
        {"key": key_fields, "row_numbers": indices, "count": len(indices)}
        for indices in seen.values()
        if len(indices) > 1
    ]
    unique_count = len(seen)
    return {
        "key_fields": key_fields,
        "unique_rows": unique_count,
        "duplicate_groups": duplicates,
        "duplicate_rows": sum(len(group["row_numbers"]) - 1 for group in duplicates),
    }


def cleaning_suggestions(headers: list[str], rows: list[list[str]]) -> list[str]:
    """Local deterministic column/table cleaning suggestions, without external AI."""
    suggestions = []
    normalized_headers: list[str] = []
    seen: set[str] = set()
    for header in headers:
        normalized = re.sub(r"[_-]+", " ", str(header).strip())
        normalized = re.sub(r"\s+", " ", normalized).strip().title()
        normalized = normalized or "Column"
        candidate = normalized
        number = 2
        while candidate.casefold() in seen:
            candidate = f"{normalized} {number}"
            number += 1
        seen.add(candidate.casefold())
        normalized_headers.append(candidate)
    if normalized_headers != headers:
        suggestions.append("Normalize column names to clean, unique title-case headers.")
    duplicate = duplicate_rows(headers, rows)
    if duplicate["duplicate_rows"]:
        suggestions.append(
            f"Remove {duplicate['duplicate_rows']} normalized duplicate row(s); "
            f"identity fields: {', '.join(duplicate['key_fields']) or 'whole row'}."
        )
    column_totals = [
        sum(bool(index < len(row) and str(row[index]).strip()) for row in rows)
        for index in range(len(headers))
    ]
    for index, header in enumerate(headers):
        if rows and column_totals[index] == 0:
            suggestions.append(f"Remove empty column '{header}'.")
            continue
        values = [str(row[index]).strip() for row in rows
                  if index < len(row) and str(row[index]).strip()]
        if len(values) >= 3:
            price_like = sum(bool(re.search(r"(?:[$€£¥]|price|cost|salary)", value, re.I)) for value in values)
            date_like = sum(bool(re.match(r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})", value)) for value in values)
            email_like = sum(bool(re.search(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", value)) for value in values)
            if price_like >= max(2, len(values) * 0.8):
                suggestions.append(f"Treat '{header}' as a numeric currency column.")
            elif date_like >= max(2, len(values) * 0.8):
                suggestions.append(f"Normalize '{header}' to ISO dates.")
            elif email_like >= max(2, len(values) * 0.8):
                suggestions.append(f"Validate and normalize '{header}' as email addresses.")
    return suggestions


def compare_snapshots(previous: dict, current: dict, track_fields: list[str] | tuple[str, ...] | None = None) -> dict:
    """Create a structured change-history comparison between two exported snapshots."""
    import site_schedule

    changes = site_schedule.diff_tables(
        previous,
        current,
        track_fields=track_fields,
    )
    return {
        "summary": site_schedule.summarize(changes),
        "changed": bool(changes),
        "changes": changes,
    }
