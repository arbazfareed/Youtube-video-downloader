import queue
import sqlite3
import threading
import time
from types import SimpleNamespace
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch

from app import MAX_SPEEDS, DownloaderApp, normalize_url
from bandwidth import GlobalBandwidthLimiter
from checksum import verify_checksum
from history_store import DownloadHistory
from download_engine import (
    ACTIVE_TARGETS,
    DownloadCancelled,
    RetryPolicy,
    TARGET_LOCK,
    WebPageResponseError,
    _claim_target,
    _download_direct,
    _range_download_validator,
    _is_direct_file_url,
    _release_target,
    _safe_filename,
    _video_format_selector,
    _audio_language_format_ids,
    _audio_format_selector,
    _all_audio_tracks_selector,
    _download_with_ytdlp,
    _fragment_workers,
    download_url,
    _progress_details,
    _wait_until_resumed,
    parse_custom_headers,
)
from torrent_engine import _find_aria2, download_torrent, is_torrent_url
import requests


class DownloadFinalizationRaceTests(unittest.TestCase):
    def test_final_publish_preserves_file_created_after_target_check(self):
        import os
        from download_engine import _claim_target, _replace_with_retry

        with TemporaryDirectory() as folder:
            directory = Path(folder)
            partial = directory / "archive.zip.part"
            partial.write_bytes(b"completed download")
            destination = _claim_target(directory, "archive.zip")
            real_link = os.link
            competitor_created = False

            def create_competitor_once(source, target):
                nonlocal competitor_created
                if target == destination and not competitor_created:
                    competitor_created = True
                    target.write_bytes(b"another process file")
                return real_link(source, target)

            try:
                with patch("download_engine.os.link", side_effect=create_competitor_once):
                    result = _replace_with_retry(
                        partial, destination, threading.Event()
                    )
                self.assertTrue(competitor_created)
                self.assertEqual(destination.read_bytes(), b"another process file")
                self.assertEqual(result.name, "archive (1).zip")
                self.assertEqual(result.read_bytes(), b"completed download")
                self.assertFalse(partial.exists())
            finally:
                _release_target(result if "result" in locals() else destination)


class Mp3ConversionSafetyTests(unittest.TestCase):
    def test_conversion_preserves_existing_mp3_and_uses_unique_output(self):
        from download_engine import _convert_to_mp3_if_needed

        with TemporaryDirectory() as folder:
            source = Path(folder) / "lecture.webm"
            source.write_bytes(b"original media")
            existing = Path(folder) / "lecture.mp3"
            existing.write_bytes(b"existing user audio")

            def fake_ffmpeg(command, **_kwargs):
                Path(command[-1]).write_bytes(b"converted audio")
                return SimpleNamespace(stderr="")

            with (
                patch("download_engine._ffmpeg_directory", return_value=Path(folder)),
                patch("subprocess.run", side_effect=fake_ffmpeg) as run,
            ):
                result = _convert_to_mp3_if_needed(source, "mp3 audio")

            self.assertEqual(result.name, "lecture (1).mp3")
            self.assertEqual(existing.read_bytes(), b"existing user audio")
            self.assertEqual(result.read_bytes(), b"converted audio")
            self.assertFalse(source.exists())
            self.assertIn("-n", run.call_args.args[0])

    def test_failed_conversion_keeps_source_and_releases_output_claim(self):
        from download_engine import _convert_to_mp3_if_needed

        with TemporaryDirectory() as folder:
            source = Path(folder) / "lecture.webm"
            source.write_bytes(b"original media")
            with (
                patch("download_engine._ffmpeg_directory", return_value=Path(folder)),
                patch("subprocess.run", side_effect=RuntimeError("ffmpeg failed")),
            ):
                with self.assertRaisesRegex(RuntimeError, "original download was kept"):
                    _convert_to_mp3_if_needed(source, "mp3 audio")

            self.assertTrue(source.is_file())
            self.assertFalse((Path(folder) / "lecture.mp3").exists())
            self.assertEqual(ACTIVE_TARGETS, set())


    def test_failed_ffmpeg_does_not_delete_competing_mp3(self):
        import subprocess
        from download_engine import _convert_to_mp3_if_needed

        with TemporaryDirectory() as folder:
            directory = Path(folder)
            source = directory / "lecture.webm"
            source.write_bytes(b"original media")
            competitor = directory / "lecture.mp3"

            def competitor_wins(command, **_kwargs):
                competitor.write_bytes(b"another process audio")
                raise subprocess.CalledProcessError(1, command, stderr="File exists")

            with (
                patch("download_engine._ffmpeg_directory", return_value=directory),
                patch("subprocess.run", side_effect=competitor_wins),
            ):
                with self.assertRaisesRegex(RuntimeError, "original download was kept"):
                    _convert_to_mp3_if_needed(source, "mp3 audio")

            self.assertEqual(competitor.read_bytes(), b"another process audio")
            self.assertEqual(source.read_bytes(), b"original media")
            self.assertEqual(ACTIVE_TARGETS, set())

    def test_publish_collision_retries_without_overwriting_competing_mp3(self):
        import os
        from download_engine import _convert_to_mp3_if_needed

        with TemporaryDirectory() as folder:
            directory = Path(folder)
            source = directory / "lecture.webm"
            source.write_bytes(b"original media")
            competitor = directory / "lecture.mp3"
            real_link = os.link
            competitor_created = False

            def create_competitor_once(temp_source, destination):
                nonlocal competitor_created
                if destination == competitor and not competitor_created:
                    competitor_created = True
                    competitor.write_bytes(b"another process audio")
                return real_link(temp_source, destination)

            def fake_ffmpeg(command, **_kwargs):
                Path(command[-1]).write_bytes(b"converted audio")
                return SimpleNamespace(stderr="")

            with (
                patch("download_engine._ffmpeg_directory", return_value=directory),
                patch("subprocess.run", side_effect=fake_ffmpeg),
                patch("download_engine.os.link", side_effect=create_competitor_once),
            ):
                result = _convert_to_mp3_if_needed(source, "mp3 audio")

            self.assertTrue(competitor_created)
            self.assertEqual(competitor.read_bytes(), b"another process audio")
            self.assertEqual(result.name, "lecture (1).mp3")
            self.assertEqual(result.read_bytes(), b"converted audio")
            self.assertFalse(source.exists())
            self.assertEqual(ACTIVE_TARGETS, set())


class RangeValidatorSelectionTests(unittest.TestCase):
    def test_uses_strong_etag_for_if_range(self):
        self.assertEqual(
            _range_download_validator({"ETag": '"strong-v1"'}),
            'etag:"strong-v1"',
        )

    def test_weak_etag_falls_back_to_last_modified(self):
        self.assertEqual(
            _range_download_validator(
                {"ETag": 'W/"weak-v1"', "Last-Modified": "Tue, 15 Nov 1994 12:45:26 GMT"}
            ),
            "last-modified:Tue, 15 Nov 1994 12:45:26 GMT",
        )

    def test_weak_etag_without_date_disables_validator(self):
        self.assertEqual(_range_download_validator({"ETag": 'W/"weak-v1"'}), "")


class _FakeJobs:
    def __init__(self, statuses):
        self.selected = ()
        self.rows = {
            job_id: {"status": status, "location": "original", "link": ""}
            for job_id, status in statuses.items()
        }

    def get_children(self):
        return tuple(self.rows)

    def set(self, job_id, column, value=None):
        if value is None:
            return self.rows[job_id][column]
        self.rows[job_id][column] = value

    def delete(self, job_id):
        del self.rows[job_id]

    def exists(self, job_id):
        return job_id in self.rows

    def selection(self):
        return self.selected


class _FakeRoot:
    def after(self, *_args):
        return None


class _FakeStringVar:
    def __init__(self, value=""):
        self.value = value

    def set(self, value):
        self.value = value

    def get(self):
        return self.value


class _FakeEntry:
    def __init__(self, value=""):
        self.value = value

    def get(self):
        return self.value

    def delete(self, *_args):
        self.value = ""

    def insert(self, _index, value):
        self.value = value


