#!/usr/bin/env python3
"""Generate a synthetic multi-face demo video for manual and e2e verification.

The video shows two simple drawn faces (left and right) whose mouths animate
while an alternating tone burst plays for that side.  The default output is a
35 s 1280x720 MP4 with AAC audio.
"""

from __future__ import annotations

import argparse
import math
import subprocess
import tempfile
import wave
from pathlib import Path

import cv2
import numpy as np

SAMPLE_RATE = 44100
TONE_HZ = {0: 440.0, 1: 660.0}
MOUTH_HZ = 0.625
SWITCH_SEC = 4.0


def _active_side(t: float) -> int:
    """Return 0 for the left face, 1 for the right face at time ``t``."""
    return int(math.floor(t / SWITCH_SEC)) % 2


def mouth_open_at(t: float, side: int) -> float:
    """Mouth openness (0..1) for ``side`` at time ``t``."""
    if _active_side(t) != side:
        return 0.0
    return 0.5 + 0.5 * math.sin(2.0 * math.pi * MOUTH_HZ * t)


def _face_geometry(width: int, height: int) -> tuple[tuple[float, float], tuple[float, float], float]:
    size = min(height * 0.72, width * 0.34)
    left = (width * 0.25, height * 0.5)
    right = (width * 0.75, height * 0.5)
    return left, right, size


def _draw_face_base(
    img: np.ndarray, cx: float, cy: float, size: float
) -> None:
    """Draw a high-contrast frontal face without the mouth."""
    k = size / 320.0

    def pt(x: float, y: float) -> tuple[int, int]:
        return int(round(cx + (x - 160.0) * k)), int(round(cy + (y - 160.0) * k))

    def axes(rx: float, ry: float) -> tuple[int, int]:
        return max(1, int(round(rx * k))), max(1, int(round(ry * k)))

    # Face oval.
    cv2.ellipse(img, pt(160, 160), axes(85, 110), 0, 0, 360, (170, 185, 210), -1)
    # Hair.
    cv2.ellipse(img, pt(160, 95), axes(92, 60), 0, 180, 360, (35, 30, 25), -1)
    # Forehead highlight.
    cv2.ellipse(img, pt(160, 120), axes(80, 30), 0, 0, 360, (150, 165, 190), -1)
    # Eye sockets.
    cv2.ellipse(img, pt(125, 145), axes(25, 15), 0, 0, 360, (120, 135, 160), -1)
    cv2.ellipse(img, pt(195, 145), axes(25, 15), 0, 0, 360, (120, 135, 160), -1)
    # Whites.
    cv2.ellipse(img, pt(125, 145), axes(18, 9), 0, 0, 360, (245, 245, 245), -1)
    cv2.ellipse(img, pt(195, 145), axes(18, 9), 0, 0, 360, (245, 245, 245), -1)
    # Irises and pupils.
    cv2.circle(img, pt(125, 145), max(1, int(round(8 * k))), (60, 40, 30), -1)
    cv2.circle(img, pt(195, 145), max(1, int(round(8 * k))), (60, 40, 30), -1)
    cv2.circle(img, pt(125, 145), max(1, int(round(4 * k))), (10, 10, 10), -1)
    cv2.circle(img, pt(195, 145), max(1, int(round(4 * k))), (10, 10, 10), -1)
    # Eyebrows.
    cv2.ellipse(img, pt(125, 125), axes(28, 6), 0, 180, 360, (30, 25, 20), -1)
    cv2.ellipse(img, pt(195, 125), axes(28, 6), 0, 180, 360, (30, 25, 20), -1)
    # Nose.
    cv2.line(img, pt(160, 145), pt(155, 185), (110, 125, 150), max(1, int(round(4 * k))))
    cv2.ellipse(img, pt(160, 188), axes(15, 7), 0, 0, 360, (120, 135, 160), -1)
    # Neck / shoulders.
    cv2.ellipse(img, pt(160, 260), axes(50, 15), 0, 0, 360, (150, 165, 190), -1)


