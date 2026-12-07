"""Scenario tests for the read-only Wi-Fi internet health checker."""
import sys
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import wifi_internet_health as health


class WifiInternetHealthTests(unittest.TestCase):
    def test_parses_windows_ping_replies_and_average_latency(self):
        parsed = health.parse_ping_output(
            "Reply from 1.1.1.1: bytes=32 time=10ms TTL=57\n"
            "Reply from 1.1.1.1: bytes=32 time<1ms TTL=57\n"
            "Request timed out."
        )
        self.assertEqual(parsed["replies"], 2)
        self.assertEqual(parsed["average_ms"], 5.5)

    def test_parses_no_replies_without_inventing_latency(self):
        parsed = health.parse_ping_output("Request timed out.\nDestination host unreachable.")
        self.assertEqual(parsed, {"replies": 0, "average_ms": None})

    def test_classifies_disconnected_wifi_first(self):
        self.assertEqual(
            health.classify_health(connected=False, dns_ok=True, ping_replies=3),
            "wifi_disconnected",
        )

    def test_classifies_both_checks_successful(self):
        self.assertEqual(
            health.classify_health(connected=True, dns_ok=True, ping_replies=2),
            "online",
        )

    def test_distinguishes_dns_failure_when_ping_works(self):
        self.assertEqual(
            health.classify_health(connected=True, dns_ok=False, ping_replies=1),
            "dns_problem_or_blocked",
        )

    def test_does_not_claim_offline_when_only_icmp_fails(self):
        self.assertEqual(
            health.classify_health(connected=True, dns_ok=True, ping_replies=0),
            "icmp_blocked_or_route_issue",
        )
        report = " ".join(health.build_report({
            "status": "icmp_blocked_or_route_issue", "dns_ok": True,
            "ping_replies": 0, "ping_average_ms": None,
        }))
        self.assertIn("does not prove the internet is offline", report)

    def test_report_handles_both_checks_failing(self):
        report = " ".join(health.build_report({
            "status": "internet_or_dns_unavailable", "dns_ok": False,
            "dns_error": "DNS lookup did not return a successful result.",
            "ping_replies": 0, "ping_average_ms": None,
        }))
        self.assertIn("both checks failed", report)
        self.assertIn("No router settings were changed", report)

    def test_disconnected_report_does_not_claim_internet_failure(self):
        report = " ".join(health.build_report({
            "status": "wifi_disconnected", "dns_ok": None,
            "ping_replies": 0, "ping_average_ms": None,
        }))
        self.assertIn("not currently connected to Wi-Fi", report)
        self.assertNotIn("both checks failed", report)


if __name__ == "__main__":
    unittest.main()
