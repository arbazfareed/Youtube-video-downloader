"""Convert selected documents and safe archive contents into Markdown reports."""
from __future__ import annotations

import csv
import json
import shutil
import stat
import tarfile
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import TextIO

from extract import _member_path


TEXT_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".log",
}
HTML_EXTENSIONS = {".html", ".htm", ".xhtml", ".xml"}
IMAGE_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff", ".avif",
}
ARCHIVE_SUFFIXES = (
    ".tar.gz", ".tar.bz2", ".tar.xz", ".zip", ".tar", ".tgz", ".rar", ".epub",
)
SUPPORTED_EXTENSIONS = (
    ".pdf", ".docx", ".xlsx", ".csv", ".tsv", ".json", ".jsonl",
    *sorted(TEXT_EXTENSIONS),
    *sorted(HTML_EXTENSIONS),
    *sorted(IMAGE_EXTENSIONS),
    *ARCHIVE_SUFFIXES,
)
FILE_DIALOG_TYPES = (
    (
        "Supported documents and archives",
        " ".join(f"*{extension}" for extension in SUPPORTED_EXTENSIONS),
    ),
    ("All files", "*.*"),
)

MAX_ARCHIVE_ENTRIES = 2000
MAX_ARCHIVE_EXPANDED_BYTES = 1024 * 1024 * 1024
MAX_ARCHIVE_DEPTH = 2
_COPY_CHUNK_BYTES = 64 * 1024


@dataclass
class MarkdownConversionResult:
    output_directory: Path
    combined_file: Path
    files: list[Path] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    def __str__(self) -> str:
        return (
            f"{self.combined_file}\n"
            f"Converted {len(self.files)} file(s); "
            f"{len(self.problems)} file(s) skipped or failed."
        )


@dataclass
class _ConversionState:
    output_directory: Path
    files_directory: Path
    combined: TextIO
    result: MarkdownConversionResult
    expanded_bytes: int = 0
    archive_entries: int = 0


class UnsupportedFormatError(ValueError):
    """Raised when a selected file type has no safe Markdown reader."""


def convert_files(paths: list[Path] | tuple[Path, ...], output_parent: Path) -> MarkdownConversionResult:
    """Write one Markdown file per readable input plus a combined report.

    Direct files have no fixed size cap. Archive expansion is capped to protect
    disk space and reject decompression bombs; nested archives are bounded too.
    """
    sources = [Path(path).expanduser() for path in paths]
    if not sources:
        raise ValueError("Choose at least one file to convert.")

    parent = Path(output_parent).expanduser()
    parent.mkdir(parents=True, exist_ok=True)
    output_directory = _new_output_directory(parent)
    files_directory = output_directory / "files"
    files_directory.mkdir()
    combined_file = output_directory / "combined.md"
    result = MarkdownConversionResult(output_directory, combined_file)

    with combined_file.open("x", encoding="utf-8", newline="\n") as combined:
        combined.write("# Combined Markdown report\n\n")
        state = _ConversionState(output_directory, files_directory, combined, result)
        for source in sources:
            label = _clean_label(source.name or str(source))
            _convert_path(source, label, 0, state)
        if result.problems:
            combined.write("\n## Files skipped or failed\n\n")
            for problem in result.problems:
                combined.write(f"- {_clean_label(problem)}\n")
        if not result.files and not result.problems:
            combined.write("No files were available to convert.\n")

    return result


def _new_output_directory(parent: Path) -> Path:
    for index in range(1, 1001):
        name = "markdown" if index == 1 else f"markdown-{index}"
        candidate = parent / name
        try:
            candidate.mkdir()
            return candidate
        except FileExistsError:
            continue
    raise FileExistsError("Could not find an unused Markdown output folder.")


def _clean_label(value: str) -> str:
    return " ".join(str(value).replace("\x00", "").split())


def _output_name(label: str, index: int) -> str:
    name = Path(label.replace("\\", "/")).name
    stem = Path(name).stem or "file"
    safe = "".join(
        character if character.isalnum() or character in " ._-" else "_"
        for character in stem
    ).strip(" ._-")[:80] or "file"
    return f"{index:04d}-{safe}.md"


def _is_archive(path: Path) -> bool:
    name = path.name.casefold()
    return any(name.endswith(suffix) for suffix in ARCHIVE_SUFFIXES)


