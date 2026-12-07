"""Scenario tests for the in-memory Wi-Fi stability monitor."""
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_wifi
import wifi_stability


class WifiStabilityTests(unittest.TestCase):
    def sample(self, state="connected", signal="80%"):
        return site_wifi.WifiOverview(
            networks=[], state=state, connected_ssid="Home" if state == "connected" else "",
            signal=signal,
        )

    def test_initial_connected_sample_and_report(self):
        monitor = wifi_stability.WifiStabilityMonitor()
        monitor.observe(self.sample(), datetime(2026, 1, 1, tzinfo=timezone.utc))
        report = " ".join(monitor.report_lines())
        self.assertIn("Connected", report)
        self.assertIn("80%", report)
        self.assertIn("in memory", report)

    def test_disconnect_and_reconnect_are_recorded(self):
        monitor = wifi_stability.WifiStabilityMonitor()
        monitor.observe(self.sample())
        monitor.observe(self.sample("disconnected", ""))
        monitor.observe(self.sample())
        events = " ".join(monitor.events)
        self.assertIn("Connection lost", events)
        self.assertIn("Connection restored", events)

    def test_large_signal_change_is_recorded_but_small_change_is_not(self):
        monitor = wifi_stability.WifiStabilityMonitor()
        monitor.observe(self.sample(signal="80%"))
        monitor.observe(self.sample(signal="72%"))
        self.assertEqual(len(monitor.events), 1)
        monitor.observe(self.sample(signal="55%"))
        self.assertIn("decreased by 17", monitor.events[-1])

    def test_missing_signal_does_not_create_false_change(self):
        monitor = wifi_stability.WifiStabilityMonitor()
        monitor.observe(self.sample(signal="Unknown"))
        monitor.observe(self.sample(signal="45%"))
        self.assertEqual(len(monitor.events), 1)

    def test_sample_and_event_history_is_bounded(self):
        monitor = wifi_stability.WifiStabilityMonitor(max_samples=3)
        for value in range(10):
            monitor.observe(self.sample(signal=f"{80 - value}%"))
        self.assertEqual(monitor.sample_count, 3)
        self.assertLessEqual(len(monitor.events), 3)

    def test_invalid_history_limit_is_rejected(self):
        with self.assertRaises(ValueError):
            wifi_stability.WifiStabilityMonitor(max_samples=1)


if __name__ == "__main__":
    unittest.main()
