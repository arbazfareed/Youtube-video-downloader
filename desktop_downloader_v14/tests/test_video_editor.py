"""video_editor.py: trim, thumbnail-frame, merge and audio-removal helpers.

These mock ``subprocess.run`` so they exercise the file-handling (atomic temp-file writes,
argument building, error surfacing) without needing a real ffmpeg binary or a real video file.
"""
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import video_editor


def _ok(temp_out: Path, payload: bytes = b"ffmpeg-output") -> subprocess.CompletedProcess:
    temp_out.write_bytes(payload)
    return subprocess.CompletedProcess(args=["ffmpeg"], returncode=0, stdout="", stderr="")


def _fail(message: str = "boom") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=["ffmpeg"], returncode=1, stdout="", stderr=message)


class ProbeDurationTests(unittest.TestCase):
    def test_returns_seconds_from_ffprobe(self) -> None:
        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "clip.mp4"
            source.write_bytes(b"data")
            fake = subprocess.CompletedProcess(args=["ffprobe"], returncode=0, stdout="12.5\n", stderr="")
            with patch("subprocess.run", return_value=fake), patch("shutil.which", return_value="/usr/bin/ffprobe"):
                self.assertEqual(video_editor.probe_duration(source, Path("/usr/bin")), 12.5)

    def test_never_raises_when_ffprobe_is_missing(self) -> None:
        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "clip.mp4"
            source.write_bytes(b"data")
            with patch("shutil.which", return_value=None):
                self.assertIsNone(video_editor.probe_duration(source, Path("/no/such/dir")))

    def test_never_raises_when_ffprobe_fails(self) -> None:
        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "clip.mp4"
            source.write_bytes(b"data")
            with patch("subprocess.run", return_value=_fail()), patch("shutil.which", return_value="/usr/bin/ffprobe"):
                self.assertIsNone(video_editor.probe_duration(source, Path("/usr/bin")))


class TrimClipTests(unittest.TestCase):
    def test_trims_and_writes_destination_atomically(self) -> None:
        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "clip.mp4"
            source.write_bytes(b"data")
            destination = Path(temp_dir) / "trimmed.mp4"
            with patch("subprocess.run", side_effect=lambda cmd, **k: _ok(Path(cmd[-1]))), \
                    patch("shutil.which", return_value="/usr/bin/ffmpeg"):
                video_editor.trim_clip(source, destination, 1.0, 5.0, Path("/usr/bin"))
            self.assertTrue(destination.is_file())
            self.assertEqual(destination.read_bytes(), b"ffmpeg-output")
            # no leftover temp files beside the destination
            self.assertEqual(sorted(p.name for p in Path(temp_dir).iterdir()), ["clip.mp4", "trimmed.mp4"])

    def test_rejects_an_end_time_before_the_start(self) -> None:
        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "clip.mp4"
            source.write_bytes(b"data")
            with self.assertRaises(video_editor.VideoEditError):
                video_editor.trim_clip(source, Path(temp_dir) / "out.mp4", 5.0, 2.0, Path("/usr/bin"))

    def test_raises_with_ffmpeg_stderr_on_failure(self) -> None:
        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "clip.mp4"
            source.write_bytes(b"data")
            destination = Path(temp_dir) / "trimmed.mp4"
            with patch("subprocess.run", return_value=_fail("bad seek")), \
                    patch("shutil.which", return_value="/usr/bin/ffmpeg"):
                with self.assertRaises(video_editor.VideoEditError) as ctx:
                    video_editor.trim_clip(source, destination, 0.0, 5.0, Path("/usr/bin"))
            self.assertIn("bad seek", str(ctx.exception))
            self.assertFalse(destination.exists())

    def test_missing_ffmpeg_raises_a_clear_error(self) -> None:
        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "clip.mp4"
            source.write_bytes(b"data")
            with patch("shutil.which", return_value=None):
                with self.assertRaises(video_editor.VideoEditError):
                    video_editor.trim_clip(source, Path(temp_dir) / "out.mp4", 0.0, 5.0, Path("/no/such/dir"))


class ExtractFrameTests(unittest.TestCase):
    def test_saves_a_frame(self) -> None:
        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "clip.mp4"
            source.write_bytes(b"data")
            destination = Path(temp_dir) / "frame.png"
            with patch("subprocess.run", side_effect=lambda cmd, **k: _ok(Path(cmd[-1]), b"png-bytes")), \
                    patch("shutil.which", return_value="/usr/bin/ffmpeg"):
                video_editor.extract_frame(source, destination, 3.0, Path("/usr/bin"))
            self.assertEqual(destination.read_bytes(), b"png-bytes")

    def test_negative_timestamp_is_rejected(self) -> None:
        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "clip.mp4"
            source.write_bytes(b"data")
            with self.assertRaises(video_editor.VideoEditError):
                video_editor.extract_frame(source, Path(temp_dir) / "frame.png", -1.0, Path("/usr/bin"))


class RemoveAudioTests(unittest.TestCase):
    def test_strips_audio(self) -> None:
        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "clip.mp4"
            source.write_bytes(b"data")
            destination = Path(temp_dir) / "silent.mp4"
            captured = {}

            def fake_run(cmd, **kwargs):
                captured["cmd"] = cmd
                return _ok(Path(cmd[-1]))

            with patch("subprocess.run", side_effect=fake_run), patch("shutil.which", return_value="/usr/bin/ffmpeg"):
                video_editor.remove_audio(source, destination, Path("/usr/bin"))
            self.assertIn("-an", captured["cmd"])
            self.assertTrue(destination.is_file())


