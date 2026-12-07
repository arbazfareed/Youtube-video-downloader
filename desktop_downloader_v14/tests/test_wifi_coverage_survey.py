"""Scenario tests for the manual Wi-Fi coverage survey."""
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import wifi_coverage_survey as survey


class WifiCoverageSurveyTests(unittest.TestCase):
    def test_signal_parser_handles_valid_and_invalid_values(self):
        self.assertEqual(survey.parse_signal_percent("Signal : 82%"), 82)
        self.assertEqual(survey.parse_signal_percent("0 %"), 0)
        self.assertIsNone(survey.parse_signal_percent(""))
        self.assertIsNone(survey.parse_signal_percent("101%"))
        self.assertIsNone(survey.parse_signal_percent("unknown"))

    def test_samples_are_grouped_case_insensitively_by_location(self):
        tool = survey.WifiCoverageSurvey()
        tool.add_sample("Living room", "80%", "Home")
        tool.add_sample(" living ROOM ", "60%", "Home")
        result = tool.summaries()
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["location"], "Living room")
        self.assertEqual(result[0]["samples"], 2)
        self.assertEqual(result[0]["average"], 70.0)
        self.assertEqual(result[0]["median"], 70.0)
        self.assertEqual(result[0]["quality"], "Good")

    def test_report_identifies_weak_coverage(self):
        tool = survey.WifiCoverageSurvey()
        tool.add_sample("Back bedroom", "25%", "Home")
        report = "\n".join(tool.report_lines())
        self.assertIn("Weak-coverage locations: Back bedroom", report)
        self.assertIn("not a calibrated dBm", report)

    def test_invalid_location_and_signal_are_rejected(self):
        tool = survey.WifiCoverageSurvey()
        with self.assertRaises(ValueError):
            tool.add_sample("  ", "70%")
        with self.assertRaises(ValueError):
            tool.add_sample("Office", "unknown")
        with self.assertRaises(ValueError):
            tool.add_sample("x" * 61, "70%")

    def test_history_is_bounded_and_clear_removes_all_samples(self):
        tool = survey.WifiCoverageSurvey(max_samples=2)
        for value in (50, 60, 70):
            tool.add_sample("Office", f"{value}%")
        self.assertEqual(len(tool.samples), 2)
        self.assertEqual(tool.summaries()[0]["average"], 65.0)
        tool.clear()
        self.assertEqual(tool.samples, [])
        self.assertIn("No locations measured", " ".join(tool.report_lines()))

    def test_invalid_sample_limit_is_rejected(self):
        with self.assertRaises(ValueError):
            survey.WifiCoverageSurvey(max_samples=0)

    def test_timestamp_is_normalized_to_timezone_aware_iso(self):
        tool = survey.WifiCoverageSurvey()
        sample = tool.add_sample(
            "Hall", "45%", timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc)
        )
        self.assertTrue(sample.timestamp.endswith("+00:00"))


if __name__ == "__main__":
    unittest.main()
