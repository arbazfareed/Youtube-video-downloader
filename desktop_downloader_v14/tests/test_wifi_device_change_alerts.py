import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))
import wifi_device_change_alerts as alerts


class DeviceChangeAlertTests(unittest.TestCase):
    def setUp(self):
        self.a = {"ip_address": "192.168.1.2", "mac_address": "aa-bb-cc-dd-ee-01", "entry_type": "dynamic"}
        self.b = {"ip_address": "192.168.1.3", "mac_address": "AA:BB:CC:DD:EE:02", "entry_type": "dynamic"}

    def test_identical_snapshots_have_no_changes(self):
        result = alerts.compare_snapshots([self.a], [self.a])
        self.assertEqual(result["newly_seen"], [])
        self.assertEqual(result["no_longer_seen"], [])
        self.assertEqual(result["ip_changes"], [])

    def test_new_device_is_detected_by_mac(self):
        result = alerts.compare_snapshots([self.a], [self.a, self.b])
        self.assertEqual([x["mac_address"] for x in result["newly_seen"]], ["AA:BB:CC:DD:EE:02"])

    def test_missing_device_is_reported_as_no_longer_visible(self):
        result = alerts.compare_snapshots([self.a, self.b], [self.a])
        self.assertEqual([x["mac_address"] for x in result["no_longer_seen"]], ["AA:BB:CC:DD:EE:02"])

    def test_ip_change_for_same_mac_is_not_new_device(self):
        changed = dict(self.a, ip_address="192.168.1.20")
        result = alerts.compare_snapshots([self.a], [changed])
        self.assertEqual(result["newly_seen"], [])
        self.assertEqual(result["no_longer_seen"], [])
        self.assertEqual(result["ip_changes"][0]["old_ip"], "192.168.1.2")
        self.assertEqual(result["ip_changes"][0]["new_ip"], "192.168.1.20")

    def test_mac_format_is_normalized(self):
        result = alerts.compare_snapshots([self.a], [{"ip_address": "192.168.1.2", "mac_address": "AA:BB:CC:DD:EE:01"}])
        self.assertEqual(result["newly_seen"], [])

    def test_invalid_records_are_ignored(self):
        result = alerts.compare_snapshots([{"ip_address": "1.2.3.4", "mac_address": "bad"}], [self.a])
        self.assertEqual(result["baseline_count"], 0)
        self.assertEqual(result["current_count"], 1)

    def test_report_explains_limits(self):
        result = alerts.compare_snapshots([self.a], [self.a, self.b])
        report = " ".join(alerts.build_report(result)).casefold()
        self.assertIn("not proof of an intruder", report)
        self.assertIn("not a complete router client list", report)
        self.assertIn("only while this window is open", report)

    def test_empty_snapshots_are_handled(self):
        result = alerts.compare_snapshots([], [])
        self.assertEqual(result["baseline_count"], 0)
        self.assertIn("No changes", " ".join(alerts.build_report(result)))


if __name__ == "__main__":
    unittest.main()
