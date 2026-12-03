"""Make scraped tables immediately usable: tidy text, real numbers and dates, merged repeats.

Nothing is guessed silently: every change is counted in a plain-language report, columns that
look like identifiers (IDs, phone numbers, codes) are never turned into numbers, and rows are
only merged when they cannot contradict each other.
"""
from __future__ import annotations

import html
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from site_scraper import Dataset, SiteData, score_dataset

PLACEHOLDERS = {"n/a", "na", "null", "none", "nil", "-", "--", "—", "–", "undefined", "nan", "tbd", "?"}
_INVISIBLE = re.compile("[​-‏⁠﻿­]")
_ENTITY = re.compile(r"&(#\d+|#x[0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]{1,8});")
_CURRENCY_SYMBOLS = "$€£¥₹₨₩₽₺฿₫₪₦₱"
_CURRENCY_WORDS = r"(?:US\$|CA\$|A\$|NZ\$|HK\$|USD|EUR|GBP|PKR|INR|AED|SAR|CAD|AUD|JPY|CNY|CHF|SEK|NOK|DKK|TRY|BDT|LKR|NPR|Rs\.?|PRs\.?)"
_CURRENCY = re.compile(rf"^(?P<pre>[{_CURRENCY_SYMBOLS}]|{_CURRENCY_WORDS})?\s*(?P<num>[^A-Za-z{_CURRENCY_SYMBOLS}]*?)\s*(?P<post>[{_CURRENCY_SYMBOLS}]|{_CURRENCY_WORDS})?$", re.I)
_NUMBER = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d{1,3}(?:\.\d{3})+|\d+)(?:[.,]\d+)?$")
_ID_HEADER = re.compile(r"\b(id|code|zip|postal|postcode|phone|tel|mobile|sku|isbn|upc|ean|barcode|pin|ref|reference|serial|year)\b", re.I)
_SOURCE_COLUMNS = {"source page", "found on"}
_LINK_KEYS = ("link", "url", "page url", "product url", "href")
_TITLE_KEYS = ("title", "name", "product", "model", "item", "headline")
_MONTHS = "|".join(["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
                    "November", "December", "Jan", "Feb", "Mar", "Apr", "Jun", "Jul", "Aug", "Sep", "Sept", "Oct", "Nov", "Dec"])
_DATE_FORMATS = ("%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y", "%b %d %Y", "%B %d %Y", "%Y/%m/%d", "%d %B, %Y")


# ----------------------------------------------------------------------- text
def clean_text(value) -> str:
    text = "" if value is None else str(value)
    if "&" in text and _ENTITY.search(text):
        text = html.unescape(text)
    text = _INVISIBLE.sub("", text.replace("\xa0", " "))
    return " ".join(text.split())


# --------------------------------------------------------------------- numbers
def parse_number(text: str) -> tuple[Decimal, str] | None:
    """('$1,249.50') -> (Decimal('1249.50'), '$').  None when it is not clearly a number."""
    text = text.strip()
    if not text or len(text) > 30:
        return None
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative, text = True, text[1:-1].strip()
    text = text.replace("−", "-").replace("–", "-")
    text = re.sub(r"\s*(?:/-|/=|-/|\*+|†|‡)$", "", text)           # "Rs. 1,299/-", "$19.99*" (footnote marks)
    lead = ""
    if text[:1] in "+-" and len(text) > 1 and not text[1].isdigit():       # "-$5.00": the sign comes before the symbol
        lead, text = text[0], text[1:].lstrip()
    match = _CURRENCY.match(text)
    if not match or not match.group("num").strip():
        return None
    currency = (match.group("pre") or match.group("post") or "").strip()
    number = lead + match.group("num").strip()
    if re.search(r"\d\s+\d", number):                       # "92 300 1234567" is a phone number, not a quantity
        return None
    if number.endswith("-") and not number.startswith("-"):
        negative, number = True, number[:-1]
    if not _NUMBER.match(number):
        return None
    sign = -1 if number.startswith("-") else 1
    number = number.lstrip("+-")
    if re.match(r"^0\d", number) or len(re.sub(r"\D", "", number)) >= 13:      # 00123, long barcodes
        return None
    if "," in number and "." in number:
        decimal = "," if number.rfind(",") > number.rfind(".") else "."
    elif "," in number:
        tail = number.rsplit(",", 1)[1]
        decimal = "," if (number.count(",") == 1 and len(tail) != 3) else ""
    elif "." in number:
        tail = number.rsplit(".", 1)[1]
        decimal = "." if number.count(".") == 1 else ""
        if decimal and len(tail) == 3 and re.match(r"^\d{1,3}\.\d{3}$", number) and currency:
            decimal = ""                                    # "€1.249" is a thousand, not 1.249
    else:
        decimal = ""
    if decimal:
        whole, _, fraction = number.rpartition(decimal)
        normal = re.sub(r"[.,]", "", whole) + "." + fraction
    else:
        normal = re.sub(r"[.,]", "", number)
    try:
        value = Decimal(normal) * sign
    except InvalidOperation:
        return None
    return (-value if negative else value), currency


