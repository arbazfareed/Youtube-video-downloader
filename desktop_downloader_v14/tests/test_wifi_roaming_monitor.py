"""Scenario tests for Wi-Fi access-point roaming observations."""
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import wifi_roaming_monitor as roaming


class WifiRoamingMonitorTests(unittest.TestCase):
    def overview(self, state="connected", ssid="Home", bssid="00:11:22:33:44:55",
                 channel="36", radio="802.11ac", signal="80%"):
        return type("Overview", (), {
            "state": state, "connected_ssid": ssid, "bssid": bssid,
            "channel": channel, "radio_type": radio, "signal": signal,
        })()

    def test_same_ssid_bssid_change_is_roaming(self):
        monitor = roaming.WifiRoamingMonitor()
        monitor.observe(self.overview())
        monitor.observe(self.overview(bssid="00:11:22:aa:bb:cc"))
        self.assertEqual(monitor.roam_count, 1)
        self.assertIn("Roamed within Home", monitor.events[-1])
        self.assertNotIn("00:11:22:33:44:55", monitor.events[-1])

    def test_ssid_change_is_network_switch_not_roaming(self):
        monitor = roaming.WifiRoamingMonitor()
        monitor.observe(self.overview())
        monitor.observe(self.overview(ssid="Guest", bssid="00:11:22:aa:bb:cc"))
        self.assertEqual(monitor.network_switch_count, 1)
        self.assertEqual(monitor.roam_count, 0)
        self.assertIn("Network changed from Home to Guest", monitor.events[-1])

    def test_disconnect_and_reconnect_are_recorded(self):
        monitor = roaming.WifiRoamingMonitor()
        monitor.observe(self.overview())
        monitor.observe(self.overview(state="disconnected"))
        monitor.observe(self.overview())
        self.assertIn("Connection lost", " ".join(monitor.events))
        self.assertIn("Connection restored", " ".join(monitor.events))

    def test_channel_and_radio_changes_are_reported(self):
        monitor = roaming.WifiRoamingMonitor()
        monitor.observe(self.overview())
        monitor.observe(self.overview(channel="149"))
        self.assertIn("Channel changed", monitor.events[-1])
        monitor.observe(self.overview(channel="149", radio="802.11ax"))
        self.assertIn("Radio type changed", monitor.events[-1])

    def test_history_is_bounded_and_report_is_informative(self):
        monitor = roaming.WifiRoamingMonitor(max_samples=3)
        for i in range(6):
            monitor.observe(self.overview(bssid=f"00:11:22:33:44:{i:02x}"))
        self.assertEqual(len(monitor.samples), 3)
        report = " ".join(monitor.report_lines())
        self.assertIn("same-network roaming events", report)
        self.assertIn("in memory only", report)

    def test_invalid_history_limit_is_rejected(self):
        with self.assertRaises(ValueError):
            roaming.WifiRoamingMonitor(max_samples=1)

    def test_timestamp_is_timezone_aware(self):
        monitor = roaming.WifiRoamingMonitor()
        sample = monitor.observe(
            self.overview(), datetime(2026, 1, 1, tzinfo=timezone.utc)
        )
        self.assertTrue(sample.timestamp.endswith("+00:00"))


if __name__ == "__main__":
    unittest.main()
