#!/usr/bin/env python3
"""Measure real CPU vs GPU render/transcription performance on this machine.

Usage:
  QUICKCUTS_ROCM_PYTHON=/path/to/rocm/python \
  QUICKCUTS_WHISPER_ROCM_CACHE=/path/to/rocm/models \
  uv run --project backend python scripts/benchmark.py --audio /path/to/speech.wav

No numbers are invented: every row comes from a timed run on this host.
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

from clipforge_backend import hardware, render  # noqa: E402
from clipforge_backend.captions import Cue, build_ass  # noqa: E402
from clipforge_backend.config import Settings  # noqa: E402
from clipforge_backend.probe import probe_video  # noqa: E402
from clipforge_backend.speakers import CropRect  # noqa: E402


def _make_source(path: Path, ffmpeg: str, seconds: int = 5) -> None:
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


def benchmark_render(settings: Settings, tmp: Path, iterations: int = 3) -> list[dict]:
    source = tmp / "source.mp4"
    _make_source(source, settings.ffmpeg_bin, 5)
    info = probe_video(source, settings)
    ass = tmp / "captions.ass"
    ass.write_text(
        build_ass([Cue(text="QuickCuts benchmark", start=0.1, end=4.9)], "bold-pop"),
        encoding="utf-8",
    )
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
        out = tmp / f"render-{preference.replace('/', '_')}.mp4"
        # One untimed warm-up, then timed runs; report the median.
        render.render_short(source, out, 0.0, 5.0, info, traj, ass, run_settings)
        samples: list[float] = []
        outcome = None
        for _ in range(iterations):
            start = time.perf_counter()
            outcome = render.render_short(source, out, 0.0, 5.0, info, traj, ass, run_settings)
            samples.append(time.perf_counter() - start)
        assert outcome is not None
        rows.append({
            "task": "render 5s 1080x1920",
            "backend": label,
            "encoder": outcome.encoder,
            "device": outcome.device,
            "seconds": round(statistics.median(samples), 3),
            "samples": [round(s, 3) for s in samples],
            "outputBytes": out.stat().st_size,
        })
    return rows


def benchmark_transcription(settings: Settings, audio: Path, iterations: int = 3) -> list[dict]:
    rows: list[dict] = []
    wav = audio
    if wav.suffix.lower() != ".wav":
        wav = audio.with_suffix(".wav")
        subprocess.run(
            [settings.ffmpeg_bin, "-y", "-i", str(audio), "-ac", "1", "-ar", "16000", str(wav)],
            check=True, capture_output=True,
        )
    for label, preference in (("CPU faster-whisper", "cpu"), ("GPU ROCm Whisper", "rocm")):
        run_settings = Settings(
            data_dir=settings.data_dir,
            work_dir=settings.work_dir,
            model_cache_dir=settings.model_cache_dir,
            whisper_rocm_cache_dir=settings.whisper_rocm_cache_dir,
            rocm_python=settings.rocm_python,
            ffmpeg_bin=settings.ffmpeg_bin,
            ffprobe_bin=settings.ffprobe_bin,
            transcription_backend=preference,
        )
        try:
            from clipforge_backend.transcription import resolve_backend
            selection = resolve_backend(run_settings, preference)
            if not selection.backend.is_available():
                rows.append({"task": "transcribe", "backend": label, "seconds": None, "error": "unavailable"})
                continue
            # One untimed warm-up, then timed runs; report the median.
            selection.backend.transcribe(wav, model=run_settings.whisper_model)
            samples: list[float] = []
            segments = []
            for _ in range(iterations):
                start = time.perf_counter()
                segments = selection.backend.transcribe(wav, model=run_settings.whisper_model)
                samples.append(time.perf_counter() - start)
            rows.append({
                "task": f"transcribe {wav.name}",
                "backend": label,
                "model": run_settings.whisper_model,
                "seconds": round(statistics.median(samples), 3),
                "samples": [round(s, 3) for s in samples],
                "segments": len(segments),
                "text": " ".join(s.text for s in segments)[:80],
            })
        except Exception as exc:
            rows.append({"task": "transcribe", "backend": label, "seconds": None, "error": str(exc)})
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--audio", type=Path, help="Speech audio file for transcription benchmark")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--iterations", type=int, default=3)
    args = parser.parse_args()
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        print("ffmpeg/ffprobe not found", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory(prefix="quickcuts-bench-") as tmpdir:
        tmp = Path(tmpdir)
        settings = Settings(
            data_dir=tmp / "data",
            work_dir=tmp / "work",
            model_cache_dir=Path(
                __import__("os").environ.get("CLIPFORGE_MODEL_CACHE", str(ROOT / "backend" / "models"))
            ),
            whisper_rocm_cache_dir=Path(
                __import__("os").environ.get("QUICKCUTS_WHISPER_ROCM_CACHE", str(Path.home() / ".local/share/quickcuts/models/whisper-rocm"))
            ),
            rocm_python=__import__("os").environ.get("QUICKCUTS_ROCM_PYTHON", str(Path.home() / ".local/share/quickcuts/runtimes/rocm-whisper/bin/python")),
            ffmpeg_bin=ffmpeg,
            ffprobe_bin=ffprobe,
        )
        settings.ensure_dirs()
        rows = benchmark_render(settings, tmp, iterations=max(1, args.iterations))
        if args.audio and args.audio.exists():
            rows += benchmark_transcription(settings, args.audio, iterations=max(1, args.iterations))
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        print("| Task | Backend | Encoder/Model | Median seconds | Samples |")
        print("| --- | --- | --- | --- | --- |")
        for row in rows:
            print(
                f"| {row['task']} | {row['backend']} | "
                f"{row.get('encoder', row.get('model', ''))} | {row['seconds']} | "
                f"{row.get('samples', '')} |"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
