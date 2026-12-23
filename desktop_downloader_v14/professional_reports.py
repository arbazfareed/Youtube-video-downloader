"""Branded, templated, combined reports for website automation."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

from history_store import DownloadHistory


REPORT_SETTINGS_KEY = "professional_report_settings"


@dataclass
class ReportBranding:
    company_name: str = "Smart Downloader"
    report_title: str = "Website Data Report"
    subtitle: str = ""
    primary_color: str = "2F5597"
    footer_text: str = ""
    logo_path: str = ""
    hide_product_branding: bool = False


@dataclass
class ReportTemplate:
    id: str = "default"
    name: str = "Standard report"
    include_summary: bool = True
    include_tables: bool = True
    include_notes: bool = True
    include_failures: bool = True
    include_charts: bool = True
    formats: list[str] = field(default_factory=lambda: ["xlsx", "docx", "pdf"])


@dataclass
class ProfessionalReportSettings:
    branding: ReportBranding = field(default_factory=ReportBranding)
    templates: list[ReportTemplate] = field(default_factory=lambda: [
        ReportTemplate(),
        ReportTemplate(
            id="executive",
            name="Executive dashboard",
            include_notes=True,
            include_charts=True,
            formats=["xlsx", "pdf"],
        ),
        ReportTemplate(
            id="customer",
            name="Customer-ready white-label",
            include_summary=True,
            include_tables=True,
            include_notes=False,
            include_failures=False,
            include_charts=True,
            formats=["xlsx", "docx", "pdf"],
        ),
    ])
    selected_template: str = "default"


def load_settings(history: DownloadHistory) -> ProfessionalReportSettings:
    try:
        data = json.loads(history.get_setting(REPORT_SETTINGS_KEY, "{}") or "{}")
        if not isinstance(data, dict):
            return ProfessionalReportSettings()
        branding = ReportBranding(
            **{key: value for key, value in data.get("branding", {}).items()
               if key in ReportBranding.__dataclass_fields__}
        )
        templates: list[ReportTemplate] = []
        for item in data.get("templates", []):
            if isinstance(item, dict):
                templates.append(ReportTemplate(
                    **{key: value for key, value in item.items()
                       if key in ReportTemplate.__dataclass_fields__}
                ))
        return ProfessionalReportSettings(
            branding=branding,
            templates=templates or ProfessionalReportSettings().templates,
            selected_template=str(data.get("selected_template", "default")),
        )
    except (json.JSONDecodeError, TypeError, ValueError):
        return ProfessionalReportSettings()


def save_settings(history: DownloadHistory, settings: ProfessionalReportSettings) -> None:
    history.set_setting(REPORT_SETTINGS_KEY, json.dumps(asdict(settings), ensure_ascii=False))


def selected_template(settings: ProfessionalReportSettings) -> ReportTemplate:
    return next(
        (template for template in settings.templates if template.id == settings.selected_template),
        ReportTemplate(),
    )


def _color(primary_color: str) -> str:
    value = "".join(character for character in primary_color if character.isalnum())
    return value[:6].upper() if len(value) == 6 else "2F5597"


def apply_docx_branding(document, branding: ReportBranding) -> None:
    """Apply branding to an existing python-docx document."""
    for section in document.sections:
        header = section.header
        paragraph = header.paragraphs[0]
        paragraph.text = branding.company_name if not branding.hide_product_branding else ""
        footer = section.footer
        footer.paragraphs[0].text = (
            branding.footer_text
            or f"Confidential - {branding.company_name}"
        )
    for style_name in ("Title", "Heading 1", "Heading 2"):
        try:
            style = document.styles[style_name]
            style.font.color.rgb = __import__("docx").shared.RGBColor.from_string(_color(branding.primary_color))
        except (KeyError, AttributeError):
            pass
    if branding.logo_path:
        logo = Path(branding.logo_path).expanduser()
        if logo.is_file():
            paragraph = document.sections[0].header.paragraphs[0]
            paragraph.add_run().add_picture(str(logo), width=__import__("docx").shared.Inches(1.5))


def write_branded_docx(
    site,
    output: Path,
    settings: ProfessionalReportSettings,
) -> Path:
    from docx import Document

    template = selected_template(settings)
    branding = settings.branding
    document = Document()
    first = site.pages[0] if site.pages else None
    title = first.title if first and first.title else site.start_url
    document.add_heading(
        branding.report_title if branding.report_title else title,
        level=0,
    )
    if branding.subtitle:
        document.add_paragraph(branding.subtitle)
    if template.include_summary:
        document.add_heading("Executive summary", level=1)
        document.add_paragraph(f"Source: {site.start_url}")
        document.add_paragraph(f"Collected: {site.fetched_at}")
        document.add_paragraph(f"Pages analyzed: {len(site.pages)}")
        document.add_paragraph(site.summary())
    if template.include_notes:
        for note in site.notes:
            document.add_paragraph(f"Note: {note}")
    if template.include_failures and site.failures:
        document.add_heading("Pages that could not be read", level=1)
        for failure in site.failures:
            document.add_paragraph(
                f"{failure.get('url', '')} - {failure.get('message', '')}",
                style="List Bullet",
            )
    if template.include_tables:
        from site_export import _all_tables
        for table in _all_tables(site):
            if table.kind in {"text", "headings"}:
                continue
            document.add_heading(table.name, level=1)
            if not table.headers:
                continue
            word_table = document.add_table(rows=1, cols=len(table.headers))
            word_table.style = "Table Grid"
            for index, header in enumerate(table.headers):
                word_table.rows[0].cells[index].text = str(header)
            for row in table.rows[:200]:
                cells = word_table.add_row().cells
                for index, header in enumerate(table.headers):
                    cells[index].text = str(row[index]) if index < len(row) and row[index] is not None else ""
            if len(table.rows) > 200:
                document.add_paragraph(
                    f"{len(table.rows) - 200} additional rows are available in the Excel export."
                )
    apply_docx_branding(document, branding)
    document.core_properties.title = branding.report_title
    document.save(output)
    return output


def write_dashboard_xlsx(
    site,
    output: Path,
    settings: ProfessionalReportSettings,
) -> Path:
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, Reference
    from openpyxl.styles import Font, PatternFill

    from site_export import _all_tables

    branding = settings.branding
    template = selected_template(settings)
    workbook = Workbook()
    dashboard = workbook.active
    dashboard.title = "Dashboard"
    dashboard.append(["Website", "Value"])
    dashboard.append(["Address", site.start_url])
    dashboard.append(["Pages analyzed", len(site.pages)])
    dashboard.append(["Tables", len(site.datasets)])
    if template.include_notes:
        dashboard.append(["Notes", len(site.notes)])
    if template.include_failures:
        dashboard.append(["Failed pages", len(site.failures)])

    for cell in dashboard[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=_color(branding.primary_color))
    dashboard.freeze_panes = "A2"
    dashboard.column_dimensions["A"].width = 24
    dashboard.column_dimensions["B"].width = 80

    chart = BarChart()
    chart.title = "Content overview"
    chart.y_axis.title = "Count"
    chart.x_axis.title = "Metric"
    chart.add_data(Reference(dashboard, min_col=2, min_row=1, max_row=dashboard.max_row), titles_from_data=True)
    chart.set_categories(Reference(dashboard, min_col=1, min_row=2, max_row=dashboard.max_row))
    chart.height = 7
    chart.width = 12
    if template.include_charts:
        dashboard.add_chart(chart, "D2")

    used: set[str] = set()

    def sheet_name(raw: str) -> str:
        name = "".join(character if character not in "[]*/?:\\" else " " for character in raw).strip()[:31] or "Sheet"
        candidate = name
        number = 2
        while candidate.casefold() in used:
            suffix = f" {number}"
            candidate = name[:31 - len(suffix)] + suffix
            number += 1
        used.add(candidate.casefold())
        return candidate

    for table in _all_tables(site):
        sheet = workbook.create_sheet(sheet_name(table.name))
        sheet.append(table.headers)
        for row in table.rows:
            sheet.append(row)
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor=_color(branding.primary_color))
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
    workbook.save(output)
    return output


def write_pdf(
    site,
    output: Path,
    settings: ProfessionalReportSettings,
) -> Path:
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.pdfbase.pdfmetrics import stringWidth
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    except ImportError as error:
        raise RuntimeError(
            "Branded PDF reports require the ReportLab package."
        ) from error

    template = selected_template(settings)
    branding = settings.branding
    document = SimpleDocTemplate(
        str(output),
        pagesize=A4,
        rightMargin=15 * mm,
        leftMargin=15 * mm,
        topMargin=15 * mm,
        bottomMargin=15 * mm,
        title=branding.report_title,
        author=branding.company_name,
    )
    styles = getSampleStyleSheet()
    accent = colors.HexColor("#" + _color(branding.primary_color))
    story = [
        Paragraph(branding.report_title or "Website Data Report", styles["Title"]),
    ]
    if branding.subtitle:
        story.append(Paragraph(branding.subtitle, styles["Normal"]))
    story.append(Spacer(1, 6 * mm))
    if template.include_summary:
        story.append(Paragraph("Executive summary", styles["Heading1"]))
        story.append(Paragraph(f"<b>Source:</b> {site.start_url}", styles["Normal"]))
        story.append(Paragraph(f"<b>Collected:</b> {site.fetched_at}", styles["Normal"]))
        story.append(Paragraph(f"<b>Pages analyzed:</b> {len(site.pages)}", styles["Normal"]))
        story.append(Paragraph(site.summary(), styles["Normal"]))
    if template.include_notes:
        for note in site.notes:
            story.append(Paragraph(f"Note: {note}", styles["Normal"]))
    if template.include_failures and site.failures:
        story.append(Paragraph("Pages that could not be read", styles["Heading1"]))
        for failure in site.failures:
            story.append(Paragraph(
                f"{failure.get('url', '')} - {failure.get('message', '')}",
                styles["Normal"],
            ))
    if template.include_tables:
        from site_export import _all_tables
        for table in _all_tables(site):
            if table.kind in {"text", "headings"} or not table.headers:
                continue
            story.append(Paragraph(table.name, styles["Heading1"]))
            headers = [str(value) for value in table.headers]
            rows = [
                [str(value) if value is not None else "" for value in row[:len(headers)]]
                for row in table.rows[:100]
            ]
            data = [headers] + rows
            pdf_table = Table(data, repeatRows=1, hAlign="LEFT")
            pdf_table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), accent),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ]))
            story.append(pdf_table)
            story.append(Spacer(1, 4 * mm))
    footer_text = branding.footer_text or f"Confidential - {branding.company_name}"

    def add_page(canvas, pdf_document) -> None:
        canvas.saveState()
        canvas.setFillColor(accent)
        canvas.rect(0, 0, 18 * mm, A4[1], fill=1, stroke=0)
        canvas.setFillColor(colors.HexColor("#555555"))
        canvas.drawString(25 * mm, 10 * mm, footer_text[:150])
        canvas.drawRightString(A4[0] - 15 * mm, 10 * mm, f"{canvas.getPageNumber()}")
        canvas.restoreState()

    document.build(story, onFirstPage=add_page, onLaterPages=add_page)
    return output


def export_professional_report(
    site,
    output_folder: Path,
    settings: ProfessionalReportSettings,
    formats: Iterable[str] | None = None,
) -> list[Path]:
    folder = Path(output_folder)
    folder.mkdir(parents=True, exist_ok=True)
    template = selected_template(settings)
    chosen = [value.casefold() for value in (formats or template.formats)]
    stem = "professional-report"
    written: list[Path] = []
    if "xlsx" in chosen:
        written.append(write_dashboard_xlsx(site, folder / f"{stem}.xlsx", settings))
    if "docx" in chosen:
        written.append(write_branded_docx(site, folder / f"{stem}.docx", settings))
    if "pdf" in chosen:
        written.append(write_pdf(site, folder / f"{stem}.pdf", settings))
    if "md" in chosen:
        import site_export
        written.append(site_export.write_markdown(site, folder / f"{stem}.md"))
    if not written:
        raise ValueError("Choose at least one professional report format.")
    return written


def write_combined_markdown(
    reports: list[tuple[str, dict]],
    output: Path,
    settings: ProfessionalReportSettings,
) -> Path:
    branding = settings.branding
    lines = [
        f"# {branding.report_title}",
        "",
        f"**Organization:** {branding.company_name}",
    ]
    if branding.subtitle:
        lines += ["", branding.subtitle]
    for name, report in reports:
        lines += [
            "",
            f"## {name}",
            "",
            f"- Address: {report.get('address', '')}",
            f"- Pages: {len(report.get('pages', []))}",
            f"- Tables: {len(report.get('tables', []))}",
            f"- Summary: {report.get('summary', '')}",
        ]
    output.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return output
