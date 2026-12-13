"""Simple ffmpeg-backed video editing: trim a clip, grab a thumbnail frame, join several clips
together, or remove a clip's audio track.

Every function here shells out to ``ffmpeg``/``ffprobe`` and can take a few seconds (or longer, for
a merge of large files). None of them are safe to call directly from a button press on the Tk main
thread — callers must run them on ``self.executor`` and poll with ``self.root.after``, the same
pattern every other slow action in this app uses, so a long edit never freezes the window.

Nothing here uploads or shares anything; every operation reads and writes files only on this
computer.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from download_engine import _ffmpeg_directory


class VideoEditError(Exception):
    """Raised when ffmpeg could not perform the requested edit."""


@dataclass
class ClipInfo:
    path: Path
    duration_seconds: float | None     # None if ffprobe could not tell us


def _resolve_tool(name: str, ffmpeg_directory: Path | None) -> Path | None:
    """Find ``ffmpeg``/``ffprobe`` the same way the rest of the app does: the bundled copy first,
    then whatever is on PATH."""
    if ffmpeg_directory is None:
        ffmpeg_directory = _ffmpeg_directory()
    if ffmpeg_directory:
        candidate = ffmpeg_directory / (f"{name}.exe" if os.name == "nt" else name)
        if candidate.is_file():
            return candidate
    which = shutil.which(name)
    return Path(which) if which else None


def _require_tool(name: str, ffmpeg_directory: Path | None) -> Path:
    tool = _resolve_tool(name, ffmpeg_directory)
    if not tool:
        raise VideoEditError(
            f"Could not find {name}. Smart Downloader needs ffmpeg for video editing; "
            "reinstalling it (or installing ffmpeg separately) should fix this.")
    return tool


def probe_duration(source: Path, ffmpeg_directory: Path | None = None) -> float | None:
    """The clip's length in seconds, or ``None`` if ffprobe could not tell us (never raises)."""
    ffprobe = _resolve_tool("ffprobe", ffmpeg_directory)
    source = Path(source)
    if not ffprobe or not source.is_file():
        return None
    try:
        result = subprocess.run(
            [
                str(ffprobe), "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(source),
            ],
            capture_output=True, text=True, check=False, timeout=10,
        )
        if result.returncode != 0:
            return None
        return float(result.stdout.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _atomic_write(destination: Path, suffix: str, build: "Callable[[Path], subprocess.CompletedProcess]") -> None:
    """Run ``build`` against a private temporary file inside ``destination``'s own folder, then
    publish it with ``os.replace`` only once ffmpeg has actually produced usable output. ``build``
    must return the ``CompletedProcess`` for the ffmpeg call it ran against the temporary path."""
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=f".{destination.stem}.", suffix=suffix, dir=destination.parent, delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
        temporary_path.unlink()
        result = build(temporary_path)
        if result.returncode != 0 or not temporary_path.is_file() or temporary_path.stat().st_size == 0:
            error = (result.stderr or "").strip() or f"FFmpeg exited with status {result.returncode}."
            raise VideoEditError(error)
        os.replace(temporary_path, destination)
        temporary_path = None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def trim_clip(
    source: Path,
    destination: Path,
    start_seconds: float,
    end_seconds: float | None,
    ffmpeg_directory: Path | None = None,
) -> None:
    """Save the part of ``source`` between ``start_seconds`` and ``end_seconds`` (or the end of the
    clip, if ``end_seconds`` is ``None``) to ``destination``. Re-encodes, so the cut lands exactly
    on the times asked for rather than the nearest keyframe."""
    source = Path(source)
    destination = Path(destination)
    ffmpeg = _require_tool("ffmpeg", ffmpeg_directory)
    if not source.is_file():
        raise VideoEditError(f"Could not find {source}.")
    if start_seconds < 0 or (end_seconds is not None and end_seconds <= start_seconds):
        raise VideoEditError("The end of the clip must come after the start.")

    def build(temporary_path: Path) -> subprocess.CompletedProcess:
        cmd = [
            str(ffmpeg), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
            "-ss", f"{start_seconds:.3f}", "-i", str(source),
        ]
        if end_seconds is not None:
            cmd.extend(["-t", f"{end_seconds - start_seconds:.3f}"])
        cmd.extend(["-c:v", "libx264", "-c:a", "aac", str(temporary_path)])
        return subprocess.run(cmd, capture_output=True, text=True, check=False)

    _atomic_write(destination, destination.suffix or ".mp4", build)


def extract_frame(
    source: Path,
    destination: Path,
    timestamp_seconds: float,
    ffmpeg_directory: Path | None = None,
) -> None:
    """Save the video frame at ``timestamp_seconds`` to ``destination`` as an image (the picture a
    person chooses for the clip's thumbnail)."""
    source = Path(source)
    destination = Path(destination)
    ffmpeg = _require_tool("ffmpeg", ffmpeg_directory)
    if not source.is_file():
        raise VideoEditError(f"Could not find {source}.")
    if timestamp_seconds < 0:
        raise VideoEditError("The timestamp must not be negative.")

    def build(temporary_path: Path) -> subprocess.CompletedProcess:
        cmd = [
            str(ffmpeg), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
            "-ss", f"{timestamp_seconds:.3f}", "-i", str(source),
            "-vframes", "1", str(temporary_path),
        ]
        return subprocess.run(cmd, capture_output=True, text=True, check=False)

    _atomic_write(destination, destination.suffix or ".png", build)


def remove_audio(source: Path, destination: Path, ffmpeg_directory: Path | None = None) -> None:
    """Save a copy of ``source`` with its audio track stripped out (video re-used as-is, so this
    is fast and lossless)."""
    source = Path(source)
    destination = Path(destination)
    ffmpeg = _require_tool("ffmpeg", ffmpeg_directory)
    if not source.is_file():
        raise VideoEditError(f"Could not find {source}.")

    def build(temporary_path: Path) -> subprocess.CompletedProcess:
        cmd = [
            str(ffmpeg), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
            "-i", str(source), "-c:v", "copy", "-an", str(temporary_path),
        ]
        return subprocess.run(cmd, capture_output=True, text=True, check=False)

    _atomic_write(destination, destination.suffix or ".mp4", build)


def replace_audio(
    source: Path,
    audio_source: Path,
    destination: Path,
    ffmpeg_directory: Path | None = None,
) -> None:
    """Save a copy of ``source`` with its audio swapped out for ``audio_source``'s audio (the
    video stream is re-used as-is; the new audio is re-encoded to AAC so it plays back reliably
    whatever format it started in). The result is always exactly as long as the original clip: if
    the new audio is shorter, the clip keeps playing silently after the audio ends; if it's
    longer, the extra audio is cut off at the clip's end."""
    source = Path(source)
    audio_source = Path(audio_source)
    destination = Path(destination)
    ffmpeg = _require_tool("ffmpeg", ffmpeg_directory)
    if not source.is_file():
        raise VideoEditError(f"Could not find {source}.")
    if not audio_source.is_file():
        raise VideoEditError(f"Could not find {audio_source}.")

    video_duration = probe_duration(source, ffmpeg_directory)

    def build(temporary_path: Path) -> subprocess.CompletedProcess:
        cmd = [
            str(ffmpeg), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
            "-i", str(source), "-i", str(audio_source),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "aac",
        ]
        if video_duration is not None:
            cmd.extend(["-t", f"{video_duration:.3f}"])
        cmd.append(str(temporary_path))
        return subprocess.run(cmd, capture_output=True, text=True, check=False)

    _atomic_write(destination, destination.suffix or ".mp4", build)


def merge_clips(sources: list[Path], destination: Path, ffmpeg_directory: Path | None = None) -> None:
    """Join several clips, in the given order, into one file at ``destination``.

    Tries ffmpeg's fast "concat demuxer" first (just copies the streams, no quality loss); if the
    clips don't match closely enough for that, falls back to re-encoding them together instead of
    failing outright.
    """
    sources = [Path(path) for path in sources]
    destination = Path(destination)
    ffmpeg = _require_tool("ffmpeg", ffmpeg_directory)
    if len(sources) < 2:
        raise VideoEditError("Add at least two clips to merge.")
    missing = [str(path) for path in sources if not path.is_file()]
    if missing:
        raise VideoEditError("Could not find: " + ", ".join(missing))

    list_file: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", prefix=".merge-list-", suffix=".txt", dir=destination.parent,
            delete=False, encoding="utf-8",
        ) as handle:
            list_file = Path(handle.name)
            for path in sources:
                escaped = str(path.resolve()).replace("'", "'\\''")
                handle.write(f"file '{escaped}'\n")

        def build_fast(temporary_path: Path) -> subprocess.CompletedProcess:
            cmd = [
                str(ffmpeg), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                "-f", "concat", "-safe", "0", "-i", str(list_file),
                "-c", "copy", str(temporary_path),
            ]
            return subprocess.run(cmd, capture_output=True, text=True, check=False)

        try:
            _atomic_write(destination, destination.suffix or ".mp4", build_fast)
            return
        except VideoEditError:
            pass    # Streams didn't match closely enough for a copy; re-encode instead below.

        def build_reencoded(temporary_path: Path) -> subprocess.CompletedProcess:
            cmd = [str(ffmpeg), "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
            for path in sources:
                cmd.extend(["-i", str(path)])
            filter_parts = "".join(f"[{i}:v:0][{i}:a:0]" for i in range(len(sources)))
            filter_complex = f"{filter_parts}concat=n={len(sources)}:v=1:a=1[outv][outa]"
            cmd.extend([
                "-filter_complex", filter_complex,
                "-map", "[outv]", "-map", "[outa]",
                "-c:v", "libx264", "-c:a", "aac", str(temporary_path),
            ])
            return subprocess.run(cmd, capture_output=True, text=True, check=False)

        _atomic_write(destination, destination.suffix or ".mp4", build_reencoded)
    finally:
        if list_file is not None:
            list_file.unlink(missing_ok=True)



def _run_video_filter(
    source: Path,
    destination: Path,
    video_filter: str,
    ffmpeg_directory: Path | None = None,
    audio_filter: str | None = None,
) -> None:
    """Re-encode a video filter operation and atomically publish its output."""
    source, destination = Path(source), Path(destination)
    ffmpeg = _require_tool("ffmpeg", ffmpeg_directory)
    if not source.is_file():
        raise VideoEditError(f"Could not find {source}.")
    if source.resolve() == destination.resolve():
        raise VideoEditError("Choose a different output file so the original is preserved.")

    def build(temporary_path: Path) -> subprocess.CompletedProcess:
        cmd = [
            str(ffmpeg), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
            "-i", str(source), "-map", "0:v:0", "-map", "0:a?",
            "-vf", video_filter, "-c:v", "libx264", "-preset", "medium", "-crf", "20",
            "-c:a", "aac",
        ]
        if audio_filter:
            cmd.extend(["-af", audio_filter])
        cmd.append(str(temporary_path))
        return subprocess.run(cmd, capture_output=True, text=True, check=False)

    _atomic_write(destination, destination.suffix or ".mp4", build)


def crop_video(
    source: Path, destination: Path, width: int, height: int,
    x: int | None = None, y: int | None = None,
    ffmpeg_directory: Path | None = None,
) -> None:
    """Crop to a positive pixel rectangle; omitted x/y center the crop."""
    if isinstance(width, bool) or isinstance(height, bool) or width <= 0 or height <= 0:
        raise VideoEditError("Crop width and height must be positive pixel values.")
    if x is not None and (isinstance(x, bool) or x < 0):
        raise VideoEditError("Crop X must be zero or greater.")
    if y is not None and (isinstance(y, bool) or y < 0):
        raise VideoEditError("Crop Y must be zero or greater.")
    x_expr = "(in_w-out_w)/2" if x is None else str(x)
    y_expr = "(in_h-out_h)/2" if y is None else str(y)
    _run_video_filter(source, destination, f"crop={int(width)}:{int(height)}:{x_expr}:{y_expr}", ffmpeg_directory)


def rotate_video(
    source: Path, destination: Path, degrees: int,
    ffmpeg_directory: Path | None = None,
) -> None:
    """Rotate clockwise by 90, 180, or 270 degrees."""
    filters = {90: "transpose=1", 180: "hflip,vflip", 270: "transpose=2"}
    if degrees not in filters:
        raise VideoEditError("Rotation must be 90, 180, or 270 degrees clockwise.")
    _run_video_filter(source, destination, filters[degrees], ffmpeg_directory)


def resize_video(
    source: Path, destination: Path, width: int, height: int,
    mode: str = "fit", ffmpeg_directory: Path | None = None,
) -> None:
    """Resize to even output dimensions using fit, contain (letterbox), or stretch."""
    if (isinstance(width, bool) or isinstance(height, bool)
            or width < 2 or height < 2 or width % 2 or height % 2):
        raise VideoEditError("Resize width and height must be even pixel values of at least 2.")
    if mode not in {"fit", "contain", "stretch"}:
        raise VideoEditError("Resize mode must be fit, contain, or stretch.")
    if mode == "stretch":
        video_filter = f"scale={width}:{height},setsar=1"
    elif mode == "contain":
        video_filter = (
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1"
        )
    else:
        video_filter = f"scale={width}:{height}:force_original_aspect_ratio=decrease,setsar=1"
    _run_video_filter(source, destination, video_filter, ffmpeg_directory)


def _atempo_chain(speed: float) -> str:
    """Build an FFmpeg atempo chain whose individual factors remain in [0.5, 2]."""
    remaining = speed
    factors: list[float] = []
    while remaining < 0.5:
        factors.append(0.5)
        remaining /= 0.5
    while remaining > 2.0:
        factors.append(2.0)
        remaining /= 2.0
    factors.append(remaining)
    return ",".join(f"atempo={factor:.6f}" for factor in factors)


def change_speed(
    source: Path, destination: Path, speed: float,
    ffmpeg_directory: Path | None = None,
) -> None:
    """Change playback speed from 0.25x to 4x and keep audio in sync."""
    try:
        if isinstance(speed, bool):
            raise ValueError
        speed = float(speed)
    except (TypeError, ValueError) as error:
        raise VideoEditError("Playback speed must be a number between 0.25x and 4x.") from error
    if not 0.25 <= speed <= 4.0:
        raise VideoEditError("Playback speed must be between 0.25x and 4x.")
    _run_video_filter(
        source, destination, f"setpts=PTS/{speed:.8f}", ffmpeg_directory,
        audio_filter=_atempo_chain(speed),
    )


def insert_subtitles(
    source: Path, subtitle_source: Path, destination: Path,
    ffmpeg_directory: Path | None = None,
) -> None:
    """Add a selectable soft subtitle track without permanently burning text into video."""
    source, subtitle_source, destination = Path(source), Path(subtitle_source), Path(destination)
    ffmpeg = _require_tool("ffmpeg", ffmpeg_directory)
    if not source.is_file():
        raise VideoEditError(f"Could not find {source}.")
    if not subtitle_source.is_file():
        raise VideoEditError(f"Could not find subtitle file {subtitle_source}.")
    if source.resolve() == destination.resolve():
        raise VideoEditError("Choose a different output file so the original is preserved.")
    supported = {".srt", ".ass", ".ssa", ".vtt"}
    if subtitle_source.suffix.lower() not in supported:
        raise VideoEditError("Use an SRT, ASS, SSA, or VTT subtitle file.")
    subtitle_codec = "mov_text" if destination.suffix.lower() in {".mp4", ".m4v", ".mov"} else "srt"

    def build(temporary_path: Path) -> subprocess.CompletedProcess:
        cmd = [
            str(ffmpeg), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
            "-i", str(source), "-i", str(subtitle_source),
            "-map", "0", "-map", "1:0", "-c", "copy", "-c:s", subtitle_codec,
            str(temporary_path),
        ]
        return subprocess.run(cmd, capture_output=True, text=True, check=False)

    _atomic_write(destination, destination.suffix or ".mkv", build)


@dataclass
class BatchEditResult:
    completed: list[Path]
    failed: dict[Path, str]


def batch_edit(
    sources: list[Path], output_directory: Path, operation: str, options: dict,
    ffmpeg_directory: Path | None = None,
) -> BatchEditResult:
    """Apply one supported edit to each input, continuing after individual failures.

    Output names are derived from each input and never overwrite the source. The operation
    options are the same for every item; callers should run this function on a worker thread.
    """
    handlers = {
        "crop": lambda src, dst: crop_video(src, dst, ffmpeg_directory=ffmpeg_directory, **options),
        "rotate": lambda src, dst: rotate_video(src, dst, ffmpeg_directory=ffmpeg_directory, **options),
        "resize": lambda src, dst: resize_video(src, dst, ffmpeg_directory=ffmpeg_directory, **options),
        "speed": lambda src, dst: change_speed(src, dst, ffmpeg_directory=ffmpeg_directory, **options),
        "subtitles": lambda src, dst: insert_subtitles(src, options["subtitle_source"], dst, ffmpeg_directory),
    }
    handler = handlers.get(operation)
    if handler is None:
        raise VideoEditError("Choose crop, rotate, resize, speed, or subtitles for batch editing.")
    if not sources:
        raise VideoEditError("Add at least one video for batch editing.")
    output_directory = Path(output_directory)
    if not output_directory.exists():
        output_directory.mkdir(parents=True, exist_ok=True)
    if not output_directory.is_dir():
        raise VideoEditError("The batch output location must be a folder.")

    completed: list[Path] = []
    failed: dict[Path, str] = {}
    for raw_source in sources:
        source = Path(raw_source)
        if not source.is_file():
            failed[source] = f"Could not find {source}."
            continue
        suffix = source.suffix or ".mp4"
        destination = output_directory / f"{source.stem}-{operation}{suffix}"
        if destination.exists():
            failed[source] = f"Output already exists: {destination.name}. Choose an empty folder."
            continue
        try:
            handler(source, destination)
            completed.append(destination)
        except Exception as error:
            failed[source] = str(error)
    return BatchEditResult(completed=completed, failed=failed)
