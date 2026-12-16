"""Pure-logic tests for the custom filename naming pattern (filename_template.py):
token validation, path-traversal rejection, rendering to a yt-dlp outtmpl, and the
human-readable preview.
"""
import sys
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import filename_template as ft


class RenderingTests(unittest.TestCase):
    def test_default_template_matches_the_app_s_original_fixed_layout(self) -> None:
        # This exact string is what download_engine.py hardcoded before this
        # feature existed. A person who never opens the naming preference must
        # keep getting precisely this, byte for byte.
        expected = (
            "%(playlist_title,playlist|Single Videos)s/%(playlist_index&{} - |)s"
            "%(title).80B [%(id)s].%(ext)s"
        )
        self.assertEqual(ft.render_outtmpl(None)["default"], expected)
        self.assertEqual(ft.render_outtmpl("")["default"], expected)
        self.assertEqual(ft.render_outtmpl("   ")["default"], expected)

    def test_a_custom_pattern_expands_its_tokens_and_keeps_literal_text(self) -> None:
        result = ft.render_outtmpl("{uploader}/{title} [{id}]")
        self.assertEqual(
            result["default"],
            "%(uploader,channel|Unknown uploader)s/%(title).80B [%(id)s].%(ext)s",
        )

    def test_the_file_extension_token_is_always_appended_once(self) -> None:
        result = ft.render_outtmpl("{title}")
        self.assertTrue(result["default"].endswith(".%(ext)s"))
        self.assertEqual(result["default"].count("%(ext)s"), 1)

    def test_an_invalid_saved_template_falls_back_to_the_default_instead_of_crashing(self) -> None:
        bad = ft.render_outtmpl("../{title}")
        good = ft.render_outtmpl(None)
        self.assertEqual(bad, good)

    def test_an_unknown_token_in_a_saved_template_falls_back_to_the_default(self) -> None:
        bad = ft.render_outtmpl("{not_a_real_token}")
        good = ft.render_outtmpl(None)
        self.assertEqual(bad, good)


class ValidationTests(unittest.TestCase):
    def test_empty_pattern_is_rejected(self) -> None:
        with self.assertRaises(ft.InvalidFilenameTemplate):
            ft.validate_template("")
        with self.assertRaises(ft.InvalidFilenameTemplate):
            ft.validate_template("   ")
        with self.assertRaises(ft.InvalidFilenameTemplate):
            ft.validate_template(None)

    def test_raw_percent_syntax_is_rejected(self) -> None:
        with self.assertRaises(ft.InvalidFilenameTemplate):
            ft.validate_template("%(title)s")

    def test_unknown_token_is_rejected_with_a_helpful_message(self) -> None:
        with self.assertRaises(ft.InvalidFilenameTemplate) as ctx:
            ft.validate_template("{nonsense}")
        self.assertIn("nonsense", str(ctx.exception))

    def test_leading_slash_is_rejected(self) -> None:
        with self.assertRaises(ft.InvalidFilenameTemplate):
            ft.validate_template("/etc/{title}")

    def test_drive_letter_prefix_is_rejected(self) -> None:
        with self.assertRaises(ft.InvalidFilenameTemplate):
            ft.validate_template("C:\\{title}")

    def test_parent_directory_segments_are_rejected_with_either_slash_style(self) -> None:
        for bad in ("../{title}", "{title}/../etc", "..\\{title}", "{title}/.."):
            with self.subTest(bad=bad):
                with self.assertRaises(ft.InvalidFilenameTemplate):
                    ft.validate_template(bad)

    def test_a_literal_single_dot_segment_is_rejected(self) -> None:
        with self.assertRaises(ft.InvalidFilenameTemplate):
            ft.validate_template("./{title}")

    def test_every_documented_token_alone_is_a_valid_pattern(self) -> None:
        for token in ft.available_tokens():
            with self.subTest(token=token):
                ft.validate_template(f"{{{token}}}")  # must not raise

    def test_a_reasonable_custom_pattern_is_accepted(self) -> None:
        ft.validate_template("{uploader}/{upload_date} - {title} [{resolution}]")  # must not raise


class PreviewTests(unittest.TestCase):
    def test_preview_shows_a_sample_filename_for_a_valid_pattern(self) -> None:
        preview = ft.preview("{uploader}/{title} [{id}]")
        self.assertEqual(preview, "Example Channel/My Video Title [dQw4w9WgXcQ].mp4")

    def test_preview_of_an_invalid_pattern_returns_the_error_message_not_a_filename(self) -> None:
        preview = ft.preview("{bogus}")
        self.assertIn("bogus", preview)

    def test_preview_of_a_blank_pattern_shows_the_default_layout(self) -> None:
        preview = ft.preview("")
        self.assertEqual(preview, "Single Videos/My Video Title [dQw4w9WgXcQ].mp4")


if __name__ == "__main__":
    unittest.main()
