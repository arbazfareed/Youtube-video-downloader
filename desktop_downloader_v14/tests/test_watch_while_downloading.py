"""Watching a video while it is still downloading (the player side is mocked)."""
import http.server
import os
import struct
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import download_engine
import growing_media


def box(kind, payload):
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


FTYP = box(b"ftyp", b"isom" + bytes(12))
MOOV = box(b"moov", bytes(400))
MDAT = box(b"mdat", bytes(range(256)) * 600)


class EngineInOrderTests(unittest.TestCase):
    PAYLOAD = FTYP + MOOV + MDAT * 30      # > 4 MB would be parallel in "fast" mode

    @classmethod
    def setUpClass(cls):
        data = cls.PAYLOAD * 6

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_HEAD(self):
                self.go(False)

            def do_GET(self):
                self.go(True)

            def go(self, body):
                start, end, partial = 0, len(data) - 1, False
                rng = self.headers.get("Range", "")
                if rng.startswith("bytes="):
                    first, _, last = rng[6:].partition("-")
                    start = int(first)
                    end = int(last) if last else end
                    partial = True
                chunk = data[start:end + 1]
                self.send_response(206 if partial else 200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("ETag", '"x"')
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(chunk)))
                if partial:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
                self.end_headers()
                if body:
                    try:
                        self.wfile.write(chunk)
                    except OSError:
                        pass

        cls.data = data
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}/clip.mp4"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def run_download(self, speed, seen):
        folder = Path(tempfile.mkdtemp())

        def report(status, percent, details):
            seen.update(p.name for p in folder.rglob("*") if p.is_file())

        result = download_engine.download_url(
            self.url, folder, "direct file", "video", "best", "single video",
            threading.Event(), report, speed)
        return folder, Path(result)

    def test_in_order_mode_uses_one_connection_and_a_single_growing_file(self):
        self.assertEqual(download_engine.FRAGMENT_WORKERS["in order"], 1)
        seen = set()
        folder, result = self.run_download("in order", seen)
        self.assertEqual(result.read_bytes(), self.data)
        self.assertFalse([n for n in seen if "segment" in n], seen)
        self.assertTrue(any(n.endswith(".part") for n in seen), seen)
        self.assertEqual(sorted(p.name for p in folder.rglob("*") if p.is_file()), ["clip.mp4"])

    def test_fast_mode_still_uses_parallel_pieces(self):
        seen = set()
        folder, result = self.run_download("fast", seen)
        self.assertEqual(result.read_bytes(), self.data)
        self.assertTrue([n for n in seen if "segment" in n], seen)


def _tk():
    try:
        import tkinter as tk
        if not hasattr(tk.Label, "configure"):
            raise unittest.SkipTest("tkinter is stubbed")
        root = tk.Tk()
        root.withdraw()
        return tk, root
    except Exception as error:
        raise unittest.SkipTest(f"Tk display unavailable: {error}")


