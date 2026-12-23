import os
import tempfile
import unittest
from pathlib import Path
from fastapi import HTTPException
from fastapi.testclient import TestClient

from fastapi.security import HTTPAuthorizationCredentials

import api
import premium_platform
import site_batch
from license_manager import KNOWN_FEATURES


class PremiumPlatformTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.store = premium_platform.TeamUsageStore(
            Path(self.temporary.name) / "usage.sqlite3",
        )

    def test_team_usage_tracks_calls_jobs_and_bytes(self):
        calls = self.store.add_call("Engineering")
        jobs = self.store.add_job("Engineering")
        bytes_used = self.store.add_bytes("Engineering", 2048)

        self.assertEqual(calls["api_calls"], 1)
        self.assertEqual(jobs["jobs"], 1)
        self.assertEqual(bytes_used["bytes_used"], 2048)
        self.assertEqual(self.store.snapshot("Engineering")["jobs"], 1)

    def test_quota_reservation_is_atomic(self):
        reserved, snapshot = self.store.reserve_job("Engineering", 2)
        self.assertTrue(reserved)
        reserved, snapshot = self.store.reserve_job("Engineering", 2)
        self.assertTrue(reserved)
        reserved, snapshot = self.store.reserve_job("Engineering", 2)
        self.assertFalse(reserved)
        self.assertEqual(snapshot["jobs"], 2)

    def test_team_key_authorization_and_quota(self):
        previous = os.environ.get("SMART_DOWNLOADER_TEAM_KEYS")
        os.environ["SMART_DOWNLOADER_TEAM_KEYS"] = (
            '[{"name":"Engineering","key":"team-secret","monthly_limit":2}]'
        )
        self.addCleanup(
            lambda: (
                os.environ.pop("SMART_DOWNLOADER_TEAM_KEYS", None)
                if previous is None
                else os.environ.__setitem__("SMART_DOWNLOADER_TEAM_KEYS", previous)
            )
        )

        team_name, error = premium_platform.authorize_team_key(
            self.store,
            "team-secret",
        )
        self.assertEqual(team_name, "Engineering")
        self.assertIsNone(error)

        self.store.add_job("Engineering")
        self.store.add_job("Engineering")
        team_name, error = premium_platform.authorize_team_key(
            self.store,
            "team-secret",
        )
        self.assertIsNone(team_name)
        self.assertIn("quota", error.lower())

    def test_api_authorization_accepts_the_owner_bearer_token(self):
        credentials = HTTPAuthorizationCredentials(
            scheme="Bearer",
            credentials=api._TOKEN,
        )
        result = api._authorized(credentials)
        self.assertEqual(result, "owner")

    def test_usage_endpoint_is_available_to_the_owner(self):
        with TestClient(api.app) as client:
            response = client.get(
                "/usage",
                headers={"Authorization": f"Bearer {api._TOKEN}"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn("month", response.json())

    def test_api_authorization_rejects_an_unknown_key(self):
        credentials = HTTPAuthorizationCredentials(
            scheme="Bearer",
            credentials="not-a-team-key",
        )
        with self.assertRaises(HTTPException) as raised:
            api._authorized(credentials)
        self.assertIn(raised.exception.status_code, (401, 429))

    def test_api_output_byte_counter_counts_downloaded_files(self):
        output = Path(self.temporary.name) / "download"
        output.mkdir()
        (output / "first.bin").write_bytes(b"12345")
        (output / "second.bin").write_bytes(b"123")
        job = api.ApiJob(
            "api-output",
            api.JobRequest(url="https://example.test/file", output=str(output)),
        )
        self.assertEqual(api._count_output_bytes(job), 8)

    def test_large_batch_limit_is_above_the_old_limit(self):
        self.assertGreaterEqual(site_batch.MAX_BATCH_SITES, 5000)
        self.assertGreaterEqual(site_batch.MAX_WORKERS, 12)

    def test_premium_platform_features_are_registered(self):
        for feature in (
            "api_team_usage",
            "large_scale_batch",
            "ocr_document_workflows",
            "advanced_exports",
            "professional_exports",
            "advanced_extraction",
            "unattended_scheduler",
        ):
            self.assertIn(feature, KNOWN_FEATURES)
