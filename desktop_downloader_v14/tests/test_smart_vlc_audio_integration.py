"""Real libVLC integration tests for Smart VLC audio-track menu selection.

These tests generate a local four-language media file, play it through libVLC,
and invoke the real Tk audio menu entries. They assert libVLC's active stream
ID changes while playback continues; checking only the menu StringVar is not
sufficient.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path

from app_media import MediaMixin


class SmartVlcAudioMenuIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The real-engine integration workflow runs on Linux under Xvfb.
        # Windows regression/build jobs do not install the VLC DLL and must
        # skip this integration-only test before importing the python-vlc shim.
        if os.name == "nt":
            raise unittest.SkipTest("real libVLC integration runs in the dedicated Linux workflow")
        if not os.environ.get("DISPLAY"):
            raise unittest.SkipTest("a Tk display is required for the real VLC integration test")
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise unittest.SkipTest("ffmpeg is installed only in the dedicated VLC integration job")

        import vlc

        cls.vlc = vlc
        cls._temporary_directory = tempfile.TemporaryDirectory(prefix="smart-vlc-audio-")
        cls.media_path = Path(cls._temporary_directory.name) / "four-language-audio.mka"
        frequencies = (440, 550, 660, 770)
        languages = ("eng", "hin", "urd", "spa")
        titles = ("English", "Hindi", "Urdu", "Spanish")
        command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
        for frequency in frequencies:
            command.extend([
                "-f", "lavfi", "-i",
                f"sine=frequency={frequency}:sample_rate=48000:duration=30",
            ])
        for index in range(4):
            command.extend(["-map", f"{index}:a:0"])
        command.extend(["-c:a", "pcm_s16le"])
        for index, (language, title) in enumerate(zip(languages, titles)):
            command.extend([
                f"-metadata:s:a:{index}", f"language={language}",
                f"-metadata:s:a:{index}", f"title={title}",
            ])
        command.append(str(cls.media_path))
        subprocess.run(command, check=True, capture_output=True, text=True)

    @classmethod
    def tearDownClass(cls):
        cls._temporary_directory.cleanup()

    def setUp(self):
        self.instance = self.vlc.Instance(
            "--aout=dummy",
            "--no-video",
            "--no-video-title-show",
            "--quiet",
            "--ignore-config",
        )
        if self.instance is None:
            self.fail("libVLC could not be initialized")
        self.player = self.instance.media_player_new()
        media = self.instance.media_new(str(self.media_path))
        self.player.set_media(media)
        media.release()

        self.root = tk.Tk()
        self.root.title("Smart VLC audio integration test")
        self.root.geometry("320x100+0+0")
        self.button = tk.Button(self.root, text="Audio")
        self.button.pack()
        self.root.update()

        self.mixin = MediaMixin()
        self.mixin.root = self.root
        self.mixin._in_app_player_window = self.root
        self.mixin._in_app_player = self.player
        self.mixin._in_app_audio_track = tk.StringVar(self.root, value="")
        self.mixin._in_app_audio_button = None
        self.mixin._in_app_player_status = tk.StringVar(self.root, value="")
        self.mixin._t = lambda value: value

        self.assertEqual(self.player.play(), 0, "libVLC refused to start the generated media")
        self._wait_until(
            lambda: self.player.is_playing(),
            "libVLC did not enter the playing state",
        )
        self.root.update()
        self.mixin._refresh_in_app_audio_tracks(force=True)
        self.track_ids = self._find_track_ids()

    def tearDown(self):
        try:
            if getattr(self, "mixin", None) is not None:
                self.mixin._cleanup_in_app_settings_menu()
        finally:
            if getattr(self, "player", None) is not None:
                self.player.stop()
                self.player.release()
            if getattr(self, "instance", None) is not None:
                self.instance.release()
            if getattr(self, "root", None) is not None:
                self.root.destroy()

    def _wait_until(self, predicate, failure_message, timeout=8.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.root.update()
            if predicate():
                return
            time.sleep(0.025)
        self.fail(failure_message)

    def _find_track_ids(self):
        descriptions = self.player.audio_get_track_description() or []
        labels = {}
        for track_id, description in descriptions:
            if isinstance(description, bytes):
                label = description.decode("utf-8", errors="replace")
            else:
                label = str(description)
            labels[label.casefold()] = int(track_id)

        resolved = {}
        for language in ("English", "Hindi", "Urdu", "Spanish"):
            matches = [
                track_id for label, track_id in labels.items()
                if language.casefold() in label
            ]
            self.assertEqual(
                len(matches), 1,
                f"Expected exactly one {language} track in libVLC descriptions; "
                f"received {descriptions!r}",
            )
            resolved[language] = matches[0]
        self.assertEqual(len(resolved), 4)
        return resolved

    def _set_initial_track(self, language):
        target_id = self.track_ids[language]
        self.assertNotEqual(
            self.player.audio_set_track(target_id), -1,
            f"libVLC rejected initial {language} track",
        )
        self._wait_until(
            lambda: self.player.audio_get_track() == target_id,
            f"libVLC did not activate initial {language} track",
        )

    def _click_audio_menu_entry(self, language):
        self.mixin._show_in_app_audio_menu(self.button)
        self.root.update()
        menu = self.mixin._in_app_settings_menu
        self.assertIsNotNone(menu, "Smart VLC did not keep the audio menu open")

        end_index = menu.index("end")
        matching_indices = [
            index for index in range(end_index + 1)
            if language.casefold() in menu.entrycget(index, "label").casefold()
        ]
        self.assertEqual(
            len(matching_indices), 1,
            f"Smart VLC audio menu did not contain one {language} entry",
        )

        selected_label = menu.entrycget(matching_indices[0], "label")
        target_id = self.track_ids[language]
        previous_time = self.player.get_time()
        # Tk Menu.invoke executes the same command installed for a real menu click.
        menu.invoke(matching_indices[0])
        try:
            menu.unpost()
        except tk.TclError:
            pass

        self._wait_until(
            lambda: self.player.audio_get_track() == target_id,
            f"Clicking {language} did not change libVLC's active audio stream ID "
            f"to {target_id}; current ID is {self.player.audio_get_track()}",
        )
        self._wait_until(
            lambda: self.player.is_playing() and self.player.get_time() > previous_time,
            f"Playback did not continue after switching to {language}",
        )
        self._wait_until(
            lambda: not isinstance(getattr(self.mixin, "_in_app_audio_switch", None), dict)
            or self.mixin._in_app_audio_switch.get("target") is None,
            f"Smart VLC did not confirm the {language} track switch after libVLC activated it",
        )
        self.assertEqual(
            self.mixin._in_app_audio_track.get(), selected_label,
            "The displayed track selection did not synchronize with the active VLC track",
        )

    def test_english_to_hindi_and_urdu_switches_real_libvlc_stream(self):
        self._set_initial_track("English")
        self.assertEqual(self.player.audio_get_track(), self.track_ids["English"])
        self._click_audio_menu_entry("Hindi")
        self._click_audio_menu_entry("Urdu")

    def test_spanish_to_english_switches_real_libvlc_stream(self):
        self._set_initial_track("Spanish")
        self.assertEqual(self.player.audio_get_track(), self.track_ids["Spanish"])
        self._click_audio_menu_entry("English")


if __name__ == "__main__":
    unittest.main()