def _convert_path(path: Path, label: str, archive_depth: int, state: _ConversionState) -> None:
    if not path.is_file():
        state.result.problems.append(f"{label}: not a regular file.")
        return
    if _is_archive(path):
        _convert_archive(path, label, archive_depth, state)
        return

    extension = path.suffix.casefold()
    supported = (
        extension in TEXT_EXTENSIONS
        or extension in HTML_EXTENSIONS
        or extension in IMAGE_EXTENSIONS
        or extension in {".pdf", ".docx", ".xlsx", ".csv", ".tsv", ".json", ".jsonl"}
    )
    if not supported:
        state.result.problems.append(
            f"{label}: unsupported file type {extension or '(no extension)'}."
        )
        return

    output = state.files_directory / _output_name(label, len(state.result.files) + 1)
    complete = False
    created = False
    try:
        with output.open("x", encoding="utf-8", newline="\n") as handle:
            created = True
            handle.write(f"# {_clean_label(label)}\n\n")
            _render_file(path, extension, handle)
        complete = True
    except (
        OSError,
        ValueError,
        UnicodeError,
        RuntimeError,
        ImportError,
        zipfile.BadZipFile,
        tarfile.TarError,
        json.JSONDecodeError,
    ) as error:
        state.result.problems.append(f"{label}: {error}")
    finally:
        if not complete and created:
            output.unlink(missing_ok=True)
    if not complete:
        return

    state.result.files.append(output)
    state.combined.write(f"## {_clean_label(label)}\n\n")
    with output.open("r", encoding="utf-8") as source:
        shutil.copyfileobj(source, state.combined, length=_COPY_CHUNK_BYTES)
    state.combined.write("\n---\n\n")


def _render_file(path: Path, extension: str, output: TextIO) -> None:
    if extension in TEXT_EXTENSIONS:
        _render_text(path, extension, output)
    elif extension in HTML_EXTENSIONS:
        _render_html(path, output)
    elif extension in IMAGE_EXTENSIONS:
        _render_image(path, output)
    elif extension == ".pdf":
        _render_pdf(path, output)
    elif extension == ".docx":
        _render_docx(path, output)
    elif extension == ".xlsx":
        _render_xlsx(path, output)
    elif extension in {".csv", ".tsv"}:
        _render_csv(path, extension, output)
    elif extension == ".json":
        _render_json(path, output)
    elif extension == ".jsonl":
        _render_json_lines(path, output)
    else:
        raise UnsupportedFormatError(f"Unsupported file type {extension}.")


def _render_text(path: Path, extension: str, output: TextIO) -> None:
    if extension in {".md", ".markdown"}:
        with path.open("r", encoding="utf-8-sig", newline="") as source:
            shutil.copyfileobj(source, output, length=_COPY_CHUNK_BYTES)
        return
    fence = _fence_for_text_file(path)
    output.write(f"{fence}text\n")
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        shutil.copyfileobj(source, output, length=_COPY_CHUNK_BYTES)
    output.write(f"\n{fence}\n")


def _fence_for_text_file(path: Path) -> str:
    longest_run = current_run = 0
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        for chunk in iter(lambda: source.read(_COPY_CHUNK_BYTES), ""):
            for character in chunk:
                if character == "`":
                    current_run += 1
                    longest_run = max(longest_run, current_run)
                else:
                    current_run = 0
    return "`" * max(3, longest_run + 1)


def _render_csv(path: Path, extension: str, output: TextIO) -> None:
    delimiter = "\t" if extension == ".tsv" else ","
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        rows = csv.reader(source, delimiter=delimiter)
        headers = next(rows, None)
        if headers is None:
            output.write("No rows found.\n")
            return
        _write_markdown_table(output, headers, rows)