def _places(value: Decimal) -> int:
    exponent = value.as_tuple().exponent
    return max(0, -exponent) if isinstance(exponent, int) else 0


def format_number(value: Decimal, places: int) -> str:
    return f"{value:.{places}f}"


# ----------------------------------------------------------------------- dates
def _slash_order(values: list[str]) -> str | None:
    """'dmy' / 'mdy' when the column proves it (a part above 12); None when ambiguous."""
    first_big = second_big = False
    for v in values:
        m = re.match(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})$", v)
        if m:
            first_big |= int(m.group(1)) > 12
            second_big |= int(m.group(2)) > 12
    if first_big and not second_big:
        return "dmy"
    if second_big and not first_big:
        return "mdy"
    return None


def parse_date(text: str, slash_order: str | None = None) -> tuple[datetime, bool] | None:
    """(datetime, has_time) or None."""
    text = text.strip()
    if not text or len(text) > 40 or not re.search(r"\d", text):
        return None
    if re.match(r"^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2})?(\.\d+)?(Z|[+-]\d{2}:?\d{2})?)?$", text):
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed.replace(tzinfo=None), len(text) > 10
    m = re.match(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})$", text)
    if m and slash_order:
        a, b, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        day, month = (a, b) if slash_order == "dmy" else (b, a)
        try:
            return datetime(year, month, day), False
        except ValueError:
            return None
    if re.search(_MONTHS, text, re.I):
        for fmt in _DATE_FORMATS:
            try:
                return datetime.strptime(text.replace("Sept", "Sep"), fmt), False
            except ValueError:
                continue
    return None


# ---------------------------------------------------------------------- report
class Report:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def add(self, text: str) -> None:
        self.lines.append(text)


# --------------------------------------------------------------------- cleaning
def clean_dataset(dataset: Dataset, *, dedupe: bool = True) -> tuple[Dataset, list[str]]:
    """Return (cleaned copy, what-was-done lines).  The input is not changed."""
    if dataset.kind == "pages":
        return dataset, []
    done: list[str] = []
    headers = [clean_text(h) or f"Column {i}" for i, h in enumerate(dataset.headers, 1)]
    rows = [[clean_text(c) for c in row] + [""] * (len(headers) - len(row)) for row in dataset.rows]
    rows = [r[:len(headers)] for r in rows]
    blanks = 0
    for row in rows:
        for i, cell in enumerate(row):
            if cell.casefold() in PLACEHOLDERS:
                row[i] = ""
                blanks += 1
    if blanks:
        done.append(f"{blanks} placeholder(s) like N/A or '-' emptied")
    before = len(rows)
    rows = [r for r in rows if any(r)]
    if len(rows) < before:
        done.append(f"{before - len(rows)} empty row(s) removed")

    # drop columns that are empty everywhere
    keep = [i for i in range(len(headers)) if any(r[i] for r in rows)] or list(range(len(headers)))
    if len(keep) < len(headers):
        done.append(f"{len(headers) - len(keep)} empty column(s) removed")
        headers = [headers[i] for i in keep]
        rows = [[r[i] for i in keep] for r in rows]

    types = ["text"] * len(headers)
    helpers: list[tuple[str, list[str]]] = []          # extra "currency" columns, added at the end
    for index, header in enumerate(list(headers)):
        values = [r[index] for r in rows]
        filled = [v for v in values if v]
        if len(filled) < 2:
            continue
        if not _ID_HEADER.search(header):
            parsed = [parse_number(v) for v in filled]
            if sum(p is not None for p in parsed) >= 0.8 * len(filled):
                numbers = [p for p in parsed if p]
                places = max(_places(n[0]) for n in numbers)
                symbols = [n[1] for n in numbers if n[1]]
                currency_cells = []
                for r in rows:
                    p = parse_number(r[index]) if r[index] else None
                    currency_cells.append(p[1] if p else "")
                    if p:
                        r[index] = format_number(p[0], places)
                types[index] = f"number:{places}"
                if len(symbols) >= 0.3 * len(filled):
                    helpers.append((f"{header} currency", currency_cells))
                    done.append(f"'{header}' became numbers (currency kept in '{header} currency')")
                else:
                    done.append(f"'{header}' became numbers")
                continue
        order = _slash_order(filled)
        dates = [parse_date(v, order) for v in filled]
        if sum(d is not None for d in dates) >= 0.8 * len(filled):
            has_time = any(d[1] for d in dates if d)
            for r in rows:
                d = parse_date(r[index], order) if r[index] else None
                if d:
                    r[index] = d[0].strftime("%Y-%m-%d %H:%M" if has_time else "%Y-%m-%d")
            types[index] = "datetime" if has_time else "date"
            done.append(f"'{header}' became {'date-times' if has_time else 'dates'} (YYYY-MM-DD)")
    for name, cells in helpers:
        base, n = name, 2
        while name.casefold() in {h.casefold() for h in headers}:      # never create a second "Price currency"
            name, n = f"{base} ({n})", n + 1
        headers.append(name)
        types.append("text")
        for r, cell in zip(rows, cells):
            r.append(cell)

    if dedupe and rows:
        rows, merged, key = _merge_repeats(headers, rows)
        if merged:
            done.append(f"{merged} repeated row(s) merged (same {key})")
    cleaned = Dataset(dataset.name, dataset.kind, headers, rows[:], dataset.source)
    cleaned.types = types
    cleaned.confidence = dataset.confidence
    score_dataset(cleaned)
    return cleaned, done


