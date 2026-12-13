"""Regression tests for advanced transforms and resilient batch editing."""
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


def _ok(command, **kwargs):
    Path(command[-1]).write_bytes(b"edited-video")
    return subprocess.CompletedProcess(command, 0, "", "")


class VideoTransformTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source.mp4"
        self.source.write_bytes(b"source")
        self.destination = self.root / "output.mp4"

    def _run(self, function, *args, **kwargs):
        captured = []
        def fake(command, **run_kwargs):
            captured.append(command)
            return _ok(command, **run_kwargs)
        with patch("video_editor._require_tool", return_value=Path("/fake/ffmpeg")), \
             patch("video_editor.subprocess.run", side_effect=fake):
            function(*args, **kwargs)
        self.assertTrue(self.destination.is_file())
        return captured[0]

    def test_crop_uses_center_when_coordinates_are_omitted(self):
        command = self._run(video_editor.crop_video, self.source, self.destination, 640, 360)
        self.assertIn("crop=640:360:(in_w-out_w)/2:(in_h-out_h)/2", command)

    def test_crop_rejects_non_positive_dimensions(self):
        with self.assertRaises(video_editor.VideoEditError):
            video_editor.crop_video(self.source, self.destination, 0, 360)

    def test_rotate_uses_clockwise_transpose_filter(self):
        command = self._run(video_editor.rotate_video, self.source, self.destination, 90)
        self.assertEqual(command[command.index("-vf") + 1], "transpose=1")

    def test_rotate_rejects_unsupported_angle(self):
        with self.assertRaises(video_editor.VideoEditError):
            video_editor.rotate_video(self.source, self.destination, 45)

    def test_resize_contain_preserves_aspect_and_pads_to_requested_canvas(self):
        command = self._run(video_editor.resize_video, self.source, self.destination, 1280, 720, "contain")
        filter_value = command[command.index("-vf") + 1]
        self.assertIn("force_original_aspect_ratio=decrease", filter_value)
        self.assertIn("pad=1280:720", filter_value)

    def test_resize_rejects_odd_dimensions(self):
        with self.assertRaises(video_editor.VideoEditError):
            video_editor.resize_video(self.source, self.destination, 1279, 720)

    def test_speed_adjusts_video_and_audio_together(self):
        command = self._run(video_editor.change_speed, self.source, self.destination, 4.0)
        self.assertIn("setpts=PTS/4.00000000", command)
        audio_filter = command[command.index("-af") + 1]
        self.assertEqual(audio_filter, "atempo=2.000000,atempo=2.000000")

    def test_speed_rejects_values_outside_supported_range(self):
        with self.assertRaises(video_editor.VideoEditError):
            video_editor.change_speed(self.source, self.destination, 8.0)

    def test_subtitles_are_added_as_selectable_track_for_mp4(self):
        subtitle = self.root / "captions.srt"
        subtitle.write_text("1\\n00:00:00,000 --> 00:00:01,000\\nHello\\n", encoding="utf-8")
        command = self._run(video_editor.insert_subtitles, self.source, subtitle, self.destination)
        self.assertIn("1:0", command)
        self.assertIn("mov_text", command)

    def test_subtitles_reject_unsupported_file_type(self):
        subtitle = self.root / "captions.txt"
        subtitle.write_text("hello", encoding="utf-8")
        with self.assertRaises(video_editor.VideoEditError):
            video_editor.insert_subtitles(self.source, subtitle, self.destination)

    def test_transform_never_overwrites_original(self):
        with self.assertRaises(video_editor.VideoEditError):
            video_editor.rotate_video(self.source, self.source, 90)
        self.assertEqual(self.source.read_bytes(), b"source")


class BatchEditTests(unittest.TestCase):
    def test_batch_continues_after_one_failure_and_reports_both_results(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first, second = root / "one.mp4", root / "two.mp4"
            first.write_bytes(b"one")
            second.write_bytes(b"two")
            output = root / "out"
            calls = []
            def fake_crop(source, destination, **kwargs):
                calls.append(Path(source).name)
                if Path(source) == second:
                    raise video_editor.VideoEditError("bad input")
                Path(destination).write_bytes(b"done")
            with patch.object(video_editor, "crop_video", side_effect=fake_crop):
                result = video_editor.batch_edit([first, second], output, "crop", {"width": 100, "height": 100})
            self.assertEqual(calls, ["one.mp4", "two.mp4"])
            self.assertEqual([p.name for p in result.completed], ["one-crop.mp4"])
            self.assertIn(second, result.failed)
            self.assertIn("bad input", result.failed[second])

    def test_batch_does_not_overwrite_existing_outputs(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "clip.mp4"
            source.write_bytes(b"source")
            output = root / "out"
            output.mkdir()
            existing = output / "clip-rotate.mp4"
            existing.write_bytes(b"keep")
            with patch.object(video_editor, "rotate_video") as rotate:
                result = video_editor.batch_edit([source], output, "rotate", {"degrees": 90})
            rotate.assert_not_called()
            self.assertFalse(result.completed)
            self.assertEqual(existing.read_bytes(), b"keep")
            self.assertIn(source, result.failed)

    def test_batch_rejects_unknown_operation(self):
        with TemporaryDirectory() as temp_dir:
            with self.assertRaises(video_editor.VideoEditError):
                video_editor.batch_edit([], Path(temp_dir), "unknown", {})


if __name__ == "__main__":
    unittest.main()
