"""Price and availability monitoring for scheduled public-page extracts."""
from __future__ import annotations

import html
import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

DB_NAME = ".market-watch.sqlite3"
MAX_HISTORY_PER_SCHEDULE = 10_000
_CURRENCY = re.compile(r"^[A-Z]{3}$")
_IN_STOCK = ("in stock", "available", "ready to ship", "ships now")
_OUT_OF_STOCK = ("out of stock", "not in stock", "not available", "unavailable", "sold out", "coming soon")


class MarketWatchError(ValueError):
    """A market watch configuration or extracted product row is invalid."""


@dataclass(frozen=True)
class MarketWatchRun:
    products_seen: int
    events: tuple[dict[str, str], ...]
    alerts: tuple[dict[str, str], ...]

    @property
    def summary(self) -> str:
        price_changes = sum(event["kind"] == "price" for event in self.events)
        availability_changes = sum(event["kind"] == "availability" for event in self.events)
        if not price_changes and not availability_changes:
            if self.alerts:
                return f"Market Watch: {self.products_seen} product(s) checked; {len(self.alerts)} alert(s)."
            return f"Market Watch: {self.products_seen} product(s) checked; no price or availability changes."
        summary = (
            f"Market Watch: {price_changes} price change(s), "
            f"{availability_changes} availability change(s) across "
            f"{self.products_seen} product(s)."
        )
        if self.alerts:
            summary += f" {len(self.alerts)} alert(s)."
        return summary


def parse_price(value: object) -> Decimal | None:
    """Parse common grouped or decimal prices without using locale-sensitive floats."""
    text = unicodedata.normalize("NFKC", str(value or "")).strip()
    negative = text.startswith("(") and text.endswith(")")
    number = re.sub(r"[^0-9,.+-]", "", text)
    if not number or not re.search(r"\d", number):
        return None
    sign = "-" if negative or number.startswith("-") else ""
    number = number.lstrip("+-")
    if "," in number and "." in number:
        decimal_separator = "," if number.rfind(",") > number.rfind(".") else "."
        grouping_separator = "." if decimal_separator == "," else ","
        whole, fraction = number.rsplit(decimal_separator, 1)
        normalized = whole.replace(grouping_separator, "").replace(",", "").replace(".", "")
        number = f"{normalized}.{fraction}"
    elif "," in number:
        whole, fraction = number.rsplit(",", 1)
        if len(fraction) in {1, 2}:
            number = f"{whole.replace(',', '')}.{fraction}"
        else:
            number = number.replace(",", "")
    elif number.count(".") > 1:
        whole, fraction = number.rsplit(".", 1)
        number = f"{whole.replace('.', '')}.{fraction}" if len(fraction) in {1, 2} else number.replace(".", "")
    try:
        result = Decimal(sign + number)
    except InvalidOperation:
        return None
    return result if result.is_finite() and result >= 0 else None


def classify_availability(value: object) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    text = " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())
    if not text:
        return "unknown"
    if text in {"0", "no", "false"} or any(term in text for term in _OUT_OF_STOCK):
        return "out of stock"
    if text in {"1", "yes", "true"} or any(term in text for term in _IN_STOCK):
        return "in stock"
    return "unknown"


def validate_config(config: dict, snapshot: dict) -> dict[str, str]:
    if not isinstance(config, dict):
        raise MarketWatchError("Market Watch settings are invalid.")
    table_name = str(config.get("table", "")).strip()
    product_field = str(config.get("product_field", "")).strip()
    price_field = str(config.get("price_field", "")).strip()
    availability_field = str(config.get("availability_field", "")).strip()
    currency = str(config.get("currency", "")).strip().upper()
    target_text = str(config.get("target_price", "")).strip()
    if not table_name or not product_field or not price_field:
        raise MarketWatchError("Choose a product table, product identifier, and price field.")
    if not _CURRENCY.fullmatch(currency):
        raise MarketWatchError("Enter a three-letter currency code, such as USD or EUR.")
    if target_text and parse_price(target_text) is None:
        raise MarketWatchError("The target price must be a non-negative number.")
    tables = snapshot.get("tables", []) if isinstance(snapshot, dict) else []
    table = next(
        (item for item in tables if isinstance(item, dict) and item.get("name") == table_name),
        None,
    )
    if table is None:
        raise MarketWatchError("The selected product table is no longer in the latest snapshot.")
    columns = table.get("columns", [])
    if product_field not in columns or price_field not in columns:
        raise MarketWatchError("The selected product or price field is missing from the latest snapshot.")
    if availability_field and availability_field not in columns:
        raise MarketWatchError("The selected availability field is missing from the latest snapshot.")
    return {
        "table": table_name,
        "product_field": product_field,
        "price_field": price_field,
        "availability_field": availability_field,
        "currency": currency,
        "target_price": target_text,
    }