class RequestOptionTests(unittest.TestCase):
    def test_custom_header_parser_rejects_invalid_or_conflicting_headers(self):
        self.assertEqual(
            parse_custom_headers(["X-Api-Key: test-token", "Accept: image/*"]),
            {"X-Api-Key": "test-token", "Accept": "image/*"},
        )
        with self.assertRaisesRegex(ValueError, "managed"):
            parse_custom_headers({"Range": "bytes=0-"})
        with self.assertRaisesRegex(ValueError, "more than once"):
            parse_custom_headers(["X-Key: first", "x-key: second"])
        with self.assertRaisesRegex(ValueError, "Name: value"):
            parse_custom_headers(["not a header"])
        with self.assertRaisesRegex(ValueError, "Invalid value"):
            parse_custom_headers(["X-Key: safe\r\nInjected: yes"])

    def test_retry_policy_validates_bounds_and_caps_exponential_backoff(self):
        policy = RetryPolicy(attempts=4, base_delay=2, max_delay=5)
        self.assertEqual(
            [policy.delay(attempt) for attempt in range(1, 5)],
            [2, 4, 5, 5],
        )
        for values in (
            {"attempts": 0},
            {"attempts": 21},
            {"base_delay": -1},
            {"base_delay": 4, "max_delay": 3},
            {"max_delay": 301},
        ):
            with self.subTest(values=values), self.assertRaises(ValueError):
                RetryPolicy(**values)

    def test_retry_after_seconds_parses_numeric_header(self):
        from download_engine import _retry_after_seconds

        response = requests.Response()
        response.headers["Retry-After"] = "5"
        self.assertEqual(_retry_after_seconds(response), 5.0)

    def test_retry_after_seconds_parses_http_date_header(self):
        from email.utils import format_datetime
        from datetime import datetime, timedelta, timezone

        from download_engine import _retry_after_seconds

        future = datetime.now(timezone.utc) + timedelta(seconds=30)
        response = requests.Response()
        response.headers["Retry-After"] = format_datetime(future, usegmt=True)
        seconds = _retry_after_seconds(response)
        self.assertIsNotNone(seconds)
        self.assertAlmostEqual(seconds, 30, delta=2)

    def test_retry_after_seconds_ignores_missing_invalid_past_or_absent_response(self):
        from download_engine import _retry_after_seconds

        no_header = requests.Response()
        self.assertIsNone(_retry_after_seconds(no_header))

        garbage = requests.Response()
        garbage.headers["Retry-After"] = "not-a-date-or-number"
        self.assertIsNone(_retry_after_seconds(garbage))

        already_past = requests.Response()
        already_past.headers["Retry-After"] = "-5"
        self.assertIsNone(_retry_after_seconds(already_past))

        self.assertIsNone(_retry_after_seconds(None))

    def test_retry_after_seconds_is_capped(self):
        from download_engine import _retry_after_seconds

        response = requests.Response()
        response.headers["Retry-After"] = "100000"
        self.assertEqual(_retry_after_seconds(response), 300.0)

    def test_direct_download_honors_retry_after_header_on_429(self):
        session = Mock()
        session.headers = {}
        response = requests.Response()
        response.status_code = 429
        response.headers["Retry-After"] = "5"
        session.get.side_effect = requests.exceptions.HTTPError(response=response)
        policy = RetryPolicy(attempts=2, base_delay=0, max_delay=0)
        with (
            TemporaryDirectory() as folder,
            patch("download_engine.requests.Session", return_value=session),
            patch("download_engine._wait_for_retry", return_value=False) as wait_for_retry,
        ):
            with self.assertRaisesRegex(RuntimeError, "after 2 attempts"):
                _download_direct(
                    "https://example.org/file.bin",
                    Path(folder),
                    threading.Event(),
                    lambda *_args: None,
                    retry_policy=policy,
                )
        # base_delay=0 would normally retry instantly; the server's Retry-After
        # header must win so we do not hammer a rate-limited server.
        wait_for_retry.assert_called_once()
        self.assertEqual(wait_for_retry.call_args.args[1], 5.0)

    def test_direct_download_ignores_retry_after_on_non_429_status(self):
        session = Mock()
        session.headers = {}
        response = requests.Response()
        response.status_code = 503
        response.headers["Retry-After"] = "90"
        session.get.side_effect = requests.exceptions.HTTPError(response=response)
        policy = RetryPolicy(attempts=2, base_delay=0, max_delay=0)
        with (
            TemporaryDirectory() as folder,
            patch("download_engine.requests.Session", return_value=session),
            patch("download_engine._wait_for_retry", return_value=False) as wait_for_retry,
        ):
            with self.assertRaisesRegex(RuntimeError, "after 2 attempts"):
                _download_direct(
                    "https://example.org/file.bin",
                    Path(folder),
                    threading.Event(),
                    lambda *_args: None,
                    retry_policy=policy,
                )
        wait_for_retry.assert_called_once()
        self.assertEqual(wait_for_retry.call_args.args[1], 0.0)

    def test_custom_headers_are_stripped_on_cross_origin_redirect(self):
        from download_engine import _strip_custom_headers_on_cross_origin_redirect

        original = requests.Request(
            "GET", "https://origin.example/file", headers={"X-Api-Key": "secret"}
        ).prepare()
        redirected = requests.Request(
            "GET", "https://cdn.example/file", headers={"X-Api-Key": "secret"}
        ).prepare()
        response = requests.Response()
        response.request = original

        _strip_custom_headers_on_cross_origin_redirect(
            redirected, response, {"X-Api-Key": "secret"}
        )

        self.assertNotIn("X-Api-Key", redirected.headers)

    def test_custom_headers_remain_on_same_origin_redirect(self):
        from download_engine import _strip_custom_headers_on_cross_origin_redirect

        original = requests.Request(
            "GET", "https://origin.example/file", headers={"X-Api-Key": "secret"}
        ).prepare()
        redirected = requests.Request(
            "GET", "https://origin.example/other", headers={"X-Api-Key": "secret"}
        ).prepare()
        response = requests.Response()
        response.request = original

        _strip_custom_headers_on_cross_origin_redirect(
            redirected, response, {"X-Api-Key": "secret"}
        )

        self.assertEqual(redirected.headers["X-Api-Key"], "secret")

    def test_direct_download_uses_custom_headers_and_configured_attempt_count(self):
        session = Mock()
        session.headers = {}
        session.get.side_effect = requests.ConnectionError("connection reset")
        policy = RetryPolicy(attempts=2, base_delay=0, max_delay=0)
        with (
            TemporaryDirectory() as folder,
            patch("download_engine.requests.Session", return_value=session),
            patch("download_engine._wait_for_retry", return_value=False),
        ):
            with self.assertRaisesRegex(RuntimeError, "after 2 attempts"):
                _download_direct(
                    "https://example.org/file.bin",
                    Path(folder),
                    threading.Event(),
                    lambda *_args: None,
                    custom_headers={"X-Api-Key": "test-token"},
                    retry_policy=policy,
                )
        self.assertEqual(session.headers["X-Api-Key"], "test-token")
        self.assertEqual(session.get.call_count, 3)

    def test_bandwidth_limiter_counts_bytes_after_ytdlp_counter_reset(self):
        limiter = Mock()
        limiter.acquire.return_value = True

        with TemporaryDirectory() as folder, patch(
            "download_engine.yt_dlp.YoutubeDL"
        ) as youtube_dl:
            downloader = youtube_dl.return_value.__enter__.return_value

            def emit_progress(*_args, **_kwargs):
                hook = youtube_dl.call_args.args[0]["progress_hooks"][0]
                hook({"status": "downloading", "downloaded_bytes": 100,
                      "info_dict": {"id": "first"}})
                # Retry or next playlist entry resets yt-dlp's byte counter.
                hook({"status": "downloading", "downloaded_bytes": 20,
                      "info_dict": {"id": "second"}})
                return {"_filename": "playlist.mp4"}

            downloader.extract_info.side_effect = emit_progress
            _download_with_ytdlp(
                "https://example.org/playlist",
                Path(folder),
                "video",
                "best",
                "entire playlist",
                threading.Event(),
                lambda *_args: None,
                bandwidth_limiter=limiter,
            )

        self.assertEqual(
            [call.args[0] for call in limiter.acquire.call_args_list],
            [100, 20],
        )

    def test_bandwidth_limiter_counts_first_bytes_of_new_playlist_item(self):
        limiter = Mock()
        limiter.acquire.return_value = True

        with TemporaryDirectory() as folder, patch(
            "download_engine.yt_dlp.YoutubeDL"
        ) as youtube_dl:
            downloader = youtube_dl.return_value.__enter__.return_value

            def emit_progress(*_args, **_kwargs):
                hook = youtube_dl.call_args.args[0]["progress_hooks"][0]
                hook({
                    "status": "downloading",
                    "downloaded_bytes": 100,
                    "info_dict": {"id": "first", "playlist_index": 1},
                })
                # No zero-byte event is guaranteed between playlist items.
                # The second item's first report can exceed the first item's
                # final count, but all 150 bytes belong to the new item.
                hook({
                    "status": "downloading",
                    "downloaded_bytes": 150,
                    "info_dict": {"id": "second", "playlist_index": 2},
                })
                return {"_filename": "playlist.mp4"}

            downloader.extract_info.side_effect = emit_progress
            _download_with_ytdlp(
                "https://example.org/playlist",
                Path(folder),
                "video",
                "best",
                "entire playlist",
                threading.Event(),
                lambda *_args: None,
                bandwidth_limiter=limiter,
            )

        self.assertEqual(
            [call.args[0] for call in limiter.acquire.call_args_list],
            [100, 150],
        )

    def test_supported_site_download_passes_headers_and_retry_policy_to_ytdlp(self):
        policy = RetryPolicy(attempts=3, base_delay=0.5, max_delay=2)
        with TemporaryDirectory() as folder, patch(
            "download_engine.yt_dlp.YoutubeDL"
        ) as youtube_dl:
            downloader = youtube_dl.return_value.__enter__.return_value
            downloader.extract_info.return_value = {"_filename": "video.mp4"}
            _download_with_ytdlp(
                "https://example.org/video",
                Path(folder),
                "video",
                "1080p",
                "single video",
                threading.Event(),
                lambda *_args: None,
                custom_headers={"X-Api-Key": "test-token"},
                retry_policy=policy,
            )
        options = youtube_dl.call_args.args[0]
        self.assertEqual(options["http_headers"], {"X-Api-Key": "test-token"})
        self.assertEqual(options["retries"], 3)
        self.assertEqual(options["fragment_retries"], 3)
        self.assertEqual(options["extractor_retries"], 3)


class _FakeHistory:
    def __init__(self):
        self.hidden = []

    def set_hidden(self, record_id, hidden):
        self.hidden.append((record_id, hidden))


class _FakeResponse:
    status_code = 200
    headers = {
        "Content-Length": "3",
        "Content-Type": "application/octet-stream",
    }
    url = "https://example.org/archive.bin"

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def raise_for_status(self):
        return None

    def iter_content(self, chunk_size):
        yield b"def"


