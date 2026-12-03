"""Helpers for safe local HTTP fixtures in scraper tests."""
from __future__ import annotations

import ipaddress
from unittest import mock

import site_render_proxy


def allow_local_test_servers():
    """Permit loopback destinations only while a test module owns local HTTP fixtures.

    Production SafeProxy policy remains unchanged. Public and non-loopback addresses
    continue through the real allow-list check.
    """
    real_is_allowed = site_render_proxy.is_allowed

    def _allow(address: str, port: int) -> bool:
        try:
            if ipaddress.ip_address(address.split("%", 1)[0]).is_loopback:
                return True
        except ValueError:
            pass
        return real_is_allowed(address, port)

    return mock.patch.object(site_render_proxy, "is_allowed", side_effect=_allow)
