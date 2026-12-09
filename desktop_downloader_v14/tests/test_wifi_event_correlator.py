"""Scenario tests for cross-log Wi-Fi event correlation."""
import unittest
from unittest import mock
from types import SimpleNamespace

import wifi_event_correlator as correlator


def event_xml(provider, event_id, timestamp="2026-12-09T01:02:03.000Z"):
    return (
        '<Event xmlns="http://schemas.microsoft.com/win/2004/08/events/event">'
        f'<System><Provider Name="{provider}"/><EventID>{event_id}</EventID>'
        f'<TimeCreated SystemTime="{timestamp}"/></System><EventData/></Event>'
    )


class WifiEventCorrelationTests(unittest.TestCase):
    def test_parses_dhcp_dns_and_adapter_providers_only(self):
        xml = (
            event_xml("Microsoft-Windows-Dhcp-Client", 1001)
            + event_xml("Microsoft-Windows-DNS-Client", 1014)
            + event_xml("Microsoft-Windows-NDIS", 10400)
            + event_xml("Unrelated-Provider", 42)
        )
        events = correlator.parse_infrastructure_events(xml, "System")
        self.assertEqual([event.category for event in events], ["dhcp", "dns", "adapter"])

    def test_rejects_malformed_xml(self):
        with self.assertRaisesRegex(ValueError, "malformed XML"):
            correlator.parse_infrastructure_events("<Event>", "System")

    def test_dhcp_event_near_disconnect_is_correlated(self):
        wlan = [SimpleNamespace(
            timestamp="2026-12-09T01:02:03+00:00", label="Disconnected",
            category="disconnect", ssid="Home", reason_code="8", event_id=8003,
        )]
        dhcp = correlator.parse_infrastructure_events(
            event_xml("Microsoft-Windows-Dhcp-Client", 1001), "System"
        )
        report = correlator.correlate_events(wlan, dhcp)
        self.assertEqual(len(report["correlated_events"]), 1)
        self.assertTrue(any("DHCP event occurred" in hint for hint in report["hints"]))

    def test_events_outside_three_minute_window_are_not_correlated(self):
        wlan = [SimpleNamespace(
            timestamp="2026-12-09T01:02:03+00:00", label="Failed",
            category="failure", ssid="", reason_code="", event_id=8002,
        )]
        far = correlator.parse_infrastructure_events(
            event_xml("Microsoft-Windows-Dhcp-Client", 1001,
                      "2026-12-09T01:10:03.000Z"), "System"
        )
        report = correlator.correlate_events(wlan, far)
        self.assertEqual(report["correlated_events"], [])
        self.assertTrue(any("No DHCP" in hint for hint in report["hints"]))

    def test_dns_is_not_misreported_as_radio_disconnect_cause(self):
        wlan = [SimpleNamespace(
            timestamp="2026-12-09T01:02:03+00:00", label="Disconnected",
            category="disconnect", ssid="", reason_code="", event_id=8003,
        )]
        dns = correlator.parse_infrastructure_events(
            event_xml("Microsoft-Windows-DNS-Client", 1014), "DNS"
        )
        report = correlator.correlate_events(wlan, dns)
        self.assertTrue(any("does not by itself explain a radio disconnect" in hint
                            for hint in report["hints"]))

    @mock.patch("wifi_event_correlator.platform.system", return_value="Linux")
    def test_non_windows_is_rejected(self, _platform):
        with self.assertRaises(correlator.WifiCorrelationUnavailable):
            correlator.read_diagnostic_timeline()


if __name__ == "__main__":
    unittest.main()
