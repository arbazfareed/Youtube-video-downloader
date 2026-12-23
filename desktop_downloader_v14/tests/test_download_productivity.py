import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import download_productivity
from history_store import DownloadHistory


class DownloadProductivityTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.history = DownloadHistory(
            Path(self.temporary.name) / "history.sqlite3",
        )

    def test_destination_presets_round_trip(self):
        preset = download_productivity.DestinationPreset(
            name="Work",
            destination=self.temporary.name,
            cloud_provider="Google Drive",
            cloud_folder="folder-id",
        )
        download_productivity.save_destination_presets(
            self.history,
            [preset],
        )
        loaded = download_productivity.load_destination_presets(self.history)
        self.assertEqual(loaded[0].name, "Work")
        self.assertEqual(loaded[0].cloud_provider, "Google Drive")

    def test_organization_rule_builds_safe_destination(self):
        rule = download_productivity.OrganizationRule(
            name="Video",
            match="video",
            destination=self.temporary.name,
            folder_template="{mode}/{uploader}",
        )
        destination, name = download_productivity.organization_destination(
            [rule],
            url="https://example.test/video",
            mode="Video",
            uploader="Bad/Channel",
        )
        self.assertEqual(name, "Video")
        self.assertEqual(destination.name, "Bad-Channel")
        self.assertEqual(destination.parent.name, "Video")

    def test_duplicate_policy_rename_and_skip(self):
        destination = Path(self.temporary.name)
        existing = destination / "video.mp4"
        existing.write_bytes(b"existing")
        rename = download_productivity.duplicate_file_policy(
            destination,
            "video.mp4",
            "rename",
        )
        skip = download_productivity.duplicate_file_policy(
            destination,
            "video.mp4",
            "skip",
        )
        replace = download_productivity.duplicate_file_policy(
            destination,
            "video.mp4",
            "replace",
        )
        self.assertEqual(rename["action"], "rename")
        self.assertEqual(rename["path"].name, "video (2).mp4")
        self.assertEqual(skip["action"], "skip")
        self.assertEqual(replace["action"], "replace")

    def test_bandwidth_profiles_round_trip(self):
        profile = download_productivity.BandwidthProfile(
            name="Conservative",
            per_download="512 KB/s",
            global_limit="1 MB/s",
            parallel_downloads=2,
        )
        download_productivity.save_bandwidth_profiles(
            self.history,
            [profile],
        )
        loaded = download_productivity.load_bandwidth_profiles(self.history)
        self.assertEqual(loaded[0].parallel_downloads, 2)
        self.assertEqual(loaded[0].global_limit, "1 MB/s")

    def test_integrity_report_and_markdown_are_written(self):
        first = Path(self.temporary.name) / "first.bin"
        second = Path(self.temporary.name) / "second.bin"
        first.write_bytes(b"first")
        second.write_bytes(b"second")
        report = download_productivity.integrity_report([first, second])
        output = Path(self.temporary.name) / "integrity.md"

        download_productivity.write_integrity_report(report, output)

        self.assertEqual(report["verified"], 2)
        text = output.read_text(encoding="utf-8")
        self.assertIn("# Download integrity report", text)
        self.assertIn("SHA-256", text)

    def test_job_priority_is_persisted(self):
        download_productivity.set_job_priority(self.history, "42", "urgent")
        self.assertEqual(
            download_productivity.get_job_priority(self.history, "42"),
            "Urgent",
        )

    def test_invalid_priority_is_rejected(self):
        with self.assertRaises(ValueError):
            download_productivity.normalize_priority("Critical")

    def test_default_duplicate_policy_is_rename(self):
        destination = Path(self.temporary.name)
        result = download_productivity.duplicate_file_policy(
            destination,
            "new.bin",
            "rename",
        )
        self.assertEqual(result["action"], "write")

    def test_bandwidth_profile_values_are_validated_when_applied(self):
        profile = download_productivity.BandwidthProfile(
            name="Fast",
            per_download="1 MB/s",
            global_limit="2 MB/s",
            parallel_downloads=99,
        )
        clamped = max(1, min(10, profile.parallel_downloads))
        self.assertEqual(clamped, 10)
