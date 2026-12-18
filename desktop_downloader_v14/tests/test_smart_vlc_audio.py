import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, call, patch

# Ensure v14 folder is in sys.path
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
        if timer_id in self.timers:
            del self.timers[timer_id]


class _FakePlayer:
    def __init__(self, tracks=None, active_track=1, is_playing=True):
        self._tracks = tracks or [(1, b"Hindi"), (2, b"English")]
        self._active_track = active_track
        self._is_playing = is_playing
        self.set_track_calls = []
        self._time = 15000
        self.set_time_calls = []

    def audio_get_track_description(self):
        return self._tracks

    def audio_get_track(self):
        return self._active_track

    def audio_set_track(self, track_id):
        self.set_track_calls.append(track_id)
        return 0

    def is_playing(self):
        return self._is_playing

    def get_time(self):
        return self._time

    def set_time(self, pos):
        self.set_time_calls.append(pos)

    def is_seekable(self):
        return True


class SmartVlcAudioTrackTest(unittest.TestCase):
    def setUp(self):
        self.mixin = MediaMixin()
        self.mixin.root = _FakeRoot()
        self.mixin.language = _FakeTkVar("en")
        self.mixin._t = lambda text: text

    def test_apply_vlc_audio_track_immediate_single_call(self):
        player = _FakePlayer(active_track=1)
        self.mixin._in_app_player = player
        self.mixin._in_app_audio_track = _FakeTkVar("Hindi")

        # Select track 2 (English)
        self.mixin._choose_in_app_audio_track(2)

        # audio_set_track must have been called exactly once immediately
        self.assertEqual(player.set_track_calls, [2])
        # Switch state pending
        self.assertIsNotNone(self.mixin._in_app_audio_switch)
        self.assertEqual(self.mixin._in_app_audio_switch["target"], 2)

        # Player reports track 2 active now
        player._active_track = 2

        # Fire the scheduled verification timer
        timer_id = self.mixin._in_app_audio_switch["after"]
        self.assertIn(timer_id, self.mixin.root.timers)
        self.mixin.root.timers[timer_id]()

        # Target should now be cleared as switch is confirmed
        self.assertIsNone(self.mixin._in_app_audio_switch["target"])
        # No extra audio_set_track calls should have occurred during polling
        self.assertEqual(player.set_track_calls, [2])
        self.assertEqual(self.mixin._in_app_audio_track.get(), "English")

    def test_audio_track_rejection_is_reported_and_selection_is_restored(self):
        player = _FakePlayer(active_track=1)
        player.audio_set_track = MagicMock(return_value=-1)
        self.mixin._in_app_player = player
        self.mixin._in_app_audio_track = _FakeTkVar("Hindi")
        self.mixin._in_app_player_status = _FakeTkVar("")
        self.mixin._show_in_app_controls = MagicMock()

        with patch("app_media.messagebox.showerror") as show_error:
            self.mixin._choose_in_app_audio_track(2)

        player.audio_set_track.assert_called_once_with(2)
        self.assertIsNone(self.mixin._in_app_audio_switch["target"])
        self.assertEqual(self.mixin._in_app_audio_track.get(), "Hindi")
        self.assertEqual(
            self.mixin._in_app_player_status.get(),
            "Audio track switch failed; VLC rejected the selected track.",
        )
        self.assertEqual(self.mixin.root.timers, {})
        show_error.assert_called_once()

    def test_audio_track_exception_is_reported_without_fake_pending_state(self):
        player = _FakePlayer(active_track=1)
        player.audio_set_track = MagicMock(side_effect=RuntimeError("VLC error"))
        self.mixin._in_app_player = player
        self.mixin._in_app_audio_track = _FakeTkVar("Hindi")
        self.mixin._in_app_player_status = _FakeTkVar("")
        self.mixin._show_in_app_controls = MagicMock()

        with patch("app_media.messagebox.showerror") as show_error:
            self.mixin._choose_in_app_audio_track(2)

        player.audio_set_track.assert_called_once_with(2)
        self.assertIsNone(self.mixin._in_app_audio_switch["target"])
        self.assertEqual(self.mixin._in_app_audio_track.get(), "Hindi")
        self.assertEqual(self.mixin.root.timers, {})
        show_error.assert_called_once()

    def test_apply_vlc_audio_track_paused_state_does_not_spam(self):
        player = _FakePlayer(active_track=1, is_playing=False)
        self.mixin._in_app_player = player
        self.mixin._in_app_audio_track = _FakeTkVar("Hindi")

        # User chooses English while paused
        self.mixin._choose_in_app_audio_track(2)

        # Initial call made
        self.assertEqual(player.set_track_calls, [2])

        # Step runs while still paused
        timer_id = self.mixin._in_app_audio_switch["after"]
        self.mixin.root.timers[timer_id]()

        # Verify it didn't spam set_track and kept the target pending
        self.assertEqual(player.set_track_calls, [2])
        self.assertEqual(self.mixin._in_app_audio_switch["target"], 2)

    def test_toggle_playback_resumes_pending_audio_switch(self):
        player = _FakePlayer(active_track=1, is_playing=False)
        self.mixin._in_app_player = player
        self.mixin._in_app_audio_track = _FakeTkVar("Hindi")
        self.mixin._in_app_playback_button = MagicMock()

        # Track 2 is pending
        self.mixin._in_app_audio_switch = {"target": 2, "after": None}

        # Mock player.play to flip is_playing to True
        def mock_play():
            player._is_playing = True
            return 0
        player.play = mock_play
        player.pause = lambda: None

        self.mixin._toggle_in_app_playback()

        # Resuming must have triggered _choose_in_app_audio_track for target 2
        self.assertEqual(player.set_track_calls, [2])

    def test_refresh_in_app_audio_tracks_synchronizes_active_track(self):
        player = _FakePlayer(
            tracks=[(1, b"Hindi"), (2, b"English")],
            active_track=2,
        )
        self.mixin._in_app_player = player
        self.mixin._in_app_audio_track = _FakeTkVar("Hindi")

        # Force refresh
        self.mixin._refresh_in_app_audio_tracks(force=True)
        self.assertEqual(self.mixin._in_app_audio_track.get(), "English")

        # Subsequent refresh with force=False should still reflect active track
        player._active_track = 1
        self.mixin._refresh_in_app_audio_tracks(force=False)
        self.assertEqual(self.mixin._in_app_audio_track.get(), "Hindi")

    def test_in_app_settings_menu_lifecycle(self):
        player = _FakePlayer(tracks=[(1, b"Hindi"), (2, b"English")], active_track=1)
        self.mixin._in_app_player = player
        self.mixin._in_app_player_window = MagicMock()
        self.mixin._in_app_audio_track = _FakeTkVar("Hindi")
        self.mixin._in_app_playback_rate = _FakeTkVar("1.0x")
        self.mixin._in_app_subtitle_track = _FakeTkVar("Off")
        self.mixin._end_in_app_control_interaction = MagicMock()

        fake_button = MagicMock()
        fake_button.winfo_rootx.return_value = 100
        fake_button.winfo_rooty.return_value = 200

        with patch("app_media.tk.Menu") as mock_menu_cls:
            mock_menu_instance = MagicMock()
            mock_menu_cls.return_value = mock_menu_instance
            mock_menu_instance.winfo_reqheight.return_value = 100
            bindings = {}
            mock_menu_instance.bind.side_effect = (
                lambda sequence, callback, **kwargs: bindings.setdefault(sequence, callback)
            )

            self.mixin._show_in_app_settings_menu(fake_button)

            mock_menu_instance.tk_popup.assert_called_once()
            # tk_popup is non-blocking: the menu must remain alive so the
            # user's click can invoke a track-selection command.
            mock_menu_instance.destroy.assert_not_called()
            mock_menu_instance.grab_release.assert_not_called()
            self.assertIs(self.mixin._in_app_settings_menu, mock_menu_instance)
            bindings["<Unmap>"](None)
            mock_menu_instance.grab_release.assert_called_once()
            mock_menu_instance.destroy.assert_called_once()
            self.mixin._end_in_app_control_interaction.assert_called_once()


    def test_polling_recovers_after_transient_vlc_status_exception(self):
        from types import SimpleNamespace

        playing, ended, error = object(), object(), object()
        player = _FakePlayer(is_playing=True)
        player.get_state = MagicMock(side_effect=[RuntimeError("temporary VLC error"), playing])
        player.get_length = lambda: 60000
        player.get_time = lambda: 15000
        player.is_seekable = lambda: True
        self.mixin._in_app_player = player
        self.mixin._in_app_player_window = MagicMock()
        self.mixin._in_app_vlc = SimpleNamespace(
            State=SimpleNamespace(Playing=playing, Ended=ended, Error=error)
        )
        self.mixin._in_app_duration = _FakeTkVar("")
        self.mixin._in_app_current_time = _FakeTkVar("")
        self.mixin._in_app_position_var = _FakeTkVar(0)
        self.mixin._in_app_seeking = False
        self.mixin._in_app_playback_button = MagicMock()
        self.mixin._in_app_player_status = _FakeTkVar("")
        self.mixin._draw_in_app_timeline = MagicMock()
        self.mixin._refresh_in_app_audio_tracks = MagicMock()
        self.mixin._refresh_in_app_subtitle_tracks = MagicMock()

        self.mixin._poll_in_app_playback()

        retry_id = self.mixin._in_app_playback_after
        self.assertIsNotNone(retry_id)
        self.assertIn(retry_id, self.mixin.root.timers)
        self.assertEqual(
            self.mixin._in_app_player_status.get(),
            "Playback status temporarily unavailable",
        )

        self.mixin.root.timers[retry_id]()

        self.assertIsNotNone(self.mixin._in_app_playback_after)
        self.assertIn(self.mixin._in_app_playback_after, self.mixin.root.timers)
        self.assertEqual(self.mixin._in_app_current_time.get(), "00:15")
        self.assertEqual(self.mixin._in_app_duration.get(), "01:00")

    def test_polling_recovers_after_seekability_query_exception(self):
        from types import SimpleNamespace

        playing, ended, error = object(), object(), object()
        player = _FakePlayer(is_playing=True)
        player.get_state = lambda: playing
        player.get_length = lambda: 60000
        player.get_time = lambda: 15000
        player.is_seekable = MagicMock(
            side_effect=[RuntimeError("temporary seekability error"), True]
        )
        self.mixin._in_app_player = player
        self.mixin._in_app_player_window = MagicMock()
        self.mixin._in_app_vlc = SimpleNamespace(
            State=SimpleNamespace(Playing=playing, Ended=ended, Error=error)
        )
        self.mixin._in_app_duration = _FakeTkVar("")
        self.mixin._in_app_current_time = _FakeTkVar("")
        self.mixin._in_app_position_var = _FakeTkVar(0)
        self.mixin._in_app_seeking = False
        self.mixin._in_app_playback_button = MagicMock()
        self.mixin._in_app_player_status = _FakeTkVar("")
        self.mixin._draw_in_app_timeline = MagicMock()
        self.mixin._refresh_in_app_audio_tracks = MagicMock()
        self.mixin._refresh_in_app_subtitle_tracks = MagicMock()

        self.mixin._poll_in_app_playback()

        retry_id = self.mixin._in_app_playback_after
        self.assertIsNotNone(retry_id)
        self.assertIn(retry_id, self.mixin.root.timers)
        self.assertEqual(
            self.mixin._in_app_player_status.get(),
            "Playback seek status temporarily unavailable",
        )

        self.mixin.root.timers[retry_id]()

        self.assertIsNotNone(self.mixin._in_app_playback_after)
        self.assertIn(self.mixin._in_app_playback_after, self.mixin.root.timers)
        self.assertEqual(self.mixin._in_app_position_var.get(), 25)
        self.assertEqual(self.mixin._in_app_current_time.get(), "00:15")

    def test_playback_poll_does_not_enumerate_native_tracks(self):
        from types import SimpleNamespace

        playing, ended, error = object(), object(), object()
        player = _FakePlayer(is_playing=True)
        player.get_state = lambda: playing
        player.get_length = lambda: 60000
        player.get_time = lambda: 15000
        self.mixin._in_app_player = player
        self.mixin._in_app_player_window = MagicMock()
        self.mixin._in_app_vlc = SimpleNamespace(
            State=SimpleNamespace(Playing=playing, Ended=ended, Error=error)
        )
        self.mixin._in_app_duration = _FakeTkVar("")
        self.mixin._in_app_current_time = _FakeTkVar("")
        self.mixin._in_app_position_var = _FakeTkVar(0)
        self.mixin._in_app_seeking = False
        self.mixin._in_app_playback_button = MagicMock()
        self.mixin._in_app_player_status = _FakeTkVar("")
        self.mixin._draw_in_app_timeline = MagicMock()
        self.mixin._in_app_audio_refresh_ticks = 3
        self.mixin._refresh_in_app_audio_tracks = MagicMock(
            side_effect=AssertionError("track enumeration must not block playback polling")
        )
        self.mixin._refresh_in_app_subtitle_tracks = MagicMock(
            side_effect=AssertionError("track enumeration must not block playback polling")
        )

        self.mixin._poll_in_app_playback()

        self.mixin._refresh_in_app_audio_tracks.assert_not_called()
        self.mixin._refresh_in_app_subtitle_tracks.assert_not_called()
        self.assertEqual(self.mixin._in_app_position_var.get(), 25)
        self.assertIsNotNone(self.mixin._in_app_playback_after)
        self.assertIn(self.mixin._in_app_playback_after, self.mixin.root.timers)
    def test_replay_after_end_restarts_playback_polling(self):
        from types import SimpleNamespace

        ended, playing, error = object(), object(), object()
        current_state = {"value": ended}
        player = _FakePlayer(active_track=1, is_playing=False)
        player.get_state = lambda: current_state["value"]
        player.get_length = lambda: 60000
        player.play = lambda: setattr(player, "_is_playing", True) or 0
        self.mixin._in_app_player = player
        self.mixin._in_app_player_window = MagicMock()
        self.mixin._in_app_vlc = SimpleNamespace(
            State=SimpleNamespace(Ended=ended, Playing=playing, Error=error)
        )
        self.mixin._in_app_duration = _FakeTkVar("")
        self.mixin._in_app_current_time = _FakeTkVar("")
        self.mixin._in_app_position_var = _FakeTkVar(0)
        self.mixin._in_app_seeking = False
        self.mixin._in_app_playback_button = MagicMock()
        self.mixin._in_app_player_status = _FakeTkVar("")
        self.mixin._in_app_ab_loop = {"A": None, "B": None}
        self.mixin._draw_in_app_timeline = MagicMock()
        self.mixin._refresh_in_app_audio_tracks = MagicMock()
        self.mixin._refresh_in_app_subtitle_tracks = MagicMock()
        self.mixin._show_in_app_controls = MagicMock()
        self.mixin._set_in_app_launcher_buttons = MagicMock()
        self.mixin._in_app_playback_after = "stale-fired-callback"

        self.mixin._poll_in_app_playback()
        self.assertIsNone(getattr(self.mixin, "_in_app_playback_after", None))
        self.assertEqual(self.mixin.root.timers, {})

        current_state["value"] = playing
        self.mixin._toggle_in_app_playback()
        self.assertIsNotNone(self.mixin._in_app_playback_after)
        self.assertIn(self.mixin._in_app_playback_after, self.mixin.root.timers)


    def test_ab_loop_restart_play_exception_resets_ui_and_polling(self):
        from types import SimpleNamespace

        ended, playing, error = object(), object(), object()
        player = _FakePlayer(active_track=1, is_playing=False)
        player.get_state = lambda: ended
        player.get_length = lambda: 60000
        player.play = MagicMock(side_effect=RuntimeError("VLC play error"))
        self.mixin._in_app_player = player
        window = MagicMock()
        self.mixin._in_app_player_window = window
        self.mixin._in_app_vlc = SimpleNamespace(
            State=SimpleNamespace(Ended=ended, Playing=playing, Error=error)
        )
        self.mixin._in_app_duration = _FakeTkVar("")
        self.mixin._in_app_current_time = _FakeTkVar("")
        self.mixin._in_app_position_var = _FakeTkVar(0)
        self.mixin._in_app_seeking = False
        self.mixin._in_app_playback_button = MagicMock()
        self.mixin._in_app_player_status = _FakeTkVar("")
        self.mixin._in_app_ab_loop = {"A": 10000, "B": 20000}
        self.mixin._draw_in_app_timeline = MagicMock()
        self.mixin._refresh_in_app_audio_tracks = MagicMock()
        self.mixin._refresh_in_app_subtitle_tracks = MagicMock()
        self.mixin._show_in_app_controls = MagicMock()
        self.mixin._set_in_app_launcher_buttons = MagicMock()

        with patch("app_media.messagebox.showerror") as show_error:
            self.mixin._poll_in_app_playback()

        player.play.assert_called_once()
        self.assertIsNone(getattr(self.mixin, "_in_app_playback_after", None))
        self.assertEqual(self.mixin.root.timers, {})
        self.mixin._in_app_playback_button.configure.assert_called_once_with(text="▶")
        self.mixin._set_in_app_launcher_buttons.assert_called_once_with(False)
        self.assertEqual(self.mixin._in_app_player_status.get(), "Could not restart playback")
        show_error.assert_called_once()
        self.assertEqual(self.mixin._in_app_ab_loop, {"A": 10000, "B": 20000})

    def test_ab_loop_restart_failure_resets_playback_ui_and_polling(self):
        from types import SimpleNamespace

        ended, playing, error = object(), object(), object()
        player = _FakePlayer(active_track=1, is_playing=False)
        player.get_state = lambda: ended
        player.get_length = lambda: 60000
        player.play = MagicMock(return_value=-1)
        self.mixin._in_app_player = player
        window = MagicMock()
        self.mixin._in_app_player_window = window
        self.mixin._in_app_vlc = SimpleNamespace(
            State=SimpleNamespace(Ended=ended, Playing=playing, Error=error)
        )
        self.mixin._in_app_duration = _FakeTkVar("")
        self.mixin._in_app_current_time = _FakeTkVar("")
        self.mixin._in_app_position_var = _FakeTkVar(0)
        self.mixin._in_app_seeking = False
        self.mixin._in_app_playback_button = MagicMock()
        self.mixin._in_app_player_status = _FakeTkVar("")
        self.mixin._in_app_ab_loop = {"A": 10000, "B": 20000}
        self.mixin._draw_in_app_timeline = MagicMock()
        self.mixin._refresh_in_app_audio_tracks = MagicMock()
        self.mixin._refresh_in_app_subtitle_tracks = MagicMock()
        self.mixin._show_in_app_controls = MagicMock()
        self.mixin._set_in_app_launcher_buttons = MagicMock()

        with patch("app_media.messagebox.showerror") as show_error:
            self.mixin._poll_in_app_playback()

        player.play.assert_called_once()
        self.assertIsNone(getattr(self.mixin, "_in_app_playback_after", None))
        self.assertEqual(self.mixin.root.timers, {})
        self.mixin._in_app_playback_button.configure.assert_called_once_with(text="▶")
        self.mixin._set_in_app_launcher_buttons.assert_called_once_with(False)
        self.assertEqual(
            self.mixin._in_app_player_status.get(), "Could not restart playback"
        )
        show_error.assert_called_once()

    def test_ab_loop_restart_seek_failure_clears_loop_and_continues_polling(self):
        from types import SimpleNamespace

        ended, playing, error = object(), object(), object()
        player = _FakePlayer(is_playing=False)
        player.get_state = lambda: ended
        player.get_length = lambda: 60000
        player.set_time = MagicMock(return_value=-1)
        player.play = MagicMock(return_value=0)
        self.mixin._in_app_player = player
        self.mixin._in_app_player_window = MagicMock()
        self.mixin._in_app_vlc = SimpleNamespace(
            State=SimpleNamespace(Ended=ended, Playing=playing, Error=error)
        )
        self.mixin._in_app_duration = _FakeTkVar("")
        self.mixin._in_app_current_time = _FakeTkVar("")
        self.mixin._in_app_position_var = _FakeTkVar(0)
        self.mixin._in_app_seeking = False
        self.mixin._in_app_playback_button = MagicMock()
        self.mixin._in_app_player_status = _FakeTkVar("")
        self.mixin._in_app_ab_loop = {"A": 10000, "B": 20000}
        self.mixin._in_app_ab_loop_button = MagicMock()
        self.mixin._draw_in_app_timeline = MagicMock()
        self.mixin._refresh_in_app_audio_tracks = MagicMock()
        self.mixin._refresh_in_app_subtitle_tracks = MagicMock()
        self.mixin._show_in_app_controls = MagicMock()
        self.mixin._set_in_app_launcher_buttons = MagicMock()

        self.mixin._poll_in_app_playback()

        player.play.assert_called_once()
        player.set_time.assert_called_once_with(10000)
        self.assertEqual(self.mixin._in_app_ab_loop, {"A": None, "B": None})
        self.mixin._in_app_ab_loop_button.configure.assert_called_once_with(
            text="A-B", foreground="#FFFFFF"
        )
        self.assertEqual(
            self.mixin._in_app_player_status.get(),
            "A-B loop restart seek failed; loop cleared",
        )
        self.assertIsNotNone(self.mixin._in_app_playback_after)
        self.assertIn(self.mixin._in_app_playback_after, self.mixin.root.timers)

    def test_timeline_drag_start_seekability_exception_is_recoverable(self):
        player = MagicMock()
        player.is_seekable.side_effect = RuntimeError("VLC seekability failed")
        self.mixin._in_app_player = player
        self.mixin._in_app_duration_ms = 60000
        self.mixin._in_app_seeking = False
        self.mixin._set_in_app_player_status = MagicMock()

        self.mixin._begin_in_app_seek()

        self.assertFalse(self.mixin._in_app_seeking)
        self.mixin._set_in_app_player_status.assert_called_once_with(
            "Seek temporarily unavailable; try again"
        )

    def test_timeline_seek_failure_restores_actual_position(self):
        player = _FakePlayer(is_playing=True)
        player.get_length = lambda: 60000
        player._time = 15000
        player.set_time = MagicMock(return_value=-1)
        self.mixin._in_app_player = player
        self.mixin._in_app_seeking = True
        self.mixin._in_app_duration_ms = 60000
        self.mixin._in_app_position_var = _FakeTkVar(40)
        self.mixin._in_app_current_time = _FakeTkVar("00:24")
        self.mixin._in_app_timeline = MagicMock()
        self.mixin._in_app_playback_button = MagicMock()
        self.mixin._set_in_app_player_status = MagicMock()
        self.mixin._draw_in_app_timeline = MagicMock()
        self.mixin._show_in_app_controls = MagicMock()

        self.mixin._seek_in_app_player()

        player.set_time.assert_called_once_with(24000)
        self.assertEqual(self.mixin._in_app_position_var.get(), 25)
        self.assertEqual(self.mixin._in_app_current_time.get(), "00:15")
        self.mixin._set_in_app_player_status.assert_called_once_with(
            "Could not seek to selected position"
        )
        self.assertFalse(self.mixin._in_app_seeking)

    def test_timeline_seek_exception_restores_position_and_cleans_drag_state(self):
        player = _FakePlayer(is_playing=True)
        player.get_length = lambda: 60000
        player._time = 15000
        player.set_time = MagicMock(side_effect=RuntimeError("VLC seek exception"))
        self.mixin._in_app_player = player
        self.mixin._in_app_seeking = True
        self.mixin._in_app_control_interaction = True
        self.mixin._in_app_position_var = _FakeTkVar(40)
        self.mixin._in_app_current_time = _FakeTkVar("00:24")
        self.mixin._in_app_timeline = MagicMock()
        self.mixin._set_in_app_player_status = MagicMock()
        self.mixin._draw_in_app_timeline = MagicMock()
        self.mixin._show_in_app_controls = MagicMock()

        self.mixin._seek_in_app_player()

        player.set_time.assert_called_once_with(24000)
        self.assertEqual(self.mixin._in_app_position_var.get(), 25)
        self.assertEqual(self.mixin._in_app_current_time.get(), "00:15")
        self.assertFalse(self.mixin._in_app_seeking)
        self.assertFalse(self.mixin._in_app_control_interaction)
        self.mixin._draw_in_app_timeline.assert_called_once()
        self.mixin._show_in_app_controls.assert_called_once()
        self.mixin._set_in_app_player_status.assert_called_once_with(
            "Could not seek to selected position"
        )

    def test_stop_cancels_playback_poll_timer(self):
        player = _FakePlayer(is_playing=True)
        player.stop = MagicMock()
        self.mixin._in_app_player = player
        self.mixin._in_app_playback_after = self.mixin.root.after(
            250, self.mixin._poll_in_app_playback
        )

        timer_id = self.mixin._in_app_playback_after
        self.assertIn(timer_id, self.mixin.root.timers)

        self.mixin._stop_in_app_player()

        player.stop.assert_called_once()
        self.assertNotIn(timer_id, self.mixin.root.timers)
        self.assertIsNone(self.mixin._in_app_playback_after)


    def test_close_player_continues_cleanup_after_native_release_errors(self):
        player = MagicMock()
        player.stop.side_effect = RuntimeError("VLC stop failed")
        player.release.side_effect = RuntimeError("VLC player release failed")
        instance = MagicMock()
        instance.release.side_effect = RuntimeError("VLC instance release failed")
        window = MagicMock()
        controls_window = MagicMock()
        top_window = MagicMock()
        self.mixin._in_app_player = player
        self.mixin._in_app_vlc_instance = instance
        self.mixin._in_app_player_window = window
        self.mixin._in_app_controls_overlay_window = controls_window
        self.mixin._in_app_top_controls_overlay_window = top_window
        self.mixin._cleanup_in_app_settings_menu = MagicMock()
        self.mixin._set_in_app_launcher_buttons = MagicMock()

        self.mixin._close_in_app_player()

        player.stop.assert_called_once()
        player.release.assert_called_once()
        instance.release.assert_called_once()
        controls_window.destroy.assert_called_once()
        top_window.destroy.assert_called_once()
        window.destroy.assert_called_once()
        self.assertIsNone(self.mixin._in_app_player)
        self.assertIsNone(self.mixin._in_app_vlc_instance)
        self.assertIsNone(self.mixin._in_app_player_window)


    def test_stop_native_exception_preserves_ui_and_restarts_polling(self):
        player = _FakePlayer(is_playing=True)
        player.stop = MagicMock(side_effect=RuntimeError("VLC stop failed"))
        self.mixin._in_app_player = player
        self.mixin._refresh_in_app_audio_tracks = MagicMock()
        self.mixin._set_in_app_launcher_buttons = MagicMock()
        self.mixin._in_app_playback_button = MagicMock()
        self.mixin._set_in_app_player_status = MagicMock()
        self.mixin._show_in_app_controls = MagicMock()
        old_timer = self.mixin.root.after(250, self.mixin._poll_in_app_playback)
        self.mixin._in_app_playback_after = old_timer

        self.mixin._stop_in_app_player()

        player.stop.assert_called_once()
        self.assertNotIn(old_timer, self.mixin.root.timers)
        self.assertIsNotNone(self.mixin._in_app_playback_after)
        self.assertIn(self.mixin._in_app_playback_after, self.mixin.root.timers)
        self.mixin._set_in_app_launcher_buttons.assert_not_called()
        self.mixin._set_in_app_player_status.assert_called_once_with(
            "Could not stop playback"
        )
        self.mixin._show_in_app_controls.assert_called_once()


    def test_stop_still_calls_native_stop_if_track_refresh_raises(self):
        player = _FakePlayer(is_playing=True)
        player.stop = MagicMock()
        self.mixin._in_app_player = player
        self.mixin._refresh_in_app_audio_tracks = MagicMock(
            side_effect=RuntimeError("VLC track query failed")
        )
        self.mixin._set_in_app_launcher_buttons = MagicMock()
        self.mixin._in_app_playback_button = MagicMock()
        self.mixin._set_in_app_player_status = MagicMock()
        self.mixin._show_in_app_controls = MagicMock()

        self.mixin._stop_in_app_player()

        player.stop.assert_called_once()
        self.mixin._set_in_app_launcher_buttons.assert_called_once_with(False)


    def test_stop_restores_audio_selector_to_active_track(self):
        player = _FakePlayer(active_track=1, is_playing=True)
        player.stop = MagicMock()
        self.mixin._in_app_player = player
        self.mixin._in_app_audio_track = _FakeTkVar("Hindi")
        self.mixin._show_in_app_controls = MagicMock()
        self.mixin._set_in_app_launcher_buttons = MagicMock()
        self.mixin._in_app_playback_button = MagicMock()
        self.mixin._in_app_audio_switch = {"target": 2, "after": None}

        # The selector shows the requested track while VLC still has Hindi active.
        self.mixin._refresh_in_app_audio_tracks(force=False)
        self.assertEqual(self.mixin._in_app_audio_track.get(), "English")

        self.mixin._stop_in_app_player()

        self.assertEqual(self.mixin._in_app_audio_track.get(), "Hindi")
        self.assertIsNone(self.mixin._in_app_audio_switch)
        player.stop.assert_called_once()


    def test_stop_cancels_pending_audio_switch_and_allows_new_selection(self):
        player = _FakePlayer(is_playing=True)
        player.stop = MagicMock()
        self.mixin._in_app_player = player
        self.mixin._in_app_audio_track = _FakeTkVar("Hindi")
        self.mixin._show_in_app_controls = MagicMock()
        self.mixin._set_in_app_launcher_buttons = MagicMock()
        self.mixin._in_app_playback_button = MagicMock()

        pending_timer = self.mixin.root.after(250, lambda: self.fail(
            "A stopped audio-switch callback must not run"
        ))
        self.mixin._in_app_audio_switch = {"target": 2, "after": pending_timer}

        self.mixin._stop_in_app_player()

        player.stop.assert_called_once()
        self.assertNotIn(pending_timer, self.mixin.root.timers)
        self.assertIsNone(self.mixin._in_app_audio_switch)

        # A fresh selection after Stop must create a new, independent request.
        self.mixin._choose_in_app_audio_track(1)
        self.assertEqual(player.set_track_calls, [1])
        self.assertEqual(self.mixin._in_app_audio_switch["target"], 1)
        self.assertIsNotNone(self.mixin._in_app_audio_switch["after"])


    def test_snapshots_use_unique_paths_and_preserve_previous_file(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as folder:
            self.mixin.destination = _FakeTkVar(folder)
            self.mixin._in_app_player_window = MagicMock()
            self.mixin._set_in_app_player_status = MagicMock()
            player = MagicMock()

            def write_snapshot(_display, path, _width, _height):
                Path(path).write_bytes(b"snapshot")
                return 0

            player.video_take_snapshot.side_effect = write_snapshot
            self.mixin._in_app_player = player
            fixed_time = MagicMock()
            fixed_time.strftime.return_value = "20261124_210000_123456"

            with patch("app_media.datetime") as mock_datetime:
                mock_datetime.now.return_value = fixed_time
                self.mixin._take_in_app_snapshot()
                first = next(Path(folder, "Screenshots").glob("snapshot_*.png"))
                first.write_bytes(b"first saved image")

                self.mixin._take_in_app_snapshot()
                files = sorted(Path(folder, "Screenshots").glob("snapshot_*.png"))

            self.assertEqual(len(files), 2)
            self.assertEqual(first.read_bytes(), b"first saved image")
            self.assertEqual(player.video_take_snapshot.call_count, 2)


    def test_playback_start_exception_does_not_escape_or_claim_playing(self):
        player = _FakePlayer(is_playing=False)
        player.play = MagicMock(side_effect=RuntimeError("native VLC start error"))
        self.mixin._in_app_player = player
        self.mixin._in_app_playback_button = MagicMock()
        self.mixin._set_in_app_launcher_buttons = MagicMock()
        self.mixin._set_in_app_player_status = MagicMock()
        self.mixin._show_in_app_controls = MagicMock()

        self.mixin._toggle_in_app_playback()

        player.play.assert_called_once_with()
        self.mixin._set_in_app_launcher_buttons.assert_not_called()
        self.mixin._in_app_playback_button.configure.assert_not_called()
        self.assertIsNone(getattr(self.mixin, "_in_app_playback_after", None))
        self.assertEqual(self.mixin.root.timers, {})
        self.mixin._set_in_app_player_status.assert_called_once_with(
            "Playback command failed"
        )
        self.mixin._show_in_app_controls.assert_called_once()

    def test_pause_exception_preserves_existing_playback_poll(self):
        player = _FakePlayer(is_playing=True)
        player.pause = MagicMock(side_effect=RuntimeError("native VLC pause error"))
        self.mixin._in_app_player = player
        self.mixin._in_app_playback_button = MagicMock()
        self.mixin._set_in_app_launcher_buttons = MagicMock()
        self.mixin._set_in_app_player_status = MagicMock()
        self.mixin._show_in_app_controls = MagicMock()
        timer_id = self.mixin.root.after(250, self.mixin._poll_in_app_playback)
        self.mixin._in_app_playback_after = timer_id

        self.mixin._toggle_in_app_playback()

        player.pause.assert_called_once_with()
        self.mixin._set_in_app_launcher_buttons.assert_not_called()
        self.mixin._in_app_playback_button.configure.assert_not_called()
        self.assertEqual(self.mixin._in_app_playback_after, timer_id)
        self.assertIn(timer_id, self.mixin.root.timers)
        self.mixin._set_in_app_player_status.assert_called_once_with(
            "Playback command failed"
        )
        self.mixin._show_in_app_controls.assert_called_once()

    def test_playback_start_failure_does_not_claim_playing_or_poll(self):
        player = _FakePlayer(is_playing=False)
        player.play = MagicMock(return_value=-1)
        self.mixin._in_app_player = player
        self.mixin._in_app_player_window = MagicMock()
        self.mixin._in_app_playback_button = MagicMock()
        self.mixin._set_in_app_launcher_buttons = MagicMock()
        self.mixin._set_in_app_player_status = MagicMock()
        self.mixin._show_in_app_controls = MagicMock()

        with patch("app_media.messagebox.showerror") as show_error:
            self.mixin._toggle_in_app_playback()

        player.play.assert_called_once_with()
        self.mixin._set_in_app_launcher_buttons.assert_called_once_with(False)
        self.mixin._in_app_playback_button.configure.assert_called_once_with(text="▶")
        self.assertIsNone(getattr(self.mixin, "_in_app_playback_after", None))
        self.assertEqual(self.mixin.root.timers, {})
        self.mixin._set_in_app_player_status.assert_called_once_with(
            "Could not start playback"
        )
        show_error.assert_called_once()



    def test_ab_loop_point_native_query_exceptions_are_recoverable(self):
        cases = ("get_time", "is_seekable", "get_length")
        for method in cases:
            with self.subTest(method=method):
                player = _FakePlayer(is_playing=True)
                setattr(
                    player,
                    method,
                    MagicMock(side_effect=RuntimeError("temporary VLC query error")),
                )
                self.mixin._in_app_player = player
                self.mixin._in_app_player_window = MagicMock()
                self.mixin._in_app_ab_loop = (
                    {"A": 12000, "B": None}
                    if method == "get_length"
                    else {"A": None, "B": None}
                )
                button = MagicMock()
                self.mixin._in_app_ab_loop_button = button
                status = MagicMock()
                self.mixin._set_in_app_player_status = status

                self.mixin._toggle_in_app_ab_loop()

                if method == "get_length":
                    self.assertEqual(
                        self.mixin._in_app_ab_loop, {"A": 12000, "B": None}
                    )
                    status.assert_called_once_with(
                        "Could not read media duration; A-B loop unchanged"
                    )
                else:
                    self.assertEqual(
                        self.mixin._in_app_ab_loop, {"A": None, "B": None}
                    )
                    status.assert_called_once_with(
                        "Could not read playback position; A-B loop unchanged"
                    )
                button.configure.assert_not_called()

    def test_ab_loop_rejects_non_seekable_media(self):
        player = _FakePlayer(is_playing=True)
        player.is_seekable = lambda: False
        player.set_time = MagicMock()
        self.mixin._in_app_player = player
        self.mixin._in_app_player_window = MagicMock()
        self.mixin._in_app_ab_loop = {"A": None, "B": None}
        self.mixin._in_app_ab_loop_button = MagicMock()
        self.mixin._set_in_app_player_status = MagicMock()

        self.mixin._toggle_in_app_ab_loop()

        self.assertEqual(self.mixin._in_app_ab_loop, {"A": None, "B": None})
        player.set_time.assert_not_called()
        self.mixin._set_in_app_player_status.assert_called_once_with(
            "A-B loop is unavailable for non-seekable media."
        )

    def test_ab_loop_default_endpoint_is_clamped_to_media_duration(self):
        player = _FakePlayer(is_playing=True)
        player.get_length = lambda: 60000
        player.set_time = MagicMock()
        self.mixin._in_app_player = player
        self.mixin._in_app_player_window = MagicMock()
        self.mixin._in_app_ab_loop = {"A": 59000, "B": None}
        self.mixin._in_app_ab_loop_button = MagicMock()
        self.mixin._set_in_app_player_status = MagicMock()

        self.mixin._toggle_in_app_ab_loop()

        self.assertEqual(self.mixin._in_app_ab_loop, {"A": 59000, "B": 60000})
        player.set_time.assert_called_once_with(59000)

    def test_ab_loop_rejects_a_point_at_media_end(self):
        player = _FakePlayer(is_playing=True)
        player.get_length = lambda: 60000
        player.set_time = MagicMock()
        self.mixin._in_app_player = player
        self.mixin._in_app_player_window = MagicMock()
        self.mixin._in_app_ab_loop = {"A": 60000, "B": None}
        self.mixin._in_app_ab_loop_button = MagicMock()
        self.mixin._set_in_app_player_status = MagicMock()

        self.mixin._toggle_in_app_ab_loop()

        self.assertEqual(self.mixin._in_app_ab_loop, {"A": 60000, "B": None})
        player.set_time.assert_not_called()
        self.mixin._set_in_app_player_status.assert_called_once_with(
            "Loop point B must be after A; move A earlier."
        )



    def test_ab_loop_clears_when_initial_seek_fails(self):
        player = _FakePlayer(is_playing=True)
        player.get_length = lambda: 60000
        player.set_time = MagicMock(return_value=-1)
        self.mixin._in_app_player = player
        self.mixin._in_app_player_window = MagicMock()
        self.mixin._in_app_ab_loop = {"A": 10000, "B": None}
        button = MagicMock()
        self.mixin._in_app_ab_loop_button = button
        self.mixin._set_in_app_player_status = MagicMock()

        self.mixin._toggle_in_app_ab_loop()

        self.assertEqual(self.mixin._in_app_ab_loop, {"A": None, "B": None})
        self.assertEqual(button.configure.call_args, call(text="A-B", foreground="#FFFFFF"))
        self.mixin._set_in_app_player_status.assert_called_once_with(
            "Could not seek to loop point; A-B loop cleared"
        )

    def test_ab_loop_clears_when_boundary_seek_raises(self):
        from types import SimpleNamespace

        ended, playing, error = object(), object(), object()
        player = _FakePlayer(is_playing=True)
        player.get_state = lambda: playing
        player.get_length = lambda: 60000
        player._time = 25000
        player.set_time = MagicMock(side_effect=RuntimeError("VLC seek error"))
        self.mixin._in_app_player = player
        self.mixin._in_app_player_window = MagicMock()
        self.mixin._in_app_vlc = SimpleNamespace(
            State=SimpleNamespace(Ended=ended, Playing=playing, Error=error)
        )
        self.mixin._in_app_duration = _FakeTkVar("")
        self.mixin._in_app_current_time = _FakeTkVar("")
        self.mixin._in_app_position_var = _FakeTkVar(0)
        self.mixin._in_app_seeking = False
        self.mixin._in_app_ab_loop = {"A": 10000, "B": 20000}
        self.mixin._in_app_ab_loop_button = MagicMock()
        self.mixin._draw_in_app_timeline = MagicMock()
        self.mixin._refresh_in_app_audio_tracks = MagicMock()
        self.mixin._refresh_in_app_subtitle_tracks = MagicMock()
        self.mixin._set_in_app_player_status = MagicMock()

        self.mixin._poll_in_app_playback()

        player.set_time.assert_called_once_with(10000)
        self.assertEqual(self.mixin._in_app_ab_loop, {"A": None, "B": None})
        self.assertEqual(self.mixin._in_app_current_time.get(), "00:25")
        self.mixin._in_app_ab_loop_button.configure.assert_called_once_with(
            text="A-B", foreground="#FFFFFF"
        )
        self.mixin._set_in_app_player_status.assert_called_once_with(
            "A-B loop seek failed; loop cleared"
        )
        self.assertIsNotNone(self.mixin._in_app_playback_after)
        self.assertIn(self.mixin._in_app_playback_after, self.mixin.root.timers)

    def test_ab_loop_clears_when_boundary_seek_fails(self):
        from types import SimpleNamespace

        ended, playing, error = object(), object(), object()
        player = _FakePlayer(is_playing=True)
        player.get_state = lambda: playing
        player.get_length = lambda: 60000
        player._time = 25000
        player.set_time = MagicMock(return_value=-1)
        self.mixin._in_app_player = player
        self.mixin._in_app_player_window = MagicMock()
        self.mixin._in_app_vlc = SimpleNamespace(
            State=SimpleNamespace(Ended=ended, Playing=playing, Error=error)
        )
        self.mixin._in_app_duration = _FakeTkVar("")
        self.mixin._in_app_current_time = _FakeTkVar("")
        self.mixin._in_app_position_var = _FakeTkVar(0)
        self.mixin._in_app_seeking = False
        self.mixin._in_app_ab_loop = {"A": 10000, "B": 20000}
        button = MagicMock()
        self.mixin._in_app_ab_loop_button = button
        self.mixin._draw_in_app_timeline = MagicMock()
        self.mixin._refresh_in_app_audio_tracks = MagicMock()
        self.mixin._refresh_in_app_subtitle_tracks = MagicMock()
        self.mixin._set_in_app_player_status = MagicMock()

        self.mixin._poll_in_app_playback()

        self.assertEqual(self.mixin._in_app_ab_loop, {"A": None, "B": None})
        self.assertEqual(self.mixin._in_app_current_time.get(), "00:25")
        button.configure.assert_called_once_with(text="A-B", foreground="#FFFFFF")
        self.mixin._set_in_app_player_status.assert_called_once_with(
            "A-B loop seek failed; loop cleared"
        )
        self.assertIsNotNone(self.mixin._in_app_playback_after)


    def test_control_hide_schedule_survives_is_playing_exception(self):
        player = _FakePlayer(is_playing=True)
        player.is_playing = MagicMock(side_effect=RuntimeError("VLC status error"))
        self.mixin._in_app_player = player
        self.mixin._in_app_controls_after = None
        self.mixin._cancel_in_app_controls_hide = MagicMock()

        self.mixin._schedule_in_app_controls_hide()

        self.assertIsNone(self.mixin._in_app_controls_after)
        self.assertEqual(self.mixin.root.timers, {})

    def test_control_hide_callback_restores_controls_after_is_playing_exception(self):
        player = _FakePlayer(is_playing=True)
        player.is_playing = MagicMock(side_effect=RuntimeError("VLC status error"))
        self.mixin._in_app_player = player
        self.mixin._in_app_controls_after = "expired-timer"
        self.mixin._show_in_app_controls = MagicMock()
        self.mixin._start_in_app_controls_fade = MagicMock()

        self.mixin._hide_in_app_controls()

        self.assertIsNone(self.mixin._in_app_controls_after)
        self.mixin._show_in_app_controls.assert_called_once()
        self.mixin._start_in_app_controls_fade.assert_not_called()


    def test_video_preview_volume_native_exception_keeps_label_and_reports_status(self):
        player = MagicMock()
        player.audio_set_volume.side_effect = RuntimeError("VLC volume error")
        self.mixin._preview_vlc_player = player
        label = MagicMock()
        self.mixin.preview_player_volume_label = label
        self.mixin.preview_video_status = _FakeTkVar("")

        self.mixin._set_video_preview_volume("73")

        player.audio_set_volume.assert_called_once_with(73)
        label.configure.assert_not_called()
        self.assertEqual(
            self.mixin.preview_video_status.get(),
            "Preview volume change failed; try again",
        )

    def test_video_preview_volume_rejected_result_does_not_update_label(self):
        player = MagicMock()
        player.audio_set_volume.return_value = -1
        self.mixin._preview_vlc_player = player
        label = MagicMock()
        self.mixin.preview_player_volume_label = label
        self.mixin.preview_video_status = _FakeTkVar("")

        self.mixin._set_video_preview_volume("88")

        label.configure.assert_not_called()
        self.assertEqual(
            self.mixin.preview_video_status.get(),
            "Preview volume change failed; try again",
        )

    def test_video_preview_volume_updates_label_after_success(self):
        player = MagicMock()
        player.audio_set_volume.return_value = 0
        self.mixin._preview_vlc_player = player
        label = MagicMock()
        self.mixin.preview_player_volume_label = label
        self.mixin.preview_video_status = _FakeTkVar("old error")

        self.mixin._set_video_preview_volume("120")

        player.audio_set_volume.assert_called_once_with(100)
        label.configure.assert_called_once_with(text="100%")
        self.assertEqual(self.mixin.preview_video_status.get(), "")

    def test_video_preview_rate_native_exception_restores_last_rate_when_getter_fails(self):
        player = MagicMock()
        player.set_rate.side_effect = RuntimeError("VLC preview rate setter failed")
        player.get_rate.side_effect = RuntimeError("VLC preview rate getter failed")
        self.mixin._preview_vlc_player = player
        self.mixin._preview_playback_rate = _FakeTkVar("1.5x")
        self.mixin._preview_last_playback_rate = "1.0x"
        self.mixin.preview_video_status = _FakeTkVar("")

        self.mixin._set_video_preview_playback_rate()

        player.set_rate.assert_called_once_with(1.5)
        player.get_rate.assert_called_once_with()
        self.assertEqual(self.mixin._preview_playback_rate.get(), "1.0x")
        self.assertEqual(
            self.mixin.preview_video_status.get(),
            "Preview playback speed change failed; try again",
        )

    def test_video_preview_rate_rejected_result_restores_reported_rate(self):
        player = MagicMock()
        player.set_rate.return_value = -1
        player.get_rate.return_value = 2.0
        self.mixin._preview_vlc_player = player
        self.mixin._preview_playback_rate = _FakeTkVar("1.5x")
        self.mixin.preview_video_status = _FakeTkVar("")

        self.mixin._set_video_preview_playback_rate()

        self.assertEqual(self.mixin._preview_playback_rate.get(), "2.0x")
        self.assertEqual(
            self.mixin.preview_video_status.get(),
            "Preview playback speed change failed; try again",
        )

    def test_video_preview_rate_success_remembers_selected_rate(self):
        player = MagicMock()
        player.set_rate.return_value = 0
        self.mixin._preview_vlc_player = player
        self.mixin._preview_playback_rate = _FakeTkVar("1.5x")
        self.mixin.preview_video_status = _FakeTkVar("previous error")

        self.mixin._set_video_preview_playback_rate()

        self.assertEqual(self.mixin._preview_last_playback_rate, "1.5x")
        self.assertEqual(self.mixin.preview_video_status.get(), "")

    def test_video_preview_audio_refresh_preserves_cache_on_track_query_error(self):
        player = MagicMock()
        player.audio_get_track_description.side_effect = RuntimeError("VLC audio list error")
        self.mixin._preview_vlc_player = player
        self.mixin._preview_audio_track = _FakeTkVar("French")
        self.mixin._preview_audio_tracks = {"French": 2}
        self.mixin.preview_video_status = _FakeTkVar("")

        self.mixin._refresh_video_preview_audio_tracks()

        self.assertEqual(self.mixin._preview_audio_tracks, {"French": 2})
        self.assertEqual(self.mixin._preview_audio_track.get(), "French")
        self.assertEqual(
            self.mixin.preview_video_status.get(),
            "Audio track information temporarily unavailable",
        )

    def test_video_preview_audio_refresh_active_track_query_error_preserves_ui(self):
        player = MagicMock()
        player.audio_get_track_description.return_value = [(1, b"Track One")]
        player.audio_get_track.side_effect = RuntimeError("VLC active audio query error")
        selector = MagicMock()
        self.mixin._preview_vlc_player = player
        self.mixin._preview_audio_track = _FakeTkVar("Old selection")
        self.mixin._preview_audio_tracks = {"Old selection": 8}
        self.mixin.preview_audio_selector = selector
        self.mixin.preview_video_status = _FakeTkVar("")

        self.mixin._refresh_video_preview_audio_tracks()

        self.assertEqual(self.mixin._preview_audio_tracks, {"Old selection": 8})
        self.assertEqual(self.mixin._preview_audio_track.get(), "Old selection")
        selector.configure.assert_not_called()
        self.assertEqual(
            self.mixin.preview_video_status.get(),
            "Audio track information temporarily unavailable",
        )

    def test_video_preview_subtitle_refresh_preserves_cache_on_native_query_error(self):
        player = MagicMock()
        player.video_get_spu_description.side_effect = RuntimeError("VLC subtitle list error")
        self.mixin._preview_vlc_player = player
        self.mixin._preview_subtitle_track = _FakeTkVar("French")
        self.mixin._preview_subtitle_tracks = {"French": 3}
        self.mixin.preview_video_status = _FakeTkVar("")

        self.mixin._refresh_video_preview_subtitle_tracks()

        self.assertEqual(self.mixin._preview_subtitle_tracks, {"French": 3})
        self.assertEqual(self.mixin._preview_subtitle_track.get(), "French")
        self.assertEqual(
            self.mixin.preview_video_status.get(),
            "Subtitle information temporarily unavailable",
        )

    def test_video_preview_subtitle_selection_exception_is_recoverable(self):
        player = MagicMock()
        player.video_set_spu.side_effect = RuntimeError("VLC subtitle setter error")
        self.mixin._preview_vlc_player = player
        self.mixin._preview_subtitle_track = _FakeTkVar("English")
        self.mixin._preview_subtitle_tracks = {"English": 4}
        self.mixin.root = MagicMock()
        self.mixin._refresh_video_preview_subtitle_tracks = MagicMock()

        with patch("app_media.messagebox.showerror") as showerror:
            self.mixin._set_video_preview_subtitle_track()

        player.video_set_spu.assert_called_once_with(4)
        showerror.assert_called_once()
        self.mixin._refresh_video_preview_subtitle_tracks.assert_called_once()

    def test_video_preview_subtitle_toggle_query_exception_does_not_escape(self):
        player = MagicMock()
        player.video_get_spu.side_effect = RuntimeError("VLC subtitle query error")
        self.mixin._preview_vlc_player = player
        self.mixin._preview_subtitle_track = _FakeTkVar("English")
        self.mixin._preview_subtitle_tracks = {"English": 4}
        self.mixin.preview_video_status = _FakeTkVar("")
        self.mixin._refresh_video_preview_subtitle_tracks = MagicMock()

        self.mixin._toggle_video_preview_subtitles()

        player.video_set_spu.assert_not_called()
        self.assertEqual(
            self.mixin.preview_video_status.get(),
            "Subtitle information temporarily unavailable",
        )

    def test_video_preview_subtitle_toggle_restores_last_selected_track(self):
        player = MagicMock()
        # The second query is the next toggle; do not consume it during disable.
        player.video_get_spu.side_effect = [7, -1]
        player.video_set_spu.return_value = 0
        self.mixin._preview_vlc_player = player
        self.mixin._preview_subtitle_track = _FakeTkVar("English")
        self.mixin._preview_subtitle_tracks = {"English": 7, "Spanish": 8}
        self.mixin._refresh_video_preview_subtitle_tracks = MagicMock()

        self.mixin._toggle_video_preview_subtitles()
        self.assertEqual(self.mixin._preview_subtitle_track.get(), "Off")
        self.assertEqual(self.mixin._preview_last_subtitle_track, "English")

        self.mixin._toggle_video_preview_subtitles()

        player.video_set_spu.assert_called_with(7)
        self.assertEqual(self.mixin._preview_subtitle_track.get(), "English")

    def test_video_preview_subtitle_disable_updates_ui_even_if_native_query_is_stale(self):
        player = MagicMock()
        player.video_set_spu.return_value = 0
        player.video_get_spu.return_value = 5
        self.mixin._preview_vlc_player = player
        self.mixin._preview_subtitle_track = _FakeTkVar("English")
        self.mixin._preview_subtitle_tracks = {"English": 5}
        self.mixin.root = MagicMock()
        self.mixin._refresh_video_preview_subtitle_tracks = MagicMock()

        with patch("app_media.messagebox.showerror") as showerror:
            self.mixin._disable_video_preview_subtitles()

        player.video_set_spu.assert_called_once_with(-1)
        player.video_get_spu.assert_not_called()
        self.assertEqual(self.mixin._preview_subtitle_track.get(), "Off")
        showerror.assert_not_called()
        self.mixin._refresh_video_preview_subtitle_tracks.assert_not_called()

    def test_video_preview_subtitle_disable_exception_keeps_selection(self):
        player = MagicMock()
        player.video_set_spu.side_effect = RuntimeError("VLC subtitle disable error")
        self.mixin._preview_vlc_player = player
        self.mixin._preview_subtitle_track = _FakeTkVar("English")
        self.mixin.root = MagicMock()
        self.mixin._refresh_video_preview_subtitle_tracks = MagicMock()

        with patch("app_media.messagebox.showerror") as showerror:
            self.mixin._disable_video_preview_subtitles()

        player.video_set_spu.assert_called_once_with(-1)
        self.assertEqual(self.mixin._preview_subtitle_track.get(), "English")
        showerror.assert_called_once()

    def test_video_preview_toggle_native_command_errors_are_recoverable(self):
        cases = (
            ("is_playing", RuntimeError("VLC status error")),
            ("pause", RuntimeError("VLC pause error")),
            ("play", RuntimeError("VLC play error")),
            ("play", -1),
        )
        for method, failure in cases:
            with self.subTest(method=method, failure=failure):
                player = MagicMock()
                player.is_playing.return_value = method == "pause"
                getattr(player, method).side_effect = (
                    failure if isinstance(failure, Exception) else None
                )
                if failure == -1:
                    player.play.return_value = -1
                self.mixin._preview_vlc_player = player
                button = MagicMock()
                self.mixin.preview_player_play_button = button
                status = _FakeTkVar("")
                self.mixin.preview_video_status = status
                self.mixin._schedule_video_preview_poll = MagicMock()
                self.mixin._choose_video_preview_audio_track = MagicMock()

                self.mixin._toggle_video_preview()

                self.assertEqual(
                    status.get(), "Preview playback command failed; try again"
                )
                button.configure.assert_not_called()
                self.mixin._schedule_video_preview_poll.assert_not_called()

    def test_video_preview_poll_retries_after_native_status_exception(self):
        from types import SimpleNamespace

        player = MagicMock()
        player.get_state.side_effect = RuntimeError("temporary VLC status error")
        self.mixin._preview_vlc_player = player
        self.mixin._preview_vlc = SimpleNamespace(
            State=SimpleNamespace(Error=object(), Playing=object(), Paused=object())
        )
        self.mixin._schedule_video_preview_poll = MediaMixin._schedule_video_preview_poll.__get__(
            self.mixin, MediaMixin
        )

        self.mixin._poll_video_preview()

        retry_id = self.mixin._preview_playback_after
        self.assertIsNotNone(retry_id)
        self.assertEqual(len(self.mixin.root.timers), 1)
        self.assertIn(retry_id, self.mixin.root.timers)

        # The transient failure clears; the next callback updates and schedules
        # the following poll, proving the preview loop remains alive.
        player.get_state.side_effect = None
        player.get_state.return_value = self.mixin._preview_vlc.State.Playing
        player.get_length.return_value = 60000
        player.get_time.return_value = 15000
        player.is_seekable.return_value = True
        self.mixin.preview_video_placeholder = MagicMock()
        self.mixin.preview_player_duration = _FakeTkVar("")
        self.mixin.preview_player_current_time = _FakeTkVar("")
        self.mixin.preview_player_position = _FakeTkVar(0)
        self.mixin._preview_seeking = False
        self.mixin._preview_audio_refresh_ticks = 1
        self.mixin._draw_video_preview_timeline = MagicMock()

        self.mixin.root.timers[retry_id]()

        self.assertEqual(self.mixin.preview_player_current_time.get(), "00:15")
        self.assertEqual(self.mixin.preview_player_position.get(), 25)
        self.assertIsNotNone(self.mixin._preview_playback_after)
        self.assertIn(self.mixin._preview_playback_after, self.mixin.root.timers)



    def test_video_preview_seek_exception_releases_drag_state(self):
        player = MagicMock()
        player.get_length.return_value = 60000
        player.is_seekable.return_value = True
        player.set_time.side_effect = RuntimeError("temporary VLC seek error")
        self.mixin._preview_vlc_player = player
        self.mixin._preview_seeking = True
        self.mixin._preview_duration_ms = 60000
        self.mixin.preview_player_position = _FakeTkVar(40)
        self.mixin.preview_player_timeline = MagicMock()
        self.mixin._draw_video_preview_timeline = MagicMock()

        self.mixin._seek_video_preview()

        player.set_time.assert_called_once_with(24000)
        self.assertFalse(self.mixin._preview_seeking)
        self.mixin._draw_video_preview_timeline.assert_called_once()



    def test_subtitle_selection_native_exception_is_recoverable(self):
        player = MagicMock()
        player.video_set_spu.side_effect = RuntimeError("temporary VLC subtitle error")
        self.mixin._in_app_player = player
        self.mixin._in_app_subtitle_track = _FakeTkVar("English")
        self.mixin._in_app_subtitle_tracks = {"English": 2}
        self.mixin._in_app_player_status = _FakeTkVar("")
        self.mixin._show_in_app_controls = MagicMock()
        self.mixin._refresh_in_app_subtitle_tracks = MagicMock()

        self.mixin._set_in_app_subtitle_track()

        player.video_set_spu.assert_called_once_with(2)
        self.assertEqual(self.mixin._in_app_player_status.get(), "Subtitle selection failed; try again")
        self.mixin._refresh_in_app_subtitle_tracks.assert_called_once()

    def test_subtitle_toggle_native_query_exception_does_not_escape(self):
        player = MagicMock()
        player.video_get_spu.side_effect = RuntimeError("temporary VLC query error")
        self.mixin._in_app_player = player
        self.mixin._in_app_subtitle_track = _FakeTkVar("English")
        self.mixin._in_app_subtitle_tracks = {"English": 2}
        self.mixin._in_app_player_status = _FakeTkVar("")
        self.mixin._show_in_app_controls = MagicMock()

        self.mixin._toggle_in_app_subtitles()

        self.assertEqual(self.mixin._in_app_player_status.get(), "Subtitle information temporarily unavailable")
        player.video_set_spu.assert_not_called()

    def test_subtitle_off_always_forces_vlc_track_disabled(self):
        player = MagicMock()
        # VLC can report no active track while subtitle rendering is still
        # visible; choosing Off must still send the native disable command.
        player.video_get_spu.return_value = -1
        player.video_set_spu.return_value = 0
        self.mixin._in_app_player = player
        self.mixin._in_app_subtitle_track = _FakeTkVar("English")
        self.mixin._in_app_cc_button = MagicMock()
        self.mixin._in_app_player_status = _FakeTkVar("")
        self.mixin._show_in_app_controls = MagicMock()

        self.mixin._disable_in_app_subtitles()

        player.video_set_spu.assert_called_once_with(-1)
        player.video_get_spu.assert_not_called()
        self.assertEqual(self.mixin._in_app_subtitle_track.get(), "Off")
        self.mixin._in_app_cc_button.configure.assert_called_once_with(
            foreground="#FFFFFF"
        )

    def test_subtitle_off_does_not_reject_success_for_stale_native_track_query(self):
        player = MagicMock()
        player.video_set_spu.return_value = 0
        player.video_get_spu.return_value = 2
        self.mixin._in_app_player = player
        self.mixin._in_app_subtitle_track = _FakeTkVar("English")
        self.mixin._in_app_player_status = _FakeTkVar("")
        self.mixin._show_in_app_controls = MagicMock()

        self.mixin._disable_in_app_subtitles()

        player.video_set_spu.assert_called_once_with(-1)
        player.video_get_spu.assert_not_called()
        self.assertEqual(self.mixin._in_app_subtitle_track.get(), "Off")
        self.assertEqual(self.mixin._in_app_player_status.get(), "")

    def test_subtitle_refresh_exception_preserves_cached_tracks(self):
        player = MagicMock()
        player.video_get_spu_description.side_effect = RuntimeError("temporary VLC subtitle query error")
        self.mixin._in_app_player = player
        self.mixin._in_app_subtitle_track = _FakeTkVar("English")
        self.mixin._in_app_cc_button = MagicMock()
        self.mixin._in_app_subtitle_tracks = {"English": 2}
        self.mixin._in_app_subtitle_tracks_loaded = True
        self.mixin._in_app_player_status = _FakeTkVar("")

        self.mixin._refresh_in_app_subtitle_tracks()

        self.assertEqual(self.mixin._in_app_subtitle_tracks, {"English": 2})
        self.assertTrue(self.mixin._in_app_subtitle_tracks_loaded)
        self.assertEqual(self.mixin._in_app_subtitle_track.get(), "English")
        self.assertEqual(self.mixin._in_app_player_status.get(), "Subtitle information temporarily unavailable")



    def test_playback_rate_native_exception_restores_last_known_rate(self):
        player = MagicMock()
        player.set_rate.side_effect = RuntimeError("VLC rate setter failed")
        player.get_rate.side_effect = RuntimeError("VLC rate query failed")
        self.mixin._in_app_player = player
        self.mixin._in_app_playback_rate = _FakeTkVar("1.5x")
        self.mixin._in_app_last_playback_rate = "1.0x"
        self.mixin._in_app_player_status = _FakeTkVar("")
        self.mixin._show_in_app_controls = MagicMock()

        self.mixin._set_in_app_playback_rate()

        player.set_rate.assert_called_once_with(1.5)
        player.get_rate.assert_called_once_with()
        self.assertEqual(self.mixin._in_app_playback_rate.get(), "1.0x")
        self.assertEqual(self.mixin._in_app_player_status.get(), "Playback speed change failed; try again")

    def test_playback_rate_success_remembers_selected_rate(self):
        player = MagicMock()
        player.set_rate.return_value = 0
        self.mixin._in_app_player = player
        self.mixin._in_app_playback_rate = _FakeTkVar("1.5x")
        self.mixin._show_in_app_controls = MagicMock()

        self.mixin._set_in_app_playback_rate()

        player.set_rate.assert_called_once_with(1.5)
        self.assertEqual(self.mixin._in_app_last_playback_rate, "1.5x")

    def test_volume_native_exception_restores_last_applied_value(self):
        player = MagicMock()
        player.audio_set_volume.side_effect = RuntimeError("VLC volume setter failed")
        self.mixin._in_app_player = player
        self.mixin._in_app_volume_var = _FakeTkVar(80)
        self.mixin._in_app_volume_label = _FakeTkVar("")
        self.mixin._in_app_last_volume = 45
        self.mixin._in_app_player_status = _FakeTkVar("")

        self.mixin._set_in_app_volume("80")

        player.audio_set_volume.assert_called_once_with(80)
        self.assertEqual(self.mixin._in_app_volume_var.get(), 45)
        self.assertEqual(self.mixin._in_app_volume_label.get(), "45%")
        self.assertEqual(self.mixin._in_app_player_status.get(), "Volume change failed; try again")

    def test_volume_native_query_exception_does_not_escape_keyboard_adjustment(self):
        player = MagicMock()
        player.audio_get_volume.side_effect = RuntimeError("VLC volume query failed")
        self.mixin._in_app_player = player
        self.mixin._in_app_player_status = _FakeTkVar("")

        self.mixin._adjust_in_app_volume(5)

        player.audio_get_volume.assert_called_once_with()
        player.audio_set_volume.assert_not_called()
        self.assertEqual(self.mixin._in_app_player_status.get(), "Volume information temporarily unavailable")

    def test_fullscreen_native_failure_keeps_windowed_state(self):
        window = MagicMock()
        window.attributes.side_effect = RuntimeError("Tk native failure")
        self.mixin._in_app_player_window = window
        self.mixin._in_app_fullscreen = False
        self.mixin._in_app_fullscreen_button = MagicMock()
        self.mixin._set_in_app_player_status = MagicMock()

        self.assertEqual(self.mixin._toggle_in_app_fullscreen(), "break")

        self.assertFalse(self.mixin._in_app_fullscreen)
        self.mixin._in_app_fullscreen_button.configure.assert_not_called()
        self.mixin._set_in_app_player_status.assert_called_once_with(
            "Could not enter full screen; try again"
        )

    def test_exit_fullscreen_native_failure_preserves_fullscreen_state(self):
        window = MagicMock()
        window.attributes.side_effect = RuntimeError("Tk native failure")
        self.mixin._in_app_player_window = window
        self.mixin._in_app_fullscreen = True
        self.mixin._in_app_fullscreen_button = MagicMock()
        self.mixin._set_in_app_player_status = MagicMock()

        self.assertEqual(self.mixin._exit_in_app_fullscreen(), "break")

        self.assertTrue(self.mixin._in_app_fullscreen)
        self.mixin._in_app_fullscreen_button.configure.assert_not_called()
        self.mixin._set_in_app_player_status.assert_called_once_with(
            "Could not exit full screen; try again"
        )

    def test_fullscreen_success_updates_state_and_button(self):
        window = MagicMock()
        self.mixin._in_app_player_window = window
        self.mixin._in_app_fullscreen = False
        self.mixin._in_app_fullscreen_button = MagicMock()
        self.mixin._show_in_app_controls = MagicMock()
        self.mixin._refresh_in_app_video_target = MagicMock()

        self.assertEqual(self.mixin._toggle_in_app_fullscreen(), "break")

        self.assertTrue(self.mixin._in_app_fullscreen)
        window.attributes.assert_called_once_with("-fullscreen", True)
        self.mixin._in_app_fullscreen_button.configure.assert_called_once_with(
            text="⛶"
        )


    def test_video_surface_tk_failure_is_recoverable(self):
        player = MagicMock()
        surface = MagicMock()
        surface.update.side_effect = RuntimeError("Tk surface not ready")
        self.mixin._in_app_player = player
        self.mixin._set_in_app_player_status = MagicMock()

        self.mixin._set_in_app_video_target(surface)

        player.set_hwnd.assert_not_called()
        self.mixin._set_in_app_player_status.assert_called_once_with(
            "Video surface unavailable; playback can be retried"
        )

    def test_video_surface_native_binding_failure_is_recoverable(self):
        player = MagicMock()
        player.set_hwnd.side_effect = RuntimeError("VLC native window error")
        surface = MagicMock()
        self.mixin._in_app_player = player
        self.mixin._set_in_app_player_status = MagicMock()

        with patch("app_media.sys.platform", "win32"):
            self.mixin._set_in_app_video_target(surface)

        player.set_hwnd.assert_called_once_with(surface.winfo_id())
        self.mixin._set_in_app_player_status.assert_called_once_with(
            "Video surface unavailable; playback can be retried"
        )


    def test_keyboard_seek_native_query_exception_is_recoverable(self):
        player = MagicMock()
        player.is_seekable.return_value = True
        player.get_time.side_effect = RuntimeError("VLC seek query failed")
        self.mixin._in_app_player = player
        self.mixin._set_in_app_player_status = MagicMock()

        self.mixin._nudge_in_app_player_seek(5)

        player.set_time.assert_not_called()
        self.mixin._set_in_app_player_status.assert_called_once_with(
            "Seek temporarily unavailable; try again"
        )

    def test_keyboard_seek_native_set_failure_reports_status(self):
        player = MagicMock()
        player.is_seekable.return_value = True
        player.get_time.return_value = 15000
        player.get_length.return_value = 60000
        player.set_time.return_value = -1
        self.mixin._in_app_player = player
        self.mixin._set_in_app_player_status = MagicMock()

        self.mixin._nudge_in_app_player_seek(5)

        player.set_time.assert_called_once_with(20000)
        self.mixin._set_in_app_player_status.assert_called_once_with(
            "Seek failed; try again"
        )


    def test_preview_cleanup_releases_resources_after_native_stop_error(self):
        player = MagicMock()
        player.stop.side_effect = RuntimeError("VLC stop failed")
        instance = MagicMock()
        self.mixin._preview_vlc_player = player
        self.mixin._preview_vlc_instance = instance
        self.mixin._preview_vlc = MagicMock()
        self.mixin.preview_video_status = _FakeTkVar("")
        self.mixin.preview_player_play_button = MagicMock()

        with patch("app_media.threading.Thread") as thread:
            self.mixin._stop_video_preview(release_instance=True)

        thread.assert_called_once()
        thread.call_args.kwargs["target"]()
        player.release.assert_called_once_with()
        instance.release.assert_called_once_with()
        self.assertIsNone(self.mixin._preview_vlc_player)
        self.assertIsNone(self.mixin._preview_vlc_instance)
        self.assertIsNone(self.mixin._preview_vlc)
        self.assertEqual(self.mixin.preview_video_status.get(), "")
        self.mixin.preview_player_play_button.configure.assert_called_once_with(
            text="▶"
        )

    def test_preview_cleanup_continues_when_player_release_raises(self):
        player = MagicMock()
        player.release.side_effect = RuntimeError("VLC player release failed")
        instance = MagicMock()
        self.mixin._preview_vlc_player = player
        self.mixin._preview_vlc_instance = instance

        with patch("app_media.threading.Thread") as thread:
            self.mixin._stop_video_preview(release_instance=True)

        thread.assert_called_once()
        thread.call_args.kwargs["target"]()
        instance.release.assert_called_once_with()
        self.assertIsNone(self.mixin._preview_vlc_player)
        self.assertIsNone(self.mixin._preview_vlc_instance)

    def test_preview_stop_keeps_vlc_instance_alive_by_default(self):
        # Recreating the libVLC Instance from scratch is what makes switching
        # videos slow and briefly freezes the window, so an ordinary stop
        # (no release_instance=True) must leave the Instance in place for the
        # next video to reuse.
        player = MagicMock()
        instance = MagicMock()
        self.mixin._preview_vlc_player = player
        self.mixin._preview_vlc_instance = instance
        self.mixin._preview_vlc = MagicMock()
        self.mixin.preview_video_status = _FakeTkVar("")
        self.mixin.preview_player_play_button = MagicMock()

        with patch("app_media.threading.Thread") as thread:
            self.mixin._stop_video_preview()

        thread.assert_called_once()
        thread.call_args.kwargs["target"]()
        player.release.assert_called_once_with()
        instance.release.assert_not_called()
        self.assertIsNone(self.mixin._preview_vlc_player)
        self.assertIs(self.mixin._preview_vlc_instance, instance)



    def test_preview_fullscreen_is_cancelled_when_native_pause_raises(self):
        player = MagicMock()
        player.is_playing.return_value = True
        player.pause.side_effect = RuntimeError("VLC pause failed")
        self.mixin._preview_media_path = Path("sample.mp4")
        self.mixin._preview_vlc_player = player
        self.mixin.preview_video_status = _FakeTkVar("")
        self.mixin.preview_player_play_button = MagicMock()
        self.mixin._play_media_in_app = MagicMock()

        self.mixin._open_preview_fullscreen()

        self.mixin._play_media_in_app.assert_not_called()
        self.assertIn("could not pause", self.mixin.preview_video_status.get())
        self.mixin.preview_player_play_button.configure.assert_not_called()

    def test_preview_fullscreen_is_cancelled_when_native_pause_rejected(self):
        player = MagicMock()
        player.is_playing.return_value = True
        player.pause.return_value = -1
        self.mixin._preview_media_path = Path("sample.mp4")
        self.mixin._preview_vlc_player = player
        self.mixin.preview_video_status = _FakeTkVar("")
        self.mixin.preview_player_play_button = MagicMock()
        self.mixin._play_media_in_app = MagicMock()

        self.mixin._open_preview_fullscreen()

        self.mixin._play_media_in_app.assert_not_called()
        self.assertIn("could not pause", self.mixin.preview_video_status.get())



    def test_smart_vlc_arrow_up_and_down_adjust_volume_when_player_has_focus(self):
        player = _FakePlayer(active_track=1)
        player.audio_set_volume = MagicMock(return_value=0)
        self.mixin._in_app_player = player
        self.mixin._in_app_player_window = MagicMock()
        self.mixin._in_app_volume_var = _FakeTkVar(50)
        self.mixin._in_app_volume_label = _FakeTkVar("")
        self.mixin._in_app_last_volume = 50
        self.mixin._show_in_app_controls = MagicMock()
        event = MagicMock()
        event.widget.winfo_toplevel.return_value = self.mixin._in_app_player_window

        event.keysym = "Up"
        self.assertEqual(self.mixin._handle_playback_arrow_key(event), "break")
        player.audio_set_volume.assert_called_with(55)
        event.keysym = "Down"
        self.assertEqual(self.mixin._handle_playback_arrow_key(event), "break")
        player.audio_set_volume.assert_called_with(50)
        self.assertEqual(player.audio_set_volume.call_args_list, [call(55), call(50)])

    def test_audio_button_menu_uses_popup_grab_and_track_selection_callback(self):
        self.mixin._in_app_player_window = MagicMock()
        self.mixin._in_app_audio_tracks = {"Hindi": 1, "English": 2}
        self.mixin._in_app_audio_track = _FakeTkVar("Hindi")
        self.mixin._refresh_in_app_audio_tracks = MagicMock()
        self.mixin._begin_in_app_control_interaction = MagicMock()
        self.mixin._end_in_app_control_interaction = MagicMock()
        self.mixin._choose_in_app_audio_track = MagicMock()
        button = MagicMock()
        button.winfo_rootx.return_value = 120
        button.winfo_rooty.return_value = 220

        with patch("app_media.tk.Menu") as menu_cls:
            menu = menu_cls.return_value
            menu.winfo_reqheight.return_value = 80
            callbacks = []
            bindings = {}
            menu.add_radiobutton.side_effect = lambda **kwargs: callbacks.append(kwargs["command"])
            menu.bind.side_effect = (
                lambda sequence, callback, **kwargs: bindings.setdefault(sequence, callback)
            )
            self.mixin._show_in_app_audio_menu(button)

            menu.tk_popup.assert_called_once_with(120, 136)
            self.assertEqual(len(callbacks), 2)
            # The menu remains available after tk_popup returns; a real click
            # now reaches the bound VLC audio stream ID.
            menu.destroy.assert_not_called()
            self.assertIs(self.mixin._in_app_settings_menu, menu)
            callbacks[1]()
            self.mixin._choose_in_app_audio_track.assert_called_once_with(2)
            bindings["<Unmap>"](None)
            menu.grab_release.assert_called_once()
            menu.destroy.assert_called_once()
        self.assertIsNone(self.mixin._in_app_settings_menu)
        self.mixin._end_in_app_control_interaction.assert_called_once()


    def test_subtitle_menu_selection_binds_stream_and_waits_for_vlc_confirmation(self):
        player = MagicMock()
        player.video_set_spu.return_value = 0
        player.video_get_spu.return_value = 2
        self.mixin._in_app_player = player
        self.mixin._in_app_subtitle_track = _FakeTkVar("Hindi")
        self.mixin._in_app_subtitle_tracks = {"Hindi": 1, "English": 2}
        self.mixin._in_app_cc_button = MagicMock()
        self.mixin._show_in_app_controls = MagicMock()
        self.mixin._refresh_in_app_subtitle_tracks = MagicMock()

        self.mixin._choose_in_app_subtitle_track(2, "English")

        player.video_set_spu.assert_called_once_with(2)
        self.assertEqual(self.mixin._in_app_subtitle_track.get(), "English")
        self.assertEqual(self.mixin._in_app_subtitle_switch["target"], 2)
        timer = self.mixin._in_app_subtitle_switch["after"]
        self.mixin.root.timers[timer]()
        self.assertIsNone(self.mixin._in_app_subtitle_switch["target"])
        self.mixin._refresh_in_app_subtitle_tracks.assert_called_once()

    def test_subtitle_selection_rejection_restores_actual_track(self):
        player = MagicMock()
        player.video_set_spu.return_value = -1
        player.video_get_spu.return_value = 1
        self.mixin._in_app_player = player
        self.mixin._in_app_subtitle_track = _FakeTkVar("English")
        self.mixin._in_app_subtitle_tracks = {"Hindi": 1, "English": 2}
        self.mixin._in_app_player_status = _FakeTkVar("")
        self.mixin._in_app_cc_button = MagicMock()
        self.mixin._show_in_app_controls = MagicMock()
        self.mixin._refresh_in_app_subtitle_tracks = MagicMock()

        self.mixin._choose_in_app_subtitle_track(2, "English")

        self.assertIsNone(self.mixin._in_app_subtitle_switch["target"])
        self.assertIn("did not activate", self.mixin._in_app_player_status.get())
        self.mixin._refresh_in_app_subtitle_tracks.assert_called_once()

    def test_pending_subtitle_selection_survives_stale_track_refresh(self):
        player = MagicMock()
        player.video_get_spu_description.return_value = [(1, b"Hindi"), (2, b"English")]
        player.video_get_spu.return_value = 1
        self.mixin._in_app_player = player
        self.mixin._in_app_subtitle_track = _FakeTkVar("English")
        self.mixin._in_app_subtitle_tracks = {"Hindi": 1, "English": 2}
        self.mixin._in_app_subtitle_switch = {"target": 2, "label": "English", "after": None}
        self.mixin._in_app_cc_button = MagicMock()
        self.mixin._set_in_app_player_status = MagicMock()

        self.mixin._refresh_in_app_subtitle_tracks()

        self.assertEqual(self.mixin._in_app_subtitle_track.get(), "English")
        self.mixin._in_app_cc_button.configure.assert_called_with(foreground="#FF3333")


if __name__ == "__main__":
    unittest.main()


class VideoPreviewFallbackDoesNotFreezeTest(unittest.TestCase):
    """When VLC cannot play a file, the ffmpeg thumbnail fallback must not block the UI thread."""

    def setUp(self):
        from concurrent.futures import ThreadPoolExecutor
        self.mixin = MediaMixin()
        self.mixin.root = _FakeRoot()
        self.mixin.executor = ThreadPoolExecutor(max_workers=2)
        self.addCleanup(self.mixin.executor.shutdown, wait=False)
        self.mixin._t = lambda text: text
        self.mixin._prepare_bundled_vlc_runtime = MagicMock()
        self.mixin._preview_vlc_player = None
        self.mixin._preview_media_path = Path("preview.mp4")
        self.mixin.preview_video_surface = MagicMock()
        self.mixin.preview_video_surface.winfo_id.return_value = 42
        self.mixin.preview_video_placeholder = MagicMock()
        self.mixin.preview_image_label = MagicMock()
        self.mixin.preview_image_label.winfo_exists.return_value = True
        self.mixin._stop_video_preview = MagicMock()

    def test_the_method_returns_before_the_slow_thumbnail_extraction_finishes(self):
        import threading
        import time
        from types import SimpleNamespace

        release = threading.Event()
        calls = []

        def slow_extract(path):
            calls.append(path)
            release.wait(timeout=5)
            return None

        vlc_module = SimpleNamespace(Instance=MagicMock(return_value=None))     # forces "VLC could not initialize."
        with patch.dict("sys.modules", {"vlc": vlc_module}), \
                patch("app_media.extract_video_thumbnail", side_effect=slow_extract):
            started = time.monotonic()
            MediaMixin._toggle_video_preview(self.mixin)
            elapsed = time.monotonic() - started

        # The call itself must not have waited for the (5 s-capable) extraction to finish.
        self.assertLess(elapsed, 1.0)
        self.assertEqual(calls, [Path("preview.mp4")])
        # A background poll was scheduled rather than the result being handled inline.
        self.assertEqual(len(self.mixin.root.timers), 1)
        loading_call = self.mixin.preview_image_label.configure.call_args_list[-1]
        self.assertIn("Loading preview", loading_call.kwargs.get("text", ""))

        release.set()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and self.mixin.root.timers:
            for timer_id in list(self.mixin.root.timers):
                callback = self.mixin.root.timers.pop(timer_id)
                callback()
            time.sleep(0.02)

        final_call = self.mixin.preview_image_label.configure.call_args_list[-1]
        self.assertIn("Preview unavailable", final_call.kwargs.get("text", ""))


class Mp3ConversionProbeDoesNotFreezeTest(unittest.TestCase):
    """Checking a file's audio tracks (ffprobe) before converting it must not block the UI thread."""

    def setUp(self):
        from concurrent.futures import ThreadPoolExecutor
        self.mixin = MediaMixin()
        self.mixin.root = _FakeRoot()
        self.mixin.executor = ThreadPoolExecutor(max_workers=2)
        self.addCleanup(self.mixin.executor.shutdown, wait=False)
        self.mixin._t = lambda text: text
        self.mixin.progress_summary = _FakeTkVar("")

    def _pump(self, timeout=5):
        import time
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and self.mixin.root.timers:
            for timer_id in list(self.mixin.root.timers):
                self.mixin.root.timers.pop(timer_id)()
            time.sleep(0.02)

    def test_the_method_returns_before_the_slow_probe_finishes(self):
        import threading
        import time
        from pathlib import Path as RealPath

        release = threading.Event()

        def slow_probe(source, ffmpeg_directory):
            release.wait(timeout=5)
            return []

        with patch("app_media.filedialog.askopenfilename", return_value="video.mkv"), \
                patch("app_media._ffmpeg_directory", return_value=RealPath("/usr/bin")), \
                patch("app_media.probe_audio_streams", side_effect=slow_probe), \
                patch.object(self.mixin, "_convert_local_file_to_mp3_after_probe") as after_probe:
            started = time.monotonic()
            self.mixin.convert_local_file_to_mp3()
            elapsed = time.monotonic() - started

            self.assertLess(elapsed, 1.0)
            after_probe.assert_not_called()
            self.assertEqual(len(self.mixin.root.timers), 1)

            release.set()
            self._pump()
            after_probe.assert_called_once()
            self.assertEqual(after_probe.call_args.args[2], [])


class PreviewPlaybackGetsKeyboardFocusTest(unittest.TestCase):
    """B (audio track) and V (subtitles) only act on a widget inside the preview pane: playback
    must give that pane focus itself, instead of requiring the person to click the video first."""

    def setUp(self):
        self.mixin = MediaMixin()
        self.mixin.root = _FakeRoot()
        self.mixin._t = lambda text: text
        self.mixin._prepare_bundled_vlc_runtime = MagicMock()
        self.mixin._preview_media_path = Path("preview.mp4")
        self.mixin.preview_video_surface = MagicMock()
        self.mixin.preview_video_surface.winfo_id.return_value = 42
        self.mixin.preview_video_placeholder = MagicMock()
        self.mixin.preview_player_play_button = MagicMock()
        self.mixin.preview_player_volume = MagicMock(get=MagicMock(return_value=80))
        self.mixin._preview_playback_rate = _FakeTkVar("1.0x")
        self.mixin._schedule_video_preview_poll = MagicMock()
        self.mixin._preview_vlc_player = None

    def test_starting_playback_for_the_first_time_focuses_the_preview_so_b_and_v_work_right_away(self):
        from types import SimpleNamespace
        vlc_instance = MagicMock()
        vlc_player = vlc_instance.media_player_new.return_value
        vlc_player.play.return_value = 0
        vlc_module = SimpleNamespace(Instance=MagicMock(return_value=vlc_instance))

        with patch("app_media.sys.platform", "win32"), patch.dict("sys.modules", {"vlc": vlc_module}):
            MediaMixin._toggle_video_preview(self.mixin)

        self.mixin.preview_video_surface.focus_set.assert_called_once()

    def test_resuming_from_pause_also_refocuses_the_preview(self):
        player = _FakePlayer(active_track=1)
        player.is_playing = MagicMock(return_value=False)
        player.play = MagicMock(return_value=0)
        self.mixin._preview_vlc_player = player
        self.mixin.preview_video_status = _FakeTkVar("")
        self.mixin._preview_audio_switch = None

        MediaMixin._toggle_video_preview(self.mixin)

        self.mixin.preview_video_surface.focus_set.assert_called_once()

    def test_a_key_press_elsewhere_in_the_window_is_ignored_until_the_preview_has_focus(self):
        """Proves the mechanism this bug exploited: _handle_playback_arrow_key only reacts to a
        key event whose focused widget sits inside preview_container."""
        self.mixin.preview_container = MagicMock()
        self.mixin._preview_vlc_player = _FakePlayer(active_track=1)
        self.mixin._cycle_video_preview_audio_track = MagicMock()
        event = MagicMock()
        event.keysym = "b"
        event.widget.winfo_toplevel.return_value = self.mixin.root
        self.mixin.root_is_toplevel_sentinel = object()
        self.mixin.root = self.mixin.root            # unchanged; event.widget is NOT inside preview_container

        with patch.object(MediaMixin, "_widget_is_within", return_value=False):
            result = self.mixin._handle_playback_arrow_key(event)
        self.assertIsNone(result)
        self.mixin._cycle_video_preview_audio_track.assert_not_called()

        with patch.object(MediaMixin, "_widget_is_within", return_value=True):
            result = self.mixin._handle_playback_arrow_key(event)
        self.assertEqual(result, "break")
        self.mixin._cycle_video_preview_audio_track.assert_called_once()
