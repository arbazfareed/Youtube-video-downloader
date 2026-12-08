"""Scenario tests for evidence-based Wi-Fi problem prediction."""
import sys, unittest
from datetime import datetime, timezone
from pathlib import Path
BASE=Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path: sys.path.insert(0,str(BASE))
import wifi_problem_predictor as predictor

class WifiProblemPredictorTests(unittest.TestCase):
    def observation(self, **changes):
        row={"connected":True,"ssid":"Home","signal_percent":80,"dns_ok":True,"ping_replies":5,"ping_average_ms":25,"health_status":"online"}
        row.update(changes); return row
    def test_healthy_samples_low_risk(self):
        m=predictor.WifiProblemPredictor()
        for _ in range(5): m.observe(self.observation())
        self.assertEqual(m.assessment()["risk"],"low")
    def test_repeated_weak_signal(self):
        m=predictor.WifiProblemPredictor()
        for _ in range(4): m.observe(self.observation(signal_percent=25))
        self.assertIn(m.assessment()["risk"],{"medium","high"})
        self.assertTrue(m.assessment()["recommendations"])
    def test_repeated_dns_failures(self):
        m=predictor.WifiProblemPredictor()
        for _ in range(3): m.observe(self.observation(dns_ok=False))
        self.assertTrue(any("DNS" in x for x in m.assessment()["findings"]))
    def test_one_failed_ping_is_not_outage(self):
        m=predictor.WifiProblemPredictor(); m.observe(self.observation(ping_replies=0))
        self.assertEqual(m.assessment()["risk"],"low")
        self.assertFalse(any("disconnected" in x for x in m.assessment()["findings"]))
    def test_repeated_high_latency(self):
        m=predictor.WifiProblemPredictor()
        for value in (220,240,30,210): m.observe(self.observation(ping_average_ms=value))
        self.assertTrue(any("latency" in x.casefold() for x in m.assessment()["findings"]))
    def test_disconnect_reconnect_timeline(self):
        m=predictor.WifiProblemPredictor(); m.observe(self.observation())
        m.observe(self.observation(connected=False,signal_percent=None)); m.observe(self.observation())
        self.assertTrue(any("disconnected" in x for x in m.events))
        self.assertTrue(any("reconnected" in x for x in m.events))
    def test_signal_drop(self):
        m=predictor.WifiProblemPredictor()
        for value in (90,60,85): m.observe(self.observation(signal_percent=value))
        self.assertTrue(any("signal drops" in x.casefold() for x in m.assessment()["findings"]))
    def test_bounded_history_and_timestamp(self):
        m=predictor.WifiProblemPredictor(max_samples=3)
        first=m.observe(self.observation(),datetime(2026,1,1,tzinfo=timezone.utc))
        for _ in range(5): m.observe(self.observation())
        self.assertEqual(len(m.samples),3); self.assertTrue(first.timestamp.endswith("+00:00"))
    def test_invalid_limit(self):
        with self.assertRaises(ValueError): predictor.WifiProblemPredictor(max_samples=1)
    def test_report_caveats(self):
        m=predictor.WifiProblemPredictor(); m.observe(self.observation())
        report=" ".join(m.report_lines()).casefold()
        self.assertIn("not a guaranteed prediction",report); self.assertIn("in-memory only",report)
        self.assertIn("failed ping alone is not proof",report)

if __name__=="__main__": unittest.main()
