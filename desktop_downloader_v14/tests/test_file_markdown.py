"""Tests for local and archive-to-Markdown conversion."""
import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import file_markdown


class FileMarkdownTests(unittest.TestCase):
    def test_csv_json_html_and_markdown_write_individual_and_combined_reports(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            csv_path = root / "prices.csv"
            csv_path.write_text("Product,Price\nWidget,12\n", encoding="utf-8")
            json_path = root / "data.json"
            json_path.write_text('{"items":[{"name":"Widget"}]}', encoding="utf-8")
            html_path = root / "page.html"
            html_path.write_text(
                "<html><head><title>Product page</title></head>"
                "<body><main><h1>Widget</h1><p>A useful product description.</p>"
                "</main></body></html>",
                encoding="utf-8",
            )
            markdown_path = root / "notes.md"
            markdown_path.write_text("# Existing notes\n\nKeep this heading.\n", encoding="utf-8")

            result = file_markdown.convert_files(
                [csv_path, json_path, html_path, markdown_path], root,
            )

            self.assertEqual(len(result.files), 4)
            self.assertTrue(result.combined_file.is_file())
            contents = [path.read_text(encoding="utf-8") for path in result.files]
            self.assertIn("| Product | Price |", contents[0])
            self.assertIn('"name": "Widget"', contents[1])
            self.assertIn("A useful product description.", contents[2])
            self.assertIn("# Existing notes", contents[3])
            self.assertIn("Combined Markdown report", result.combined_file.read_text(encoding="utf-8"))

            second = file_markdown.convert_files([csv_path], root)
            self.assertEqual(second.output_directory.name, "markdown-2")

    def test_docx_xlsx_and_pdf_extract_readable_content(self):
        import pymupdf
        from docx import Document
        from openpyxl import Workbook

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            docx_path = root / "report.docx"
            document = Document()
            document.add_heading("Quarterly report", level=1)
            document.add_paragraph("Revenue increased.")
            document.save(docx_path)

            xlsx_path = root / "metrics.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = "Metrics"
            sheet.append(["Metric", "Value"])
            sheet.append(["Revenue", 42])
            workbook.save(xlsx_path)

            pdf_path = root / "summary.pdf"
            pdf = pymupdf.open()
            page = pdf.new_page()
            page.insert_text((72, 72), "PDF summary text")
            pdf.save(pdf_path)
            pdf.close()

            result = file_markdown.convert_files(
                [docx_path, xlsx_path, pdf_path], root,
            )

            output = "\n".join(path.read_text(encoding="utf-8") for path in result.files)
            self.assertIn("Quarterly report", output)
            self.assertIn("Revenue increased.", output)
            self.assertIn("| Metric | Value |", output)
            self.assertIn("PDF summary text", output)
            self.assertEqual(result.problems, [])

    def test_nested_archive_converts_members_and_rejects_traversal(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            inner = io.BytesIO()
            with zipfile.ZipFile(inner, "w") as archive:
                archive.writestr("notes.txt", "Nested archive text.")
            nested_path = root / "nested.zip"
            with zipfile.ZipFile(nested_path, "w") as archive:
                archive.writestr("inner.zip", inner.getvalue())

            result = file_markdown.convert_files([nested_path], root)
            self.assertEqual(len(result.files), 1)
            self.assertIn("Nested archive text.", result.files[0].read_text(encoding="utf-8"))

            unsafe_path = root / "unsafe.zip"
            with zipfile.ZipFile(unsafe_path, "w") as archive:
                archive.writestr("../escape.txt", "must not escape")
            unsafe_result = file_markdown.convert_files([unsafe_path], root)
            self.assertEqual(unsafe_result.files, [])
            self.assertTrue(any("Unsafe archive member path" in problem for problem in unsafe_result.problems))
            self.assertFalse((root / "escape.txt").exists())

    def test_archive_expansion_limit_is_reported_without_extracting(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive_path = root / "large.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("large.txt", "This exceeds the test limit.")
            with mock.patch.object(file_markdown, "MAX_ARCHIVE_EXPANDED_BYTES", 8):
                result = file_markdown.convert_files([archive_path], root)

            self.assertEqual(result.files, [])
            self.assertTrue(any("safety limit" in problem for problem in result.problems))

    def test_archive_entry_limit_applies_across_nested_archives(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            inner = io.BytesIO()
            with zipfile.ZipFile(inner, "w") as archive:
                archive.writestr("one.txt", "one")
                archive.writestr("two.txt", "two")
            archive_path = root / "nested.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("inner.zip", inner.getvalue())
                archive.writestr("sibling.txt", "sibling")

            with mock.patch.object(file_markdown, "MAX_ARCHIVE_ENTRIES", 2):
                result = file_markdown.convert_files([archive_path], root)

            self.assertEqual(len(result.files), 1)
            self.assertIn("sibling", result.files[0].read_text(encoding="utf-8"))
            self.assertTrue(any("more than 2 entries" in problem for problem in result.problems))

    def test_image_ocr_missing_engine_is_explicit_and_other_inputs_continue(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            image_path = root / "image.png"
            Image.new("RGB", (2, 2), color="white").save(image_path)
            text_path = root / "notes.txt"
            text_path.write_text("Readable text.", encoding="utf-8")
            with mock.patch.dict(sys.modules, {"pytesseract": None}):
                result = file_markdown.convert_files([image_path, text_path], root)

            self.assertEqual(len(result.files), 1)
            self.assertTrue(any("pytesseract" in problem for problem in result.problems))
            combined = result.combined_file.read_text(encoding="utf-8")
            self.assertIn("Readable text.", combined)
            self.assertIn("pytesseract", combined)

    def test_image_ocr_writes_recognized_text(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            image_path = root / "image.png"
            Image.new("RGB", (2, 2), color="white").save(image_path)
            ocr_engine = mock.Mock()
            ocr_engine.image_to_string.return_value = "Recognized words"
            with mock.patch.dict(sys.modules, {"pytesseract": ocr_engine}):
                result = file_markdown.convert_files([image_path], root)

            self.assertEqual(result.problems, [])
            self.assertIn("Recognized words", result.files[0].read_text(encoding="utf-8"))

    def test_unsupported_files_are_listed_not_silently_ignored(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "program.exe"
            source.write_bytes(b"not a document")

            result = file_markdown.convert_files([source], root)

            self.assertEqual(result.files, [])
            self.assertTrue(any("unsupported file type .exe" in problem for problem in result.problems))

    def test_malformed_json_is_reported_and_not_published_as_converted(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "broken.json"
            source.write_text('{"missing":', encoding="utf-8")

            result = file_markdown.convert_files([source], root)

            self.assertEqual(result.files, [])
            self.assertTrue(any("Invalid JSON" in problem for problem in result.problems))

    def test_local_tool_uses_selected_files_and_output_folder(self):
        from app_media import MediaMixin

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "notes.txt"
            source.write_text("Local source text.", encoding="utf-8")
            results = []
            owner = SimpleNamespace(
                root=object(),
                destination=SimpleNamespace(get=lambda: ""),
                _process_document=lambda operation, _description: results.append(operation()),
            )
            with (
                mock.patch("app_media.filedialog.askopenfilenames", return_value=(str(source),)),
                mock.patch("app_media.filedialog.askdirectory", return_value=str(root)),
            ):
                MediaMixin.convert_local_files_to_markdown(owner)

            self.assertEqual(len(results), 1)
            self.assertIn(
                "Local source text.",
                results[0].files[0].read_text(encoding="utf-8"),
            )


if __name__ == "__main__":
    unittest.main()
