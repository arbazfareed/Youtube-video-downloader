"""Scenario tests for passive Wi-Fi interference-pattern estimates."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import wifi_interference_intelligence as feature


class InterferenceIntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "history.json"

    def tearDown(self):
        self.temp.cleanup()

    def test_scan_persists_only_aggregate_channel_data(self):
        rows = [
            {"name": "PrivateHome", "bssids": ("00:11:22:33:44:55",), "channel": "6", "signal": "85%"},
            {"name": "Neighbour", "bssids": ("00:11:22:33:44:66",), "channel": "6", "signal": "65%"},
        ]
        sample = feature.summarize_environment(rows, "2026-01-01T00:00:00+00:00")
        feature.save_sample(sample, self.path)
        raw = self.path.read_text(encoding="utf-8")
        self.assertNotIn("PrivateHome", raw)
        self.assertNotIn("00:11:22:33:44:55", raw)
        self.assertEqual(feature.load_history(self.path)[0]["channels"]["6"]["count"], 2)

    def test_invalid_channel_and_signal_are_ignored_safely(self):
        sample = feature.summarize_environment([{"channel": "unknown", "signal": "n/a"}])
        self.assertEqual(sample["channels"], {})
        self.assertEqual(feature.assess_congestion(sample)["level"], "unknown")

    def test_same_channel_density_increases_score(self):
        crowded = feature.summarize_environment([
            {"channel": "1", "signal": "90%"},
            {"channel": "1", "signal": "75%"},
            {"channel": "1", "signal": "65%"},
            {"channel": "1", "signal": "55%"},
        ])
        sparse = feature.summarize_environment([{"channel": "1", "signal": "90%"}])
        self.assertGreater(feature.assess_congestion(crowded)["score"],
                           feature.assess_congestion(sparse)["score"])

    def test_24ghz_adjacent_channels_are_weighted_but_distant_are_not(self):
        self.assertGreater(feature._overlap_weight(1, 3), feature._overlap_weight(1, 11))
        self.assertEqual(feature._overlap_weight(1, 11), 0)

    def test_5ghz_only_same_channel_is_counted(self):
        self.assertEqual(feature._overlap_weight(36, 36), 1)
        self.assertEqual(feature._overlap_weight(36, 40), 0)

    def test_quality_correlation_requires_repeated_paired_observations(self):
        base = "2026-01-01T00:"
        scans = []
        quality = []
        for minute in (0, 5, 10):
            timestamp = base + f"{minute:02d}:00+00:00"
            scans.append(feature.summarize_environment(
                [{"channel": "6", "signal": "90%"} for _ in range(4)], timestamp))
            quality.append({"timestamp": timestamp, "ping_average_ms": 140, "packet_loss_percent": 8})
        result = feature.correlate_quality(scans, quality)
        self.assertEqual(result["matched"], 3)
        self.assertEqual(result["poor_quality_matches"], 3)
        self.assertIn("correlation", result["finding"])

    def test_quality_outside_time_window_is_not_matched(self):
        scan = feature.summarize_environment([{"channel": "1", "signal": "80%"}],
                                             "2026-01-01T00:00:00+00:00")
        result = feature.correlate_quality([scan], [
            {"timestamp": "2026-01-01T02:00:00+00:00", "ping_average_ms": 200}
        ])
        self.assertEqual(result["matched"], 0)

    def test_history_is_bounded_and_malformed_records_ignored(self):
        for index in range(feature.MAX_SAMPLES + 5):
            stamp = f"2026-01-{1 + index // 24:02d}T{index % 24:02d}:00:00+00:00"
            sample = feature.summarize_environment([{"channel": "11", "signal": "60%"}], stamp)
            feature.save_sample(sample, self.path)
        self.assertEqual(len(feature.load_history(self.path)), feature.MAX_SAMPLES)
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        payload["samples"].append({"timestamp": "bad", "channels": [], "access_point_count": 1})
        self.path.write_text(json.dumps(payload), encoding="utf-8")
        self.assertEqual(len(feature.load_history(self.path)), feature.MAX_SAMPLES)

    def test_malformed_history_returns_empty_list(self):
        self.path.write_text("{bad", encoding="utf-8")
        self.assertEqual(feature.load_history(self.path), [])


if __name__ == "__main__":
    unittest.main()
