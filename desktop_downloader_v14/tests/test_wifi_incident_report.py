"""Tests for privacy-conscious Wi-Fi incident report export."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import wifi_incident_report as report_export


class WifiIncidentReportTests(unittest.TestCase):
    def sample(self):
        return {
            "days": 7, "total": 2, "failures": 1, "disconnects": 1, "successes": 0,
            "correlation_window_seconds": 180,
            "events": [SimpleNamespace(
                timestamp="2026-12-09T01:02:03Z", label="Disconnected",
                source="WLAN", provider="Microsoft-Windows-WLAN-AutoConfig",
                ssid="PrivateHome", reason_code="8", category="disconnect", event_id=8003,
                bssid="aa:bb:cc:dd:ee:ff", ip_address="192.0.2.10",
            )],
            "correlated_events": [],
            "hints": ["Review DHCP events."],
            "warnings": [],
            "raw_xml": "<Event>secret</Event>",
        }

    def test_redacts_network_names_and_excludes_unapproved_fields(self):
        payload = report_export.build_export_payload(
            self.sample(), generated_at="2026-12-09T00:00:00Z"
        )
        event = payload["events"][0]
        self.assertEqual(event["ssid"], "[redacted]")
        self.assertNotIn("bssid", event)
        self.assertNotIn("ip_address", event)
        self.assertNotIn("raw_xml", payload)
        self.assertFalse(payload["privacy"]["raw_event_xml_included"])

    def test_explicit_nonredacted_export_keeps_ssid_only(self):
        payload = report_export.build_export_payload(
            self.sample(), redact_network_names=False,
            generated_at="2026-12-09T00:00:00Z",
        )
        self.assertEqual(payload["events"][0]["ssid"], "PrivateHome")
        self.assertNotIn("bssid", payload["events"][0])

    def test_export_writes_valid_json_atomically(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "incident.json"
            result = report_export.export_report(
                self.sample(), target
            )
            loaded = json.loads(result.read_text(encoding="utf-8"))
            self.assertEqual(loaded["summary"]["disconnects"], 1)
            self.assertEqual(loaded["events"][0]["ssid"], "[redacted]")
            self.assertEqual(sorted(p.name for p in Path(directory).iterdir()),
                             ["incident.json"])

    def test_rejects_wrong_extension_without_creating_file(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "incident.txt"
            with self.assertRaisesRegex(ValueError, r"\.json"):
                report_export.export_report(self.sample(), target)
            self.assertFalse(target.exists())

    def test_rejects_invalid_event_collections(self):
        with self.assertRaisesRegex(ValueError, "event collections"):
            report_export.build_export_payload({"events": None})


if __name__ == "__main__":
    unittest.main()
