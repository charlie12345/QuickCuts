"""Video probing via ffprobe."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .config import Settings
from .errors import ProbeError
from .proc import run_command


@dataclass
class VideoInfo:
    duration_sec: float
    width: int
    height: int
    fps: float
    has_audio: bool


def _parse_fps(raw: object) -> float | None:
    if not isinstance(raw, str) or not raw or raw == "0/0":
        return None
    if "/" in raw:
        num_s, _, den_s = raw.partition("/")
        try:
            num = float(num_s)
            den = float(den_s)
        except ValueError:
            return None
        if den == 0 or num <= 0:
            return None
        return num / den
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if value > 0 else None


def _parse_float(raw: object) -> float | None:
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def probe_video(path: Path, settings: Settings, cancel: object | None = None) -> VideoInfo:
    path = Path(path)
    if not path.is_file():
        raise ProbeError(f"Video file not found: {path}")

    cmd = [
        settings.ffprobe_bin,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    try:
        result = run_command(cmd, timeout=60, cancel=cancel, text=True)
    except subprocess.TimeoutExpired as exc:
        raise ProbeError(f"ffprobe timed out for {path}") from exc
    except OSError as exc:
        raise ProbeError(f"Failed to run ffprobe: {exc}") from exc

    if result.returncode != 0:
        detail = (result.stderr or "").strip() or f"exit code {result.returncode}"
        raise ProbeError(f"ffprobe failed for {path}: {detail}")

    try:
        data = json.loads(result.stdout or "")
    except json.JSONDecodeError as exc:
        raise ProbeError(f"Invalid ffprobe output for {path}: {exc}") from exc

    streams = data.get("streams") or []
    video_stream = next(
        (s for s in streams if s.get("codec_type") == "video"), None
    )
    if video_stream is None:
        raise ProbeError(f"No video stream found in {path}")

    has_audio = any(s.get("codec_type") == "audio" for s in streams)

    fmt = data.get("format") or {}
    duration = _parse_float(fmt.get("duration"))
    if duration is None:
        duration = _parse_float(video_stream.get("duration"))
    if duration is None:
        raise ProbeError(f"Could not determine duration for {path}")

    width = int(video_stream.get("width") or 0)
    height = int(video_stream.get("height") or 0)
    if width <= 0 or height <= 0:
        raise ProbeError(f"Could not determine video dimensions for {path}")

    fps = _parse_fps(video_stream.get("avg_frame_rate"))
    if fps is None:
        fps = _parse_fps(video_stream.get("r_frame_rate"))
    if fps is None:
        fps = 30.0

    return VideoInfo(
        duration_sec=duration,
        width=width,
        height=height,
        fps=fps,
        has_audio=has_audio,
    )
