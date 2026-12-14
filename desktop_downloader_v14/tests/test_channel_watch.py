"""Tests for channel_watch.py: watching a channel/playlist for videos not seen before.

list_entries() is the only part that touches the network (through yt-dlp), so it is
tested here with yt_dlp.YoutubeDL replaced by a small fake that returns canned info
dicts, exactly the shapes yt-dlp's "flat" extraction actually produces. Everything
else is pure and tested directly.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import channel_watch
import yt_dlp


class FakeYoutubeDL:
    """Stands in for yt_dlp.YoutubeDL: records the options it was built with and
    returns a canned info dict (or raises) from extract_info, like the real thing
    would after reading a channel or playlist's listing page."""

    last_options: dict | None = None

    def __init__(self, options: dict) -> None:
        FakeYoutubeDL.last_options = options
        self._info = None
        self._error: Exception | None = None

    def __enter__(self) -> "FakeYoutubeDL":
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None

    def extract_info(self, url: str, download: bool = False) -> dict | None:
        if self._error is not None:
            raise self._error
        return self._info


def fake_ydl_returning(info: dict | None = None, error: Exception | None = None):
    def factory(options: dict) -> FakeYoutubeDL:
        instance = FakeYoutubeDL(options)
        instance._info = info
        instance._error = error
        return instance
    return factory


class LoadDumpTests(unittest.TestCase):
    def test_round_trips_through_json(self) -> None:
        watches = [
            channel_watch.ChannelWatch(url="https://x/", folder="/tmp", every_minutes=60,
                                        known_ids=["a", "b"]),
        ]
        restored = channel_watch.load(channel_watch.dump(watches))
        self.assertEqual(restored, watches)

    def test_blank_or_garbage_input_loads_as_no_watches(self) -> None:
        self.assertEqual(channel_watch.load(""), [])
        self.assertEqual(channel_watch.load("not json"), [])
        self.assertEqual(channel_watch.load("[1, 2, 3]"), [])


class DueAndMarkCheckedTests(unittest.TestCase):
    def test_due_returns_only_watches_whose_time_has_come(self) -> None:
        not_yet = channel_watch.ChannelWatch(url="https://a/", folder="/tmp", every_minutes=60,
                                              next_run=1_000.0)
        overdue = channel_watch.ChannelWatch(url="https://b/", folder="/tmp", every_minutes=60,
                                              next_run=100.0)
        self.assertEqual(channel_watch.due([not_yet, overdue], now=500.0), [overdue])

    def test_mark_checked_schedules_the_next_run_from_now_not_from_the_missed_slot(self) -> None:
        """An app that was closed for three days must not try to "catch up" three missed
        checks in a row the moment it reopens - one check now is enough."""
        watch = channel_watch.ChannelWatch(url="https://x/", folder="/tmp", every_minutes=60,
                                            next_run=100.0)
        channel_watch.mark_checked(watch, "Found 2 new video(s)", now=100_000.0)
        self.assertEqual(watch.next_run, 100_000.0 + 60 * 60)
        self.assertEqual(watch.last_run, 100_000.0)
        self.assertEqual(watch.last_result, "Found 2 new video(s)")

    def test_mark_checked_updates_known_ids_when_given(self) -> None:
        watch = channel_watch.ChannelWatch(url="https://x/", folder="/tmp", every_minutes=60,
                                            known_ids=["old"])
        channel_watch.mark_checked(watch, "ok", known_ids=["old", "new"], now=1.0)
        self.assertEqual(watch.known_ids, ["old", "new"])

    def test_mark_checked_leaves_known_ids_alone_on_a_failed_check(self) -> None:
        """A transient failure (network hiccup) must not make the app forget what it had
        already seen, or every already-downloaded video would look "new" again next time."""
        watch = channel_watch.ChannelWatch(url="https://x/", folder="/tmp", every_minutes=60,
                                            known_ids=["old"])
        channel_watch.mark_checked(watch, "Failed: timed out", now=1.0)
        self.assertEqual(watch.known_ids, ["old"])

    def test_known_ids_are_capped_so_a_huge_channel_does_not_grow_without_bound(self) -> None:
        watch = channel_watch.ChannelWatch(url="https://x/", folder="/tmp", every_minutes=60)
        huge = [str(n) for n in range(channel_watch.MAX_KNOWN_IDS + 500)]
        channel_watch.mark_checked(watch, "ok", known_ids=huge, now=1.0)
        self.assertEqual(len(watch.known_ids), channel_watch.MAX_KNOWN_IDS)
        self.assertEqual(watch.known_ids, huge[-channel_watch.MAX_KNOWN_IDS:])


