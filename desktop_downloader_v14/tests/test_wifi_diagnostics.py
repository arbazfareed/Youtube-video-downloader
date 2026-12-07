"""Scenario tests for read-only Wi-Fi diagnostics."""
import sys
import unittest
from pathlib import Path
BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
import site_wifi
import wifi_diagnostics as diagnostics


class WifiDiagnosticsTests(unittest.TestCase):
    def test_signal_strength_thresholds_and_missing_values(self):
        self.assertEqual(diagnostics.signal_assessment("92%")[0], "Strong")
        self.assertEqual(diagnostics.signal_assessment("65%")[0], "Moderate")
        self.assertEqual(diagnostics.signal_assessment("40%")[0], "Weak")
        self.assertEqual(diagnostics.signal_assessment("12%")[0], "Very weak")
        self.assertEqual(diagnostics.signal_assessment("Unknown")[0], "Unknown")

    def test_24ghz_channel_counts_are_observations_not_claims(self):
        nearby = [
            site_wifi.WifiNearbyNetwork(name="Home", channel="6"),
            site_wifi.WifiNearbyNetwork(name="A", channel="6"),
            site_wifi.WifiNearbyNetwork(name="B", channel="5"),
            site_wifi.WifiNearbyNetwork(name="C", channel="11"),
            site_wifi.WifiNearbyNetwork(name="D", channel="36"),
        ]
        result = diagnostics.channel_observations("6", nearby, "Home")
        self.assertEqual(result["band"], "2.4 GHz")
        self.assertEqual(result["same_channel"], 1)
        self.assertEqual(result["nearby_channels"], 1)
        self.assertIn("do not prove interference", result["note"])

    def test_5ghz_channel_only_counts_exact_channel(self):
        nearby = [
            site_wifi.WifiNearbyNetwork(name="A", channel="36"),
            site_wifi.WifiNearbyNetwork(name="B", channel="40"),
        ]
        result = diagnostics.channel_observations("36", nearby)
        self.assertEqual(result["same_channel"], 1)
        self.assertEqual(result["nearby_channels"], 0)

    def test_invalid_channel_returns_unknown(self):
        result = diagnostics.channel_observations("", [])
        self.assertEqual(result["band"], "Unknown")
        self.assertIsNone(result["same_channel"])

    def test_disconnected_report_gives_safe_reconnection_steps(self):
        overview = site_wifi.WifiOverview(networks=[], state="disconnected")
        report = diagnostics.build_diagnostics(overview, [])
        joined = " ".join(report)
        self.assertIn("Not connected", joined)
        self.assertIn("airplane mode", joined)
        self.assertNotIn("interference detected", joined.casefold())

    def test_connected_report_explains_link_rate_and_limits(self):
        overview = site_wifi.WifiOverview(
            networks=[], state="connected", connected_ssid="Home",
            signal="48%", radio_type="802.11ac", channel="36",
            receive_rate="433", transmit_rate="390",
            authentication="WPA2-Personal", cipher="CCMP",
        )
        joined = " ".join(diagnostics.build_diagnostics(overview, []))
        self.assertIn("Weak", joined)
        self.assertIn("not an internet speed test", joined)
        self.assertIn("does not", joined)


if __name__ == "__main__":
    unittest.main()
