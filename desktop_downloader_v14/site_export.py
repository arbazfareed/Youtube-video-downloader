"""Write scraped website data as Excel, CSV, JSON, Word and Markdown files."""
from __future__ import annotations

import csv
import json
import re
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from site_scraper import Dataset, SiteData, field_quality

FORMATS = ("xlsx", "csv", "json", "md", "docx", "sqlite")
FORMAT_LABELS = {
    "xlsx": "Excel workbook (.xlsx)",
    "csv": "CSV files (one per table)",
    "json": "JSON (everything, structured)",
    "md": "Markdown report (.md)",
    "docx": "Word document (.docx)",
    "sqlite": "SQLite database (.sqlite)",
}
_ILLEGAL_XLSX = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_MD_ROW_LIMIT = 200
_DOCX_ROW_LIMIT = 200


_PLAIN_NUMBER = re.compile(r"[+-]?\s?\d[\d,]*(?:\.\d+)?(?:[eE][+-]?\d+)?\s?%?"
                           r"|\+?\d[\d ()./-]{4,}\d")                  # phone-like: digits, spaces, dashes, brackets


def safe_cell(value) -> str:
    """Stop spreadsheet programs treating scraped text as a formula.

    Anything starting with = @ + - tab or CR is defused with a leading apostrophe, except text that is
    plainly just a number ("-12.5", "+3%"): "-2+3+cmd|..." starts with a digit after the sign but is an attack."""
    text = "" if value is None else str(value)
    if not text:
        return text
    if text[0] in "=@\t\r":
        return "'" + text
    if text[0] in "+-" and len(text) > 1 and not _PLAIN_NUMBER.fullmatch(text):
        return "'" + text
    return text


def slug(text: str, fallback: str = "site", limit: int = 40) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()[:limit].strip("-")
    return cleaned or fallback


def output_folder(base: Path, site: SiteData, now: datetime | None = None) -> Path:
    now = now or datetime.now()
    host = (urlsplit(site.start_url).hostname or "site").removeprefix("www.")
    name = f"{slug(host, 'site')}-{now:%Y%m%d-%H%M}"
    folder = Path(base) / name
    counter = 2
    while folder.exists():
        folder = Path(base) / f"{name}-{counter}"
        counter += 1
    return folder


def _sheet_name(raw: str, used: set[str]) -> str:
    name = re.sub(r"[\[\]\*\?/\\:]", " ", raw).strip() or "Sheet"
    name = name[:31]
    candidate, n = name, 2
    while candidate.casefold() in used:
        suffix = f" {n}"
        candidate = name[: 31 - len(suffix)] + suffix
        n += 1
    used.add(candidate.casefold())
    return candidate


