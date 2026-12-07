import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))
import wifi_profile_privacy_audit as audit


class WifiProfilePrivacyAuditTests(unittest.TestCase):
    def test_auto_connect_to_non_broadcast_network_warns(self):
        finding = audit.assess_profile("Hidden", "Connect automatically",
                                       "Connect even if this network is not broadcasting")
        self.assertEqual(finding.level, "warning")
        self.assertIn("auto-connect", finding.advice)

    def test_regular_auto_connect_requests_review(self):
        finding = audit.assess_profile("Home", "Connect automatically",
                                       "Connect only if this network is broadcasting")
        self.assertEqual(finding.level, "review")

    def test_manual_connection_is_user_controlled(self):
        finding = audit.assess_profile("Home", "Connect manually",
                                       "Connect only if this network is broadcasting")
        self.assertEqual(finding.level, "good")

    def test_manual_with_automatic_switch_requests_review(self):
        finding = audit.assess_profile("Home", "Connect manually", "",
                                       "Switch to more preferred networks")
        self.assertEqual(finding.level, "review")

    def test_missing_connection_mode_is_unknown(self):
        self.assertEqual(audit.assess_profile("Unknown", "", "").level, "unknown")

    def test_unrecognized_mode_is_unknown(self):
        self.assertEqual(audit.assess_profile("Unknown", "Some future mode", "").level, "unknown")

    def test_audit_reads_only_available_profile_metadata(self):
        profiles = [SimpleNamespace(name="Cafe", connection_mode="Connect automatically",
                                    network_broadcast="Connect only if this network is broadcasting",
                                    auto_switch="Do not switch to other networks")]
        self.assertEqual(audit.audit_profiles(profiles)[0].level, "review")

    def test_report_discloses_read_only_scope_and_no_credentials(self):
        report = " ".join(audit.build_report([audit.assess_profile("Home", "Connect manually", "")]))
        self.assertIn("does not change Windows settings", report)
        self.assertIn("No Wi-Fi passwords", report)


if __name__ == "__main__":
    unittest.main()
