import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app_media import MediaMixin
from track_preferences import TrackPreferenceStore


class _FakeTkVar:
    def __init__(self, value=""):
        self._val = value

    def get(self):
        return self._val

    def set(self, val):
        self._val = val


class _FakeRoot:
    def __init__(self):
        self.timers = {}
        self.counter = 0

    def after(self, delay, callback):
        self.counter += 1
        timer_id = f"timer_{self.counter}"
        self.timers[timer_id] = callback
        return timer_id

    def after_cancel(self, timer_id):
        self.timers.pop(timer_id, None)


class _FakeAudioPlayer:
    """Just enough of python-vlc's player to exercise audio-track switching."""

    def __init__(self, tracks, active_track):
        self._tracks = tracks
        self._active_track = active_track
        self.set_track_calls = []

    def audio_get_track_description(self):
        return self._tracks

    def audio_get_track(self):
        return self._active_track

    def audio_set_track(self, track_id):
        self.set_track_calls.append(track_id)
        return 0

    def is_playing(self):
        return True


class _FakeSubtitlePlayer:
    def __init__(self, tracks, active_track):
        self._tracks = tracks
        self._active_track = active_track
        self.set_spu_calls = []

    def video_get_spu_description(self):
        return self._tracks

    def video_get_spu(self):
        return self._active_track

    def video_set_spu(self, track_id):
        self.set_spu_calls.append(track_id)
        self._active_track = track_id
        return 0


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = TrackPreferenceStore(Path(self.dir.name) / "t.json")
        self.video = Path(self.dir.name) / "a.mp4"
        self.video.touch()

    def tearDown(self):
        self.dir.cleanup()

    def test_saves_and_returns_audio_label(self):
        self.store.save_audio(self.video, "English")
        self.assertEqual(
            TrackPreferenceStore(self.store.path).get_audio(self.video), "English"
        )  # survives restart

    def test_never_saved_audio_is_none(self):
        self.assertIsNone(self.store.get_audio(self.video))

    def test_subtitle_three_way_state(self):
        self.assertIsNone(self.store.get_subtitle(self.video))   # never touched
        self.store.save_subtitle(self.video, "")
        self.assertEqual(self.store.get_subtitle(self.video), "")   # explicitly off
        self.store.save_subtitle(self.video, "French")
        self.assertEqual(self.store.get_subtitle(self.video), "French")

    def test_subtitle_off_saved_with_none_label(self):
        self.store.save_subtitle(self.video, None)
        self.assertEqual(self.store.get_subtitle(self.video), "")

    def test_independent_videos(self):
        other = Path(self.dir.name) / "b.mp4"; other.touch()
        self.store.save_audio(self.video, "English")
        self.store.save_audio(other, "Urdu")
        self.assertEqual(self.store.get_audio(self.video), "English")
        self.assertEqual(self.store.get_audio(other), "Urdu")

    def test_corrupt_file_is_harmless(self):
        self.store.path.write_text("{not json", encoding="utf-8")
        self.assertIsNone(self.store.get_audio(self.video))
        self.store.save_audio(self.video, "English")
        self.assertEqual(self.store.get_audio(self.video), "English")

    def test_empty_label_is_not_saved(self):
        self.store.save_audio(self.video, "")
        self.assertIsNone(self.store.get_audio(self.video))

    def test_old_entries_are_trimmed(self):
        for i in range(520):
            self.store.save_audio(Path(self.dir.name) / f"v{i}.mp4", "English")
        self.assertLessEqual(len(self.store._read()), 500)


