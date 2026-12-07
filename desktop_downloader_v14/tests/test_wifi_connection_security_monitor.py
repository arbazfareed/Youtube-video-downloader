import sys
import unittest
from unittest import mock
from pathlib import Path
from types import SimpleNamespace

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

import wifi_connection_security_monitor as monitor
import site_wifi


class WifiConnectionSecurityMonitorTests(unittest.TestCase):
    def setUp(self):
        self.trusted = {
            "HomeWiFi": {
                "bssids": ["AA:BB:CC:DD:EE:01"],
                "authentication": "WPA2-Personal",
                "encryption": "CCMP",
            }
        }
        self.good = monitor.WifiConnectionSnapshot(
            True, "HomeWiFi", "AA:BB:CC:DD:EE:01", "WPA2-Personal", "CCMP"
        )

    def test_snapshot_reads_connected_metadata(self):
        overview = SimpleNamespace(
            state="connected", connected_ssid="HomeWiFi", bssid="aa-bb-cc-dd-ee-01",
            authentication="WPA2-Personal", cipher="CCMP",
        )
        snapshot = monitor.snapshot_from_overview(overview)
        self.assertEqual(snapshot.bssid, "AA:BB:CC:DD:EE:01")
        self.assertEqual(snapshot.ssid, "HomeWiFi")

    def test_network_overview_exposes_connected_bssid(self):
        interface = """
    State                  : connected
    SSID                   : HomeWiFi
    BSSID                  : aa:bb:cc:dd:ee:01
    Authentication         : WPA2-Personal
    Cipher                 : CCMP
"""
        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi, "_run", side_effect=[interface, ""]):
            overview = site_wifi.get_network_overview()
        self.assertEqual(overview.bssid, "aa:bb:cc:dd:ee:01")

    def test_snapshot_disconnected_does_not_leak_stale_fields(self):
        overview = SimpleNamespace(
            state="disconnected", connected_ssid="Old", bssid="AA:BB:CC:DD:EE:01",
            authentication="WPA2", cipher="CCMP",
        )
        snapshot = monitor.snapshot_from_overview(overview)
        self.assertFalse(snapshot.connected)
        self.assertEqual(snapshot.ssid, "")

    def test_known_trusted_connection_has_no_findings(self):
        self.assertEqual(monitor.analyze_trusted_connection(self.good, self.trusted), [])

    def test_unrecognized_connected_bssid_warns(self):
        changed = monitor.WifiConnectionSnapshot(
            True, "HomeWiFi", "AA:BB:CC:DD:EE:99", "WPA2-Personal", "CCMP"
        )
        findings = monitor.analyze_trusted_connection(changed, self.trusted)
        self.assertEqual(findings[0].level, "warning")
        self.assertIn("mesh", findings[0].detail)

    def test_open_network_is_security_downgrade(self):
        changed = monitor.WifiConnectionSnapshot(
            True, "HomeWiFi", "AA:BB:CC:DD:EE:01", "Open", "None"
        )
        findings = monitor.analyze_trusted_connection(changed, self.trusted)
        self.assertEqual(findings[0].level, "critical")
        self.assertIn("downgrade", findings[0].title.casefold())

    def test_wpa_tkip_is_weaker_than_wpa2_ccmp(self):
        changed = monitor.WifiConnectionSnapshot(
            True, "HomeWiFi", "AA:BB:CC:DD:EE:01", "WPA-Personal", "TKIP"
        )
        findings = monitor.analyze_trusted_connection(changed, self.trusted)
        self.assertEqual(findings[0].level, "warning")

    def test_unknown_security_does_not_create_false_downgrade(self):
        changed = monitor.WifiConnectionSnapshot(
            True, "HomeWiFi", "AA:BB:CC:DD:EE:01", "", ""
        )
        self.assertEqual(monitor.analyze_trusted_connection(changed, self.trusted), [])

    def test_untrusted_network_is_not_called_safe(self):
        changed = monitor.WifiConnectionSnapshot(
            True, "GuestWiFi", "AA:BB:CC:DD:EE:02", "WPA2", "CCMP"
        )
        findings = monitor.analyze_trusted_connection(changed, self.trusted)
        self.assertEqual(findings[0].level, "info")
        self.assertIn("No safety verdict", findings[0].detail)

    def test_bssid_transition_is_logged_once_per_transition(self):
        tracker = monitor.WifiConnectionSecurityMonitor()
        tracker.observe(self.good, self.trusted)
        changed = monitor.WifiConnectionSnapshot(
            True, "HomeWiFi", "AA:BB:CC:DD:EE:99", "WPA2-Personal", "CCMP"
        )
        tracker.observe(changed, self.trusted)
        tracker.observe(changed, self.trusted)
        titles = [item.title for item in tracker.events]
        self.assertEqual(titles.count("Connected access point changed"), 1)

    def test_security_downgrade_during_session_is_logged(self):
        tracker = monitor.WifiConnectionSecurityMonitor()
        tracker.observe(self.good, self.trusted)
        changed = monitor.WifiConnectionSnapshot(
            True, "HomeWiFi", "AA:BB:CC:DD:EE:01", "Open", "None"
        )
        tracker.observe(changed, self.trusted)
        self.assertTrue(any(item.title == "Live Wi-Fi security downgrade" for item in tracker.events))

    def test_disconnect_and_reconnect_are_logged(self):
        tracker = monitor.WifiConnectionSecurityMonitor()
        tracker.observe(self.good, self.trusted)
        tracker.observe(monitor.WifiConnectionSnapshot(False), self.trusted)
        tracker.observe(self.good, self.trusted)
        self.assertIn("Wi-Fi connection lost", [item.title for item in tracker.events])
        self.assertIn("Wi-Fi connection restored", [item.title for item in tracker.events])

    def test_network_switch_is_logged(self):
        tracker = monitor.WifiConnectionSecurityMonitor()
        tracker.observe(self.good, self.trusted)
        changed = monitor.WifiConnectionSnapshot(
            True, "OtherNetwork", "AA:BB:CC:DD:EE:02", "WPA2", "CCMP"
        )
        tracker.observe(changed, self.trusted)
        self.assertIn("Connected network changed", [item.title for item in tracker.events])

    def test_event_history_is_bounded(self):
        tracker = monitor.WifiConnectionSecurityMonitor(max_events=2)
        tracker.observe(monitor.WifiConnectionSnapshot(False))
        tracker.observe(self.good)
        tracker.observe(monitor.WifiConnectionSnapshot(False))
        self.assertLessEqual(len(tracker.events), 2)

    def test_report_explains_scope_and_limitations(self):
        tracker = monitor.WifiConnectionSecurityMonitor()
        tracker.observe(self.good, self.trusted)
        report = " ".join(tracker.report_lines()).casefold()
        self.assertIn("cannot authenticate a router", report)
        self.assertIn("cleared when the window closes", report)

    def test_invalid_event_limit_is_rejected(self):
        with self.assertRaises(ValueError):
            monitor.WifiConnectionSecurityMonitor(max_events=0)


if __name__ == "__main__":
    unittest.main()
