"""Tests for passive Wi-Fi Threat Watchtower history and alert lifecycle."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

import wifi_threat_watchtower as watchtower


class ThreatWatchtowerTests(unittest.TestCase):
    def test_first_observation_is_recorded_once(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.json"
            monitor = watchtower.ThreatWatchtower(lambda: {}, lambda *_: None, path=path)
            finding = SimpleNamespace(level="warning", title="Unknown AP",
                                      detail="BSSID changed", source="Nearby scan")
            result = {"findings": [finding]}
            first = monitor.process_result(result, "2026-12-09T10:00:00+00:00")
            second = monitor.process_result(result, "2026-12-09T10:00:30+00:00")
            self.assertEqual(len(first), 1)
            self.assertEqual(second, [])
            self.assertEqual(len(watchtower.load_history(path)), 1)

    def test_finding_reappearing_after_clear_is_recorded_again(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.json"
            monitor = watchtower.ThreatWatchtower(lambda: {}, lambda *_: None, path=path)
            item = {"level": "critical", "title": "Security downgrade", "detail": "Open",
                    "source": "WLAN scan"}
            self.assertEqual(len(monitor.process_result({"findings": [item]})), 1)
            self.assertEqual(monitor.process_result({"findings": []}), [])
            self.assertEqual(len(monitor.process_result({"findings": [item]})), 1)
            self.assertEqual(len(watchtower.load_history(path)), 2)

    def test_history_is_bounded_and_atomic_json_roundtrips(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.json"
            rows = [{"timestamp": str(i), "title": f"item-{i}"} for i in range(8)]
            watchtower.save_history(rows, path, limit=3)
            loaded = watchtower.load_history(path, limit=3)
            self.assertEqual([row["timestamp"] for row in loaded], ["5", "6", "7"])
            self.assertEqual(list(Path(folder).glob("*.tmp")), [])

    def test_invalid_history_is_ignored(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.json"
            path.write_text("{broken", encoding="utf-8")
            self.assertEqual(watchtower.load_history(path), [])

    def test_interval_is_clamped(self):
        monitor = watchtower.ThreatWatchtower(lambda: {}, lambda *_: None, interval_seconds=1)
        self.assertEqual(monitor.interval_seconds, 15)
        monitor = watchtower.ThreatWatchtower(lambda: {}, lambda *_: None, interval_seconds=99999)
        self.assertEqual(monitor.interval_seconds, 3600)

    def test_history_formatter_handles_empty(self):
        self.assertIn("No new threat findings", " ".join(watchtower.format_history([])))


if __name__ == "__main__":
    unittest.main()