def _render_json(path: Path, output: TextIO) -> None:
    import ijson
    from ijson.common import JSONError

    fence = _fence_for_text_file(path)
    output.write(f"{fence}json\n")
    containers: list[dict[str, object]] = []

    def before_value() -> None:
        if not containers:
            return
        parent = containers[-1]
        if parent["kind"] == "array":
            if not parent["first"]:
                output.write(",")
            output.write(f"\n{'  ' * len(containers)}")
            parent["first"] = False
        else:
            if not parent["awaiting_value"]:
                raise ValueError("Invalid JSON object structure.")
            parent["awaiting_value"] = False

    try:
        with path.open("rb") as source:
            for _prefix, event, value in ijson.parse(source):
                if event == "map_key":
                    parent = containers[-1]
                    if parent["kind"] != "map":
                        raise ValueError("Invalid JSON object structure.")
                    if not parent["first"]:
                        output.write(",")
                    output.write(f"\n{'  ' * len(containers)}")
                    output.write(f"{json.dumps(value, ensure_ascii=False)}: ")
                    parent["first"] = False
                    parent["awaiting_value"] = True
                elif event in {"start_map", "start_array"}:
                    before_value()
                    output.write("{" if event == "start_map" else "[")
                    containers.append({
                        "kind": "map" if event == "start_map" else "array",
                        "first": True,
                        "awaiting_value": False,
                    })
                elif event in {"end_map", "end_array"}:
                    container = containers.pop()
                    if not container["first"]:
                        output.write(f"\n{'  ' * len(containers)}")
                    output.write("}" if event == "end_map" else "]")
                else:
                    before_value()
                    if event == "string":
                        output.write(json.dumps(value, ensure_ascii=False))
                    elif event == "number":
                        output.write(str(value))
                    elif event == "boolean":
                        output.write("true" if value else "false")
                    elif event == "null":
                        output.write("null")
                    else:
                        raise ValueError(f"Unsupported JSON event: {event}")
    except JSONError as error:
        raise ValueError(f"Invalid JSON: {error}") from error
    if containers:
        raise ValueError("Invalid JSON: input ended before all containers were closed.")
    output.write(f"\n{fence}\n")


def _render_json_lines(path: Path, output: TextIO) -> None:
    output.write("```jsonl\n")
    with path.open("r", encoding="utf-8-sig") as source:
        for line in source:
            if not line.strip():
                continue
            value = json.loads(line)
            output.write(json.dumps(value, ensure_ascii=False, separators=(",", ":")))
            output.write("\n")
    output.write("```\n")


def _render_xlsx(path: Path, output: TextIO) -> None:
    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException

    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
    except (InvalidFileException, zipfile.BadZipFile, OSError, ValueError) as error:
        raise ValueError(f"Could not read Excel workbook: {error}") from error
    try:
        for sheet in workbook.worksheets:
            output.write(f"## Sheet: {_clean_label(sheet.title)}\n\n")
            rows = sheet.iter_rows(values_only=True)
            headers = next(rows, None)
            if headers is None:
                output.write("No rows found.\n\n")
                continue
            _write_markdown_table(output, headers, rows)
            output.write("\n")
    finally:
        workbook.close()


def _render_docx(path: Path, output: TextIO) -> None:
    from docx import Document
    from docx.opc.exceptions import PackageNotFoundError
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P

    try:
        document = Document(path)
    except (PackageNotFoundError, zipfile.BadZipFile, OSError, ValueError) as error:
        raise ValueError(f"Could not read Word document: {error}") from error

    for block in document.element.body.iterchildren():
        if isinstance(block, CT_P):
            paragraph = Paragraph(block, document)
            text = paragraph.text.strip()
            if not text:
                continue
            style = paragraph.style.name.casefold()
            if style.startswith("heading"):
                try:
                    level = int(style.rsplit(" ", 1)[1])
                except (IndexError, ValueError):
                    level = 2
                output.write(f"{'#' * min(max(level, 1), 6)} {text}\n\n")
            else:
                output.write(f"{text}\n\n")
        elif isinstance(block, CT_Tbl):
            table = Table(block, document)
            rows = ([cell.text for cell in row.cells] for row in table.rows)
            first_row = next(rows, None)
            if first_row is not None:
                _write_markdown_table(output, first_row, rows)
                output.write("\n")


def _render_pdf(path: Path, output: TextIO) -> None:
    import pymupdf as fitz

    try:
        document = fitz.open(path)
    except (fitz.FileDataError, OSError, RuntimeError) as error:
        raise ValueError(f"Could not read PDF: {error}") from error
    with document:
        for page_number, page in enumerate(document, start=1):
            output.write(f"## Page {page_number}\n\n")
            text = page.get_text("text").strip()
            if not text:
                try:
                    text_page = page.get_textpage_ocr()
                    text = page.get_text("text", textpage=text_page).strip()
                except RuntimeError as error:
                    output.write(f"OCR unavailable for this scanned page: {error}\n\n")
            if text:
                output.write(f"{text}\n\n")
            else:
                try:
                    tables = page.find_tables().tables
                except (AttributeError, RuntimeError):
                    tables = ()
                for table in tables:
                    rows = table.extract()
                    if rows:
                        _write_markdown_table(output, rows[0], iter(rows[1:]))
                        output.write("\n")


