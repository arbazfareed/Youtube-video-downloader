import sys
import unittest
from pathlib import Path
from unittest.mock import patch

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

import wifi_dns_profile_manager as manager


class WifiDnsProfileManagerTests(unittest.TestCase):
    def test_parse_interface_list_and_deduplicate(self):
        self.assertEqual(manager.parse_interfaces('["Wi-Fi","Ethernet","wi-fi"]'), ["Wi-Fi", "Ethernet"])

    def test_parse_empty_dns_means_dhcp(self):
        self.assertEqual(manager.parse_dns_settings('{"interface":"Wi-Fi","servers":[]}'),
                         {"interface": "Wi-Fi", "servers": []})

    def test_parse_dns_normalizes_addresses(self):
        self.assertEqual(manager.parse_dns_settings(
            '{"interface":"Wi-Fi","servers":["001.001.001.001","8.8.8.8"]}')["servers"],
            ["1.1.1.1", "8.8.8.8"])

    def test_rejects_invalid_and_ipv6_dns(self):
        for values in (["not-an-ip"], ["2001:4860:4860::8888"], ["1.1.1.1", "1.1.1.1"]):
            with self.subTest(values=values), self.assertRaises(ValueError):
                manager.validate_dns_servers(values)

    def test_rejects_more_than_four_dns_servers(self):
        with self.assertRaisesRegex(ValueError, "four"):
            manager.validate_dns_servers(["1.1.1.1", "8.8.8.8", "9.9.9.9", "4.2.2.2", "208.67.222.222"])

    def test_rejects_control_characters_in_interface(self):
        with self.assertRaises(ValueError):
            manager.read_dns_settings("Wi-Fi\nSet-DnsClientServerAddress")

    def test_windows_guard(self):
        with patch.object(manager.platform, "system", return_value="Linux"):
            with self.assertRaises(manager.WifiDnsProfileError):
                manager.list_wifi_interfaces()

    def test_apply_uses_snapshot_and_rolls_back_on_write_failure(self):
        before = {"interface": "Wi-Fi", "servers": ["1.1.1.1"]}
        with patch.object(manager.platform, "system", return_value="Windows"), \
             patch.object(manager, "read_dns_settings", side_effect=[before, before]), \
             patch.object(manager, "_write_dns_settings", side_effect=RuntimeError("access denied")) as write:
            with self.assertRaisesRegex(manager.WifiDnsProfileError, "previous IPv4 DNS configuration was restored"):
                manager.apply_dns_profile("Wi-Fi", ["8.8.8.8"])
        self.assertEqual(write.call_count, 2)
        self.assertEqual(write.call_args_list[1].args, ("Wi-Fi", ["1.1.1.1"]))

    def test_apply_restores_dhcp_when_empty_list_selected(self):
        before = {"interface": "Wi-Fi", "servers": ["1.1.1.1"]}
        after = {"interface": "Wi-Fi", "servers": []}
        with patch.object(manager.platform, "system", return_value="Windows"), \
             patch.object(manager, "read_dns_settings", side_effect=[before, after]), \
             patch.object(manager, "_write_dns_settings") as write:
            self.assertEqual(manager.apply_dns_profile("Wi-Fi", []), after)
        write.assert_called_once_with("Wi-Fi", [])

    def test_noop_does_not_write(self):
        current = {"interface": "Wi-Fi", "servers": ["1.1.1.1"]}
        with patch.object(manager.platform, "system", return_value="Windows"), \
             patch.object(manager, "read_dns_settings", return_value=current), \
             patch.object(manager, "_write_dns_settings") as write:
            self.assertEqual(manager.apply_dns_profile("Wi-Fi", ["1.1.1.1"]), current)
        write.assert_not_called()

    def test_dns_resolution_reports_addresses(self):
        with patch.object(manager.socket, "getaddrinfo", return_value=[
            (2, 1, 6, "", ("93.184.216.34", 0)),
            (2, 1, 6, "", ("93.184.216.34", 0)),
        ]):
            self.assertEqual(manager.test_dns_resolution(), ["93.184.216.34"])

    def test_dns_resolution_failure_is_clear(self):
        with patch.object(manager.socket, "getaddrinfo", side_effect=OSError("no resolver")):
            with self.assertRaisesRegex(manager.WifiDnsProfileError, "DNS resolution failed"):
                manager.test_dns_resolution()


if __name__ == "__main__":
    unittest.main()
