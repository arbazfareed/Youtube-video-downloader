"""Turn crawl failures and weak extraction signals into an honest, actionable report."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from site_scraper import Dataset, SiteData


MAX_DIAGNOSTIC_ROWS = 5_000


def dataset(site: "SiteData", domain_health: dict | list[dict] | None = None) -> "Dataset":
    from site_scraper import Dataset
    from site_soft404 import LABELS as SOFT_FAILURE_LABELS

    headers = ["Check", "Severity", "Page", "Finding", "Suggested next step"]
    rows: list[list[str]] = []
    empty_pages = [page for page in site.pages if not page.text.strip() and not page.datasets]
    soft_failures = [page for page in site.pages if page.soft_failure]
    weak_tables = [
        table for page in site.pages for table in page.datasets
        if 0 <= table.confidence < 0.35
    ]
    rows.append([
        "Crawl summary",
        "Review" if site.failures or empty_pages or soft_failures or weak_tables else "Info",
        site.start_url,
        f"{len(site.pages)} page(s) read; {len(site.failures)} fetch failure(s); "
        f"{len(empty_pages)} page(s) with no readable data; {len(weak_tables)} low-confidence table(s).",
        "Review the findings below; page and time limits may mean other site pages were not read.",
    ])
    health_entries = [domain_health] if isinstance(domain_health, dict) else domain_health or []
    for health in health_entries:
        requests = int(health.get("requests", 0))
        success_rate = float(health.get("success_rate", 0.0))
        average_latency = float(health.get("average_latency_ms", 0.0))
        blocks = int(health.get("blocks", 0))
        block_rate = float(health.get("block_rate", 0.0))
        rows.append([
            "Domain health",
            "Warning" if blocks else "Info",
            str(health.get("domain", "")),
            (
                f"{requests} request attempt(s); {health.get('successes', 0)} succeeded; "
                f"{success_rate:.0%} success rate; {average_latency:.0f} ms average response-header latency; "
                f"{health.get('retries', 0)} retry attempt(s); "
                f"{blocks} restricted/throttled response(s) ({block_rate:.0%})."
            ),
            (
                "Honor the site's cooldown and access policy; narrow the crawl or use an approved public feed."
                if blocks else "Use this per-crawl scorecard to spot slow or unreliable domains."
            ),
        ])

    suggestions = {
        "robots": "Choose a URL permitted by robots.txt or ask the site owner for an approved export.",
        "http": "Check the address and try again later; the server did not return a usable page.",
        "network": "Check your connection and the site's availability, then retry.",
        "blocked": "Use an official public endpoint or ask the site owner; do not bypass the block.",
        "challenge": "The site presented an automated-access challenge; use an approved data source.",
        "size_limit": "Choose a smaller page or a narrower crawl scope.",
    }
    for failure in site.failures:
        reason = str(failure.get("reason", "failed"))
        message = str(failure.get("message", "The page could not be read."))
        rows.append([
            "Page fetch", "Warning", str(failure.get("url", "")),
            f"{reason}: {message}"[:500],
            suggestions.get(reason, "Check the address and the site's access requirements; retry if appropriate."),
        ])
        if len(rows) >= MAX_DIAGNOSTIC_ROWS:
            break

    for page in site.pages:
        address = page.final_url or page.url
        if page.soft_failure:
            label = SOFT_FAILURE_LABELS.get(page.soft_failure, page.soft_failure)
            rows.append([
                "Page response", "Warning", address, f"The page was read but looks like {label}.",
                "Check whether the site returned the intended public page or a block/challenge screen.",
            ])
        if not page.text.strip() and not page.datasets:
            notes = " ".join(page.notes)
            if "JavaScript" in notes or "javascript" in notes.casefold():
                next_step = "Enable JavaScript mode and rerun; use a site profile to wait for content if needed."
            else:
                next_step = "Check that the URL is the intended page; if it has known fields, try custom extraction rules."
            rows.append([
                "Readable content", "Warning", address,
                "No readable text or structured data was extracted.",
                next_step,
            ])
        for table in page.datasets:
            if table.confidence >= 0 and table.confidence < 0.35:
                rows.append([
                    "Table quality", "Review", address,
                    f"'{table.name}' has low extraction confidence ({round(table.confidence * 100)}%): "
                    f"{table.reason or 'some rows or fields may be incomplete.'}"[:500],
                    "Preview the rows; adjust the site profile's custom selectors if the table is wrong.",
                ])
        if page.text.strip() and not page.datasets:
            rows.append([
                "Structured data", "Info", address,
                "Readable text was found, but no table or item records were detected.",
                "If you expected fields or repeated items, define and test custom selectors in a site profile.",
            ])
        if len(rows) >= MAX_DIAGNOSTIC_ROWS:
            break

    for note in site.notes:
        if note.startswith("Selector/schema drift:"):
            rows.append([
                "Extraction schema drift", "Warning", site.start_url, note[:500],
                "Review the page layout and update or test the field's selector candidates.",
            ])
        elif note.startswith("Fallback selector used:"):
            rows.append([
                "Selector fallback", "Info", site.start_url, note[:500],
                "The primary selector did not provide a value; verify the fallback still targets the intended field.",
            ])
        elif note.startswith("Stopped after"):
            rows.append([
                "Crawl limit", "Info", site.start_url, note[:500],
                "Increase the page limit or resume the crawl to read more pages.",
            ])
        elif note.startswith("Wait selector"):
            rows.append([
                "JavaScript selector", "Warning", site.start_url, note[:500],
                "Check the CSS selector in the browser's Inspect panel; available page content was still kept.",
            ])
        elif note.startswith("No enabled, non-form button"):
            rows.append([
                "Load-more action", "Info", site.start_url, note[:500],
                "Choose a visible native Load more button outside any form; no other control was clicked.",
            ])
        elif note.startswith("Clicked the selected load-more button"):
            rows.append([
                "Load-more action", "Info", site.start_url, note[:500],
                "Review the resulting rows to confirm the button exposed the expected content.",
            ])
        if len(rows) >= MAX_DIAGNOSTIC_ROWS:
            break
    if not rows:
        rows.append(["Crawl summary", "Info", site.start_url, "No diagnostic findings.", ""])
    return Dataset("Crawl diagnostics", "diagnostics", headers, rows[:MAX_DIAGNOSTIC_ROWS], site.start_url)