def _all_tables(site: SiteData) -> list[Dataset]:
    """Every collected value as a consistent table for Excel and CSV exports."""
    tables = list(site.datasets)
    if site.pages:
        if not any(table.kind == "pages" for table in tables):
            tables.append(Dataset("Pages", "pages", ["URL", "HTTP status", "Title", "Description", "Language"], [
                [p.final_url or p.url, str(p.status), p.title, p.description, p.language] for p in site.pages]))
        details = [
            [p.final_url or p.url, key, value]
            for p in site.pages
            for key, value in p.meta.items()
        ]
        tables.append(Dataset("Page details", "details", ["Page", "Field", "Value"], details))
        headings = [
            [p.final_url or p.url, str(index), str(level), text]
            for p in site.pages
            for index, (level, text) in enumerate(p.headings, start=1)
        ]
        tables.append(Dataset("Headings", "headings", ["Page", "Position", "Level", "Heading"], headings))
        text_blocks = [
            [p.final_url or p.url, str(index), block]
            for p in site.pages
            for index, block in enumerate(p.text.split("\n\n"), start=1)
            if block.strip()
        ]
        tables.append(Dataset("Text blocks", "text", ["Page", "Block", "Text"], text_blocks))

    links = [(p.final_url or p.url, link) for p in site.pages for link in p.links]
    if links:
        tables.append(Dataset("Links", "links", ["Text", "URL", "Type", "Category", "Platform", "Found on"], [
            [l.get("text", ""), l.get("url", ""), l.get("type", ""),
             l.get("category", "web page"), l.get("platform", ""), src]
            for src, l in links][:50_000]))
    images = [(p.final_url or p.url, img) for p in site.pages for img in p.images]
    if images:
        tables.append(Dataset("Images", "images", [
            "URL", "Description (alt)", "Caption", "Width", "Height", "Discovery source", "Found on",
        ], [
            [i.get("url", ""), i.get("alt", ""), i.get("caption", ""),
             i.get("width", ""), i.get("height", ""), i.get("source", ""), src]
            for src, i in images][:20_000]))
    contacts = [
        (detail, p.final_url or p.url)
        for p in site.pages for detail in p.contact_details
    ]
    if contacts:
        tables.append(Dataset("Contacts", "contacts", [
            "Kind", "Value", "Normalized", "Evidence source", "Confidence", "Context", "Found on",
        ], [
            [str(detail.get("kind", "")), str(detail.get("value", "")),
             str(detail.get("normalized", "")), str(detail.get("source", "")),
             str(detail.get("confidence", "")), str(detail.get("context", "")), source]
            for detail, source in contacts
        ]))
    else:
        legacy_contacts = [
            (kind, value, p.final_url or p.url)
            for p in site.pages for kind, values in p.contacts.items() for value in values
        ]
        if legacy_contacts:
            tables.append(Dataset("Contacts", "contacts", ["Kind", "Value", "Found on"], legacy_contacts))
    entities = [(entity, p.final_url or p.url) for p in site.pages for entity in p.entities]
    if entities:
        tables.append(Dataset("People and organizations", "entities", [
            "Type", "Name", "Role", "Organization", "Address", "Email", "Phone",
            "URL", "Social profiles", "Evidence source", "Confidence", "Found on",
        ], [
            [str(entity.get("type", "")), str(entity.get("name", "")),
             str(entity.get("role", "")), str(entity.get("organization", "")),
             str(entity.get("address", "")), str(entity.get("email", "")),
             str(entity.get("phone", "")), str(entity.get("url", "")),
             str(entity.get("profiles", "")), str(entity.get("source", "")),
             str(entity.get("confidence", "")), source]
            for entity, source in entities
        ]))
    return tables


def _field_quality_rows(site: SiteData) -> list[list[str]]:
    """One row per column of every rated table: how much of it is actually filled in.

    A table's overall confidence score can look fine while one column you actually need is
    empty in almost every row; this breaks that down field by field so the gap is visible
    without opening every row."""
    rows: list[list[str]] = []
    for table in site.datasets:
        if table.confidence < 0 or not table.headers:
            continue
        for field in field_quality(table):
            rows.append([
                table.name, field["column"], str(field["filled"]), str(field["missing"]),
                f"{field['missing_percent']}%",
            ])
    return rows


def _summary_rows(site: SiteData) -> list[list[str]]:
    first = site.pages[0] if site.pages else None
    rows = [
        ["Address", site.start_url],
        ["Read on", site.fetched_at],
        ["Pages read", str(len(site.pages))],
        ["Contents", site.summary()],
    ]
    if first:
        rows += [["Title", first.title], ["Description", first.description], ["Language", first.language]]
        for key in ("og:site_name", "og:type", "author", "article:published_time", "canonical"):
            if first.meta.get(key):
                rows.append([key, first.meta[key]])
    for table in site.datasets:
        if table.confidence >= 0:
            rows.append([f"Table: {table.name}", f"Confidence {round(table.confidence * 100)}% ({table.reason})"])
    rows += [["Note", n] for n in site.notes]
    return rows