def _pick_key_column(headers: list[str], rows: list[list[str]]) -> int | None:
    lowered = [h.casefold() for h in headers]
    for candidates in (_LINK_KEYS, _TITLE_KEYS):
        for wanted in candidates:
            if wanted in lowered:
                index = lowered.index(wanted)
                if sum(1 for r in rows if r[index]) >= 0.8 * len(rows):
                    return index
    return None


def _merge_repeats(headers: list[str], rows: list[list[str]]) -> tuple[list[list[str]], int, str]:
    """Drop exact repeats; merge rows with the same key that do not contradict each other."""
    content = [i for i, h in enumerate(headers) if h.casefold() not in _SOURCE_COLUMNS]
    seen: set[tuple] = set()
    unique: list[list[str]] = []
    for r in rows:
        marker = tuple(r[i].casefold() for i in content)
        if marker in seen:
            continue
        seen.add(marker)
        unique.append(r)
    removed = len(rows) - len(unique)
    key = _pick_key_column(headers, unique)
    if key is None:
        return unique, removed, "values"
    groups: dict[str, list[list[str]]] = {}
    order: list[str] = []
    result: list[list[str] | None] = []
    for r in unique:
        k = r[key].casefold()
        if not k:
            result.append(r)
            continue
        group = groups.setdefault(k, [])
        for existing in group:
            if all(not a or not b or a.casefold() == b.casefold() for i, (a, b) in enumerate(zip(existing, r)) if i in content):
                for i in content:
                    if not existing[i] and r[i]:
                        existing[i] = r[i]
                removed += 1
                break
        else:
            group.append(r)
            result.append(r)
    return [r for r in result if r is not None], removed, headers[key]


def clean_site(site: SiteData, *, dedupe: bool = True) -> list[str]:
    """Clean every table of ``site`` in place; returns the report lines (also added to its notes)."""
    lines: list[str] = []
    cleaned_tables = []
    for dataset in site.datasets:
        cleaned, done = clean_dataset(dataset, dedupe=dedupe)
        cleaned_tables.append(cleaned)
        if done:
            lines.append(f"Cleaned '{dataset.name}': " + "; ".join(done) + ".")
    site.datasets = cleaned_tables
    site.notes.extend(lines)
    return lines


def typed_value(cell: str, kind: str):
    """The cell as a real number / date for JSON and Excel; the text when it cannot be converted."""
    if not cell:
        return None if kind != "text" else cell
    if kind.startswith("number"):
        try:
            value = Decimal(cell)
        except InvalidOperation:
            return cell
        return int(value) if value == value.to_integral_value() and "." not in cell else float(value)
    if kind in {"date", "datetime"}:
        try:
            parsed = datetime.strptime(cell, "%Y-%m-%d %H:%M" if kind == "datetime" else "%Y-%m-%d")
        except ValueError:
            return cell
        return parsed if kind == "datetime" else parsed.date()
    return cell
