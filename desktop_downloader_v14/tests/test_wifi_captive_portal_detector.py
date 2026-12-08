"""Scenario tests for the read-only Wi-Fi captive portal detector."""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import wifi_captive_portal_detector as detector


class CaptivePortalDetectorTests(unittest.TestCase):
    def test_expected_connectivity_response(self):
        self.assertEqual(detector.classify_probe(status_code=200, body="Success"), "expected")

    def test_unexpected_content_suggests_interception(self):
        self.assertEqual(detector.classify_probe(status_code=200, body="<html>Sign in</html>"), "unexpected_content")

    def test_redirect_is_detected_without_following_it(self):
        self.assertEqual(detector.classify_probe(status_code=302, redirect_host="login.example"), "redirected")

    def test_transport_error_is_not_misreported_as_portal(self):
        self.assertEqual(detector.classify_probe(status_code=None, error="TimeoutError"), "error")

    def test_results_prioritize_redirect_or_intercepted_content(self):
        self.assertEqual(detector.classify_results([
            {"outcome": "expected"}, {"outcome": "redirected"},
        ]), "portal_suspected")

    def test_one_expected_endpoint_is_enough_for_no_portal_result(self):
        self.assertEqual(detector.classify_results([
            {"outcome": "expected"}, {"outcome": "error"},
        ]), "no_portal_detected")

    def test_all_failed_probes_are_inconclusive(self):
        self.assertEqual(detector.classify_results([
            {"outcome": "error"}, {"outcome": "error"},
        ]), "inconclusive")

    def test_run_detection_checks_both_known_endpoints(self):
        fake = Mock(side_effect=[
            {"outcome": "expected", "name": "Windows"},
            {"outcome": "error", "name": "Apple"},
        ])
        result = detector.run_detection(probe=fake)
        self.assertEqual(result["status"], "no_portal_detected")
        self.assertEqual(fake.call_count, 2)

    def test_report_warns_before_user_enters_credentials(self):
        report = " ".join(detector.build_report({
            "status": "portal_suspected",
            "probes": [{"name": "Windows", "outcome": "redirected", "redirect_host": "login.example"}],
        }))
        self.assertIn("Do not enter sensitive information", report)
        self.assertIn("no redirect was followed", report)

    def test_report_does_not_claim_portal_when_checks_fail(self):
        report = " ".join(detector.build_report({
            "status": "inconclusive",
            "probes": [{"name": "Windows", "outcome": "error", "error": "TimeoutError"}],
        }))
        self.assertIn("inconclusive", report)
        self.assertNotIn("captive portal was detected", report)


if __name__ == "__main__":
    unittest.main()