class _ParallelProbeResponse(_FakeResponse):
    status_code = 206
    headers = {
        "Content-Range": "bytes 0-0/6",
        "Content-Type": "application/octet-stream",
        "Content-Disposition": 'attachment; filename="archive.bin"',
        "ETag": '"stable"',
    }

    def iter_content(self, chunk_size):
        yield b"a"


class _IncompleteInitialRangeResponse(_FakeResponse):
    status_code = 206
    headers = {
        "Content-Length": "3",
        "Content-Range": "bytes 0-2/6",
        "Content-Type": "application/octet-stream",
    }

    def iter_content(self, chunk_size):
        yield b"abc"


class _RangeResponse(_FakeResponse):
    def __init__(self, payload, start, end, total):
        self.payload = payload
        self.status_code = 206
        self.headers = {"Content-Range": f"bytes {start}-{end}/{total}"}

    def iter_content(self, chunk_size):
        yield self.payload


class _FakeSession:
    def __init__(self):
        self.headers = None

    def get(self, _url, headers, **_kwargs):
        self.headers = headers
        if headers.get("Range") == "bytes=0-0":
            return _ParallelProbeResponse()
        if headers.get("Range", "").startswith("bytes=3-"):
            return _RangeResponse(b"def", 3, 5, 6)
        return _FakeResponse()

    def close(self):
        return None


class _DisconnectingResponse(_FakeResponse):
    status_code = 200
    headers = {
        "Content-Length": "6",
        "Content-Type": "application/octet-stream",
    }

    def iter_content(self, chunk_size):
        yield b"abc"
        raise requests.ConnectionError("connection dropped")


class _DisconnectingRangeResponse(_FakeResponse):
    """Like _RangeResponse, but drops the connection after delivering only part of
    the range - a flaky-but-progressing retry, as opposed to one that gets nothing."""

    def __init__(self, payload, start, end, total):
        self.payload = payload
        self.status_code = 206
        self.headers = {"Content-Range": f"bytes {start}-{end}/{total}"}

    def iter_content(self, chunk_size):
        yield self.payload
        raise requests.ConnectionError("connection dropped again")


class _ImmediatelyDisconnectingResponse(_FakeResponse):
    """Drops the connection before delivering any bytes at all - no progress."""

    status_code = 200
    headers = {"Content-Length": "6", "Content-Type": "application/octet-stream"}

    def iter_content(self, chunk_size):
        raise requests.ConnectionError("connection dropped immediately")
        yield b""   # pragma: no cover - unreachable; keeps this a generator function


class _RecordingSession(_FakeSession):
    def __init__(self, *responses):
        super().__init__()
        self.responses = list(responses)
        self.request_headers = []

    def get(self, _url, headers, **_kwargs):
        self.headers = headers
        self.request_headers.append(headers)
        return self.responses.pop(0)