def _observations(snapshot: dict, config: dict[str, str]) -> list[dict[str, str]]:
    table = next(
        item for item in snapshot.get("tables", [])
        if isinstance(item, dict) and item.get("name") == config["table"]
    )
    products: dict[str, dict[str, str]] = {}
    duplicates: set[str] = set()
    for row in table.get("rows", []):
        if not isinstance(row, dict):
            continue
        name = " ".join(str(row.get(config["product_field"], "") or "").split())
        price = parse_price(row.get(config["price_field"]))
        if not name or price is None:
            continue
        key = unicodedata.normalize("NFKC", name).casefold()
        if key in products:
            duplicates.add(name)
            continue
        availability_field = config.get("availability_field", "")
        products[key] = {
            "key": key,
            "name": name,
            "price": str(price),
            "currency": config["currency"],
            "availability": classify_availability(row.get(availability_field)) if availability_field else "unknown",
        }
    if duplicates:
        examples = ", ".join(sorted(duplicates)[:3])
        raise MarketWatchError(
            f"The product identifier field is not unique (for example: {examples}). "
            "Choose a SKU or another unique field."
        )
    return list(products.values())


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path), timeout=20)
    try:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS observations ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, schedule_id TEXT NOT NULL, "
            "product_key TEXT NOT NULL, name TEXT NOT NULL, currency TEXT NOT NULL, "
            "price TEXT NOT NULL, availability TEXT NOT NULL, observed_at TEXT NOT NULL)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS observations_schedule_product "
            "ON observations(schedule_id, product_key, id)"
        )
        connection.commit()
        return connection
    except sqlite3.Error:
        connection.close()
        raise


def record_snapshot(
    database: Path,
    schedule_id: str,
    config: dict[str, str],
    snapshot: dict,
    *,
    observed_at: str | None = None,
) -> MarketWatchRun:
    """Save product observations and return price/availability transitions."""
    observations = _observations(snapshot, config)
    if not observations:
        raise MarketWatchError("The selected table has no rows with both a product identifier and valid price.")
    target = parse_price(config.get("target_price", ""))
    when = observed_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    connection = _connect(Path(database))
    events: list[dict[str, str]] = []
    alerts: list[dict[str, str]] = []
    try:
        with connection:
            for item in observations:
                previous = connection.execute(
                    "SELECT price, currency, availability FROM observations "
                    "WHERE schedule_id=? AND product_key=? ORDER BY id DESC LIMIT 1",
                    (schedule_id, item["key"]),
                ).fetchone()
                old_price = Decimal(previous[0]) if previous else None
                new_price = Decimal(item["price"])
                if previous and previous[1] != item["currency"]:
                    raise MarketWatchError("Currency changed for a monitored product; review the watch configuration.")
                if old_price is not None and old_price != new_price:
                    direction = "decreased" if new_price < old_price else "increased"
                    event = {
                        "kind": "price",
                        "name": item["name"],
                        "previous": str(old_price),
                        "current": str(new_price),
                        "currency": item["currency"],
                        "detail": f"Price {direction} from {old_price} to {new_price} {item['currency']}.",
                    }
                    events.append(event)
                crossed_target = target is not None and new_price <= target and (
                    old_price is None or old_price > target
                )
                if crossed_target:
                    alerts.append({
                        "name": item["name"],
                        "detail": f"{item['name']} is now {new_price} {item['currency']} (target {target}).",
                    })
                old_availability = previous[2] if previous else "unknown"
                new_availability = item["availability"]
                if (
                    previous
                    and old_availability != "unknown"
                    and new_availability != "unknown"
                    and old_availability != new_availability
                ):
                    events.append({
                        "kind": "availability",
                        "name": item["name"],
                        "previous": old_availability,
                        "current": new_availability,
                        "currency": item["currency"],
                        "detail": f"Availability changed from {old_availability} to {new_availability}.",
                    })
                    if old_availability == "out of stock" and new_availability == "in stock":
                        alerts.append({
                            "name": item["name"],
                            "detail": f"{item['name']} is back in stock.",
                        })
                connection.execute(
                    "INSERT INTO observations(schedule_id, product_key, name, currency, price, availability, observed_at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (
                        schedule_id, item["key"], item["name"], item["currency"],
                        item["price"], item["availability"], when,
                    ),
                )
            connection.execute(
                "DELETE FROM observations WHERE schedule_id=? AND id NOT IN "
                "(SELECT id FROM observations WHERE schedule_id=? ORDER BY id DESC LIMIT ?)",
                (schedule_id, schedule_id, MAX_HISTORY_PER_SCHEDULE),
            )
    finally:
        connection.close()
    return MarketWatchRun(len(observations), tuple(events), tuple(alerts))


