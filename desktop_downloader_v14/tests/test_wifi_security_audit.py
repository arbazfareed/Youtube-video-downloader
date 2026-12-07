import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))
import wifi_security_audit as audit


class WifiSecurityAuditTests(unittest.TestCase):
    def test_open_network_is_critical(self):
        self.assertEqual(audit.assess_security("Cafe", "Open", "None").level, "critical")

    def test_wep_is_critical(self):
        self.assertEqual(audit.assess_security("Legacy", "WPA", "WEP").level, "critical")

    def test_legacy_wpa_warns(self):
        self.assertEqual(audit.assess_security("Old", "WPA-Personal", "TKIP").level, "warning")

    def test_tkip_warns_even_with_wpa2(self):
        self.assertEqual(audit.assess_security("Old", "WPA2-Personal", "TKIP").level, "warning")

    def test_wpa2_aes_good_baseline(self):
        self.assertEqual(audit.assess_security("Home", "WPA2-Personal", "CCMP").level, "good")

    def test_wpa3_good(self):
        self.assertEqual(audit.assess_security("Home", "WPA3-Personal", "GCMP").level, "good")

    def test_unknown_details_are_not_assumed_safe(self):
        self.assertEqual(audit.assess_security("Unknown", "", "").level, "unknown")

    def test_wpa2_unknown_cipher_requests_review(self):
        self.assertEqual(audit.assess_security("Home", "WPA2-Personal", "").level, "review")

    def test_overview_audits_saved_profiles_and_connected_profile_once(self):
        overview = SimpleNamespace(
            networks=[SimpleNamespace(name="Home", authentication="WPA2-Personal", cipher="AES")],
            connected_ssid="Home", authentication="WPA2-Personal", cipher="AES",
        )
        findings = audit.audit_overview(overview)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].level, "good")

    def test_connected_network_added_if_not_in_saved_profiles(self):
        overview = SimpleNamespace(networks=[], connected_ssid="Guest",
                                   authentication="Open", cipher="None")
        findings = audit.audit_overview(overview)
        self.assertEqual(findings[0].network, "Guest")
        self.assertEqual(findings[0].level, "critical")

    def test_report_discloses_scope_and_no_password_access(self):
        report = " ".join(audit.build_report([audit.assess_security("Home", "WPA3", "AES")]))
        self.assertIn("not a router configuration scan", report)
        self.assertIn("No Wi-Fi passwords", report)


if __name__ == "__main__":
    unittest.main()