def _draw_mouth(
    img: np.ndarray, cx: float, cy: float, size: float, mouth_open: float
) -> None:
    k = size / 320.0
    mx, my = int(round(cx)), int(round(cy + 60.0 * k))
    rx = max(1, int(round(35 * k)))
    ry = max(1, int(round((10 + 14 * mouth_open) * k)))
    cv2.ellipse(img, (mx, my), (rx, ry), 0, 0, 360, (70, 45, 50), -1)
    cv2.ellipse(img, (mx, my - max(1, int(round(ry * 0.5)))), (rx, max(1, int(round(6 * k)))), 0, 180, 360, (90, 60, 65), -1)


def _make_audio(duration: float, path: Path) -> None:
    n = int(round(duration * SAMPLE_RATE))
    t = np.arange(n, dtype=np.float64) / SAMPLE_RATE
    audio = np.zeros(n, dtype=np.float64)
    sides = np.floor(t / SWITCH_SEC).astype(np.int64) % 2
    for side in (0, 1):
        active = sides == side
        # Tone amplitude follows the mouth motion (|d/dt sin|) so the audio
        # envelope correlates with the frame-to-frame mouth activity.
        motion = np.abs(np.cos(2.0 * np.pi * MOUTH_HZ * t))
        amp = np.where(active, 0.15 + 0.85 * motion, 0.0)
        audio += amp * np.sin(2.0 * np.pi * TONE_HZ[side] * t)
    pcm = np.clip(audio * 0.6, -1.0, 1.0)
    samples = (pcm * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(samples.tobytes())


def generate_demo_fixture(
    output: Path,
    *,
    duration: float = 35.0,
    width: int = 1280,
    height: int = 720,
    fps: float = 30.0,
    ffmpeg_bin: str = "ffmpeg",
) -> Path:
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    left, right, size = _face_geometry(width, height)

    # Build a blurred base frame with both faces (no mouth), then draw the
    # animated mouth on a copy for each frame.
    base = np.zeros((height, width, 3), dtype=np.uint8)
    for y in range(height):
        shade = int(60 + 80 * y / max(1, height - 1))
        base[y, :, :] = (shade, shade - 10, shade + 20)
    _draw_face_base(base, left[0], left[1], size)
    _draw_face_base(base, right[0], right[1], size)
    base = cv2.GaussianBlur(base, (5, 5), 1.2)

    total_frames = int(round(duration * fps))
    with tempfile.TemporaryDirectory(prefix="clipforge-fixture-") as tmp:
        wav_path = Path(tmp) / "audio.wav"
        _make_audio(duration, wav_path)

        cmd = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-s",
            f"{width}x{height}",
            "-r",
            f"{fps:g}",
            "-i",
            "-",
            "-i",
            str(wav_path),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-shortest",
            "-movflags",
            "+faststart",
            str(output),
        ]
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        assert proc.stdin is not None
        try:
            for i in range(total_frames):
                t = i / fps
                frame = base.copy()
                _draw_mouth(frame, left[0], left[1], size, mouth_open_at(t, 0))
                _draw_mouth(frame, right[0], right[1], size, mouth_open_at(t, 1))
                proc.stdin.write(np.ascontiguousarray(frame).tobytes())
            proc.stdin.close()
            stderr = proc.stderr.read() if proc.stderr is not None else b""
            code = proc.wait()
        except Exception:
            proc.kill()
            proc.wait()
            raise
        if code != 0:
            raise RuntimeError(
                f"ffmpeg failed ({code}): {stderr.decode('utf-8', errors='replace')}"
            )
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Output MP4 path")
    parser.add_argument("--duration", type=float, default=35.0)
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=720)
    parser.add_argument("--fps", type=float, default=30.0)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    path = generate_demo_fixture(
        args.output,
        duration=args.duration,
        width=args.width,
        height=args.height,
        fps=args.fps,
        ffmpeg_bin=args.ffmpeg,
    )
    print(path)


if __name__ == "__main__":
    main()
