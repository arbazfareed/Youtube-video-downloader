import json
import subprocess
import unittest
from dataclasses import asdict
from unittest.mock import patch

from wifi_diagnostics import wifi_diagnostics as diagnostics


INTERFACES = """There is 1 interface on the system:

    Name                   : Wi-Fi
    Description            : Test wireless adapter
    GUID                   : ignored
    Physical address       : 00:11:22:33:44:55
    State                  : connected
    SSID                   : Home Network
    BSSID                  : 00:11:22:33:44:66
    Network type           : Infrastructure
    Radio type             : 802.11ax
    Authentication         : WPA2-Personal
    Cipher                 : CCMP
    Channel                : 36
    Receive rate (Mbps)    : 866.7
    Transmit rate (Mbps)   : 780
    Signal                 : 82%
"""

NEARBY_NETWORKS = """There are 2 networks currently visible.

    SSID 1 : Home Network
        Network type            : Infrastructure
        Authentication          : WPA2-Personal
        Encryption              : CCMP
        BSSID 1                 : 00:11:22:33:44:66
             Signal             : 82%
             Radio type         : 802.11ax
             Channel            : 36
    BSSID 2                 : 00:11:22:33:44:77
         Signal             : 51%
         Radio type         : 802.11ac
         Channel            : 36

    SSID 2 : Guest
        Network type            : Infrastructure
        Authentication          : WPA3-Personal
        Encryption              : CCMP
        BSSID 1                 : aa:bb:cc:dd:ee:ff
             Signal             : 57%
             Radio type         : 802.11ac
             Channel            : 36
"""


class ParsingTests(unittest.TestCase):
    def test_interface_parser_returns_link_details_without_adapter_identifiers(self):
        link = diagnostics.parse_interface_output(INTERFACES)

        self.assertEqual(link.ssid, "Home Network")
        self.assertEqual(link.signal_percent, 82)
        self.assertEqual(link.channel, 36)
        self.assertEqual(link.authentication, "WPA2-Personal")
        self.assertEqual(link.receive_rate_mbps, 866.7)
        serialized = json.dumps(asdict(link)).casefold()
        self.assertNotIn("bssid", serialized)
        self.assertNotIn("physical address", serialized)

    def test_interface_parser_prefers_the_connected_interface(self):
        text = INTERFACES.replace(
            "There is 1 interface on the system:",
            "There are 2 interfaces on the system:",
        ).replace(
            "    Name                   : Wi-Fi",
            "    Name                   : Disconnected adapter\n"
            "    State                  : disconnected\n\n"
            "    Name                   : Wi-Fi",
            1,
        )

        self.assertEqual(diagnostics.parse_interface_output(text).ssid, "Home Network")

    def test_interface_parser_explains_missing_interface_data(self):
        with self.assertRaisesRegex(diagnostics.DiagnosticError, "no wireless interface"):
            diagnostics.parse_interface_output("No wireless interfaces found.")

    def test_nearby_parser_omits_bssids(self):
        networks = diagnostics.parse_networks_output(NEARBY_NETWORKS)

        self.assertEqual(len(networks), 3)
        self.assertEqual(networks[0].ssid, "Home Network")
        self.assertEqual(networks[1].channel, 36)
        self.assertEqual(networks[1].ssid, "Home Network")
        self.assertNotIn(
            "bssid", json.dumps([asdict(network) for network in networks]).casefold()
        )


class ReportTests(unittest.TestCase):
    def test_report_summarizes_channel_density_and_security(self):
        link = diagnostics.parse_interface_output(INTERFACES)
        nearby = diagnostics.parse_networks_output(NEARBY_NETWORKS)

        report = diagnostics.build_report(link, nearby)

        self.assertEqual(report.security_rating, "good")
        self.assertEqual(report.health_score, 82)
        self.assertEqual(report.channel_counts, {36: 3})
        self.assertEqual(report.same_channel_radios, 3)

    def test_weak_signal_and_open_security_produce_advice(self):
        link = diagnostics.WifiLink(
            state="connected",
            ssid="Guest",
            authentication="Open",
            cipher="None",
            signal_percent=25,
            radio_type="802.11n",
            channel=6,
            receive_rate_mbps=None,
            transmit_rate_mbps=None,
        )

        report = diagnostics.build_report(link, [])

        self.assertIn("insecure or unknown", report.security_rating)
        self.assertTrue(any("Signal is weak" in item for item in report.recommendations))
        self.assertTrue(any("WPA2-AES or WPA3" in item for item in report.recommendations))

    def test_disconnected_link_has_no_score_and_clear_guidance(self):
        link = diagnostics.WifiLink(
            state="disconnected",
            ssid=None,
            authentication=None,
            cipher=None,
            signal_percent=None,
            radio_type=None,
            channel=None,
            receive_rate_mbps=None,
            transmit_rate_mbps=None,
        )

        report = diagnostics.build_report(link, [])

        self.assertIsNone(report.health_score)
        self.assertIn("Connect through Windows Wi-Fi settings.", report.recommendations[0])

    def test_connected_link_without_signal_does_not_get_a_health_score(self):
        link = diagnostics.WifiLink(
            state="connected",
            ssid="Home Network",
            authentication="WPA2-Personal",
            cipher="CCMP",
            signal_percent=None,
            radio_type="802.11ax",
            channel=36,
            receive_rate_mbps=None,
            transmit_rate_mbps=None,
        )

        self.assertIsNone(diagnostics.build_report(link, []).health_score)


class CollectionTests(unittest.TestCase):
    @patch.object(diagnostics.os, "name", "nt")
    @patch.object(diagnostics.subprocess, "run")
    def test_collection_uses_only_read_only_netsh_queries(self, run):
        run.side_effect = [
            subprocess.CompletedProcess([], 0, stdout=INTERFACES, stderr=""),
            subprocess.CompletedProcess([], 0, stdout=NEARBY_NETWORKS, stderr=""),
        ]

        report = diagnostics.collect_report()

        self.assertEqual(run.call_args_list[0].args[0], ["netsh", "wlan", "show", "interfaces"])
        self.assertEqual(
            run.call_args_list[1].args[0],
            ["netsh", "wlan", "show", "networks", "mode=bssid"],
        )
        serialized = json.dumps(asdict(report))
        self.assertNotIn("Key Content", serialized)
        self.assertNotIn("00:11:22:33:44:66", serialized)

    @patch.object(diagnostics.os, "name", "nt")
    @patch.object(diagnostics.subprocess, "run")
    def test_collection_surfaces_native_netsh_error(self, run):
        run.return_value = subprocess.CompletedProcess(
            [], 1, stdout="The wireless interface is not present.", stderr=""
        )

        with self.assertRaisesRegex(
            diagnostics.DiagnosticError, "wireless interface is not present"
        ):
            diagnostics.collect_report(scan_nearby=False)

    @patch.object(diagnostics.os, "name", "nt")
    @patch.object(diagnostics.subprocess, "run")
    def test_collection_explains_windows_location_permission_error(self, run):
        run.return_value = subprocess.CompletedProcess(
            [], 1, stdout="Network shell commands need location permission.", stderr=""
        )

        with self.assertRaisesRegex(diagnostics.DiagnosticError, "Enable Location services"):
            diagnostics.collect_report(scan_nearby=False)

    @patch.object(diagnostics.os, "name", "posix")
    def test_collection_refuses_non_windows_hosts(self):
        with self.assertRaisesRegex(diagnostics.DiagnosticError, "supports Windows only"):
            diagnostics.collect_report()


if __name__ == "__main__":
    unittest.main()