class ReplaceAudioTests(unittest.TestCase):
    def test_swaps_in_the_new_audio_and_caps_to_the_clip_length(self) -> None:
        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "clip.mp4"
            audio = Path(temp_dir) / "new.mp3"
            source.write_bytes(b"data")
            audio.write_bytes(b"audio-data")
            destination = Path(temp_dir) / "swapped.mp4"
            captured = {}

            def fake_run(cmd, **kwargs):
                captured["cmd"] = cmd
                if "-show_entries" in cmd:   # the probe_duration call
                    return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="9.0\n", stderr="")
                return _ok(Path(cmd[-1]), b"swapped-bytes")

            with patch("subprocess.run", side_effect=fake_run), patch("shutil.which", return_value="/usr/bin/ffmpeg"):
                video_editor.replace_audio(source, audio, destination, Path("/usr/bin"))
            self.assertEqual(destination.read_bytes(), b"swapped-bytes")
            self.assertIn("-t", captured["cmd"])
            self.assertIn("9.000", captured["cmd"])

    def test_still_works_when_the_clip_duration_cannot_be_probed(self) -> None:
        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "clip.mp4"
            audio = Path(temp_dir) / "new.mp3"
            source.write_bytes(b"data")
            audio.write_bytes(b"audio-data")
            destination = Path(temp_dir) / "swapped.mp4"

            def fake_run(cmd, **kwargs):
                if "-show_entries" in cmd:
                    return _fail("no duration")
                return _ok(Path(cmd[-1]), b"swapped-bytes")

            with patch("subprocess.run", side_effect=fake_run), patch("shutil.which", return_value="/usr/bin/ffmpeg"):
                video_editor.replace_audio(source, audio, destination, Path("/usr/bin"))
            self.assertEqual(destination.read_bytes(), b"swapped-bytes")

    def test_reports_a_missing_audio_file(self) -> None:
        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "clip.mp4"
            source.write_bytes(b"data")
            missing_audio = Path(temp_dir) / "missing.mp3"
            with patch("shutil.which", return_value="/usr/bin/ffmpeg"):
                with self.assertRaises(video_editor.VideoEditError) as ctx:
                    video_editor.replace_audio(source, missing_audio, Path(temp_dir) / "out.mp4", Path("/usr/bin"))
            self.assertIn("missing.mp3", str(ctx.exception))


class MergeClipsTests(unittest.TestCase):
    def test_merges_with_the_fast_concat_path_when_it_succeeds(self) -> None:
        with TemporaryDirectory() as temp_dir:
            clip_a = Path(temp_dir) / "a.mp4"
            clip_b = Path(temp_dir) / "b.mp4"
            clip_a.write_bytes(b"a")
            clip_b.write_bytes(b"b")
            destination = Path(temp_dir) / "merged.mp4"
            calls = []

            def fake_run(cmd, **kwargs):
                calls.append(cmd)
                return _ok(Path(cmd[-1]), b"merged-bytes")

            with patch("subprocess.run", side_effect=fake_run), patch("shutil.which", return_value="/usr/bin/ffmpeg"):
                video_editor.merge_clips([clip_a, clip_b], destination, Path("/usr/bin"))
            self.assertEqual(destination.read_bytes(), b"merged-bytes")
            self.assertEqual(len(calls), 1)            # only the fast path ran
            self.assertIn("concat", calls[0])
            # the scratch file list must not survive the merge
            leftovers = [p.name for p in Path(temp_dir).iterdir() if "merge-list" in p.name]
            self.assertEqual(leftovers, [])

    def test_falls_back_to_re_encoding_when_the_fast_path_fails(self) -> None:
        with TemporaryDirectory() as temp_dir:
            clip_a = Path(temp_dir) / "a.mp4"
            clip_b = Path(temp_dir) / "b.mp4"
            clip_a.write_bytes(b"a")
            clip_b.write_bytes(b"b")
            destination = Path(temp_dir) / "merged.mp4"
            calls = []

            def fake_run(cmd, **kwargs):
                calls.append(cmd)
                if "-filter_complex" in cmd:
                    return _ok(Path(cmd[-1]), b"reencoded-bytes")
                return _fail("streams did not match")

            with patch("subprocess.run", side_effect=fake_run), patch("shutil.which", return_value="/usr/bin/ffmpeg"):
                video_editor.merge_clips([clip_a, clip_b], destination, Path("/usr/bin"))
            self.assertEqual(destination.read_bytes(), b"reencoded-bytes")
            self.assertEqual(len(calls), 2)             # fast path tried, then the fallback

    def test_needs_at_least_two_clips(self) -> None:
        with TemporaryDirectory() as temp_dir:
            clip_a = Path(temp_dir) / "a.mp4"
            clip_a.write_bytes(b"a")
            with self.assertRaises(video_editor.VideoEditError):
                video_editor.merge_clips([clip_a], Path(temp_dir) / "out.mp4", Path("/usr/bin"))

    def test_reports_a_missing_clip_by_name(self) -> None:
        with TemporaryDirectory() as temp_dir:
            clip_a = Path(temp_dir) / "a.mp4"
            clip_a.write_bytes(b"a")
            missing = Path(temp_dir) / "missing.mp4"
            with patch("shutil.which", return_value="/usr/bin/ffmpeg"):
                with self.assertRaises(video_editor.VideoEditError) as ctx:
                    video_editor.merge_clips([clip_a, missing], Path(temp_dir) / "out.mp4", Path("/usr/bin"))
            self.assertIn("missing.mp4", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
