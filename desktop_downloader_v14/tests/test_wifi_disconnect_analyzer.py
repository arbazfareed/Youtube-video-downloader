"""Scenario tests for read-only Wi-Fi disconnect event analysis."""
import unittest

import wifi_disconnect_analyzer as analyzer


def event_xml(event_id, timestamp="2026-12-08T01:02:03.000Z", data=""):
    return (
        '<Event xmlns="http://schemas.microsoft.com/win/2004/08/events/event">'
        '<System><Provider Name="Microsoft-Windows-WLAN-AutoConfig"/>'
        f'<EventID>{event_id}</EventID><TimeCreated SystemTime="{timestamp}"/>'
        '</System><EventData>' + data + '</EventData></Event>'
    )


class WifiDisconnectAnalyzerTests(unittest.TestCase):
    def test_parses_disconnect_reason_and_ssid(self):
        xml = event_xml(8003, data='<Data Name="SSID">Home WiFi</Data>'
                        '<Data Name="ReasonCode">0x00000008</Data>')
        events = analyzer.parse_event_log(xml)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].category, "disconnect")
        self.assertEqual(events[0].ssid, "Home WiFi")
        self.assertEqual(events[0].reason_code, "0x00000008")

    def test_parses_adjacent_events(self):
        xml = event_xml(8001) + event_xml(11006)
        events = analyzer.parse_event_log(xml)
        self.assertEqual([item.event_id for item in events], [8001, 11006])

    def test_unknown_event_is_preserved(self):
        event = analyzer.parse_event_log(event_xml(99999))[0]
        self.assertEqual(event.category, "other")
        self.assertIn("99999", event.label)

    def test_malformed_xml_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "malformed XML"):
            analyzer.parse_event_log("<Event><System>")

    def test_empty_log_is_valid(self):
        self.assertEqual(analyzer.parse_event_log(""), [])

    def test_security_failure_produces_specific_hint(self):
        events = analyzer.parse_event_log(event_xml(11006))
        report = analyzer.analyze_events(events)
        self.assertEqual(report["failures"], 1)
        self.assertTrue(any("Security negotiation" in hint for hint in report["hints"]))

    def test_disconnects_are_counted_and_sorted_newest_first(self):
        old = event_xml(8003, "2026-12-01T00:00:00Z")
        new = event_xml(8003, "2026-12-08T00:00:00Z")
        report = analyzer.analyze_events(analyzer.parse_event_log(old + new))
        self.assertEqual(report["disconnects"], 2)
        self.assertEqual(report["events"][0].timestamp, "2026-12-08T00:00:00Z")

    def test_success_and_failure_are_not_claimed_as_single_cause(self):
        events = analyzer.parse_event_log(event_xml(8001) + event_xml(8002))
        report = analyzer.analyze_events(events)
        self.assertTrue(any("Both successful and failed" in hint for hint in report["hints"]))

    def test_no_events_gives_limited_history_caveat(self):
        report = analyzer.analyze_events([])
        self.assertTrue(any("does not prove" in hint for hint in report["hints"]))


if __name__ == "__main__":
    unittest.main()