# -------------------------------------------------------------------- writers
def write_xlsx(site: SiteData, path: Path) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    used: set[str] = set()
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="2F5597")

    def fill(sheet, headers: list[str], rows: list[list[str]], types: list[str] | None = None) -> None:
        import site_clean
        types = types or []
        sheet.append([safe_cell(_ILLEGAL_XLSX.sub("", h)) for h in headers])
        for row in rows:
            out = []
            for i, c in enumerate(row):
                kind = types[i] if i < len(types) else "text"
                typed = site_clean.typed_value(c, kind) if kind != "text" and c else None
                out.append(typed if typed is not None and not isinstance(typed, str) else _ILLEGAL_XLSX.sub("", safe_cell(c))[:32000])
            sheet.append(out)
        for i, kind in enumerate(types):                     # real numbers / dates look right in Excel
            fmt = ("0." + "0" * int(kind.split(":")[1]) if int(kind.split(":")[1]) else "0") if kind.startswith("number") else (
                "yyyy-mm-dd hh:mm" if kind == "datetime" else "yyyy-mm-dd" if kind == "date" else "")
            if fmt:
                for cells in sheet.iter_rows(min_row=2, min_col=i + 1, max_col=i + 1):
                    cells[0].number_format = fmt
        for cell in sheet[1]:
            cell.font, cell.fill = header_font, header_fill
            cell.alignment = Alignment(vertical="center", wrap_text=True)
        sheet.freeze_panes = "A2"
        if rows and headers:
            sheet.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(rows) + 1}"
        for index in range(1, len(headers) + 1):
            width = max([len(str(headers[index - 1]))] + [len(str(r[index - 1])) for r in rows[:300] if index - 1 < len(r)])
            sheet.column_dimensions[get_column_letter(index)].width = max(8, min(60, width + 2))

    summary = workbook.active
    summary.title = _sheet_name("Summary", used)
    summary_rows = _summary_rows(site)
    cut = sum(1 for t in _all_tables(site) for row in t.rows for c in row if len(str(c)) > 32000)
    if cut:
        summary_rows.append(["Note", f"{cut} cell(s) were longer than Excel allows and were cut at 32,000 characters here; the JSON file has them in full."])
    fill(summary, ["Item", "Value"], summary_rows)
    summary.freeze_panes = "A2"
    summary.column_dimensions["B"].width = 90
    quality_rows = _field_quality_rows(site)
    if quality_rows:
        quality_sheet = workbook.create_sheet(_sheet_name("Field quality", used))
        fill(quality_sheet, ["Table", "Column", "Filled", "Missing", "Missing %"], quality_rows)
    for table in _all_tables(site):
        fill(workbook.create_sheet(_sheet_name(table.name, used)), table.headers, table.rows, table.types)
    if site.failures:
        failed_sheet = workbook.create_sheet(_sheet_name("Failed pages", used))
        fill(failed_sheet, ["Page", "Why it could not be read"],
             [[f.get("url", ""), f.get("message", "")] for f in site.failures])
        failed_sheet.column_dimensions["A"].width = 70
        failed_sheet.column_dimensions["B"].width = 70
    workbook.save(path)
    return path


def write_csv_files(site: SiteData, folder: Path) -> list[Path]:
    written = []
    names: set[str] = set()
    for index, table in enumerate(_all_tables(site), start=1):
        base = slug(table.name, "table")
        name = f"{index:02d}-{base}.csv"
        names.add(name)
        path = folder / name
        with path.open("w", newline="", encoding="utf-8-sig") as handle:      # BOM: Excel opens it correctly
            writer = csv.writer(handle)
            writer.writerow([safe_cell(h) for h in table.headers])
            for row in table.rows:
                writer.writerow([safe_cell(c) for c in row])
        written.append(path)
    if site.failures:
        path = folder / "failed-pages.csv"
        with path.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.writer(handle)
            writer.writerow(["Page", "Why it could not be read"])
            for failure in site.failures:
                writer.writerow([safe_cell(failure.get("url", "")), safe_cell(failure.get("message", ""))])
        written.append(path)
    return written


