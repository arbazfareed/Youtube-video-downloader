import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))
import wifi_evil_twin_detection as detector


class EvilTwinDetectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "trusted.json"
        self.network = SimpleNamespace(
            name="HomeWiFi", bssids=("AA:BB:CC:DD:EE:01",),
            authentication="WPA2-Personal", encryption="CCMP",
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_normalizes_valid_bssid(self):
        self.assertEqual(detector.normalize_bssid("aa-bb-cc-dd-ee-01"), "AA:BB:CC:DD:EE:01")

    def test_rejects_malformed_bssid(self):
        self.assertIsNone(detector.normalize_bssid("not-a-bssid"))

    def test_trust_saves_only_valid_access_point_metadata(self):
        result = detector.trust_network(self.network, self.path)
        self.assertEqual(result["HomeWiFi"]["bssids"], ["AA:BB:CC:DD:EE:01"])
        self.assertTrue(self.path.exists())
        self.assertNotIn("password", self.path.read_text(encoding="utf-8").casefold())

    def test_save_is_readable_after_reload(self):
        detector.trust_network(self.network, self.path)
        self.assertEqual(detector.load_trusted_networks(self.path)["HomeWiFi"]["authentication"], "WPA2-Personal")

    def test_known_bssid_has_no_alert(self):
        trusted = {"HomeWiFi": {"bssids": ["AA:BB:CC:DD:EE:01"], "authentication": "WPA2-Personal", "encryption": "CCMP"}}
        self.assertEqual(detector.analyze([self.network], trusted), [])

    def test_unknown_bssid_warns_but_does_not_claim_attack(self):
        observed = SimpleNamespace(name="HomeWiFi", bssids=("AA:BB:CC:DD:EE:02",),
                                   authentication="WPA2-Personal", encryption="CCMP")
        trusted = {"HomeWiFi": {"bssids": ["AA:BB:CC:DD:EE:01"], "authentication": "WPA2-Personal", "encryption": "CCMP"}}
        findings = detector.analyze([observed], trusted)
        self.assertEqual(findings[0].level, "warning")
        self.assertIn("not proof", " ".join(detector.build_report(findings)).casefold())

    def test_security_downgrade_is_flagged(self):
        observed = SimpleNamespace(name="HomeWiFi", bssids=("AA:BB:CC:DD:EE:01",),
                                   authentication="Open", encryption="None")
        trusted = {"HomeWiFi": {"bssids": ["AA:BB:CC:DD:EE:01"], "authentication": "WPA2-Personal", "encryption": "CCMP"}}
        findings = detector.analyze([observed], trusted)
        self.assertEqual(findings[0].level, "critical")
        self.assertIn("downgrade", findings[0].summary.casefold())

    def test_new_bssid_and_downgrade_are_both_reported(self):
        observed = SimpleNamespace(name="HomeWiFi", bssids=("AA:BB:CC:DD:EE:02",),
                                   authentication="WPA", encryption="TKIP")
        trusted = {"HomeWiFi": {"bssids": ["AA:BB:CC:DD:EE:01"], "authentication": "WPA2-Personal", "encryption": "CCMP"}}
        findings = detector.analyze([observed], trusted)
        self.assertEqual({item.summary for item in findings},
                         {"Unrecognized access point", "Wi-Fi security downgrade detected"})

    def test_missing_bssid_requests_review(self):
        observed = SimpleNamespace(name="HomeWiFi", bssids=(),
                                   authentication="WPA2", encryption="CCMP")
        trusted = {"HomeWiFi": {"bssids": ["AA:BB:CC:DD:EE:01"], "authentication": "WPA2", "encryption": "CCMP"}}
        self.assertEqual(detector.analyze([observed], trusted)[0].level, "review")

    def test_network_without_baseline_is_reported_as_unverified(self):
        observed = SimpleNamespace(
            name="GuestWiFi", bssids=("AA:BB:CC:DD:EE:09",),
            authentication="WPA2-Personal", encryption="CCMP",
        )
        findings = detector.analyze([observed], {})
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].level, "info")
        self.assertEqual(findings[0].summary, "Not yet in trusted baseline")
        report = " ".join(detector.build_report(findings)).casefold()
        self.assertIn("not evidence of an attack", report)
        self.assertIn("trust selected network", report)

    def test_network_without_baseline_and_without_bssid_requests_detailed_scan(self):
        observed = SimpleNamespace(
            name="GuestWiFi", bssids=(),
            authentication="WPA2-Personal", encryption="CCMP",
        )
        findings = detector.analyze([observed], {})
        self.assertEqual(findings[0].level, "info")
        self.assertEqual(findings[0].bssid, "")
        self.assertIn("detailed access-point scan", findings[0].detail)

    def test_hidden_network_is_not_flagged(self):
        observed = SimpleNamespace(name="<Hidden network>", bssids=("AA:BB:CC:DD:EE:02",))
        self.assertEqual(detector.analyze([observed], {}), [])

    def test_trust_does_not_overwrite_existing_security_baseline(self):
        detector.trust_network(self.network, self.path)
        changed = SimpleNamespace(name="HomeWiFi", bssids=("AA:BB:CC:DD:EE:02",),
                                  authentication="Open", encryption="None")
        result = detector.trust_network(changed, self.path)
        self.assertEqual(result["HomeWiFi"]["authentication"], "WPA2-Personal")
        self.assertEqual(len(result["HomeWiFi"]["bssids"]), 2)

    def test_corrupt_store_fails_closed_to_empty_baseline(self):
        self.path.write_text("{broken", encoding="utf-8")
        self.assertEqual(detector.load_trusted_networks(self.path), {})

    def test_report_discloses_passive_scope(self):
        report = " ".join(detector.build_report([])).casefold()
        self.assertIn("not assessed as trusted or safe", report)


if __name__ == "__main__":
    unittest.main()
