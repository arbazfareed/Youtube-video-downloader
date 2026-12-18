"""Regression tests for the Smart VLC preview performance/accessibility fix.

Three user-reported bugs motivated this fix:
  1. Playback controls appeared hidden/unresponsive while a preview was starting.
  2. The user could not go back or choose a different video once one was playing.
  3. The first (and, it turned out, every) time a video played in preview it took a
     long time to start.

Root causes (see app_media.py and preview_skin.py):
  1 & 3. Creating a vlc.Instance() is slow (loads libvlc, scans its plugin cache) and
     was done synchronously on the Tk main thread on *every* video switch, not just
     the first one ever, because _stop_video_preview() always released the Instance.
     While that call runs, the whole window is frozen - nothing repaints, nothing is
     clickable - so controls looked hidden even though they were simply unresponsive.
  2. The "Available videos" switcher (Collapsible) defaults to collapsed and nothing
     ever auto-expanded it, so a user with more than one candidate video had no
     visible way to go back or pick another one.
"""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app_media import MediaMixin


class _FakeTkVar:
    def __init__(self, value=""):
        self._val = value

    def get(self):
        return self._val

    def set(self, val):
        self._val = val


class PreviewVlcInstanceReuseTests(unittest.TestCase):
    """The expensive libVLC Instance should survive a video switch and only be torn
    down for real when release_instance=True (i.e. the app is actually closing)."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.video = Path(self.dir.name) / "a.mp4"
        self.video.touch()

        self.mixin = MediaMixin()
        self.mixin.root = MagicMock()
        self.mixin._t = lambda text: text
        self.mixin._prepare_bundled_vlc_runtime = MagicMock()
        self.mixin._preview_media_path = self.video
        self.mixin.preview_video_surface = MagicMock()
        self.mixin.preview_video_surface.winfo_id.return_value = 42
        self.mixin.preview_video_placeholder = MagicMock()
        self.mixin.preview_player_play_button = MagicMock()
        self.mixin.preview_player_volume = _FakeTkVar(80)
        self.mixin.preview_player_volume_label = MagicMock()
        self.mixin._preview_playback_rate = _FakeTkVar("1.0x")
        self.mixin._schedule_video_preview_poll = MagicMock()
        self.mixin._preview_vlc_player = None
        self.mixin._track_preferences = MagicMock()
        self.mixin._track_preferences.get_volume.return_value = None
        self.mixin._track_preferences.get_speed.return_value = None

    def _start_preview(self, vlc_module):
        with patch("app_media.sys.platform", "win32"), patch.dict("sys.modules", {"vlc": vlc_module}):
            MediaMixin._toggle_video_preview(self.mixin)

    def test_create_path_builds_a_new_instance_when_none_exists_yet(self):
        vlc_instance = MagicMock()
        vlc_instance.media_player_new.return_value.play.return_value = 0
        vlc_instance.media_player_new.return_value.set_rate.return_value = 0
        vlc_module = SimpleNamespace(Instance=MagicMock(return_value=vlc_instance))

        self.mixin._preview_vlc_instance = None
        self._start_preview(vlc_module)

        vlc_module.Instance.assert_called_once()
        self.assertIs(self.mixin._preview_vlc_instance, vlc_instance)

    def test_create_path_reuses_an_existing_instance_instead_of_recreating_it(self):
        # Simulate an Instance kept alive from a previous video (the normal
        # _stop_video_preview() default no longer tears it down).
        existing_instance = MagicMock()
        existing_instance.media_player_new.return_value.play.return_value = 0
        existing_instance.media_player_new.return_value.set_rate.return_value = 0
        self.mixin._preview_vlc_instance = existing_instance

        vlc_module = SimpleNamespace(Instance=MagicMock())

        self._start_preview(vlc_module)

        # The slow, blocking vlc.Instance() constructor must not be called again.
        vlc_module.Instance.assert_not_called()
        self.assertIs(self.mixin._preview_vlc_instance, existing_instance)
        existing_instance.media_player_new.assert_called_once()


class PreviewStopInstanceLifecycleTests(unittest.TestCase):
    """_stop_video_preview()/_clear_video_preview() must only actually release the
    libVLC Instance when explicitly told the app is shutting down."""

    def setUp(self):
        self.mixin = MediaMixin()
        self.mixin._t = lambda text: text
        self.mixin.preview_video_status = _FakeTkVar("")
        self.mixin.preview_player_play_button = MagicMock()

    def _set_resources(self):
        player = MagicMock()
        instance = MagicMock()
        self.mixin._preview_vlc_player = player
        self.mixin._preview_vlc_instance = instance
        self.mixin._preview_vlc = MagicMock()
        return player, instance

    def test_ordinary_stop_keeps_the_instance_for_the_next_video(self):
        player, instance = self._set_resources()

        with patch("app_media.threading.Thread") as thread:
            self.mixin._stop_video_preview()
        thread.call_args.kwargs["target"]()

        instance.release.assert_not_called()
        self.assertIs(self.mixin._preview_vlc_instance, instance)

    def test_clear_video_preview_defaults_to_keeping_the_instance(self):
        player, instance = self._set_resources()

        with patch("app_media.threading.Thread") as thread:
            self.mixin._clear_video_preview()
        thread.call_args.kwargs["target"]()

        instance.release.assert_not_called()
        self.assertIs(self.mixin._preview_vlc_instance, instance)

    def test_clear_video_preview_releases_the_instance_on_shutdown(self):
        player, instance = self._set_resources()

        with patch("app_media.threading.Thread") as thread:
            self.mixin._clear_video_preview(release_instance=True)
        thread.call_args.kwargs["target"]()

        instance.release.assert_called_once_with()
        self.assertIsNone(self.mixin._preview_vlc_instance)


class PreviewVideosSectionAutoExpandTests(unittest.TestCase):
    """The "Available videos" switcher must reveal itself automatically once there is
    more than one video to pick from, instead of staying collapsed and hidden."""

    def setUp(self):
        self.mixin = MediaMixin()
        self.mixin._t = lambda text: text
        self.mixin.jobs = MagicMock()
        self.mixin.jobs.selection.return_value = ()
        self.mixin._local_media_path = None
        self.mixin._preview_media_path = None
        self.mixin.preview_video_selector = MagicMock()
        self.mixin.preview_video_choice = _FakeTkVar("")
        self.mixin.preview_video_count = _FakeTkVar("")
        self.mixin.preview_video_status = _FakeTkVar("")

    def _section(self, expanded=False):
        section = SimpleNamespace(expanded=expanded, toggled_with=None)

        def toggle(expand=None):
            section.expanded = (not section.expanded) if expand is None else expand
            section.toggled_with = expand

        section.toggle = toggle
        return section

    def test_auto_expands_when_more_than_one_video_is_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.mp4").touch()
            (root / "b.mp4").touch()
            self.mixin.jobs.selection.return_value = ("job-1",)
            self.mixin._selected_output_path = MagicMock(return_value=root)
            self.mixin._download_paths = {}
            self.mixin.download_options = {"job-1": {}}
            self.mixin._preview_videos_section = self._section(expanded=False)

            self.mixin._refresh_preview_video_choices()

            self.assertTrue(self.mixin._preview_videos_section.expanded)
            self.assertTrue(self.mixin._preview_videos_section.toggled_with)

    def test_stays_collapsed_when_only_one_video_is_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.mp4").touch()
            self.mixin.jobs.selection.return_value = ("job-1",)
            self.mixin._selected_output_path = MagicMock(return_value=root)
            self.mixin._download_paths = {}
            self.mixin.download_options = {"job-1": {}}
            self.mixin._preview_videos_section = self._section(expanded=False)

            self.mixin._refresh_preview_video_choices()

            self.assertFalse(self.mixin._preview_videos_section.expanded)
            self.assertIsNone(self.mixin._preview_videos_section.toggled_with)


if __name__ == "__main__":
    unittest.main()