class PreviewAudioMemoryTests(unittest.TestCase):
    def make(self, tracks, active_track, store=None, media_path=None):
        app = MediaMixin()
        app.root = _FakeRoot()
        app._t = lambda text: text
        app._preview_vlc_player = _FakeAudioPlayer(tracks, active_track)
        app._preview_audio_track = _FakeTkVar("")
        app.preview_audio_selector = MagicMock()
        app._preview_audio_switch = None
        app._preview_audio_memory_applied = False
        app._preview_last_saved_audio_label = None
        app._track_preferences = store or TrackPreferenceStore(
            Path(self.dir.name) / "t.json"
        )
        app._preview_media_path = media_path or self.video
        return app

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.video = Path(self.dir.name) / "a.mp4"
        self.video.touch()

    def test_saved_track_is_restored_on_next_open(self):
        store = TrackPreferenceStore(Path(self.dir.name) / "t.json")
        store.save_audio(self.video, "English")
        app = self.make(
            [(1, b"Hindi"), (2, b"English")], active_track=1, store=store,
        )

        app._refresh_video_preview_audio_tracks(force=False)

        # A switch to the saved track was initiated and is shown as pending immediately.
        player = app._preview_vlc_player
        self.assertEqual(player.set_track_calls, [2])
        self.assertEqual(app._preview_audio_track.get(), "English")

        # Once VLC confirms the switch, the restore is complete and not repeated.
        player._active_track = 2
        timer_id = app._preview_audio_switch["after"]
        app.root.timers[timer_id]()
        self.assertEqual(app._preview_audio_track.get(), "English")
        self.assertEqual(player.set_track_calls, [2])   # no repeated switch attempts

    def test_manually_changing_tracks_persists_the_new_choice(self):
        store = TrackPreferenceStore(Path(self.dir.name) / "t.json")
        store.save_audio(self.video, "Hindi")
        app = self.make(
            [(1, b"Hindi"), (2, b"English")], active_track=1, store=store,
        )
        # Let the restore settle first (nothing to restore: already on the saved track).
        app._refresh_video_preview_audio_tracks(force=False)
        self.assertEqual(store.get_audio(self.video), "Hindi")

        # The user now picks English by hand.
        app._choose_video_preview_audio_track(2)
        player = app._preview_vlc_player
        player._active_track = 2
        timer_id = app._preview_audio_switch["after"]
        app.root.timers[timer_id]()

        self.assertEqual(store.get_audio(self.video), "English")

    def test_no_saved_preference_falls_back_to_vlc_default(self):
        app = self.make([(1, b"Hindi"), (2, b"English")], active_track=2)

        app._refresh_video_preview_audio_tracks(force=False)

        player = app._preview_vlc_player
        self.assertEqual(player.set_track_calls, [])   # untouched
        self.assertEqual(app._preview_audio_track.get(), "English")

    def test_stale_saved_label_with_no_matching_track_is_ignored(self):
        store = TrackPreferenceStore(Path(self.dir.name) / "t.json")
        store.save_audio(self.video, "French")   # this file no longer has a French track
        app = self.make(
            [(1, b"Hindi"), (2, b"English")], active_track=1, store=store,
        )

        app._refresh_video_preview_audio_tracks(force=False)

        player = app._preview_vlc_player
        self.assertEqual(player.set_track_calls, [])
        self.assertEqual(app._preview_audio_track.get(), "Hindi")

    def test_store_failure_never_breaks_track_refresh(self):
        app = self.make([(1, b"Hindi"), (2, b"English")], active_track=1)
        app._track_preferences = MagicMock()
        app._track_preferences.get_audio.side_effect = OSError("disk")
        app._track_preferences.save_audio.side_effect = OSError("disk")

        app._refresh_video_preview_audio_tracks(force=False)

        self.assertEqual(app._preview_audio_track.get(), "Hindi")


class PreviewSubtitleMemoryTests(unittest.TestCase):
    def make(self, tracks, active_track, store=None, media_path=None):
        app = MediaMixin()
        app.root = _FakeRoot()
        app._t = lambda text: text
        app._preview_vlc_player = _FakeSubtitlePlayer(tracks, active_track)
        app._preview_subtitle_track = _FakeTkVar("Off")
        app._preview_subtitle_memory_applied = False
        app._preview_last_saved_subtitle_label = None
        app._track_preferences = store or TrackPreferenceStore(
            Path(self.dir.name) / "t.json"
        )
        app._preview_media_path = media_path or self.video
        return app

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.video = Path(self.dir.name) / "a.mp4"
        self.video.touch()

    def test_saved_off_disables_subtitles_on_next_open(self):
        store = TrackPreferenceStore(Path(self.dir.name) / "t.json")
        store.save_subtitle(self.video, "")
        app = self.make([(3, b"English")], active_track=3, store=store)

        app._refresh_video_preview_subtitle_tracks()

        player = app._preview_vlc_player
        self.assertEqual(player.set_spu_calls, [-1])
        self.assertEqual(app._preview_subtitle_track.get(), "Off")

    def test_saved_track_is_restored_on_next_open(self):
        store = TrackPreferenceStore(Path(self.dir.name) / "t.json")
        store.save_subtitle(self.video, "English")
        app = self.make([(3, b"English")], active_track=-1, store=store)

        app._refresh_video_preview_subtitle_tracks()

        player = app._preview_vlc_player
        self.assertEqual(player.set_spu_calls, [3])
        self.assertEqual(app._preview_subtitle_track.get(), "English")

    def test_no_saved_preference_leaves_default_alone(self):
        app = self.make([(3, b"English")], active_track=-1)

        app._refresh_video_preview_subtitle_tracks()

        player = app._preview_vlc_player
        self.assertEqual(player.set_spu_calls, [])
        self.assertEqual(app._preview_subtitle_track.get(), "Off")

    def test_manually_turning_subtitles_off_persists_the_choice(self):
        store = TrackPreferenceStore(Path(self.dir.name) / "t.json")
        store.save_subtitle(self.video, "English")
        app = self.make([(3, b"English")], active_track=3, store=store)
        app._refresh_video_preview_subtitle_tracks()       # settle the restore first
        self.assertEqual(store.get_subtitle(self.video), "English")

        player = app._preview_vlc_player
        player._active_track = -1                          # the user turned them off
        app._refresh_video_preview_subtitle_tracks()

        self.assertEqual(store.get_subtitle(self.video), "")

    def test_store_failure_never_breaks_subtitle_refresh(self):
        app = self.make([(3, b"English")], active_track=-1)
        app._track_preferences = MagicMock()
        app._track_preferences.get_subtitle.side_effect = OSError("disk")
        app._track_preferences.save_subtitle.side_effect = OSError("disk")

        app._refresh_video_preview_subtitle_tracks()

        self.assertEqual(app._preview_subtitle_track.get(), "Off")


if __name__ == "__main__":
    unittest.main()