def send_alerts(history, schedule_url: str, result: MarketWatchRun) -> list[str]:
    if not result.alerts:
        return []
    from automation_alerts import send_alert

    message = "\n".join(alert["detail"] for alert in result.alerts[:30])
    if len(result.alerts) > 30:
        message += f"\n…and {len(result.alerts) - 30} more alert(s)."
    sent, failures = send_alert(
        history,
        "Smart Downloader Market Watch alert",
        f"Schedule: {schedule_url}\n\n{message}",
    )
    return [*sent, *(f"Delivery failed: {failure}" for failure in failures)]


def _sparkline(values: list[Decimal]) -> str:
    if len(values) < 2:
        return '<span class="muted">Not enough history</span>'
    low, high = min(values), max(values)
    spread = high - low or Decimal(1)
    points = []
    for index, value in enumerate(values):
        x = index * 200 / (len(values) - 1)
        y = 36 - float((value - low) / spread) * 32
        points.append(f"{x:.1f},{y:.1f}")
    return (
        '<svg class="spark" viewBox="0 0 200 40" role="img" aria-label="Recent price trend">'
        f'<polyline points="{html.escape(" ".join(points), quote=True)}" '
        'fill="none" stroke="#1769aa" stroke-width="2"/></svg>'
    )


def write_dashboard(database: Path, schedule_id: str, destination: Path) -> Path:
    """Write a self-contained product and price-history dashboard."""
    rows = []
    if Path(database).is_file():
        connection = _connect(Path(database))
        try:
            latest = connection.execute(
                "SELECT product_key, MAX(id) FROM observations WHERE schedule_id=? GROUP BY product_key",
                (schedule_id,),
            ).fetchall()
            for key, row_id in latest:
                record = connection.execute(
                    "SELECT name, currency, price, availability, observed_at FROM observations WHERE id=?",
                    (row_id,),
                ).fetchone()
                history = connection.execute(
                    "SELECT price FROM observations WHERE schedule_id=? AND product_key=? "
                    "ORDER BY id DESC LIMIT 30",
                    (schedule_id, key),
                ).fetchall()
                rows.append((record, [Decimal(item[0]) for item in reversed(history)]))
        finally:
            connection.close()
    rows.sort(key=lambda item: str(item[0][0]).casefold())
    body = "".join(
        "<tr>"
        f"<td>{html.escape(record[0])}</td>"
        f"<td>{html.escape(record[2])} {html.escape(record[1])}</td>"
        f"<td>{html.escape(record[3])}</td>"
        f"<td>{html.escape(record[4])}</td>"
        f"<td>{_sparkline(history)}</td>"
        "</tr>"
        for record, history in rows
    )
    if not body:
        body = '<tr><td colspan="5">No product observations yet.</td></tr>'
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Market Watch</title><style>
body{{font:15px system-ui,sans-serif;max-width:1100px;margin:2rem auto;padding:0 1rem;color:#17212b}}
table{{border-collapse:collapse;width:100%}}th,td{{border-bottom:1px solid #ccd3da;padding:.65rem;text-align:left}}
th{{background:#f2f5f7}}.spark{{width:200px;height:40px}}.muted{{color:#65727d}}
</style></head><body><h1>Market Watch</h1>
<p class="muted">Local history only. Prices are kept in the configured currency; no currency conversion is applied.</p>
<table><thead><tr><th>Product</th><th>Price</th><th>Availability</th><th>Last checked (UTC)</th><th>Recent price trend</th></tr></thead>
<tbody>{body}</tbody></table></body></html>"""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(page, encoding="utf-8")
    return destination
