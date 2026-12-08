"""Scenario tests for bounded path-MTU diagnostics."""
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import wifi_path_mtu_diagnostic as mtu


class PathMtuDiagnosticTests(unittest.TestCase):
    def test_rejects_urls_and_shell_injection(self):
        for target in ("https://example.com", "1.1.1.1 & whoami", "", "bad host"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                mtu.validate_target(target)

    def test_accepts_ipv4_and_hostname_but_rejects_unsupported_ipv6(self):
        self.assertEqual(mtu.validate_target("1.1.1.1"), "1.1.1.1")
        self.assertEqual(mtu.validate_target("dns.google"), "dns.google")
        with self.assertRaisesRegex(ValueError, "IPv4 targets only"):
            mtu.validate_target("2001:4860:4860::8888")

    def test_all_sizes_pass_reports_1500_byte_lower_bound(self):
        calls = []
        result = mtu.run_mtu_diagnostic(
            "1.1.1.1",
            runner=lambda host, size: calls.append((host, size)) or SimpleNamespace(returncode=0),
        )
        self.assertEqual(result.status, "at_least_1500")
        self.assertEqual(len(calls), 8)
        self.assertTrue(all(host == "1.1.1.1" for host, _size in calls))
        self.assertTrue(all(host == "1.1.1.1" for host, _size in calls))
        self.assertEqual(result.lower_bound, 1500)

    def test_small_pass_large_fail_reports_cautious_size_limit(self):
        def runner(_host, size):
            return SimpleNamespace(returncode=0 if size <= 1300 else 1)
        result = mtu.run_mtu_diagnostic("1.1.1.1", runner=runner)
        self.assertEqual(result.status, "possible_size_limit")
        self.assertEqual(result.lower_bound, 1328)
        self.assertEqual(result.upper_bound, 1427)
        self.assertIn("may indicate", result.detail)

    def test_baseline_failure_is_inconclusive(self):
        result = mtu.run_mtu_diagnostic(
            "example.com", runner=lambda _host, _size: SimpleNamespace(returncode=1)
        )
        self.assertEqual(result.status, "inconclusive")
        self.assertIsNone(result.lower_bound)

    def test_partial_replies_are_inconclusive(self):
        counts = {}
        def runner(_host, size):
            counts[size] = counts.get(size, 0) + 1
            return SimpleNamespace(returncode=0 if size != 1300 or counts[size] == 1 else 1)
        result = mtu.run_mtu_diagnostic("example.com", runner=runner)
        self.assertEqual(result.status, "inconclusive")
        self.assertIn("inconsistent", result.detail)

    def test_later_success_after_failure_is_inconclusive(self):
        def runner(_host, size):
            return SimpleNamespace(returncode=0 if size in (1200, 1400, 1472) else 1)
        result = mtu.run_mtu_diagnostic("example.com", runner=runner)
        self.assertEqual(result.status, "inconclusive")

    def test_runner_timeout_is_reported_not_raised(self):
        def runner(_host, _size):
            raise subprocess.TimeoutExpired("ping", 2)
        result = mtu.run_mtu_diagnostic("example.com", runner=runner)
        self.assertEqual(result.status, "inconclusive")
        self.assertIn("could not run", result.detail)

    def test_report_discloses_icmp_limitations(self):
        result = mtu.run_mtu_diagnostic(
            "1.1.1.1", runner=lambda _host, _size: SimpleNamespace(returncode=0)
        )
        report = " ".join(mtu.build_report(result))
        self.assertIn("Don't Fragment", report)
        self.assertIn("ICMP may be blocked", report)
        self.assertIn("does not change MTU settings", report)


if __name__ == "__main__":
    unittest.main()