def _typed_row(table: Dataset, row: list[str]) -> list:
    if not table.types:
        return row
    import site_clean
    return [site_clean.typed_value(c, table.types[i] if i < len(table.types) else "text") if c else c
            for i, c in enumerate(row)]


def site_to_dict(site: SiteData) -> dict:
    return {
        "address": site.start_url,
        "read_on": site.fetched_at,
        "summary": site.summary(),
        "notes": site.notes,
        "failed_pages": list(site.failures),
        "tables": [
            {"name": t.name, "kind": t.kind, "source": t.source, "columns": t.headers,
             "confidence": t.confidence if t.confidence >= 0 else None, "confidence_reason": t.reason,
             "field_quality": field_quality(t) if t.confidence >= 0 else [],
             "rows": [dict(zip(t.headers, _typed_row(t, row))) for row in t.rows]}
            for t in site.datasets
        ],
        "pages": [
            {
                "url": p.final_url or p.url, "status": p.status, "title": p.title, "description": p.description,
                "language": p.language, "headings": [{"level": lv, "text": tx} for lv, tx in p.headings],
                "meta": p.meta, "contacts": p.contacts, "contact_details": p.contact_details,
                "entities": p.entities, "structured_data": p.structured,
                "text": p.text, "links": p.links, "images": p.images, "notes": p.notes,
            }
            for p in site.pages
        ],
    }