class DownloadEngineTests(unittest.TestCase):
    def test_audio_language_selector_matches_language_tokens_not_substrings(self):
        self.assertEqual(
            _audio_format_selector("French"),
            "bestaudio[language^=fr]/bestaudio/best",
        )
        self.assertEqual(
            _audio_format_selector("Hindi, English"),
            "bestaudio[language^=hi]/bestaudio[language^=en]/bestaudio/best",
        )
        self.assertEqual(
            _audio_format_selector("de,fr"),
            "bestaudio[language^=de]/bestaudio[language^=fr]/bestaudio/best",
        )
    def test_youtube_bot_check_error_explains_browser_cookie_retry(self):
        detail = (
            "ERROR: [youtube] Sign in to confirm you're not a bot. "
            "Use --cookies-from-browser or --cookies for authentication."
        )

        message = DownloaderApp._friendly_download_error(detail)

        self.assertIn("More settings > Connection", message)
        self.assertIn("Browser cookies", message)
        self.assertIn("retry the download", message)
        self.assertIn(detail, message)

    def test_multilingual_video_selection_keeps_one_best_track_per_language(self):
        from yt_dlp import YoutubeDL

        formats = [
            {"format_id": "137", "ext": "mp4", "url": "https://media/video",
             "vcodec": "avc1", "acodec": "none", "height": 1080, "quality": 10},
            {"format_id": "140", "ext": "m4a", "url": "https://media/en-low",
             "vcodec": "none", "acodec": "mp4a", "language": "en", "abr": 128},
            {"format_id": "251", "ext": "webm", "url": "https://media/en",
             "vcodec": "none", "acodec": "opus", "language": "en", "abr": 160},
            {"format_id": "hi-audio", "ext": "webm", "url": "https://media/hi",
             "vcodec": "none", "acodec": "opus", "language": "hi", "abr": 128},
        ]
        self.assertEqual(
            _audio_language_format_ids(formats),
            [("en", "251"), ("hi", "hi-audio")],
        )

        with YoutubeDL({"quiet": True, "allow_multiple_audio_streams": True}) as ydl:
            selector = _all_audio_tracks_selector(ydl, "1080p")
            selected = list(selector({
                "formats": formats,
                "has_merged_format": False,
                "incomplete_formats": False,
            }))

        self.assertEqual(ydl.params["merge_output_format"], "mkv")
        self.assertEqual(
            [item["format_id"] for item in selected[0]["requested_formats"]],
            ["137", "251", "hi-audio"],
        )

    def test_multilingual_video_selection_detects_language_from_notes_and_ids(self):
        formats = [
            {"format_id": "137", "ext": "mp4", "url": "https://media/video",
             "vcodec": "avc1", "acodec": "none", "height": 1080, "quality": 10},
            {"format_id": "251-1", "ext": "webm", "url": "https://media/hi",
             "vcodec": "none", "acodec": "opus", "format_note": "Hindi (original)", "abr": 160},
            {"format_id": "251-2", "ext": "webm", "url": "https://media/en",
             "vcodec": "none", "acodec": "opus", "format_note": "English - Dubbed", "abr": 160},
        ]
        self.assertEqual(
            _audio_language_format_ids(formats),
            [("en", "251-2"), ("hi", "251-1")],
        )

    def test_clear_finished_hides_only_terminal_rows(self):
        app = DownloaderApp.__new__(DownloaderApp)
        app.jobs = _FakeJobs({
            "1": "Complete",
            "2": "Failed",
            "3": "Cancelled",
            "4": "Downloading direct file",
            "5": "Queued",
        })
        app._queue_job_ids = list(app.jobs.get_children())
        app._apply_queue_filter = Mock()
        app._queue_filter = "all"
        app.history = _FakeHistory()
        app._download_paths = {job_id: Path(job_id) for job_id in app.jobs.get_children()}
        app._job_destinations = {}
        app.download_options = {}
        app._resume_errors = {}
        app.cancel_events = {job_id: threading.Event() for job_id in app.jobs.get_children()}
        app.resume_events = {job_id: threading.Event() for job_id in app.jobs.get_children()}
        app.progress_summary = _FakeStringVar()
        app.show_hidden = _FakeStringVar()

        removed = app.clear_finished()

        self.assertEqual(removed, 3)
        self.assertEqual(set(app.jobs.get_children()), {"4", "5"})
        self.assertEqual(set(app._download_paths), {"4", "5"})
        self.assertEqual(set(app.cancel_events), {"4", "5"})
        self.assertEqual(set(app.resume_events), {"4", "5"})
        self.assertEqual(set(app.history.hidden), {(1, True), (2, True), (3, True)})
        self.assertIn("Hidden 3", app.progress_summary.value)

    def test_destination_changes_do_not_rewrite_finished_rows(self):
        app = DownloaderApp.__new__(DownloaderApp)
        app.jobs = _FakeJobs({
            "1": "Complete",
            "2": "Failed",
            "3": "Cancelled",
            "4": "Interrupted",
            "5": "Downloading",
            "6": "Queued",
            "7": "Scheduled",
        })
        app._queue_job_ids = list(app.jobs.get_children())
        app._download_paths = {
            job_id: Path(job_id) for job_id in app.jobs.get_children()
        }
        app.destination = _FakeStringVar("C:\\Downloads")

        app._update_destination_labels()

        for job_id in ("1", "2", "3", "4"):
            self.assertEqual(app.jobs.set(job_id, "location"), "original")
        self.assertEqual(app.jobs.set("5", "location"), "original")
        self.assertEqual(app.jobs.set("6", "location"), "C:\\Downloads")
        self.assertEqual(app.jobs.set("7", "location"), "C:\\Downloads")

    def test_resume_options_restore_saved_settings_without_persisting_proxy(self):
        app = DownloaderApp.__new__(DownloaderApp)
        app.proxy_list = _FakeStringVar("http://user:secret@proxy.example:8080")
        app.browser_cookies = _FakeStringVar("firefox")
        record = SimpleNamespace(
            url="https://example.org/video",
            destination="C:\\Downloads",
            options={
                "source": "auto",
                "mode": "audio",
                "quality": "best",
                "destination": "C:\\Downloads",
                "output_path": "C:\\Downloads\\video.mp4",
                "cloud_provider": "local",
            },
        )

        restored = app._options_for_record(record)
        persisted = DownloaderApp._persistent_job_options_values(
            {
                **restored,
                "destination": Path("C:\\Downloads"),
                "proxy": "http://user:secret@proxy.example:8080",
            },
            Path("C:\\Downloads\\video.mp4"),
        )

        self.assertEqual(restored["mode"], "audio")
        self.assertEqual(restored["destination"], Path("C:\\Downloads"))
        self.assertEqual(restored["proxy"], "http://user:secret@proxy.example:8080")
        self.assertEqual(restored["browser_cookies"], "firefox")
        self.assertNotIn("proxy", persisted)
        self.assertEqual(persisted["output_path"], "C:\\Downloads\\video.mp4")

    def test_resume_options_persist_and_restore_custom_headers(self):
        headers = {"Referer": "https://example.org/", "X-Test": "value"}
        saved = DownloaderApp._persistent_job_options_values(
            {"destination": Path("C:\\Downloads"), "custom_headers": headers}
        )
        record = SimpleNamespace(
            url="https://example.org/file", destination="C:\\Downloads", options=saved
        )
        app = DownloaderApp.__new__(DownloaderApp)
        app.proxy_list = _FakeStringVar("")
        app.browser_cookies = _FakeStringVar("none")
        restored = app._options_for_record(record)
        self.assertEqual(saved["custom_headers"], headers)
        self.assertEqual(restored["custom_headers"], headers)

    def test_download_history_persists_updates_and_marks_interrupted_jobs(self):
        with TemporaryDirectory() as folder:
            history = DownloadHistory(Path(folder) / "history.sqlite3")
            saved_options = {
                "mode": "audio",
                "quality": "best",
                "destination": folder,
                "output_path": str(Path(folder) / "video.mp4"),
            }
            record_id = history.add(
                "https://example.org/video",
                "Downloading",
                folder,
                saved_options,
            )
            history.update(record_id, "Downloading media", "42.0%", "video.mp4", folder)

            reloaded = DownloadHistory(Path(folder) / "history.sqlite3")
            reloaded.mark_unfinished_interrupted()
            record = reloaded.list_records()[0]

            self.assertEqual(record.id, record_id)
            self.assertEqual(record.url, "https://example.org/video")
            self.assertEqual(record.status, "Interrupted")
            self.assertEqual(record.progress, "42.0%")
            self.assertEqual(record.details, "video.mp4")
            self.assertEqual(record.options, saved_options)

            reloaded.set_hidden(record_id, True)
            self.assertEqual(reloaded.list_records(), [])
            hidden_record = reloaded.list_records(include_hidden=True)[0]
            self.assertTrue(hidden_record.hidden)
            reloaded.set_hidden(record_id, False)
            self.assertFalse(reloaded.list_records()[0].hidden)

    def test_history_finds_latest_completed_url_and_persists_settings(self):
        with TemporaryDirectory() as folder:
            database_path = Path(folder) / "history.sqlite3"
            history = DownloadHistory(database_path)
            history.add("HTTPS://Example.org:443/video#first", "Complete", folder)
            latest_id = history.add("https://example.org/video#latest", "Complete", folder)
            history.add("https://example.org/failed", "Failed", folder)
            history.set_setting("dark_mode", "1")

            reloaded = DownloadHistory(database_path)
            result = reloaded.find_by_url("https://EXAMPLE.org/video#another")

            self.assertIsNotNone(result)
            self.assertEqual(result.id, latest_id)
            self.assertEqual(result.status, "Complete")
            self.assertEqual(reloaded.get_setting("dark_mode"), "1")
            self.assertIsNone(reloaded.find_by_url("https://example.org/failed"))

    def test_settings_callbacks_persist_and_recommended_setup_is_simple(self):
        app = DownloaderApp.__new__(DownloaderApp)
        app.history = Mock()
        app.dark_mode = _FakeStringVar(True)
        app.warn_on_duplicates = _FakeStringVar(False)
        app.clipboard_autofill = _FakeStringVar(True)
        app._apply_theme = Mock()
        app.source = _FakeStringVar("Supported site")
        app.mode = _FakeStringVar("MP3 audio")
        app.quality = _FakeStringVar("720p (HD)")
        app.playlist_scope = _FakeStringVar("Single video")
        app.speed_mode = _FakeStringVar("Maximum")
        app.max_speed = _FakeStringVar("1 MB/s")
        app.progress_summary = _FakeStringVar()

        app._save_theme_preference()
        app._save_duplicate_preference()
        app._save_clipboard_preference()
        app._use_recommended_settings()

        self.assertEqual(
            app.history.set_setting.call_args_list,
            [
                call("dark_mode", "1"),
                call("warn_on_duplicates", "0"),
                call("clipboard_autofill", "1"),
            ],
        )
        app._apply_theme.assert_called_once()
        self.assertEqual(app.source.get(), "Auto")
        self.assertEqual(app.mode.get(), "Video")
        self.assertEqual(app.quality.get(), "1080p (Full HD)")
        self.assertEqual(app.playlist_scope.get(), "Auto (from link)")
        self.assertEqual(app.speed_mode.get(), "Balanced")
        self.assertEqual(app.max_speed.get(), "Unlimited")

    def test_completed_duplicate_prompts_before_adding_again(self):
        app = DownloaderApp.__new__(DownloaderApp)
        app.url_entry = _FakeStringVar("https://example.org/video")
        app.destination = _FakeStringVar("C:\\Downloads")
        app.source = _FakeStringVar("Auto")
        app.warn_on_duplicates = _FakeStringVar(True)
        app.history = Mock()
        app.history.find_by_url.return_value = object()
        app._has_pending_duplicate = Mock(return_value=False)

        with patch("app.messagebox.askyesno", return_value=False) as confirm, patch(
            "license_manager.has_premium_feature",
            return_value=False,
        ):
            app.add_download()

        app.history.find_by_url.assert_called_once_with("https://example.org/video")
        confirm.assert_called_once()
        app.history.add.assert_not_called()

    def test_clipboard_watcher_fills_new_urls_without_overwriting_user_text(self):
        app = DownloaderApp.__new__(DownloaderApp)
        app.clipboard_autofill = _FakeStringVar(True)
        app._last_clipboard = ""
        app._last_autofilled_clipboard = ""
        app.url_entry = _FakeEntry()
        app.root = Mock()
        app.root.clipboard_get.return_value = " https://example.org/file "

        app._watch_clipboard()

        self.assertEqual(app.url_entry.get(), "https://example.org/file")
        app.root.after.assert_called_once_with(800, app._watch_clipboard)

        app.url_entry.delete(0, "end")
        app.url_entry.insert(0, "https://manually-entered.example/")
        app.root.clipboard_get.return_value = "https://example.org/another"
        app._watch_clipboard()

        self.assertEqual(app.url_entry.get(), "https://manually-entered.example/")

    def test_batch_add_queues_valid_links_and_restores_url_entry(self):
        app = DownloaderApp.__new__(DownloaderApp)
        app.url_entry = _FakeEntry("https://keep-this.example/")
        app.expected_checksum = _FakeStringVar("sha256:" + "a" * 64)
        app.jobs = _FakeJobs({})
        queued = []

        def add_download():
            self.assertEqual(app.expected_checksum.get(), "")
            url = app.url_entry.get()
            queued.append(url)
            app.jobs.rows[str(len(queued))] = {
                "status": "Queued",
                "location": "",
                "link": url,
            }

        app.add_download = add_download
        added, valid = app._add_batch_urls(
            [
                "https://example.org/one",
                "",
                "not a link",
                "https://[broken/",
                "http://example.org/two",
                "magnet:?xt=urn:btih:abc",
            ]
        )

        self.assertEqual((added, valid), (3, 3))
        self.assertEqual(
            queued,
            [
                "https://example.org/one",
                "http://example.org/two",
                "magnet:?xt=urn:btih:abc",
            ],
        )
        self.assertEqual(app.url_entry.get(), "https://keep-this.example/")
        self.assertEqual(app.expected_checksum.get(), "sha256:" + "a" * 64)

    def test_history_migrates_existing_database_for_hidden_records(self):
        with TemporaryDirectory() as folder:
            database_path = Path(folder) / "history.sqlite3"
            with closing(sqlite3.connect(database_path)) as connection:
                connection.execute(
                    """
                    CREATE TABLE downloads (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        url TEXT NOT NULL,
                        status TEXT NOT NULL,
                        progress TEXT NOT NULL DEFAULT '—',
                        details TEXT NOT NULL DEFAULT '',
                        destination TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    """
                    INSERT INTO downloads
                        (url, status, destination, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    ("https://example.org/video", "Complete", folder, "now", "now"),
                )
                connection.commit()

            history = DownloadHistory(database_path)

            self.assertFalse(history.list_records()[0].hidden)
            history.set_hidden(history.list_records()[0].id, True)
            self.assertEqual(history.list_records(), [])

    def test_url_normalization_ignores_host_case_default_port_and_fragment(self):
        self.assertEqual(
            normalize_url("HTTPS://Example.org:443/video?id=1#part"),
            "https://example.org/video?id=1",
        )

    def test_duplicate_detection_ignores_completed_history(self):
        app = DownloaderApp.__new__(DownloaderApp)
        app.jobs = _FakeJobs({"1": "Queued", "2": "Complete"})
        app._queue_job_ids = list(app.jobs.get_children())
        app.jobs.set("1", "link", "https://example.org/video#first")
        app.jobs.set("2", "link", "https://example.org/video")

        self.assertTrue(app._has_pending_duplicate("HTTPS://EXAMPLE.ORG/video#second"))
        app.jobs.set("1", "status", "Complete")
        self.assertFalse(app._has_pending_duplicate("https://example.org/video"))

    def test_checksum_verification_checks_sha256(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "payload.bin"
            path.write_bytes(b"payload")
            actual, matches = verify_checksum(
                path,
                "sha256",
                "239f59ed55e737c77147cf55ad0c1b030b6d7ee748a7426952f9b852d5a935e5",
            )
            self.assertEqual(len(actual), 64)
            self.assertTrue(matches)
            self.assertFalse(verify_checksum(path, "md5", "0" * 32)[1])

    def test_checksum_entry_accepts_algorithm_prefix(self):
        app = DownloaderApp.__new__(DownloaderApp)
        app.checksum_algorithm = _FakeStringVar("SHA256")
        app.expected_checksum = _FakeStringVar("md5:" + "a" * 32)

        self.assertEqual(app._checksum_options(), ("md5", "a" * 32))

    def test_job_finish_verifies_checksum_and_marks_mismatch_failed(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "payload.bin"
            path.write_bytes(b"payload")
            app = DownloaderApp.__new__(DownloaderApp)
            app.events = queue.Queue()
            app.verified_checksums = {}
            app.download_options = {
                "good": {
                    "expected_checksum": (
                        "239f59ed55e737c77147cf55ad0c1b030b6d7ee748a7426952f9b852d5a935e5"
                    ),
                    "checksum_algorithm": "sha256",
                },
                "bad": {
                    "expected_checksum": "0" * 64,
                    "checksum_algorithm": "sha256",
                },
            }
            successful_future = Mock()
            successful_future.result.return_value = str(path)
            failed_future = Mock()
            failed_future.result.return_value = str(path)

            app._job_finished("good", successful_future)
            app._job_finished("bad", failed_future)

            self.assertEqual(app.events.get_nowait(), ("finished", "good", "Complete", str(path)))
            failed_event = app.events.get_nowait()
            self.assertEqual(failed_event[:3], ("finished", "bad", "Failed"))
            self.assertIn("checksum mismatch", failed_event[3])
            self.assertEqual(app.verified_checksums["good"], (
                "sha256",
                "239f59ed55e737c77147cf55ad0c1b030b6d7ee748a7426952f9b852d5a935e5",
            ))

    def test_completion_notification_names_the_downloaded_file(self):
        app = DownloaderApp.__new__(DownloaderApp)
        app.events = queue.Queue()
        app.events.put(
            ("finished", "1", "Complete", "C:\\Downloads\\video.mp4")
        )
        app.jobs = _FakeJobs({"1": "Downloading"})
        app._refresh_job_style = Mock()
        app._apply_queue_filter = Mock()
        app._download_paths = {"1": Path("C:\\Downloads\\video.mp4")}
        app.verified_checksums = {}
        app.overall_progress = Mock()
        app.progress_summary = _FakeStringVar()
        app.root = Mock()
        app._persist_job = Mock()
        app.cancel_events = {"1": threading.Event()}
        app.resume_events = {"1": threading.Event()}
        app.schedule_timers = {}
        app.download_options = {"1": {}}

        with patch("app_events.notify") as notify_download:
            app._process_events()

        notify_download.assert_called_once_with("Download complete", "video.mp4")

    def test_active_media_progress_schedules_preview_video_list_refresh(self):
        app = DownloaderApp.__new__(DownloaderApp)
        app.events = queue.Queue()
        app.events.put(
            ("progress", "1", "Downloading media", 42.0, "video.mp4 | 2.0 MB")
        )
        app.jobs = _FakeJobs({"1": "Downloading"})
        app.jobs.selected = ("1",)
        app._download_paths = {"1": Path("C:\\Downloads")}
        app._job_destinations = {"1": "C:\\Downloads"}
        app._preview_video_refresh_after = None
        app.overall_progress = Mock()
        app.progress_summary = _FakeStringVar()
        app.root = Mock()
        app._persist_job = Mock()
        app._refresh_job_style = Mock()
        app._apply_queue_filter = Mock()
        app._record_speed_sample = Mock()
        app.cancel_events = {}
        app.resume_events = {}
        app.schedule_timers = {}

        app._process_events()

        app.root.after.assert_has_calls(
            [
                call(
                    1500,
                    app._refresh_scheduled_preview_video_choices,
                ),
                call(100, app._process_events),
            ]
        )

    def test_skipped_playlist_items_are_reported_without_a_failure_dialog(self):
        app = DownloaderApp.__new__(DownloaderApp)
        app.events = queue.Queue()
        app.events.put(
            (
                "progress",
                "1",
                "Downloading",
                None,
                "Skipping unavailable playlist entry: YouTube sign-in required",
            )
        )
        app.events.put(("finished", "1", "Complete", "C:\\Downloads\\playlist"))
        app.jobs = _FakeJobs({"1": "Downloading"})
        app._download_paths = {"1": Path("C:\\Downloads\\playlist")}
        app._playlist_warnings = {}
        app.verified_checksums = {}
        app.overall_progress = Mock()
        app.progress_summary = _FakeStringVar()
        app.root = Mock()
        app._persist_job = Mock()
        app._refresh_job_style = Mock()
        app._apply_queue_filter = Mock()
        app._record_speed_sample = Mock()
        app.cancel_events = {"1": threading.Event()}
        app.resume_events = {}
        app.schedule_timers = {}
        app.download_options = {"1": {}}

        with (
            patch("app_events.notify"),
            patch("app_events.messagebox.showerror") as show_error,
        ):
            app._process_events()

        self.assertIn("1 playlist error(s) skipped", app.progress_summary.get())
        self.assertIn("remaining entries continued", app.progress_summary.get())
        show_error.assert_not_called()

    def test_global_bandwidth_limiter_is_cancellable(self):
        cancel_event = threading.Event()
        limiter = GlobalBandwidthLimiter(1024)
        cancel_event.set()
        self.assertFalse(limiter.acquire(1024, cancel_event))

    def test_global_bandwidth_limiter_is_shared_between_jobs(self):
        cancel_event = threading.Event()
        limiter = GlobalBandwidthLimiter(8192)
        self.assertTrue(limiter.acquire(8192, cancel_event))
        started = time.monotonic()
        self.assertTrue(limiter.acquire(8192, cancel_event))
        self.assertGreaterEqual(time.monotonic() - started, 0.75)

    def test_schedule_validation_requires_future_local_time(self):
        self.assertIsNone(DownloaderApp._parse_scheduled_start(""))
        with self.assertRaisesRegex(ValueError, "YYYY-MM-DD HH:MM"):
            DownloaderApp._parse_scheduled_start("tomorrow")
        scheduled = (datetime.now().astimezone() + timedelta(minutes=2)).strftime(
            "%Y-%m-%d %H:%M"
        )
        self.assertGreater(DownloaderApp._parse_scheduled_start(scheduled), time.time())

    def test_late_schedule_event_is_ignored_after_cancel_cleanup(self):
        app = DownloaderApp.__new__(DownloaderApp)
        app.events = queue.Queue()
        app.events.put(("start", "1"))
        app.schedule_timers = {}
        app.cancel_events = {}
        app.jobs = _FakeJobs({"1": "Cancelled"})
        app.root = _FakeRoot()

        app._process_events()

        self.assertEqual(app.jobs.set("1", "status"), "Cancelled")

    def test_bandwidth_cap_options_include_unlimited_and_expected_rates(self):
        self.assertIsNone(MAX_SPEEDS["Unlimited"])
        self.assertEqual(MAX_SPEEDS["256 KB/s"], 256 * 1024)
        self.assertEqual(MAX_SPEEDS["5 MB/s"], 5 * 1024 * 1024)

    def test_detects_direct_file_links(self):
        self.assertTrue(_is_direct_file_url("https://example.org/files/video.mp4?download=1"))
        self.assertTrue(_is_direct_file_url("https://example.org/archive.zip"))

    def test_common_archive_package_and_document_links_are_direct_files(self):
        for name in ("tool.bin", "src.tgz", "pkg.deb", "lib.whl", "data.tar.xz",
                     "book.epub", "disk.img", "data.json", "backup.zst"):
            with self.subTest(name=name):
                self.assertTrue(_is_direct_file_url(f"https://example.org/files/{name}?dl=1"))

    def test_does_not_treat_site_pages_as_direct_files(self):
        self.assertFalse(_is_direct_file_url("https://www.youtube.com/watch?v=example"))
        self.assertFalse(_is_direct_file_url("https://example.org/download?id=12"))

    def test_recognizes_magnet_uris_and_direct_torrent_urls(self):
        self.assertTrue(is_torrent_url("magnet:?xt=urn:btih:0123456789abcdef"))
        self.assertTrue(is_torrent_url("magnet:?xt=urn:btmh:1220abcdef"))
        self.assertTrue(is_torrent_url("https://example.org/files/archive.TORRENT?token=x"))
        self.assertFalse(is_torrent_url("magnet:?dn=missing-info-hash"))
        self.assertFalse(is_torrent_url("https://example.org/files/archive.zip"))
        self.assertFalse(is_torrent_url("https://example.org/download?id=123"))

    def test_auto_routes_torrent_links_to_aria2_engine(self):
        links = (
            "magnet:?xt=urn:btih:0123456789abcdef",
            "https://example.org/archive.torrent",
        )
        with patch("torrent_engine.download_torrent", return_value="saved") as downloader:
            for url in links:
                with self.subTest(url=url):
                    self.assertEqual(
                        download_url(
                            url,
                            Path("downloads"),
                            "auto",
                            "video",
                            "best",
                            "auto",
                            threading.Event(),
                            lambda _status, _percent, _details: None,
                            max_speed=512 * 1024,
                        ),
                        "saved",
                    )

        self.assertEqual(downloader.call_count, len(links))
        self.assertEqual(downloader.call_args.args[-2], 512 * 1024)

    def test_torrent_download_requires_aria2_with_install_hint(self):
        with (
            TemporaryDirectory() as folder,
            patch("torrent_engine._find_aria2", return_value=None),
        ):
            with self.assertRaisesRegex(RuntimeError, "aria2c"):
                download_torrent(
                    "magnet:?xt=urn:btih:0123456789abcdef",
                    Path(folder),
                    threading.Event(),
                    lambda _status, _percent, _details: None,
                )

    def test_find_aria2_checks_winget_install_folder(self):
        with TemporaryDirectory() as folder:
            package = (
                Path(folder)
                / "Microsoft"
                / "WinGet"
                / "Packages"
                / "aria2.aria2_test"
                / "aria2-build"
            )
            package.mkdir(parents=True)
            executable = package / "aria2c.exe"
            executable.touch()
            with (
                patch("torrent_engine.shutil.which", return_value=None),
                patch("torrent_engine.sys.platform", "win32"),
                patch.dict("torrent_engine.os.environ", {"LOCALAPPDATA": folder}),
            ):
                self.assertEqual(_find_aria2(), str(executable))

    def test_aria2_torrent_download_reports_completion_and_rate_limit(self):
        process = Mock()
        process.poll.return_value = None
        completed_status = {
            "gid": "0123456789abcdef",
            "status": "complete",
            "totalLength": "6",
            "completedLength": "6",
            "downloadSpeed": "0",
            "uploadSpeed": "0",
            "files": [{"path": "downloads/archive.bin"}],
        }

        def rpc_call(_endpoint, _secret, method, *args):
            if method == "tellActive":
                return [{"gid": "0123456789abcdef", "infoHash": "abc"}]
            if method in {"tellWaiting", "tellStopped"}:
                return []
            if method == "tellStatus":
                return completed_status
            self.fail(f"Unexpected aria2 RPC method: {method}")

        progress = []
        with (
            TemporaryDirectory() as folder,
            patch("torrent_engine._find_aria2", return_value="aria2c"),
            patch("torrent_engine.subprocess.Popen", return_value=process) as popen,
            patch("torrent_engine._rpc_call", side_effect=rpc_call),
            patch("torrent_engine._rpc_port", return_value=45678),
        ):
            result = download_torrent(
                "magnet:?xt=urn:btih:0123456789abcdef",
                Path(folder),
                threading.Event(),
                lambda *event: progress.append(event),
                max_speed=512 * 1024,
            )

        self.assertEqual(result, str(Path("downloads") / "archive.bin"))
        command = popen.call_args.args[0]
        self.assertIn("--max-download-limit=524288", command)
        self.assertIn("--seed-ratio=0.0", command)
        self.assertEqual(progress[-1][1], 100.0)
        process.terminate.assert_called_once()

    def test_common_public_video_site_links_route_to_ytdlp(self):
        urls = (
            "https://www.youtube.com/watch?v=example",
            "https://www.tiktok.com/@creator/video/1234567890",
            "https://www.facebook.com/watch/?v=1234567890",
            "https://www.instagram.com/reel/example/",
            "https://t.me/example/123",
        )
        with patch("download_engine._download_with_ytdlp", return_value="saved") as downloader:
            for url in urls:
                with self.subTest(url=url):
                    result = download_url(
                        url,
                        Path("downloads"),
                        "auto",
                        "video",
                        "best",
                        "auto",
                        threading.Event(),
                        lambda _status, _percent, _details: None,
                    )
                    self.assertEqual(result, "saved")

        self.assertEqual(downloader.call_count, len(urls))

    def test_installed_ytdlp_extractors_match_common_public_platform_urls(self):
        from yt_dlp.extractor import gen_extractors

        samples = {
            "youtube": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "TikTok": "https://www.tiktok.com/@scout2015/video/6718335390845095173",
            "facebook": "https://www.facebook.com/watch/?v=1234567890",
            "Instagram": "https://www.instagram.com/reel/C0ffee12345/",
            "telegram:embed": "https://t.me/example/123",
        }
        extractors = list(gen_extractors())
        for expected_name, url in samples.items():
            with self.subTest(platform=expected_name):
                self.assertTrue(
                    any(
                        extractor.IE_NAME == expected_name and extractor.suitable(url)
                        for extractor in extractors
                    )
                )

    def test_media_site_urls_with_file_extensions_route_to_ytdlp(self):
        with (
            patch(
                "download_engine._is_supported_media_site_url", return_value=True
            ) as media_site,
            patch(
                "download_engine._download_with_ytdlp", return_value="saved"
            ) as ytdlp,
            patch("download_engine._download_direct") as direct,
        ):
            result = download_url(
                "https://www.facebook.com/watch/video.mp4",
                Path("downloads"),
                "auto",
                "video",
                "best",
                "auto",
                threading.Event(),
                lambda _status, _percent, _details: None,
            )

        self.assertEqual(result, "saved")
        media_site.assert_called_once()
        ytdlp.assert_called_once()
        direct.assert_not_called()

    def test_auto_falls_back_to_ytdlp_when_direct_link_returns_web_page(self):
        with (
            patch(
                "download_engine._is_supported_media_site_url", return_value=False
            ),
            patch(
                "download_engine._download_direct",
                side_effect=WebPageResponseError(
                    "This link returned a web page, not a direct file."
                ),
            ) as direct,
            patch(
                "download_engine._download_with_ytdlp", return_value="saved"
            ) as ytdlp,
        ):
            result = download_url(
                "https://example.com/video.mp4",
                Path("downloads"),
                "auto",
                "video",
                "best",
                "auto",
                threading.Event(),
                lambda _status, _percent, _details: None,
            )

        self.assertEqual(result, "saved")
        direct.assert_called_once()
        ytdlp.assert_called_once()

    def test_direct_file_source_keeps_web_page_error_with_supported_site_advice(self):
        with patch(
            "download_engine._download_direct",
            side_effect=WebPageResponseError(
                "This link returned a web page, not a direct file."
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "Supported site"):
                download_url(
                    "https://example.com/video.mp4",
                    Path("downloads"),
                    "direct file",
                    "video",
                    "best",
                    "auto",
                    threading.Event(),
                    lambda _status, _percent, _details: None,
                )

    def test_auto_falls_back_to_direct_when_ytdlp_reports_unsupported_url(self):
        with (
            patch(
                "download_engine._download_with_ytdlp",
                side_effect=RuntimeError(
                    "ERROR: Unsupported URL: https://example.com/watch/1"
                ),
            ) as ytdlp,
            patch(
                "download_engine._download_direct", return_value="saved-file"
            ) as direct,
        ):
            result = download_url(
                "https://example.com/watch/1",
                Path("downloads"),
                "auto",
                "video",
                "best",
                "auto",
                threading.Event(),
                lambda _status, _percent, _details: None,
            )

        self.assertEqual(result, "saved-file")
        ytdlp.assert_called_once()
        direct.assert_called_once()

    def test_supported_site_source_does_not_fall_back_to_direct_on_unsupported_url(self):
        with (
            patch(
                "download_engine._download_with_ytdlp",
                side_effect=RuntimeError(
                    "ERROR: Unsupported URL: https://example.com/watch/1"
                ),
            ) as ytdlp,
            patch("download_engine._download_direct") as direct,
        ):
            with self.assertRaisesRegex(RuntimeError, "Unsupported URL"):
                download_url(
                    "https://example.com/watch/1",
                    Path("downloads"),
                    "supported site",
                    "video",
                    "best",
                    "auto",
                    threading.Event(),
                    lambda _status, _percent, _details: None,
                )

        ytdlp.assert_called_once()
        direct.assert_not_called()

    def test_site_error_advice_is_appended_to_sign_in_errors(self):
        with patch(
            "download_engine._download_with_ytdlp",
            side_effect=RuntimeError(
                "ERROR: [youtube] Sign in to confirm you're not a bot."
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "Browser cookies"):
                download_url(
                    "https://www.youtube.com/watch?v=example",
                    Path("downloads"),
                    "supported site",
                    "video",
                    "best",
                    "auto",
                    threading.Event(),
                    lambda _status, _percent, _details: None,
                )

    def test_resolution_options_are_upper_limits(self):
        self.assertEqual(
            _video_format_selector("4320p"),
            "(bestvideo[height<=4320]/bestvideo[width<=4320])+bestaudio/(best[height<=4320]/best[width<=4320]/best)",
        )
        self.assertEqual(
            _video_format_selector("144p"),
            "(bestvideo[height<=144]/bestvideo[width<=144])+bestaudio/(best[height<=144]/best[width<=144]/best)",
        )
        self.assertEqual(_video_format_selector("best"), "bestvideo+bestaudio/best")

    def test_progress_details_show_filename_size_speed_and_eta(self):
        details = _progress_details(
            r"C:\Downloads\video.mp4",
            2 * 1024 * 1024,
            4 * 1024 * 1024,
            1024 * 1024,
            65,
        )
        self.assertEqual(details, "video.mp4 | 2.0 / 4.0 MB | 1.00 MB/s | ETA 1:05")

    def test_single_video_option_disables_playlist_download(self):
        with TemporaryDirectory() as folder, patch("download_engine.yt_dlp.YoutubeDL") as youtube_dl:
            downloader = youtube_dl.return_value.__enter__.return_value
            downloader.extract_info.return_value = {"_filename": "video.mp4"}

            _download_with_ytdlp(
                "https://example.org/video",
                Path(folder),
                "video",
                "1080p",
                "single video",
                threading.Event(),
                lambda _status, _percent, _details: None,
            )

            options = youtube_dl.call_args.args[0]
            self.assertTrue(options["noplaylist"])
            self.assertNotIn("ignoreerrors", options)
            self.assertIn("height<=1080", options["format"])
            self.assertEqual(options["concurrent_fragment_downloads"], 8)

    def test_media_options_accept_source_audio_and_bandwidth_cap(self):
        with TemporaryDirectory() as folder, patch("download_engine.yt_dlp.YoutubeDL") as youtube_dl:
            downloader = youtube_dl.return_value.__enter__.return_value
            downloader.extract_info.return_value = {"_filename": "audio.webm"}

            _download_with_ytdlp(
                "https://example.org/audio",
                Path(folder),
                "best audio",
                "best",
                "single video",
                threading.Event(),
                lambda _status, _percent, _details: None,
                max_speed=1024 * 1024,
            )

            options = youtube_dl.call_args.args[0]
            self.assertEqual(options["format"], "bestaudio/best")
            self.assertEqual(options["ratelimit"], 1024 * 1024)
            self.assertNotIn("postprocessors", options)

    def test_entire_playlist_option_keeps_playlist_items(self):
        with TemporaryDirectory() as folder, patch("download_engine.yt_dlp.YoutubeDL") as youtube_dl:
            downloader = youtube_dl.return_value.__enter__.return_value
            downloader.extract_info.return_value = {"_filename": "playlist.mp4"}
            progress_events = []

            _download_with_ytdlp(
                "https://example.org/playlist",
                Path(folder),
                "video",
                "best",
                "entire playlist",
                threading.Event(),
                lambda status, percent, details: progress_events.append(
                    (status, percent, details)
                ),
            )

            options = youtube_dl.call_args.args[0]
            self.assertFalse(options["noplaylist"])
            self.assertIs(options["ignoreerrors"], True)
            self.assertEqual(options["skip_playlist_after_errors"], 0)
            self.assertTrue(options["lazy_playlist"])
            options["logger"].error(
                "ERROR: Sign in to confirm you are not a bot; browser cookie expired"
            )
            self.assertIn(
                (
                    "Downloading",
                    None,
                    "Skipping unavailable playlist entry: A playlist item needs a "
                    "refreshed sign-in session; it was skipped. Continuing with "
                    "remaining entries.",
                ),
                progress_events,
            )
            self.assertNotIn("cookie expired", progress_events[-1][2])
            self.assertIn("playlist_title", options["outtmpl"]["default"])
            self.assertIn("playlist_index", options["outtmpl"]["default"])

    def test_playlist_partial_completion_reports_downloaded_and_skipped_counts(self):
        with TemporaryDirectory() as folder, patch("download_engine.yt_dlp.YoutubeDL") as youtube_dl:
            downloader = youtube_dl.return_value.__enter__.return_value
            progress_events = []

            def extract_with_partial_result(*_args, **_kwargs):
                options = youtube_dl.call_args.args[0]
                hook = options["progress_hooks"][0]
                for index, item_id in ((1, "ok-one"), (2, "ok-two")):
                    hook({
                        "status": "finished",
                        "filename": f"{item_id}.mp4",
                        "downloaded_bytes": 100,
                        "info_dict": {"playlist_index": index, "id": item_id},
                    })
                options["logger"].error(
                    "ERROR: Sign in to confirm you are not a bot; cookie expired"
                )
                return {
                    "entries": [
                        {"id": "ok-one", "playlist_index": 1},
                        {"id": "ok-two", "playlist_index": 2},
                        None,
                    ],
                    "requested_downloads": [
                        {"filepath": str(Path(folder) / "item.mp4")}
                    ],
                }

            downloader.extract_info.side_effect = extract_with_partial_result
            _download_with_ytdlp(
                "https://example.org/playlist",
                Path(folder),
                "video",
                "best",
                "entire playlist",
                threading.Event(),
                lambda status, percent, details: progress_events.append(
                    (status, percent, details)
                ),
            )

            partial = [
                event for event in progress_events
                if event[0] == "Playlist partially complete"
            ]
            self.assertEqual(len(partial), 1)
            self.assertIn(
                "Downloaded 2 of 3 playlist items; skipped 1.",
                partial[0][2],
            )
            self.assertIn("refreshed Browser cookies", partial[0][2])

    def test_speed_modes_map_to_fragment_worker_limits(self):
        self.assertEqual(_fragment_workers("balanced"), 4)
        self.assertEqual(_fragment_workers("fast"), 8)
        self.assertEqual(_fragment_workers("maximum"), 16)

    def test_media_cancellation_stays_distinct_from_download_failure(self):
        with TemporaryDirectory() as folder, patch("download_engine.yt_dlp.YoutubeDL") as youtube_dl:
            downloader = youtube_dl.return_value.__enter__.return_value
            cancel_event = threading.Event()

            def cancel_during_extract(*_args, **_kwargs):
                cancel_event.set()
                raise RuntimeError("yt-dlp stopped after cancellation")

            downloader.extract_info.side_effect = cancel_during_extract
            with self.assertRaises(DownloadCancelled):
                _download_with_ytdlp(
                    "https://example.org/video",
                    Path(folder),
                    "video",
                    "1080p",
                    "single video",
                    cancel_event,
                    lambda _status, _percent, _details: None,
                )

    def test_output_template_separates_playlist_and_single_video_paths(self):
        import yt_dlp

        template = (
            "%(playlist_title,playlist|Single Videos)s/"
            "%(playlist_index&{} - |)s%(title).200B [%(id)s].%(ext)s"
        )
        with yt_dlp.YoutubeDL({"quiet": True, "outtmpl": {"default": template}}) as ydl:
            single = {"title": "Example", "id": "abc", "ext": "mp4"}
            playlist = {
                "title": "Example",
                "id": "abc",
                "ext": "mp4",
                "playlist_title": "My List",
                "playlist_index": 2,
            }

            single_path = ydl.prepare_filename(single).replace("\\", "/")
            playlist_path = ydl.prepare_filename(playlist).replace("\\", "/")

        self.assertEqual(single_path, "Single Videos/Example [abc].mp4")
        self.assertEqual(playlist_path, "My List/2 - Example [abc].mp4")

    def test_sanitizes_windows_unsafe_names(self):
        self.assertEqual(_safe_filename(r"..\folder\bad:name?.mp4"), "bad_name_.mp4")
        self.assertEqual(_safe_filename("CON"), "_CON")
        self.assertEqual(_safe_filename("CON .txt"), "_CON.txt")
        self.assertEqual(_safe_filename("report.txt "), "report.txt")

    def test_releases_claimed_target_for_reuse(self):
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            target = _claim_target(directory, "archive.zip")

            _release_target(target)
            next_target = _claim_target(directory, "archive.zip")

            try:
                self.assertEqual(target, next_target)
            finally:
                _release_target(next_target)

    def test_resumes_existing_partial_and_avoids_active_duplicate(self):
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            (directory / "archive.zip.part").write_bytes(b"partial")

            first = _claim_target(directory, "archive.zip")
            second = _claim_target(directory, "archive.zip")
            try:
                self.assertEqual(first.name, "archive.zip")
                self.assertEqual(second.name, "archive (1).zip")
            finally:
                with TARGET_LOCK:
                    ACTIVE_TARGETS.discard(str(first.resolve()).casefold())
                    ACTIVE_TARGETS.discard(str(second.resolve()).casefold())

    def test_resumes_direct_file_and_uses_original_filename(self):
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            (directory / "archive.bin.part").write_bytes(b"abc")
            session = _FakeSession()

            with patch("download_engine.requests.Session", return_value=session):
                result = _download_direct(
                    "https://example.org/archive.bin",
                    directory,
                    threading.Event(),
                    lambda _status, _percent, _details: None,
                )

            self.assertEqual(session.headers, {"Range": "bytes=3-"})
            self.assertEqual(Path(result).name, "archive.bin")
            self.assertEqual(Path(result).read_bytes(), b"abcdef")

    def test_direct_download_applies_selected_bandwidth_cap(self):
        with TemporaryDirectory() as folder:
            with (
                patch("download_engine.requests.Session", return_value=_FakeSession()),
                patch("download_engine._limit_chunk_rate") as limit_rate,
            ):
                _download_direct(
                    "https://example.org/archive.bin",
                    Path(folder),
                    threading.Event(),
                    lambda _status, _percent, _details: None,
                    max_speed=512 * 1024,
                )

            limit_rate.assert_called_once()
            self.assertEqual(limit_rate.call_args.args[0], 3)
            self.assertEqual(limit_rate.call_args.args[1], 512 * 1024)

    def test_direct_download_limits_chunk_before_writing_it(self):
        with TemporaryDirectory() as folder:
            operations = []
            original_open = Path.open

            class RecordingOutput:
                def __init__(self, output):
                    self.output = output

                def __enter__(self):
                    self.output.__enter__()
                    return self

                def __exit__(self, *args):
                    return self.output.__exit__(*args)

                def __getattr__(self, name):
                    return getattr(self.output, name)

                def write(self, chunk):
                    operations.append("write")
                    return self.output.write(chunk)

            def tracked_open(path, *args, **kwargs):
                output = original_open(path, *args, **kwargs)
                if path.name.endswith(".part"):
                    return RecordingOutput(output)
                return output

            def record_rate_limit(*_args):
                operations.append("limit")

            with (
                patch("download_engine.requests.Session", return_value=_FakeSession()),
                patch("download_engine.Path.open", autospec=True, side_effect=tracked_open),
                patch("download_engine._limit_chunk_rate", side_effect=record_rate_limit),
            ):
                _download_direct(
                    "https://example.org/archive.bin",
                    Path(folder),
                    threading.Event(),
                    lambda _status, _percent, _details: None,
                    max_speed=512 * 1024,
                )

            self.assertEqual(operations, ["limit", "write"])

    def test_parallel_resume_discards_oversized_segment_from_progress(self):
        import json
        from download_engine import _parallel_range_download

        data = b"abcdef"
        progress_values = []

        with TemporaryDirectory() as folder:
            directory = Path(folder)
            target = directory / "archive.bin"
            target.with_name(target.name + ".segments.json").write_text(
                json.dumps({
                    "url": "https://example.org/archive.bin",
                    "total": len(data),
                    "validator": 'etag:"stable"',
                    "segments": [
                        {"index": 0, "start": 0, "end": 1},
                        {"index": 1, "start": 2, "end": 3},
                        {"index": 2, "start": 4, "end": 5},
                    ],
                }),
                encoding="utf-8",
            )
            # The persisted first segment is longer than its assigned range.
            # Initial progress counts its expected two bytes, then the worker
            # must remove that stale count before fetching the segment again.
            target.with_name(target.name + ".part.segment-00").write_bytes(b"bad")

            def ranged_get(_url, headers, **_kwargs):
                start, end = map(int, headers["Range"].removeprefix("bytes=").split("-"))
                return _RangeResponse(data[start:end + 1], start, end, len(data))

            with patch("download_engine.requests.get", side_effect=ranged_get):
                result = _parallel_range_download(
                    "https://example.org/archive.bin",
                    target,
                    len(data),
                    3,
                    'etag:"stable"',
                    threading.Event(),
                    None,
                    lambda _status, percent, _details: (
                        progress_values.append(percent) if percent is not None else None
                    ),
                )

            self.assertEqual(Path(result).read_bytes(), data)
            self.assertTrue(progress_values)
            self.assertLessEqual(max(progress_values), 100.0)
            self.assertEqual(progress_values[-1], 100.0)

    def test_parallel_direct_download_uses_multiple_ranges_and_assembles_file(self):
        data = b"abcdef"
        range_headers = []

        def ranged_get(_url, headers, **_kwargs):
            range_headers.append(dict(headers))
            requested = headers["Range"].removeprefix("bytes=").split("-")
            start, end = map(int, requested)
            return _RangeResponse(data[start:end + 1], start, end, len(data))

        session = _FakeSession()
        session.get = lambda _url, headers, **_kwargs: _ParallelProbeResponse()
        with (
            TemporaryDirectory() as folder,
            patch("download_engine.PARALLEL_MIN_SIZE", 1),
            patch("download_engine.requests.Session", return_value=session),
            patch("download_engine.requests.get", side_effect=ranged_get),
        ):
            result = _download_direct(
                "https://example.org/archive.bin",
                Path(folder),
                threading.Event(),
                lambda _status, _percent, _details: None,
                speed_mode="fast",
            )

            self.assertEqual(Path(result).read_bytes(), data)
            self.assertEqual(Path(result).name, "archive.bin")
            self.assertEqual(len(range_headers), 6, repr(range_headers))
            self.assertTrue(all(header.get("If-Range") == '"stable"' for header in range_headers))
            self.assertEqual(list(Path(folder).glob("*.segment-*")), [])
            self.assertEqual(list(Path(folder).glob("*.segments.json")), [])

    def test_rejects_incomplete_206_response_as_a_complete_new_download(self):
        with TemporaryDirectory() as folder:
            session = _RecordingSession(
                _ParallelProbeResponse(),
                _IncompleteInitialRangeResponse(),
            )
            with patch("download_engine.requests.Session", return_value=session):
                with self.assertRaisesRegex(
                    ValueError, "incomplete range for a new download"
                ):
                    _download_direct(
                        "https://example.org/archive.bin",
                        Path(folder),
                        threading.Event(),
                        lambda _status, _percent, _details: None,
                    )

            self.assertFalse((Path(folder) / "archive.bin").exists())
            self.assertFalse((Path(folder) / "archive.bin.part").exists())

    def test_retries_connection_drop_and_resumes_partial_file(self):
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            session = _RecordingSession(
                _ParallelProbeResponse(),
                _DisconnectingResponse(),
                _RangeResponse(b"def", 3, 5, 6),
            )
            with (
                patch("download_engine.requests.Session", return_value=session),
                patch("download_engine._wait_for_retry", return_value=False),
            ):
                result = _download_direct(
                    "https://example.org/archive.bin",
                    directory,
                    threading.Event(),
                    lambda _status, _percent, _details: None,
                )

            self.assertEqual(
                session.request_headers,
                [{"Range": "bytes=0-0"}, {}, {"Range": "bytes=3-"}],
            )
            self.assertEqual(Path(result).read_bytes(), b"abcdef")

    def test_retry_budget_resets_when_each_attempt_makes_progress(self):
        # Three connection drops in a row would exceed a budget of 2 attempts - but
        # each one delivers new bytes before dropping, so none of them should be
        # held against that budget, and the download should still finish.
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            (directory / "archive.bin.part").touch()   # pre-existing partial skips the probe
            session = _RecordingSession(
                _DisconnectingResponse(),
                _DisconnectingRangeResponse(b"d", 3, 5, 6),
                _DisconnectingRangeResponse(b"e", 4, 5, 6),
                _RangeResponse(b"f", 5, 5, 6),
            )
            policy = RetryPolicy(attempts=2, base_delay=0, max_delay=0)
            with (
                patch("download_engine.requests.Session", return_value=session),
                patch("download_engine._wait_for_retry", return_value=False),
            ):
                result = _download_direct(
                    "https://example.org/archive.bin",
                    directory,
                    threading.Event(),
                    lambda *_args: None,
                    retry_policy=policy,
                )
            self.assertEqual(Path(result).read_bytes(), b"abcdef")
            self.assertEqual(len(session.request_headers), 4)

    def test_retry_budget_still_stops_without_any_progress(self):
        # A connection that never delivers a single byte must still be abandoned
        # after the configured number of attempts; progress-based resets must not
        # turn the budget into an unbounded retry loop.
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            (directory / "archive.bin.part").touch()
            session = _RecordingSession(
                _ImmediatelyDisconnectingResponse(),
                _ImmediatelyDisconnectingResponse(),
            )
            policy = RetryPolicy(attempts=2, base_delay=0, max_delay=0)
            with (
                patch("download_engine.requests.Session", return_value=session),
                patch("download_engine._wait_for_retry", return_value=False),
            ):
                with self.assertRaisesRegex(RuntimeError, "after 2 attempts"):
                    _download_direct(
                        "https://example.org/archive.bin",
                        directory,
                        threading.Event(),
                        lambda *_args: None,
                        retry_policy=policy,
                    )
            self.assertEqual(len(session.request_headers), 2)

    def test_resume_continues_when_server_returns_valid_short_range(self):
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            (directory / "archive.bin.part").write_bytes(b"ab")
            session = _RecordingSession(
                _RangeResponse(b"cd", 2, 3, 6),
                _RangeResponse(b"ef", 4, 5, 6),
            )
            with (
                patch("download_engine.requests.Session", return_value=session),
                patch("download_engine._wait_for_retry", return_value=False),
            ):
                result = _download_direct(
                    "https://example.org/archive.bin",
                    directory,
                    threading.Event(),
                    lambda _status, _percent, _details: None,
                )

            self.assertEqual(Path(result).read_bytes(), b"abcdef")
            self.assertEqual(
                session.request_headers,
                [
                    {"Range": "bytes=2-"},
                    {"Range": "bytes=4-"},
                ],
            )

    def test_pause_waits_for_resume_and_observes_cancellation(self):
        cancel_event = threading.Event()
        resume_event = threading.Event()
        completed = threading.Event()

        thread = threading.Thread(
            target=lambda: (_wait_until_resumed(cancel_event, resume_event), completed.set())
        )
        thread.start()
        time.sleep(0.05)
        self.assertFalse(completed.is_set())
        resume_event.set()
        thread.join(timeout=1)
        self.assertTrue(completed.is_set())

        resume_event.clear()
        cancel_event.set()
        with self.assertRaises(DownloadCancelled) as raised:
            _wait_until_resumed(cancel_event, resume_event)
        self.assertEqual(str(raised.exception), "Download cancelled.")


if __name__ == "__main__":
    unittest.main()


class ParallelRangeFallbackTests(unittest.TestCase):
    def test_parallel_range_error_falls_back_to_single_stream(self):
        from download_engine import _download_direct

        with TemporaryDirectory() as folder:
            probe = Mock()
            probe.__enter__ = Mock(return_value=probe)
            probe.__exit__ = Mock(return_value=False)
            probe.status_code = 206
            probe.headers = {
                "Content-Range": "bytes 0-0/5000000",
                "Content-Type": "application/octet-stream",
                "ETag": '"stable-v1"',
            }
            probe.url = "https://files.example/asset.bin"

            response = Mock()
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=False)
            response.status_code = 200
            response.headers = {
                "Content-Type": "application/octet-stream",
                "Content-Length": "7",
            }
            response.iter_content.return_value = iter([b"payload"])
            response.url = "https://files.example/asset.bin"

            session = Mock()
            session.headers = {}
            session.get.side_effect = [probe, response]
            progress = Mock()
            with (
                patch("download_engine.requests.Session", return_value=session),
                patch("download_engine.load_cookies", return_value=None),
                patch(
                    "download_engine._parallel_range_download",
                    side_effect=RuntimeError("range response was invalid"),
                ) as parallel,
            ):
                result = _download_direct(
                    "https://files.example/asset.bin",
                    Path(folder),
                    threading.Event(),
                    progress,
                    retry_policy=RetryPolicy(attempts=1, base_delay=0, max_delay=0),
                )

            self.assertEqual(Path(result).read_bytes(), b"payload")
            parallel.assert_called_once()
            self.assertEqual(session.get.call_count, 2)
            self.assertTrue(
                any(
                    call.args[0] == "Parallel download unavailable; retrying normally"
                    for call in progress.call_args_list
                )
            )
