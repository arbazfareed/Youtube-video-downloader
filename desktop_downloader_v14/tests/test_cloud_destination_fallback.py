"""Cloud destination fallback behavior for ordinary v14 downloads."""
import unittest

from app_downloads import _resolve_cloud_destination


class CloudDestinationFallbackTests(unittest.TestCase):
    def test_unconfigured_google_drive_falls_back_to_local_download(self):
        self.assertEqual(
            _resolve_cloud_destination("google drive", "Google Drive", False),
            (
                "local",
                "Local folder",
                "Google Drive is not configured; downloading to the selected local folder instead.",
            ),
        )

    def test_configured_google_drive_keeps_cloud_upload_destination(self):
        self.assertEqual(
            _resolve_cloud_destination("google drive", "Google Drive", True),
            ("google drive", "Google Drive", ""),
        )

    def test_local_destination_never_requires_cloud_configuration(self):
        self.assertEqual(
            _resolve_cloud_destination("local", "Local folder", False),
            ("local", "Local folder", ""),
        )


if __name__ == "__main__":
    unittest.main()