def _render_html(path: Path, output: TextIO) -> None:
    from bs4 import BeautifulSoup
    import site_export
    import site_scraper

    soup = BeautifulSoup(path.read_bytes(), "html.parser")
    page = site_scraper.parse_page(str(soup), path.resolve().as_uri())
    site = site_scraper.SiteData(
        start_url=path.resolve().as_uri(),
        pages=[page],
        datasets=page.datasets,
    )
    with tempfile.TemporaryDirectory(prefix="markdown-html-") as temporary:
        markdown_path = Path(temporary) / "page.md"
        site_export.write_markdown(site, markdown_path)
        with markdown_path.open("r", encoding="utf-8") as markdown:
            shutil.copyfileobj(markdown, output, length=_COPY_CHUNK_BYTES)


def _render_image(path: Path, output: TextIO) -> None:
    from PIL import Image, ImageOps

    try:
        import pytesseract
    except ImportError as error:
        raise RuntimeError(
            "Image OCR requires pytesseract and the Tesseract OCR application."
        ) from error

    try:
        with Image.open(path) as image:
            corrected = ImageOps.exif_transpose(image)
            try:
                text = pytesseract.image_to_string(corrected, timeout=120).strip()
            finally:
                if corrected is not image:
                    corrected.close()
    except (OSError, RuntimeError, Image.DecompressionBombError) as error:
        raise RuntimeError(f"Could not OCR image: {error}") from error
    output.write(f"{text}\n" if text else "No readable text was detected in this image.\n")


def _convert_archive(path: Path, label: str, depth: int, state: _ConversionState) -> None:
    if depth >= MAX_ARCHIVE_DEPTH:
        state.result.problems.append(
            f"{label}: nested archive limit ({MAX_ARCHIVE_DEPTH}) reached."
        )
        return

    try:
        with tempfile.TemporaryDirectory(prefix="markdown-archive-") as temporary:
            root = Path(temporary) / "contents"
            root.mkdir()
            _extract_archive_bounded(path, root, state)
            members = sorted(member for member in root.rglob("*") if member.is_file())
            if not members:
                state.result.problems.append(f"{label}: archive contains no regular files.")
                return
            for member in members:
                member_label = f"{label} / {member.relative_to(root).as_posix()}"
                _convert_path(member, member_label, depth + 1, state)
    except (
        OSError,
        ValueError,
        RuntimeError,
        ImportError,
        zipfile.BadZipFile,
        tarfile.TarError,
    ) as error:
        state.result.problems.append(f"{label}: {error}")


def _extract_archive_bounded(path: Path, destination: Path, state: _ConversionState) -> None:
    archive_name = path.name.casefold()
    baseline_bytes = state.expanded_bytes
    baseline_entries = state.archive_entries
    complete = False
    try:
        if archive_name.endswith(".zip") or archive_name.endswith(".epub"):
            _extract_zip_bounded(path, destination, state)
        elif archive_name.endswith((".tar", ".tgz", ".tar.gz", ".tar.bz2", ".tar.xz")):
            _extract_tar_bounded(path, destination, state)
        elif archive_name.endswith(".rar"):
            _extract_rar_bounded(path, destination, state)
        else:
            raise UnsupportedFormatError(f"Unsupported archive format: {path.suffix}.")
        complete = True
    finally:
        if not complete:
            state.expanded_bytes = baseline_bytes
            state.archive_entries = baseline_entries


def _preflight_archive(entries: list[tuple[str, int]], state: _ConversionState) -> None:
    if state.archive_entries + len(entries) > MAX_ARCHIVE_ENTRIES:
        raise ValueError(
            f"Archive has more than {MAX_ARCHIVE_ENTRIES} entries; it was not expanded."
        )
    declared_size = sum(max(0, size) for _, size in entries)
    if state.expanded_bytes + declared_size > MAX_ARCHIVE_EXPANDED_BYTES:
        raise ValueError(
            f"Archive expansion would exceed the {MAX_ARCHIVE_EXPANDED_BYTES // 2**20} MB safety limit."
        )
    state.archive_entries += len(entries)


