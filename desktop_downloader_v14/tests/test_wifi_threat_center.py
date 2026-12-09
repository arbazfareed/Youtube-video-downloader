"""Tests for the unified Wi-Fi threat assessment center."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

import wifi_threat_center as center


class WifiThreatCenterTests(unittest.TestCase):
    def setUp(self):
        self.overview = SimpleNamespace(
            networks=[SimpleNamespace(name="Home", authentication="WPA2-Personal", cipher="CCMP")],
            state="connected", connected_ssid="Home",
            authentication="WPA2-Personal", cipher="CCMP",
        )
        self.trusted = {
            "Home": {
                "bssids": ["AA:BB:CC:DD:EE:01"],
                "authentication": "WPA2-Personal",
                "encryption": "CCMP",
            }
        }

    def test_clean_trusted_network_scores_zero(self):
        nearby = [SimpleNamespace(
            name="Home", bssids=("AA:BB:CC:DD:EE:01",),
            authentication="WPA2-Personal", encryption="CCMP",
        )]
        result = center.assess(self.overview, nearby, self.trusted)
        self.assertEqual(result["verdict"], "NO ISSUE DETECTED")
        self.assertEqual(result["risk_score"], 0)
        self.assertEqual(result["critical"], 0)

    def test_open_nearby_access_point_and_unknown_bssid_raise_risk(self):
        nearby = [SimpleNamespace(
            name="Home", bssids=("AA:BB:CC:DD:EE:99",),
            authentication="Open", encryption="None",
        )]
        result = center.assess(self.overview, nearby, self.trusted)
        self.assertEqual(result["critical"], 1)
        self.assertEqual(result["warnings"], 1)
        self.assertEqual(result["risk_score"], 58)
        self.assertEqual(result["verdict"], "HIGH RISK")

    def test_no_trusted_baseline_is_not_misreported_as_safe(self):
        result = center.assess(self.overview, [], {})
        self.assertEqual(result["risk_score"], None)
        self.assertEqual(result["verdict"], "INSUFFICIENT BASELINE")

    def test_saved_open_profile_is_reported(self):
        overview = SimpleNamespace(
            networks=[SimpleNamespace(name="Cafe", authentication="Open", cipher="None")],
            connected_ssid="", authentication="", cipher="",
        )
        result = center.assess(overview, [], {})
        self.assertEqual(result["critical"], 1)
        self.assertEqual(result["risk_score"], 40)

    def test_score_is_capped(self):
        overview = SimpleNamespace(
            networks=[SimpleNamespace(name=f"Open{i}", authentication="Open", cipher="None")
                      for i in range(5)],
            connected_ssid="", authentication="", cipher="",
        )
        result = center.assess(overview, [], {})
        self.assertEqual(result["risk_score"], 100)

    def test_report_explains_limits_and_privacy(self):
        result = center.assess(self.overview, [], {})
        report = " ".join(center.build_report(result)).casefold()
        self.assertIn("does not authenticate routers", report)
        self.assertIn("no wi-fi passwords", report)
        self.assertIn("no trusted baseline", report)


if __name__ == "__main__":
    unittest.main()
