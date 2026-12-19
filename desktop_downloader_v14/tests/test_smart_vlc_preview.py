"""Regression tests for Smart VLC dashboard preview lifecycle."""
import sys
import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app_media import MediaMixin


class SmartVlcPreviewLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.mixin = MediaMixin()
        # The production app mixin receives its translator from the main UI;
        # provide the identity translator when testing the mixin in isolation.
        self.mixin._t = lambda text: text
        self.mixin._preview_playback_after = "previous-timer"
        self.mixin._preview_vlc_player = MagicMock()
        self.mixin._preview_vlc = SimpleNamespace(
            State=SimpleNamespace(Ended=7, Error=8, Playing=3, Paused=4)
        )
        self.mixin._preview_vlc_player.get_state.return_value = 7
        self.mixin._stop_video_preview = MagicMock()
        self.mixin._schedule_video_preview_poll = MagicMock()

    def test_download_whose_start_has_not_arrived_waits_before_opening_in_vlc_preview(self):
        with tempfile.NamedTemporaryFile(suffix=".mp4.part") as partial:
            path = Path(partial.name)
            self.mixin.preview_video_choice = MagicMock()
            self.mixin.preview_video_choice.get.return_value = "unfinished"
            self.mixin._preview_video_choices = {"unfinished": path}
            self.mixin._clear_video_preview = MagicMock()
            self.mixin.preview_video_status = MagicMock()
            self.mixin.inspector_status = MagicMock()
            self.mixin._show_video_preview = MagicMock()
            self.mixin.root = MagicMock()
            self.mixin.current_thumbnail = object()

            self.mixin._select_preview_video()

            # nothing is handed to VLC yet; the app waits for the start of the file
            self.mixin._show_video_preview.assert_not_called()
            self.mixin.preview_video_status.set.assert_called_once_with(
                "Buffering the start of the video…"
            )
            self.mixin.root.after.assert_called_once()
            self.mixin.inspector_status.set.assert_called_once_with("Downloading")
            self.assertIsNone(self.mixin.current_thumbnail)

    def test_ended_preview_is_cleaned_up_and_polling_stops(self):
        self.mixin._poll_video_preview()

        self.mixin._stop_video_preview.assert_called_once_with()
        self.mixin._schedule_video_preview_poll.assert_not_called()
        self.assertIsNone(self.mixin._preview_playback_after)

    def test_paused_preview_updates_once_without_restarting_polling(self):
        self.mixin._preview_vlc_player.get_state.return_value = 4
        self.mixin.preview_video_placeholder = MagicMock()
        self.mixin.preview_player_duration = MagicMock()
        self.mixin.preview_player_current_time = MagicMock()
        self.mixin.preview_player_position = MagicMock()
        self.mixin._preview_duration_ms = 0
        self.mixin._preview_seeking = False
        self.mixin._preview_audio_refresh_ticks = 0
        self.mixin._draw_video_preview_timeline = MagicMock()
        self.mixin._refresh_video_preview_audio_tracks = MagicMock()
        self.mixin._refresh_video_preview_subtitle_tracks = MagicMock()
        self.mixin._format_in_app_time = lambda value: str(value)
        self.mixin._preview_vlc_player.get_length.return_value = 1000
        self.mixin._preview_vlc_player.get_time.return_value = 100
        self.mixin._preview_vlc_player.is_seekable.return_value = True

        self.mixin._poll_video_preview()

        self.mixin.preview_player_current_time.set.assert_called_once_with("100")
        self.mixin._schedule_video_preview_poll.assert_not_called()

    def test_preview_seek_failure_reports_to_preview_status_not_smart_vlc(self):
        player = MagicMock()
        player.is_seekable.return_value = True
        player.get_time.return_value = 12000
        player.get_length.return_value = 60000
        player.set_time.return_value = -1
        self.mixin._preview_vlc_player = player
        self.mixin.preview_video_status = MagicMock()
        self.mixin._set_in_app_player_status = MagicMock()

        self.mixin._nudge_video_preview_seek(5)

        player.set_time.assert_called_once_with(17000)
        self.mixin.preview_video_status.set.assert_called_once_with(
            "Preview seek failed; try again"
        )
        self.mixin._set_in_app_player_status.assert_not_called()

    def test_preview_seek_native_exception_reports_preview_status(self):
        player = MagicMock()
        player.is_seekable.side_effect = RuntimeError("temporary VLC query failure")
        self.mixin._preview_vlc_player = player
        self.mixin.preview_video_status = MagicMock()
        self.mixin._set_in_app_player_status = MagicMock()

        self.mixin._nudge_video_preview_seek(-5)

        self.mixin.preview_video_status.set.assert_called_once_with(
            "Preview seek temporarily unavailable; try again"
        )
        self.mixin._set_in_app_player_status.assert_not_called()

    def test_preview_timeline_uses_active_theme_palette(self):
        canvas = MagicMock()
        canvas.winfo_width.return_value = 240
        canvas.winfo_height.return_value = 20
        self.mixin.preview_player_timeline = canvas
        self.mixin.preview_player_position = MagicMock()
        self.mixin.preview_player_position.get.return_value = 40
        self.mixin._preview_timeline_colors = {
            "track": "#334455", "played": "#1ba987", "handle": "#ffffff"
        }
        self.mixin._preview_timeline_hover = True
        self.mixin._preview_seeking = False

        self.mixin._draw_video_preview_timeline()

        line_calls = canvas.create_line.call_args_list
        self.assertEqual(line_calls[0].kwargs["fill"], "#334455")
        self.assertEqual(line_calls[1].kwargs["fill"], "#1ba987")
        self.assertEqual(canvas.create_oval.call_args.kwargs["fill"], "#ffffff")

    def test_playing_preview_continues_polling(self):
        self.mixin._preview_vlc_player.get_state.return_value = 3
        self.mixin.preview_video_placeholder = MagicMock()
        self.mixin.preview_player_duration = MagicMock()
        self.mixin.preview_player_current_time = MagicMock()
        self.mixin.preview_player_position = MagicMock()
        self.mixin._preview_duration_ms = 0
        self.mixin._preview_seeking = False
        self.mixin._preview_audio_refresh_ticks = 0
        self.mixin._draw_video_preview_timeline = MagicMock()
        self.mixin._refresh_video_preview_audio_tracks = MagicMock()
        self.mixin._refresh_video_preview_subtitle_tracks = MagicMock()
        self.mixin._format_in_app_time = lambda value: str(value)
        self.mixin._preview_vlc_player.get_length.return_value = 1000
        self.mixin._preview_vlc_player.get_time.return_value = 100
        self.mixin._preview_vlc_player.is_seekable.return_value = True

        self.mixin._poll_video_preview()

        self.mixin._stop_video_preview.assert_not_called()
        self.mixin._schedule_video_preview_poll.assert_called_once_with()


