#!/usr/bin/env python3
"""Profile the existing QuickCuts render pipeline stage by stage.

Measures video decoding, OpenCV reframing, caption composition, frame transfer
to FFmpeg, and encoder wait on this host.  No numbers are invented.
"""

from __future__ import annotations

import argparse
import json
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from clipforge_backend import faces, hardware, render  # noqa: E402
from clipforge_backend.caption_render import CaptionRenderer  # noqa: E402
from clipforge_backend.captions import Cue  # noqa: E402
from clipforge_backend.config import Settings  # noqa: E402
from clipforge_backend.probe import probe_video  # noqa: E402
from clipforge_backend.speakers import CropRect  # noqa: E402
from clipforge_backend.transcribe import Word  # noqa: E402


def make_source(path: Path, ffmpeg: str, seconds: int = 5) -> None:
    subprocess.run(
        [
            ffmpeg, "-y", "-f", "lavfi",
            "-i", f"testsrc=duration={seconds}:size=1080x1920:rate=30",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
            "-shortest", "-c:v", "libx264", "-preset", "ultrafast",
            "-pix_fmt", "yuv420p", "-c:a", "aac", str(path),
        ],
        check=True, capture_output=True,
    )


def profile_render(settings: Settings, tmp: Path, iterations: int) -> list[dict]:
    source = tmp / "source.mp4"
    make_source(source, settings.ffmpeg_bin, 5)
    info = probe_video(source, settings)
    cues = [
        Cue(
            text="QuickCuts profile run",
            start=0.1,
            end=4.9,
            words=[
                Word("QuickCuts", 0.1, 1.4),
                Word("profile", 1.4, 2.8),
                Word("run", 2.8, 4.9),
            ],
        )
    ]
    renderer = CaptionRenderer(cues, "bold-pop")
    rect = CropRect(x=0.0, y=0.0, w=1080.0, h=1920.0)
    traj = [(0.0, rect), (5.0, rect)]
    rows: list[dict] = []
    choices = [("CPU libx264", "libx264")]
    for gpu in hardware.discover_gpus(settings.ffmpeg_bin):
        if gpu.permissions == "ok":
            test = hardware.test_vaapi_encoder(gpu.render_device, settings.ffmpeg_bin, frames=4)
            if test.ok:
                choices.append((f"VAAPI {gpu.name} ({gpu.render_device})", gpu.id))
    for label, preference in choices:
        run_settings = Settings(
            data_dir=settings.data_dir,
            work_dir=settings.work_dir,
            model_cache_dir=settings.model_cache_dir,
            whisper_rocm_cache_dir=settings.whisper_rocm_cache_dir,
            rocm_python=settings.rocm_python,
            ffmpeg_bin=settings.ffmpeg_bin,
            ffprobe_bin=settings.ffprobe_bin,
            video_encoder=preference,
        )
        out = tmp / f"profile-{preference.replace('/', '_')}.mp4"
        # Warm-up
        render.render_short(
            source, out, 0.0, 5.0, info, traj, tmp / "unused.ass",
            run_settings, caption_renderer=renderer, burn_captions=False,
        )
        samples: list[dict] = []
        for _ in range(iterations):
            profile: dict[str, float] = {}
            started = time.perf_counter()
            outcome = render.render_short(
                source, out, 0.0, 5.0, info, traj, tmp / "unused.ass",
                run_settings, caption_renderer=renderer, burn_captions=False,
                profile=profile,
            )
            wall = time.perf_counter() - started
            frames = max(1.0, profile.get("frames", 1.0))
            samples.append({
                "wallSeconds": wall,
                "frames": int(frames),
                "decodeMsPerFrame": profile.get("decode", 0.0) * 1000 / frames,
                "reframeMsPerFrame": profile.get("reframe", 0.0) * 1000 / frames,
                "captionMsPerFrame": profile.get("caption", 0.0) * 1000 / frames,
                "pipeMsPerFrame": profile.get("pipe", 0.0) * 1000 / frames,
                "encodeWaitMs": profile.get("encodeWait", 0.0) * 1000,
                "encoder": outcome.encoder,
                "device": outcome.device,
            })
        med = {
            key: round(statistics.median(s[key] for s in samples), 3)
            for key in (
                "wallSeconds", "decodeMsPerFrame", "reframeMsPerFrame",
                "captionMsPerFrame", "pipeMsPerFrame", "encodeWaitMs",
            )
        }
        rows.append({
            "task": "render 5s 1080x1920 with captions",
            "backend": label,
            "encoder": samples[-1]["encoder"],
            "device": samples[-1]["device"],
            **med,
            "samples": samples,
        })
    return rows


def profile_face_detection(settings: Settings, tmp: Path) -> dict:
    source = tmp / "source.mp4"
    if not source.exists():
        make_source(source, settings.ffmpeg_bin, 5)
    started = time.perf_counter()
    detections = faces.detect_faces(
        source, 0.0, 5.0, sample_fps=5.0, settings=settings,
    )
    elapsed = time.perf_counter() - started
    return {
        "task": "face detection 5s @ 5 fps",
        "seconds": round(elapsed, 3),
        "framesSampled": 25,
        "detections": len(detections),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--iterations", type=int, default=3)
    args = parser.parse_args()
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        print("ffmpeg/ffprobe not found", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory(prefix="quickcuts-profile-") as tmpdir:
        tmp = Path(tmpdir)
        settings = Settings(
            data_dir=tmp / "data",
            work_dir=tmp / "work",
            model_cache_dir=Path(
                __import__("os").environ.get("CLIPFORGE_MODEL_CACHE", str(ROOT / "backend" / "models"))
            ),
            ffmpeg_bin=ffmpeg,
            ffprobe_bin=ffprobe,
        )
        settings.ensure_dirs()
        rows = profile_render(settings, tmp, max(1, args.iterations))
        face = profile_face_detection(settings, tmp)
    payload = {"render": rows, "faceDetection": face}
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        for row in rows:
            print(f"{row['backend']} ({row['encoder']}): wall={row['wallSeconds']}s "
                  f"decode={row['decodeMsPerFrame']}ms/frame "
                  f"reframe={row['reframeMsPerFrame']}ms/frame "
                  f"caption={row['captionMsPerFrame']}ms/frame "
                  f"pipe={row['pipeMsPerFrame']}ms/frame "
                  f"encodeWait={row['encodeWaitMs']}ms")
        print(f"face detection: {face['seconds']}s for {face['framesSampled']} frames")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
