"""Scenario tests for passive Wi-Fi environment drift intelligence."""
import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import wifi_environment_drift as drift


class EnvironmentDriftTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "drift.json"
        self.engine = drift.EnvironmentDrift(self.path)
        self.ap = {"name": "Home", "bssids": ("00:11:22:33:44:55",),
                   "channel": "36", "authentication": "WPA2-Personal",
                   "encryption": "CCMP", "signal": "80%"}

    def tearDown(self):
        self.temp.cleanup()

    def test_baseline_hashes_identity_and_does_not_persist_names_or_bssid(self):
        self.engine.establish_baseline([self.ap], timestamp="2026-01-01T00:00:00+00:00")
        raw = self.path.read_text(encoding="utf-8")
        self.assertNotIn("Home", raw)
        self.assertNotIn("00:11:22:33:44:55", raw)
        self.assertEqual(len(self.engine.state["baseline"]), 1)

    def test_monitoring_requires_user_established_baseline(self):
        with self.assertRaises(ValueError):
            self.engine.observe([self.ap])

    def test_new_access_point_requires_three_consecutive_observations(self):
        self.engine.establish_baseline([self.ap])
        extra = dict(self.ap, bssids=("00:11:22:33:44:66",))
        self.assertEqual(self.engine.observe([self.ap, extra]), [])
        self.assertEqual(self.engine.observe([self.ap, extra]), [])
        events = self.engine.observe([self.ap, extra])
        self.assertEqual([e["kind"] for e in events], ["new_access_point"])

    def test_transient_new_access_point_is_not_alerted(self):
        self.engine.establish_baseline([self.ap])
        extra = dict(self.ap, bssids=("00:11:22:33:44:66",))
        self.engine.observe([self.ap, extra])
        self.engine.observe([self.ap])
        self.engine.observe([self.ap])
        self.assertFalse(any(e["kind"] == "new_access_point" for e in self.engine.state["events"]))

    def test_channel_change_requires_two_consecutive_scans(self):
        self.engine.establish_baseline([self.ap])
        changed = dict(self.ap, channel="149")
        self.assertEqual(self.engine.observe([changed]), [])
        events = self.engine.observe([changed])
        self.assertIn("channel_change", [e["kind"] for e in events])

    def test_security_downgrade_requires_confirmation(self):
        self.engine.establish_baseline([self.ap])
        weaker = dict(self.ap, authentication="Open", encryption="None")
        self.assertEqual(self.engine.observe([weaker]), [])
        events = self.engine.observe([weaker])
        self.assertIn("security_downgrade", [e["kind"] for e in events])

    def test_signal_drift_requires_three_scans(self):
        self.engine.establish_baseline([self.ap])
        changed = dict(self.ap, signal="40%")
        self.engine.observe([changed])
        self.engine.observe([changed])
        events = self.engine.observe([changed])
        self.assertIn("signal_drift", [e["kind"] for e in events])

    def test_missing_access_point_requires_three_scans_and_reappearance_resets(self):
        self.engine.establish_baseline([self.ap])
        self.engine.observe([])
        self.engine.observe([])
        events = self.engine.observe([])
        self.assertIn("access_point_missing", [e["kind"] for e in events])
        self.engine.observe([self.ap])
        self.assertNotIn("access_point_missing", [e["kind"] for e in self.engine.observe([])])

    def test_connection_loss_and_recovery_are_correlated_in_timeline(self):
        self.engine.establish_baseline([self.ap], connected=True)
        events = self.engine.observe([self.ap], connected=False)
        self.assertIn("connection_loss", [e["kind"] for e in events])
        events = self.engine.observe([self.ap], connected=True)
        self.assertIn("connection_restored", [e["kind"] for e in events])

    def test_state_roundtrips_and_is_bounded(self):
        self.engine.establish_baseline([self.ap])
        for i in range(220):
            self.engine._event("test", f"event-{i}", "detail", "2026-01-01T00:00:00+00:00")
        self.engine._save()
        loaded = drift.EnvironmentDrift(self.path)
        self.assertEqual(len(loaded.state["events"]), drift.MAX_EVENTS)
        self.assertTrue(loaded.has_baseline)

    def test_hidden_or_invalid_access_point_is_not_stored(self):
        with self.assertRaises(ValueError):
            self.engine.establish_baseline([{"name": "<Hidden network>", "bssids": ()}])

    def test_malformed_history_is_ignored(self):
        self.path.write_text("{broken", encoding="utf-8")
        loaded = drift.EnvironmentDrift(self.path)
        self.assertFalse(loaded.has_baseline)
        self.assertEqual(loaded.state["baseline"], {})
        self.assertEqual(loaded.state["events"], [])
        with self.assertRaises(ValueError):
            loaded.observe([self.ap])

    def test_missing_or_wrong_shaped_history_returns_complete_empty_state(self):
        self.path.write_text('{"unexpected": true}', encoding="utf-8")
        loaded = drift.EnvironmentDrift(self.path)
        self.assertFalse(loaded.has_baseline)
        self.assertEqual(loaded.state["baseline"], {})
        self.assertEqual(loaded.state["observations"], 0)

    def test_invalid_observation_counter_does_not_break_history_loading(self):
        self.path.write_text(
            '{"baseline": {}, "events": [], "observations": "not-a-number"}',
            encoding="utf-8",
        )
        loaded = drift.EnvironmentDrift(self.path)
        self.assertFalse(loaded.has_baseline)
        self.assertEqual(loaded.state["observations"], 0)


if __name__ == "__main__":
    unittest.main()