class ChooseAnotherPreviewVideoTests(unittest.TestCase):
    """"Choose another video" button on the player bar: the person asked for a way to
    stop a video they don't like and go back to pick a different one - previously
    there was no control for this at all once a video was playing."""

    def setUp(self):
        self.mixin = MediaMixin()
        self.mixin._t = lambda text: text
        self.mixin._clear_video_preview = MagicMock()
        self.mixin._local_media_path = Path("/tmp/whatever.mp4")
        self.mixin.current_thumbnail = object()
        self.mixin.preview_details = MagicMock()
        self.mixin.preview_video_status = MagicMock()
        self.mixin.preview_video_selector = MagicMock()
        self.mixin.preview_video_selector.cget.return_value = "readonly"
        self.mixin._preview_videos_section = MagicMock()
        self.mixin._preview_videos_section.expanded = False

    def test_stops_playback_and_resets_the_loaded_media(self):
        self.mixin._preview_video_choices = {}

        self.mixin._choose_another_preview_video()

        self.mixin._clear_video_preview.assert_called_once_with()
        self.assertIsNone(self.mixin._local_media_path)
        self.assertIsNone(self.mixin.current_thumbnail)
        self.mixin.preview_details.configure.assert_called_once_with(text="")

    def test_expands_the_collapsed_available_videos_section(self):
        self.mixin._preview_video_choices = {"a.mp4": Path("a.mp4"), "b.mp4": Path("b.mp4")}

        self.mixin._choose_another_preview_video()

        self.mixin._preview_videos_section.toggle.assert_called_once_with(expand=True)
        self.mixin.preview_video_selector.focus_set.assert_called_once_with()
        self.mixin.preview_video_status.set.assert_called_once_with(
            "Choose a video from the list above."
        )

    def test_leaves_an_already_expanded_section_alone(self):
        self.mixin._preview_videos_section.expanded = True
        self.mixin._preview_video_choices = {"a.mp4": Path("a.mp4"), "b.mp4": Path("b.mp4")}

        self.mixin._choose_another_preview_video()

        self.mixin._preview_videos_section.toggle.assert_not_called()

    def test_points_elsewhere_when_this_download_has_no_other_video_to_switch_to(self):
        self.mixin._preview_video_choices = {"only.mp4": Path("only.mp4")}

        self.mixin._choose_another_preview_video()

        self.mixin.preview_video_status.set.assert_called_once_with(
            "Select a different download from the list on the left, "
            "or use \"Browse local media\" to open another video."
        )

    def test_does_not_focus_a_disabled_selector(self):
        self.mixin._preview_video_choices = {}
        self.mixin.preview_video_selector.cget.return_value = "disabled"

        self.mixin._choose_another_preview_video()

        self.mixin.preview_video_selector.focus_set.assert_not_called()


if __name__ == "__main__":
    unittest.main()
