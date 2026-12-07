"""Scenario tests for the bounded Wi-Fi speed and latency monitor."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import wifi_speed_monitor as monitor


class WifiSpeedMonitorTests(unittest.TestCase):
    def test_parses_windows_ping_replies(self):
        output = (
            "Reply from 1.1.1.1: bytes=32 time=10ms TTL=57\n"
            "Reply from 1.1.1.1: bytes=32 time<1ms TTL=57\n"
            "Request timed out."
        )
        self.assertEqual(monitor.parse_ping_samples(output), [10.0, 1.0])

    def test_parses_unix_ping_time_format(self):
        self.assertEqual(monitor.parse_ping_samples("64 bytes from host: icmp_seq=1 ttl=55 time=12.4 ms"), [12.4])

    def test_summarizes_latency_jitter_and_packet_loss(self):
        result = monitor.summarize_ping([10, 14, 12], attempted=5)
        self.assertEqual(result["average_ms"], 12.0)
        self.assertEqual(result["jitter_ms"], 3.0)
        self.assertEqual(result["packet_loss_percent"], 40.0)

    def test_empty_ping_does_not_invent_latency(self):
        result = monitor.summarize_ping([], attempted=5)
        self.assertIsNone(result["average_ms"])
        self.assertIsNone(result["jitter_ms"])
        self.assertEqual(result["packet_loss_percent"], 100.0)

    def test_transfer_rate_uses_bits_and_seconds(self):
        self.assertEqual(monitor.transfer_mbps(1_000_000, 1), 8.0)
        self.assertIsNone(monitor.transfer_mbps(0, 1))
        self.assertIsNone(monitor.transfer_mbps(100, 0))

    def test_disconnected_wifi_skips_network_transfers(self):
        with patch.object(monitor, "_ping_sample") as ping, patch.object(monitor, "_download_sample") as down, patch.object(monitor, "_upload_sample") as up:
            result = monitor.run_speed_test(connected=False)
        ping.assert_not_called()
        down.assert_not_called()
        up.assert_not_called()
        self.assertEqual(result["status"], "wifi_disconnected")

    def test_download_upload_results_and_partial_failure(self):
        with patch.object(monitor, "_ping_sample", return_value=monitor.summarize_ping([8, 10])), patch.object(monitor, "_download_sample", return_value=(monitor.DOWNLOAD_BYTES, 2.0)), patch.object(monitor, "_upload_sample", side_effect=OSError("upload unavailable")):
            result = monitor.run_speed_test(connected=True)
        self.assertEqual(result["download_mbps"], round(monitor.DOWNLOAD_BYTES * 8 / 2 / 1_000_000, 2))
        self.assertIsNone(result["upload_mbps"])
        self.assertEqual(result["status"], "partial")
        self.assertIn("upload unavailable", result["upload_error"])

    def test_report_discloses_transfer_amount_and_limitations(self):
        result = {
            "connected": True, "download_mbps": 50.0, "upload_mbps": 10.0,
            "download_bytes": monitor.DOWNLOAD_BYTES, "upload_bytes": monitor.UPLOAD_BYTES,
            "ping": monitor.summarize_ping([10, 12, 11]),
        }
        report = " ".join(monitor.build_report(result))
        self.assertIn("internet measurements, not the Wi-Fi link rate", report)
        self.assertIn("MiB downloaded", report)
        self.assertIn("not a guaranteed ISP speed", report)


if __name__ == "__main__":
    unittest.main()
