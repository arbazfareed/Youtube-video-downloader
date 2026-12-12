import json

import network_failure_intelligence as intelligence


def result(status="healthy", dns=2, tcp=2, https=2, times=(30, 40)):
    return {
        "status": status,
        "summary": {"dns_passed": dns, "tcp_passed": tcp, "https_passed": https, "endpoint_count": 2},
        "endpoints": [{"elapsed_ms": value} for value in times],
        "ssid": "must-not-be-saved",
    }


def test_record_contains_only_aggregate_fields():
    row = intelligence.make_record(result(), "2026-12-12T00:00:00+00:00")
    assert row["status"] == "healthy"
    assert "ssid" not in row
    assert "endpoints" not in row


def test_healthy_samples_have_low_risk():
    rows = [intelligence.make_record(result(), f"2026-12-12T00:00:0{i}+00:00") for i in range(4)]
    assert intelligence.assess(rows)["risk"] == "low"


def test_repeated_dns_failure_identifies_dns_root_cause():
    rows = [intelligence.make_record(result("dns_failure", dns=0, tcp=0, https=0),
                                     f"2026-12-12T00:00:0{i}+00:00") for i in range(3)]
    assessment = intelligence.assess(rows)
    assert assessment["likely_cause"] == "dns"
    assert assessment["risk"] in {"medium", "high"}


def test_repeated_tcp_failure_is_not_mislabelled_dns():
    rows = [intelligence.make_record(result("tcp_unreachable", dns=2, tcp=0, https=0),
                                     f"2026-12-12T00:00:0{i}+00:00") for i in range(3)]
    assert intelligence.assess(rows)["likely_cause"] == "routing_or_filtering"


def test_captive_portal_is_reported():
    rows = [intelligence.make_record(result("captive_portal"),
                                     "2026-12-12T00:00:00+00:00")]
    assert intelligence.assess(rows)["likely_cause"] == "captive_portal"


def test_partial_connectivity_recurrence():
    rows = [intelligence.make_record(result("partial_connectivity"),
                                     f"2026-12-12T00:00:0{i}+00:00") for i in range(3)]
    assert intelligence.assess(rows)["likely_cause"] == "intermittent_or_destination_specific"


def test_latency_degradation_adds_evidence():
    values = [30, 35, 40, 45, 300, 330, 350, 360]
    rows = [intelligence.make_record(result(times=(value, value)),
                                     f"2026-12-12T00:00:{i:02d}+00:00") for i, value in enumerate(values)]
    assessment = intelligence.assess(rows)
    assert any("response time" in item for item in assessment["findings"])


def test_history_is_bounded_and_reloaded(tmp_path):
    path = tmp_path / "history.json"
    for i in range(intelligence.MAX_RECORDS + 5):
        intelligence.save_record(result(), path, f"2026-12-12T00:{i // 60:02d}:{i % 60:02d}+00:00")
    rows = intelligence.load_history(path)
    assert len(rows) == intelligence.MAX_RECORDS
    assert "ssid" not in path.read_text(encoding="utf-8")


def test_malformed_history_is_ignored(tmp_path):
    path = tmp_path / "history.json"
    path.write_text("{broken", encoding="utf-8")
    assert intelligence.load_history(path) == []


def test_report_discloses_limits_and_privacy():
    lines = intelligence.build_report([])
    text = " ".join(lines).casefold()
    assert "not a guaranteed prediction" in text
    assert "no ssid, ip, passwords" in text