def write_json(site: SiteData, path: Path) -> Path:
    path.write_text(json.dumps(site_to_dict(site), ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _md_cell(value: str) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ").strip()


def write_markdown(site: SiteData, path: Path) -> Path:
    lines: list[str] = []
    first = site.pages[0] if site.pages else None
    lines.append(f"# {first.title if first and first.title else site.start_url}")
    lines.append("")
    lines.append(f"- **Address:** {site.start_url}")
    lines.append(f"- **Read on:** {site.fetched_at}")
    lines.append(f"- **Contents:** {site.summary()}")
    if first and first.description:
        lines.append(f"- **Description:** {first.description}")
    for note in site.notes:
        lines.append(f"- **Note:** {note}")
    if site.failures:
        lines.append("")
        lines.append("## Pages that could not be read")
        lines.append("")
        for failure in site.failures:
            lines.append(f"- {failure.get('url', '')} - {failure.get('message', '')}")
    lines.append("")
    for page in site.pages:
        if len(site.pages) > 1:
            lines += [f"## Page: {page.title or page.final_url}", "", page.final_url or page.url, ""]
        if page.headings:
            lines.append("### Outline" if len(site.pages) > 1 else "## Outline")
            lines.append("")
            for level, text in page.headings[:60]:
                lines.append(f"{'  ' * (level - 1)}- {text}")
            lines.append("")
        if page.text:
            lines.append("### Text" if len(site.pages) > 1 else "## Text")
            lines += ["", page.text, ""]
    tables = [t for t in _all_tables(site) if t.kind not in {"text", "headings"}]
    for table in tables:
        lines += [f"## {table.name}", ""]
        if table.confidence >= 0:
            lines += [f"_Confidence {round(table.confidence * 100)}%: {table.reason}_", ""]
            gaps = [f for f in field_quality(table) if f["missing_percent"] >= 30 and f["rows"]]
            if gaps:
                worst = ", ".join(f"{g['column']} ({g['missing_percent']}% missing)" for g in gaps[:6])
                lines += [f"_Fields with notable gaps: {worst}._", ""]
        lines.append("| " + " | ".join(_md_cell(h) for h in table.headers) + " |")
        lines.append("|" + "|".join(" --- " for _ in table.headers) + "|")
        for row in table.rows[:_MD_ROW_LIMIT]:
            lines.append("| " + " | ".join(_md_cell(c) for c in row) + " |")
        if len(table.rows) > _MD_ROW_LIMIT:
            lines.append("")
            lines.append(f"_{len(table.rows) - _MD_ROW_LIMIT} more rows are in the Excel / CSV / JSON files._")
        lines.append("")
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return path


def write_docx(site: SiteData, path: Path) -> Path:
    from docx import Document

    document = Document()
    first = site.pages[0] if site.pages else None
    title = first.title if first and first.title else site.start_url
    document.add_heading(title, level=0)
    document.add_paragraph(f"Address: {site.start_url}")
    document.add_paragraph(f"Read on: {site.fetched_at}")
    document.add_paragraph(f"Contents: {site.summary()}")
    if first and first.description:
        document.add_paragraph(f"Description: {first.description}")
    for note in site.notes:
        document.add_paragraph(f"Note: {note}")

    if site.failures:
        document.add_heading("Pages that could not be read", level=1)
        for failure in site.failures:
            document.add_paragraph(
                f"{failure.get('url', '')} - {failure.get('message', '')}",
                style="List Bullet",
            )

    for page in site.pages:
        if len(site.pages) > 1:
            document.add_heading(page.title or page.final_url or page.url, level=1)
            document.add_paragraph(page.final_url or page.url)
        if page.headings:
            document.add_heading("Outline", level=2)
            for level, text in page.headings[:60]:
                style_level = min(max(level + 1, 2), 4)
                document.add_paragraph(text, style=f"Heading {style_level}")
        if page.text:
            document.add_heading("Text", level=2)
            document.add_paragraph(page.text)

    for table in _all_tables(site):
        if table.kind in {"text", "headings"}:
            continue
        document.add_heading(table.name, level=1)
        if table.confidence >= 0:
            document.add_paragraph(
                f"Confidence {round(table.confidence * 100)}%: {table.reason}",
            )
        if not table.headers:
            continue
        word_table = document.add_table(rows=1, cols=len(table.headers))
        word_table.style = "Table Grid"
        for index, header in enumerate(table.headers):
            word_table.rows[0].cells[index].text = str(header)
        for row in table.rows[:_DOCX_ROW_LIMIT]:
            cells = word_table.add_row().cells
            for index in range(len(table.headers)):
                cells[index].text = (
                    str(row[index]) if index < len(row) and row[index] is not None else ""
                )
        if len(table.rows) > _DOCX_ROW_LIMIT:
            document.add_paragraph(
                f"{len(table.rows) - _DOCX_ROW_LIMIT} more rows were omitted. "
                "Choose Excel, CSV, JSON, or SQLite to export all rows.",
            )

    document.core_properties.title = title
    document.save(path)
    return path


def export_site(site: SiteData, base_folder: Path, formats: tuple[str, ...] | list[str] = ("xlsx", "json", "md")) -> tuple[Path, list[Path]]:
    """Write the chosen formats into a new folder; returns (folder, files written)."""
    chosen = [f for f in FORMATS if f in set(formats)]
    if not chosen:
        raise ValueError("Choose at least one file format.")
    for _attempt in range(200):                 # several sites can finish in the same second: never reuse a folder
        folder = output_folder(Path(base_folder), site)
        try:
            folder.mkdir(parents=True, exist_ok=False)
            break
        except FileExistsError:
            continue
    else:
        raise OSError("Could not find a free folder name for the results.")
    files: list[Path] = []
    stem = slug((urlsplit(site.start_url).hostname or "site").removeprefix("www."), "site")
    if "xlsx" in chosen:
        files.append(write_xlsx(site, folder / f"{stem}.xlsx"))
    if "csv" in chosen:
        csv_dir = folder / "csv"
        csv_dir.mkdir()
        files.extend(write_csv_files(site, csv_dir))
    if "json" in chosen:
        files.append(write_json(site, folder / f"{stem}.json"))
    if "md" in chosen:
        files.append(write_markdown(site, folder / f"{stem}.md"))
    if "docx" in chosen:
        files.append(write_docx(site, folder / f"{stem}.docx"))
    if "sqlite" in chosen:
        import site_sqlite
        files.append(site_sqlite.write_sqlite(site, folder / f"{stem}.sqlite", _all_tables(site)))
    return folder, files
