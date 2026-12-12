"""Regression tests for the resilient nearby Wi-Fi scan path."""

import site_wifi


def test_nearby_scan_uses_shared_broadcast_scanner(monkeypatch):
    calls = []
    network = site_wifi.WifiNearbyNetwork(name="Home", saved_on_this_pc=True)
    monkeypatch.setattr(site_wifi, "is_supported", lambda: True)
    monkeypatch.setattr(site_wifi, "list_profile_names", lambda: ["Home"])
    monkeypatch.setattr(
        site_wifi, "scan_broadcast_networks",
        lambda saved_profile_names=(): calls.append(tuple(saved_profile_names)) or [network],
    )
    monkeypatch.setattr(site_wifi, "has_saved_password", lambda name: True)

    result = site_wifi.scan_nearby_networks()

    assert result == [network]
    assert calls == [("Home",)]
    assert result[0].saved_on_this_pc is True
    assert result[0].saved_password_available is True


def test_nearby_scan_marks_unmatched_network_as_not_saved(monkeypatch):
    network = site_wifi.WifiNearbyNetwork(name="Neighbour")
    monkeypatch.setattr(site_wifi, "is_supported", lambda: True)
    monkeypatch.setattr(site_wifi, "list_profile_names", lambda: ["MyNetwork"])
    monkeypatch.setattr(
        site_wifi, "scan_broadcast_networks",
        lambda saved_profile_names=(): [network],
    )
    monkeypatch.setattr(
        site_wifi, "has_saved_password",
        lambda _name: (_ for _ in ()).throw(AssertionError("must not inspect unmatched profile")),
    )

    result = site_wifi.scan_nearby_networks()

    assert result[0].saved_password_available is False


def test_nearby_scan_keeps_unknown_when_local_key_check_fails(monkeypatch):
    network = site_wifi.WifiNearbyNetwork(name="Home", saved_on_this_pc=True)
    monkeypatch.setattr(site_wifi, "is_supported", lambda: True)
    monkeypatch.setattr(site_wifi, "list_profile_names", lambda: ["Home"])
    monkeypatch.setattr(
        site_wifi, "scan_broadcast_networks",
        lambda saved_profile_names=(): [network],
    )
    monkeypatch.setattr(
        site_wifi, "has_saved_password",
        lambda _name: (_ for _ in ()).throw(site_wifi.WifiUnavailable("access denied")),
    )

    result = site_wifi.scan_nearby_networks()

    assert result[0].saved_on_this_pc is True
    assert result[0].saved_password_available is None


def test_nearby_scan_rejects_non_windows(monkeypatch):
    monkeypatch.setattr(site_wifi, "is_supported", lambda: False)

    try:
        site_wifi.scan_nearby_networks()
    except site_wifi.WifiUnavailable as error:
        assert "Windows" in str(error)
    else:
        raise AssertionError("expected WifiUnavailable")