class FindNewEntriesTests(unittest.TestCase):
    def test_entries_not_in_known_ids_are_new(self) -> None:
        entries = [{"id": "1", "url": "u1", "title": "One"}, {"id": "2", "url": "u2", "title": "Two"}]
        self.assertEqual(channel_watch.find_new_entries(entries, ["1"]), [entries[1]])

    def test_everything_is_new_the_first_time(self) -> None:
        entries = [{"id": "1", "url": "u1", "title": "One"}]
        self.assertEqual(channel_watch.find_new_entries(entries, []), entries)

    def test_nothing_is_new_once_everything_has_been_seen(self) -> None:
        entries = [{"id": "1", "url": "u1", "title": "One"}]
        self.assertEqual(channel_watch.find_new_entries(entries, ["1"]), [])

    def test_order_of_entries_is_preserved(self) -> None:
        entries = [{"id": str(n), "url": f"u{n}", "title": f"T{n}"} for n in range(5)]
        self.assertEqual(channel_watch.find_new_entries(entries, ["2"]),
                          [entries[0], entries[1], entries[3], entries[4]])


class ListEntriesTests(unittest.TestCase):
    def test_a_playlist_or_channel_listing_is_read_as_a_list_of_videos(self) -> None:
        info = {"entries": [
            {"id": "aaa", "webpage_url": "https://www.youtube.com/watch?v=aaa", "title": "Newest"},
            {"id": "bbb", "webpage_url": "https://www.youtube.com/watch?v=bbb", "title": "Older"},
        ]}
        with mock.patch.object(yt_dlp, "YoutubeDL", fake_ydl_returning(info)):
            entries = channel_watch.list_entries("https://www.youtube.com/@someone")
        self.assertEqual(entries, [
            {"id": "aaa", "url": "https://www.youtube.com/watch?v=aaa", "title": "Newest"},
            {"id": "bbb", "url": "https://www.youtube.com/watch?v=bbb", "title": "Older"},
        ])

    def test_a_single_video_link_is_read_as_one_entry(self) -> None:
        info = {"id": "solo", "webpage_url": "https://www.youtube.com/watch?v=solo", "title": "Solo video"}
        with mock.patch.object(yt_dlp, "YoutubeDL", fake_ydl_returning(info)):
            entries = channel_watch.list_entries("https://www.youtube.com/watch?v=solo")
        self.assertEqual(entries, [{"id": "solo", "url": "https://www.youtube.com/watch?v=solo",
                                     "title": "Solo video"}])

    def test_a_bare_video_id_reported_instead_of_a_url_is_turned_into_a_real_link(self) -> None:
        """Flat extraction for some sites, YouTube's own tab/playlist extractor included,
        can report just the bare video id in "url" with no "webpage_url" at all."""
        info = {"entries": [{"id": "xyz", "url": "xyz", "title": "Bare id entry"}]}
        with mock.patch.object(yt_dlp, "YoutubeDL", fake_ydl_returning(info)):
            entries = channel_watch.list_entries("https://www.youtube.com/@someone")
        self.assertEqual(entries, [{"id": "xyz", "url": "https://www.youtube.com/watch?v=xyz",
                                     "title": "Bare id entry"}])

    def test_entries_missing_an_id_or_any_url_are_skipped_not_crashed_on(self) -> None:
        info = {"entries": [
            {"id": None, "url": "https://x/1", "title": "No id"},
            {"id": "ok", "url": "", "webpage_url": "", "title": "No url"},
            {"id": "good", "webpage_url": "https://x/good", "title": "Fine"},
        ]}
        with mock.patch.object(yt_dlp, "YoutubeDL", fake_ydl_returning(info)):
            entries = channel_watch.list_entries("https://x/")
        self.assertEqual(entries, [{"id": "good", "url": "https://x/good", "title": "Fine"}])

    def test_an_entry_with_no_title_falls_back_to_its_url_as_a_label(self) -> None:
        info = {"entries": [{"id": "a", "webpage_url": "https://x/a", "title": ""}]}
        with mock.patch.object(yt_dlp, "YoutubeDL", fake_ydl_returning(info)):
            entries = channel_watch.list_entries("https://x/")
        self.assertEqual(entries[0]["title"], "https://x/a")

    def test_no_videos_found_is_an_empty_list_not_an_error(self) -> None:
        with mock.patch.object(yt_dlp, "YoutubeDL", fake_ydl_returning(None)):
            self.assertEqual(channel_watch.list_entries("https://x/empty"), [])
        with mock.patch.object(yt_dlp, "YoutubeDL", fake_ydl_returning({"entries": []})):
            self.assertEqual(channel_watch.list_entries("https://x/empty"), [])

    def test_a_yt_dlp_failure_is_reported_as_a_channel_watch_error(self) -> None:
        with mock.patch.object(
            yt_dlp, "YoutubeDL",
            fake_ydl_returning(error=yt_dlp.utils.DownloadError("could not reach the page")),
        ):
            with self.assertRaises(channel_watch.ChannelWatchError):
                channel_watch.list_entries("https://x/down")

    def test_flat_extraction_and_no_download_are_always_requested(self) -> None:
        """This must never download any media itself - only read the listing - so the
        extract_flat/skip_download options are asserted on directly, not just implied
        by the test passing."""
        info = {"entries": []}
        with mock.patch.object(yt_dlp, "YoutubeDL", fake_ydl_returning(info)):
            channel_watch.list_entries("https://x/")
        self.assertTrue(FakeYoutubeDL.last_options["extract_flat"])
        self.assertTrue(FakeYoutubeDL.last_options["skip_download"])


if __name__ == "__main__":
    unittest.main()