def _copy_archive_member(source, destination: Path, expected_size: int, state: _ConversionState) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    copied = 0
    complete = False
    created = False
    try:
        with destination.open("xb") as output:
            created = True
            while True:
                chunk = source.read(_COPY_CHUNK_BYTES)
                if not chunk:
                    break
                if state.expanded_bytes + len(chunk) > MAX_ARCHIVE_EXPANDED_BYTES:
                    raise ValueError(
                        f"Archive expansion exceeded the "
                        f"{MAX_ARCHIVE_EXPANDED_BYTES // 2**20} MB safety limit."
                    )
                output.write(chunk)
                copied += len(chunk)
                state.expanded_bytes += len(chunk)
        if copied != expected_size:
            raise ValueError(
                f"Archive member size mismatch: expected {expected_size} bytes, read {copied}."
            )
        complete = True
    finally:
        if not complete:
            state.expanded_bytes -= copied
            if created:
                destination.unlink(missing_ok=True)


def _extract_zip_bounded(path: Path, destination: Path, state: _ConversionState) -> None:
    with zipfile.ZipFile(path) as archive:
        infos = archive.infolist()
        _preflight_archive(
            [(info.filename, info.file_size if not info.is_dir() else 0) for info in infos],
            state,
        )
        for info in infos:
            target = _member_path(destination, info.filename)
            mode = info.external_attr >> 16
            kind = stat.S_IFMT(mode)
            if kind == stat.S_IFLNK or kind not in {0, stat.S_IFREG, stat.S_IFDIR}:
                raise ValueError(f"Links and special archive entries are not read: {info.filename!r}")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            with archive.open(info) as source:
                _copy_archive_member(source, target, info.file_size, state)


def _extract_tar_bounded(path: Path, destination: Path, state: _ConversionState) -> None:
    with tarfile.open(path, mode="r:*") as archive:
        members = []
        for member in archive:
            members.append(member)
            if len(members) > MAX_ARCHIVE_ENTRIES:
                raise ValueError(
                    f"Archive has more than {MAX_ARCHIVE_ENTRIES} entries; it was not expanded."
                )
        _preflight_archive(
            [(member.name, member.size if member.isfile() else 0) for member in members],
            state,
        )
        for member in members:
            target = _member_path(destination, member.name)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                source = archive.extractfile(member)
                if source is None:
                    raise RuntimeError(f"Could not read archive member: {member.name!r}")
                with source:
                    _copy_archive_member(source, target, member.size, state)
            else:
                raise ValueError(
                    f"Links and special archive entries are not read: {member.name!r}"
                )


def _extract_rar_bounded(path: Path, destination: Path, state: _ConversionState) -> None:
    try:
        import rarfile
    except ImportError as error:
        raise RuntimeError("RAR processing requires the rarfile package.") from error

    try:
        with rarfile.RarFile(path) as archive:
            infos = archive.infolist()
            _preflight_archive(
                [(info.filename, info.file_size if not info.is_dir() else 0) for info in infos],
                state,
            )
            for info in infos:
                if info.is_symlink():
                    raise ValueError(f"Links are not read from archives: {info.filename!r}")
                target = _member_path(destination, info.filename)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                with archive.open(info) as source:
                    _copy_archive_member(source, target, info.file_size, state)
    except rarfile.Error as error:
        raise ValueError(f"Could not read RAR archive: {error}") from error


def _write_markdown_table(output: TextIO, headers, rows) -> None:
    normalized_headers = [
        _markdown_cell(value) or f"Column {index + 1}"
        for index, value in enumerate(headers)
    ]
    if not normalized_headers:
        output.write("No columns found.\n")
        return
    output.write("| " + " | ".join(normalized_headers) + " |\n")
    output.write("|" + "|".join(" --- " for _ in normalized_headers) + "|\n")
    for row in rows:
        values = list(row)
        output.write(
            "| "
            + " | ".join(
                _markdown_cell(values[index]) if index < len(values) else ""
                for index in range(len(normalized_headers))
            )
            + " |\n"
        )


def _markdown_cell(value) -> str:
    if value is None:
        return ""
    return str(value).replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()
