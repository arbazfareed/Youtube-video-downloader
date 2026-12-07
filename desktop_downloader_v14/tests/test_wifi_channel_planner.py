"""Scenario tests for advisory Wi-Fi channel planning."""
import sys
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import wifi_channel_planner


class Network:
    def __init__(self, channel, signal="70%", bssids=()):
        self.channel = str(channel)
        self.signal = signal
        self.bssids = tuple(bssids)


class WifiChannelPlannerTests(unittest.TestCase):
    def test_24ghz_recommends_least_overlapping_standard_channel(self):
        networks = [Network(1, bssids=("a",)), Network(2, bssids=("b",)), Network(6, bssids=("c",))]
        result = wifi_channel_planner.analyze_channels(networks)
        self.assertEqual(result["recommended_24"], 11)
        self.assertEqual(result["total_24"], 3)

    def test_stronger_signal_has_greater_overlap_weight(self):
        networks = [Network(6, "95%", ("a",)), Network(1, "50%", ("b",))]
        result = wifi_channel_planner.analyze_channels(networks)
        self.assertGreater(result["scores_24"][6], result["scores_24"][1])

    def test_multiple_bssids_are_counted_as_access_points(self):
        result = wifi_channel_planner.analyze_channels([Network(36, "80%", ("a", "b", "c"))])
        self.assertEqual(result["total_5"], 3)
        self.assertEqual(result["counts_5"][36], 3)

    def test_5ghz_prefers_unobserved_common_channel(self):
        result = wifi_channel_planner.analyze_channels([Network(36), Network(40)])
        self.assertEqual(result["recommended_5"], 44)
        self.assertTrue(result["5ghz_channel_unused"])

    def test_unknown_channel_does_not_create_recommendation(self):
        result = wifi_channel_planner.analyze_channels([Network("unknown")])
        self.assertIsNone(result["recommended_24"])
        self.assertIsNone(result["recommended_5"])
        self.assertEqual(result["ignored"], 1)

    def test_report_discloses_advisory_limits_and_no_router_changes(self):
        report = " ".join(wifi_channel_planner.build_channel_plan([Network(6), Network(44)]))
        self.assertIn("cannot measure airtime", report)
        self.assertIn("does not log in to or modify your router", report)

    def test_empty_scan_is_handled(self):
        report = " ".join(wifi_channel_planner.build_channel_plan([]))
        self.assertIn("No 2.4 GHz", report)
        self.assertIn("No common 5 GHz", report)


if __name__ == "__main__":
    unittest.main()
