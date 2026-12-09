import json

import wifi_quality_history as history


def sample(download=80, upload=20, ping=18):
    return {
        "download_mbps": download,
        "upload_mbps": upload,
        "ping": {"average_ms": ping, "jitter_ms": 2.5, "packet_loss_percent": 0},
    }


def test_save_and_reload_aggregate_only(tmp_path):
    path = tmp_path / "quality.json"
    rows = history.save_record(sample(), path, timestamp="2026-12-09T10:00:00+00:00")
    assert len(rows) == 1
    assert history.load_history(path) == rows
    text = path.read_text()
    assert "SSID" not in text
    assert "password" not in text


def test_history_is_bounded(tmp_path):
    path = tmp_path / "quality.json"
    for index in range(history.MAX_RECORDS + 7):
        history.save_record(sample(download=index + 1), path,
                            timestamp=f"2026-12-09T10:{index // 60:02d}:{index % 60:02d}+00:00")
    rows = history.load_history(path)
    assert len(rows) == history.MAX_RECORDS
    assert rows[0]["download_mbps"] == 8


def test_malformed_file_is_ignored(tmp_path):
    path = tmp_path / "quality.json"
    path.write_text("{not json", encoding="utf-8")
    assert history.load_history(path) == []


def test_invalid_and_negative_values_are_not_saved(tmp_path):
    path = tmp_path / "quality.json"
    history.save_record({"download_mbps": -1, "upload_mbps": None, "ping": {}}, path)
    assert history.load_history(path) == []


def test_report_handles_empty_and_populated_history():
    assert "No completed" in "\n".join(history.build_report([]))
    lines = history.build_report([history.make_record(sample(), "2026-12-09T10:00:00+00:00")])
    assert any("Download: latest 80" in line for line in lines)
