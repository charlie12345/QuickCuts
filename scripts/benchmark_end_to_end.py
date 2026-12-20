#!/usr/bin/env python3
"""Measure a complete import -> captioned download run on this host.

The benchmark feeds a real video through the same JobStore/pipeline/render
path used by the API, wraps each stage to record elapsed time, samples GPU
utilization and VRAM from sysfs, and downloads the resulting captioned short.
Every number is measured; nothing is estimated.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from clipforge_backend import pipeline  # noqa: E402
from clipforge_backend.config import Settings  # noqa: E402
from clipforge_backend.jobs import JobStore  # noqa: E402


def make_source(path: Path, ffmpeg: str, audio: Path, seconds: int = 40) -> None:
    """Create a 640x360 30fps H.264/AAC source with real speech audio."""
    subprocess.run(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"testsrc2=duration={seconds}:size=640x360:rate=30",
            "-stream_loop", "-1", "-i", str(audio),
            "-t", str(seconds), "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "16000", "-ac", "1", str(path),
        ],
        check=True,
    )


def _gpu_sampler(stop: threading.Event, samples: list[dict]) -> None:
    cards = sorted(Path("/sys/class/drm").glob("card[0-9]*/device/gpu_busy_percent"))
    while not stop.is_set():
        row: dict[str, object] = {}
        for busy_path in cards:
            card = busy_path.parents[1].name
            try:
                busy = int(busy_path.read_text().strip())
            except (OSError, ValueError):
                continue
            vram = None
            mem_path = busy_path.parent / "mem_info_vram_used"
            try:
                vram = int(mem_path.read_text().strip())
            except (OSError, ValueError):
                pass
            row[card] = {"busyPercent": busy, "vramUsedBytes": vram}
        if row:
            samples.append(row)
        stop.wait(0.1)


def run_once(settings: Settings, source: Path, payload: dict) -> dict:
    timings: dict[str, float] = {}
    counts: dict[str, int] = {}
    render_profiles: list[dict] = []
    lock = threading.Lock()

    def add(name: str, elapsed: float, count: int = 1) -> None:
        with lock:
            timings[name] = timings.get(name, 0.0) + elapsed
            counts[name] = counts.get(name, 0) + count

    originals = {
        "probe": pipeline.probe.probe_video,
        "transcribe": pipeline.transcribe.transcribe,
        "detect_faces": pipeline.faces.detect_faces,
        "audio_envelope": pipeline.speakers.audio_envelope,
        "build_crop": pipeline.speakers.build_crop_trajectory,
        "build_layout": pipeline.speakers.build_layout_trajectory,
        "build_cues": pipeline.captions.build_cues,
        "build_ass": pipeline.captions.build_ass,
        "render_short": pipeline.render.render_short,
    }

    def wrap(name: str, fn):
        def wrapped(*args, **kwargs):
            started = time.perf_counter()
            try:
                return fn(*args, **kwargs)
            finally:
                add(name, time.perf_counter() - started)
        return wrapped

    for name, fn in originals.items():
        if name == "render_short":
            continue
        setattr(
            pipeline.probe if name == "probe" else
            pipeline.transcribe if name == "transcribe" else
            pipeline.faces if name == "detect_faces" else
            pipeline.speakers if name in ("audio_envelope", "build_crop", "build_layout") else
            pipeline.captions,
            {
                "probe": "probe_video",
                "transcribe": "transcribe",
                "detect_faces": "detect_faces",
                "audio_envelope": "audio_envelope",
                "build_crop": "build_crop_trajectory",
                "build_layout": "build_layout_trajectory",
                "build_cues": "build_cues",
                "build_ass": "build_ass",
            }[name],
            wrap(name, fn),
        )

    def render_wrapped(*args, **kwargs):
        profile: dict[str, float] = {}
        kwargs["profile"] = profile
        started = time.perf_counter()
        try:
            return originals["render_short"](*args, **kwargs)
        finally:
            elapsed = time.perf_counter() - started
            add("render_short", elapsed)
            with lock:
                render_profiles.append({"wall": elapsed, **profile})

    pipeline.render.render_short = render_wrapped

    store = JobStore(settings)
    gpu_samples: list[dict] = []
    stop = threading.Event()
    sampler = threading.Thread(target=_gpu_sampler, args=(stop, gpu_samples), daemon=True)
    sampler.start()
    started = time.perf_counter()
    try:
        job_id = store.create_job(io.BytesIO(source.read_bytes()), source.name, payload)
        deadline = time.monotonic() + 900
        job = None
        while time.monotonic() < deadline:
            job = store.get_job(job_id)
            if job and job["status"] in ("done", "error", "cancelled"):
                break
            time.sleep(0.05)
        job_wall = time.perf_counter() - started
        if not job or job["status"] != "done":
            raise RuntimeError(f"job failed: {job}")
        short = job["shorts"][0]
        download_started = time.perf_counter()
        path, filename = store.download_short(job_id, short["id"])
        download_elapsed = time.perf_counter() - download_started
        total_wall = time.perf_counter() - started
        output_bytes = path.stat().st_size
    finally:
        stop.set()
        sampler.join(timeout=1.0)
        for name, fn in originals.items():
            if name == "render_short":
                pipeline.render.render_short = fn
            else:
                setattr(
                    pipeline.probe if name == "probe" else
                    pipeline.transcribe if name == "transcribe" else
                    pipeline.faces if name == "detect_faces" else
                    pipeline.speakers if name in ("audio_envelope", "build_crop", "build_layout") else
                    pipeline.captions,
                    {
                        "probe": "probe_video",
                        "transcribe": "transcribe",
                        "detect_faces": "detect_faces",
                        "audio_envelope": "audio_envelope",
                        "build_crop": "build_crop_trajectory",
                        "build_layout": "build_layout_trajectory",
                        "build_cues": "build_cues",
                        "build_ass": "build_ass",
                    }[name],
                    fn,
                )

    def summarize_render(profiles: list[dict]) -> dict:
        totals: dict[str, float] = {}
        for key in ("decode", "reframe", "caption", "pipe", "encodeWait", "frames"):
            totals[key] = sum(float(p.get(key, 0.0)) for p in profiles)
        return {
            "frames": int(max(1.0, totals.get("frames", 1.0))),
            "decodeSeconds": round(totals["decode"], 3),
            "reframeSeconds": round(totals["reframe"], 3),
            "captionCompositionSeconds": round(totals["caption"], 3),
            "frameTransferSeconds": round(totals["pipe"], 3),
            "encoderWaitSeconds": round(totals["encodeWait"], 3),
        }

    # Pipeline renders the raw preview first; download_short then renders the
    # captioned export on demand. Report both separately.
    preview_profiles = render_profiles[:1]
    export_profiles = render_profiles[1:]
    render_totals = summarize_render(render_profiles)
    gpu_summary: dict[str, dict] = {}
    for card in sorted({k for sample in gpu_samples for k in sample}):
        busy = [s[card]["busyPercent"] for s in gpu_samples if card in s]
        vram = [s[card]["vramUsedBytes"] for s in gpu_samples if card in s and s[card]["vramUsedBytes"] is not None]
        if busy:
            gpu_summary[card] = {
                "maxBusyPercent": max(busy),
                "meanBusyPercent": round(statistics.mean(busy), 1),
                "peakVramUsedBytes": max(vram) if vram else None,
            }
    return {
        "status": job["status"],
        "encoder": short.get("encoder"),
        "encoderDevice": short.get("encoderDevice"),
        "transcriptionBackend": job["progress"]["detail"].get("transcriptionBackend"),
        "transcriptionDevice": job["progress"]["detail"].get("transcriptionDevice"),
        "jobWallSeconds": round(job_wall, 3),
        "downloadSeconds": round(download_elapsed, 4),
        "totalWallSeconds": round(total_wall, 3),
        "shortCount": len(job["shorts"]),
        "renderCalls": len(render_profiles),
        "outputBytes": output_bytes,
        "outputFile": filename,
        "stages": {k: round(v, 3) for k, v in sorted(timings.items())},
        "previewRender": summarize_render(preview_profiles),
        "exportRender": summarize_render(export_profiles),
        "renderProfile": render_totals,
        "gpu": gpu_summary,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--audio", type=Path, default=Path(os.environ.get("QUICKCUTS_REAL_SPEECH_WAV", str(Path(tempfile.gettempdir()) / "quickcuts-bench" / "speech-16k.wav"))))
    parser.add_argument("--seconds", type=int, default=40)
    parser.add_argument("--length", type=int, default=15)
    parser.add_argument("--iterations", type=int, default=2)
    parser.add_argument("--json-out", type=Path)
    args = parser.parse_args()
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        print("ffmpeg/ffprobe not found", file=sys.stderr)
        return 1
    tmp = Path(os.environ.get("QUICKCUTS_BENCH_TMP", str(Path(tempfile.gettempdir()) / "quickcuts-bench" / "e2e")))
    tmp.mkdir(parents=True, exist_ok=True)
    source = tmp / f"source-{args.seconds}s.mp4"
    if not source.exists():
        make_source(source, ffmpeg, args.audio, args.seconds)

    base = Settings(
        data_dir=Path(os.environ.get("QUICKCUTS_DATA_DIR", str(tmp / "data"))),
        work_dir=Path(os.environ.get("CLIPFORGE_WORK_DIR", str(tmp / "work"))),
        model_cache_dir=Path(os.environ.get("CLIPFORGE_MODEL_CACHE", str(tmp / "cpu-models"))),
        whisper_rocm_cache_dir=Path(os.environ.get("QUICKCUTS_WHISPER_ROCM_CACHE", str(tmp / "whisper-cache"))),
        rocm_python=os.environ.get("QUICKCUTS_ROCM_PYTHON", ""),
        whisper_model=os.environ.get("CLIPFORGE_WHISPER_MODEL", "base.en"),
        ffmpeg_bin=ffmpeg,
        ffprobe_bin=ffprobe,
    )
    base.ensure_dirs()
    rows: list[dict] = []
    for label, backend, encoder in (
        ("CPU transcription + CPU libx264", "cpu", "libx264"),
        ("GPU ROCm transcription + CPU libx264", "rocm", "libx264"),
        ("GPU ROCm transcription + VAAPI D128", "rocm", "/dev/dri/renderD128"),
        ("GPU ROCm transcription + VAAPI D129", "rocm", "/dev/dri/renderD129"),
    ):
        settings = Settings(
            data_dir=base.data_dir,
            work_dir=base.work_dir,
            model_cache_dir=base.model_cache_dir,
            whisper_rocm_cache_dir=base.whisper_rocm_cache_dir,
            rocm_python=base.rocm_python,
            whisper_model=base.whisper_model,
            ffmpeg_bin=ffmpeg,
            ffprobe_bin=ffprobe,
            transcription_backend=backend,
            video_encoder=encoder,
        )
        payload = {
            "styleId": "bold-pop",
            "lengthSec": args.length,
            "countMode": "custom",
            "customCount": 1,
            "smartFraming": True,
            "transcriptionBackend": backend,
            "videoEncoder": encoder,
        }
        samples: list[dict] = []
        for index in range(max(1, args.iterations)):
            print(f"[{label}] run {index + 1}...", flush=True)
            samples.append(run_once(settings, source, payload))
        rows.append({"label": label, "samples": samples})
    payload = {"sourceSeconds": args.seconds, "lengthSec": args.length, "rows": rows}
    if args.json_out:
        args.json_out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