class AppWatchTests(unittest.TestCase):
    def setUp(self):
        tk, root = _tk()
        root.destroy()
        os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp()
        import app as appmod
        self.tk = tk
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self._close)
        self.app = appmod.DownloaderApp(self.root)
        self.folder = Path(tempfile.mkdtemp())
        self.part = self.folder / "clip.mp4.part"
        self.app.jobs.insert("", 0, iid="1", values=("Downloading", "10%", "x", str(self.folder), "u"))
        self.app._download_paths["1"] = self.folder
        self.shown = []
        self.app._show_video_preview = self.shown.append

    def _close(self):
        try:
            self.app._stop_watch_server()
            self.app._stop_in_app_watch_server()
            for after_id in self.root.tk.call("after", "info"):
                self.root.tk.call("after", "cancel", after_id)
            self.root.destroy()
        except self.tk.TclError:
            pass

    def status(self):
        return self.app.preview_video_status.get()

    def test_finds_the_file_a_running_download_is_writing(self):
        self.assertIsNone(self.app._growing_file_for_job("1"))
        self.part.write_bytes(FTYP)
        self.assertEqual(self.app._growing_file_for_job("1"), self.part)

    def test_plays_as_soon_as_the_index_has_arrived(self):
        self.part.write_bytes(FTYP + MOOV + MDAT[:1000])
        self.app._watch_growing(self.part)
        self.assertEqual(self.shown, [self.part])
        self.assertIn("Watching while it downloads", self.status())

    def test_waits_and_retries_until_the_start_has_arrived(self):
        self.part.write_bytes(FTYP)
        self.app._watch_growing(self.part)
        self.assertEqual(self.shown, [])
        self.assertIn("Buffering", self.status())
        self.assertIsNotNone(self.app._watch_retry_after)
        self.part.write_bytes(FTYP + MOOV + MDAT[:500])
        self.app._watch_growing(self.part)          # what the retry timer does
        self.assertEqual(self.shown, [self.part])

    def test_video_with_its_index_at_the_end_explains_why_it_cannot_play_yet(self):
        self.part.write_bytes(FTYP + MDAT)
        self.app._watch_growing(self.part)
        self.assertEqual(self.shown, [])
        self.assertIn("index at the end", self.status())

    def test_vlc_gets_a_local_stream_for_part_files_and_the_path_for_finished_ones(self):
        self.part.write_bytes(FTYP + MOOV + MDAT)
        url = self.app._preview_media_target(self.part)
        self.assertTrue(url.startswith("http://127.0.0.1:"), url)
        self.assertIsNotNone(self.app._watch_server)
        done = self.folder / "done.mp4"
        done.write_bytes(MDAT)
        self.assertEqual(self.app._preview_media_target(done), str(done))
        self.assertIsNone(self.app._watch_server)

    def test_finishing_the_download_does_not_cut_off_the_video(self):
        self.part.write_bytes(FTYP + MOOV + MDAT)
        self.app._preview_media_target(self.part)               # a watch is running
        self.app._preview_media_path = self.part
        self.app._local_media_path = self.part
        self.part.rename(self.folder / "clip.mp4")             # the downloader finished
        self.app._refresh_preview_video_choices()
        self.assertEqual(self.app._preview_media_path, self.folder / "clip.mp4")

    def test_multi_piece_download_says_how_to_make_it_watchable(self):
        (self.folder / "clip.mp4.part.segment-00").write_bytes(b"x")
        self.app.jobs.selection_set("1")
        self.app._refresh_preview_video_choices()
        self.assertIn("In order", self.status())

    # ---- Smart Player window ------------------------------------------------
    def test_smart_player_picks_the_growing_file_when_the_output_is_only_a_folder(self):
        self.part.write_bytes(FTYP + MOOV + MDAT[:2000])
        self.app.jobs.selection_set("1")
        self.app._selected_output_path = lambda: self.folder      # what a running download reports
        self.app._integrity_guard = lambda job: True
        with mock.patch("app_media.messagebox.showinfo") as shown:
            self.assertEqual(self.app._selected_media_path(), self.part)
        shown.assert_not_called()

    def test_smart_player_explains_when_the_start_has_not_arrived(self):
        self.part.write_bytes(FTYP)
        self.app.jobs.selection_set("1")
        self.app._selected_output_path = lambda: self.folder
        self.app._integrity_guard = lambda job: True
        with mock.patch("app_media.messagebox.showinfo") as shown:
            self.assertIsNone(self.app._selected_media_path())
        self.assertIn("Try again", shown.call_args[0][1])

    def test_smart_player_gets_a_stream_for_part_files_and_remembers_no_position(self):
        instance = mock.MagicMock()
        self.part.write_bytes(FTYP + MOOV + MDAT)
        self.app._in_app_media_for(instance, self.part)
        self.assertTrue(instance.media_new.call_args[0][0].startswith("http://127.0.0.1:"))
        self.assertIsNotNone(self.app._in_app_watch_server)
        done = self.folder / "done.mp4"
        done.write_bytes(MDAT)
        self.app._in_app_media_for(instance, done)
        self.assertEqual(instance.media_new.call_args[0][0], str(done))
        self.assertIsNone(self.app._in_app_watch_server)
        self.app._in_app_media_path = self.part
        self.app._resume_store = mock.Mock(side_effect=AssertionError("must not remember a .part position"))
        self.app._resume_save_now()      # must return quietly for a file that is still downloading


class VideoPlusAudioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.part = self.folder / "clip.f137.mp4.part"
        self.part.write_bytes(FTYP + MOOV + MDAT)

    def test_audio_is_fetched_before_video_in_order_mode(self):
        flip = download_engine._audio_first
        self.assertEqual(flip("bestvideo+bestaudio/best"), "bestaudio+bestvideo/best")
        self.assertEqual(
            flip("bestvideo[ext=mp4][height<=1080]+bestaudio[ext=m4a]/best[ext=mp4]"),
            "bestaudio[ext=m4a]+bestvideo[ext=mp4][height<=1080]/best[ext=mp4]",
        )
        self.assertEqual(
            flip("(bestvideo[height<=720]/bestvideo[width<=720])+bestaudio/(best[height<=720]/best)"),
            "bestaudio+(bestvideo[height<=720]/bestvideo[width<=720])/(best[height<=720]/best)",
        )
        self.assertEqual(flip("best[height<=720]"), "best[height<=720]")   # single file: untouched

    def test_finds_the_finished_audio_next_to_a_video_only_part(self):
        self.assertIsNone(growing_media.companion_audio(self.part))
        (self.folder / "clip.f140.m4a.part").write_bytes(b"x" * 10)     # still downloading: not usable
        self.assertIsNone(growing_media.companion_audio(self.part))
        audio = self.folder / "clip.f140.m4a"
        audio.write_bytes(b"x" * 100)
        (self.folder / "other.f140.m4a").write_bytes(b"x" * 500)        # a different video's audio
        self.assertEqual(growing_media.companion_audio(self.part), audio)
        plain = self.folder / "plain.mp4.part"
        self.assertIsNone(growing_media.companion_audio(plain))

    def test_audio_is_attached_to_the_player(self):
        (self.folder / "clip.f140.m4a").write_bytes(b"x" * 100)
        import app_media
        options = app_media.MediaMixin._watch_media_options(self.part)
        self.assertIn(":network-caching=1500", options)
        self.assertTrue(any(o.startswith(":input-slave=file://") for o in options))
        self.assertEqual(app_media.MediaMixin._watch_media_options(self.folder / "done.mp4"), [])

    def test_handoff_waits_for_the_merge_then_switches(self):
        active = [True]
        state = lambda ended=False: growing_media.handoff_state(self.part, lambda: active[0], ended)
        self.assertEqual(state(), ("none", None))                      # still downloading
        self.part.rename(self.folder / "clip.f137.mp4")                # download done, merging
        self.assertEqual(state(), ("none", None))
        self.assertEqual(state(True), ("wait", None))                  # player hit the end: wait
        (self.folder / "clip.f137.mp4").unlink()                       # yt-dlp removes the pieces
        self.assertEqual(state(), ("wait", None))
        merged = self.folder / "clip.mp4"
        merged.write_bytes(MDAT)
        self.assertEqual(state(), ("go", merged))
        active[0] = False
        self.assertEqual(state(), ("go", merged))
        self.assertEqual(growing_media.handoff_state(self.folder / "x.mp4.part", lambda: True), ("none", None))

    def test_player_switches_to_the_merged_file_at_the_same_position(self):
        import app_media
        merged = self.folder / "clip.mp4"
        merged.write_bytes(MDAT)
        self.part.unlink()
        app = mock.MagicMock()
        app._seek_after_handoff = lambda *a: None
        app._finish_handoff = mock.Mock()
        player, instance = mock.MagicMock(), mock.MagicMock()
        player.get_time.return_value = 12345
        server = mock.Mock(part=self.part, active=lambda: True)
        used = app_media.MediaMixin._handoff_watch(app, player, instance, server, False)
        self.assertTrue(used)
        instance.media_new.assert_called_with(str(merged))
        player.play.assert_called()
        app._finish_handoff.assert_called_with(merged, server)


if __name__ == "__main__":
    unittest.main()
