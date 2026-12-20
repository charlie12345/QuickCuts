#!/usr/bin/env python3
"""Benchmark persistent GPU Whisper cold/warm starts across audio lengths.

Generates 1, 5, 15, 30 and 60 minute workloads from a speech sample, measures
CPU faster-whisper and ROCm Whisper (persistent worker) cold/warm starts, and
compares transcript text and timestamps.  Every number is measured on this host.
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import statistics
import sys
import tempfile
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from clipforge_backend.config import Settings  # noqa: E402
from clipforge_backend.transcription import whisper_rocm  # noqa: E402
from clipforge_backend.transcription.faster_whisper_cpu import (  # noqa: E402
    FasterWhisperCpuBackend,
)
from clipforge_backend.transcription.whisper_rocm import (  # noqa: E402
    WhisperRocmBackend,
    shutdown_all_workers,
)


def make_workload(source: Path, target: Path, minutes: int) -> None:
    with wave.open(str(source), "rb") as src:
        params = src.getparams()
        frames = src.readframes(src.getnframes())
    frame_bytes = params.sampwidth * params.nchannels
    total_frames = int(params.framerate * minutes * 60)
    with wave.open(str(target), "wb") as out:
        out.setparams(params)
        written = 0
        while written < total_frames:
            take = min(total_frames - written, params.nframes)
            out.writeframes(frames[: take * frame_bytes])
            written += take


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", text.lower()).strip()


def compare_segments(cpu_segments, gpu_segments) -> dict:
    cpu_text = _norm(" ".join(s.text for s in cpu_segments))
    gpu_text = _norm(" ".join(s.text for s in gpu_segments))
    cpu_words = [w for s in cpu_segments for w in s.words]
    gpu_words = [w for s in gpu_segments for w in s.words]
    cpu_tokens = [_norm(w.text) for w in cpu_words]
    gpu_tokens = [_norm(w.text) for w in gpu_words]
    # Align words rather than raw characters.  Repeated speech makes a
    # character-level ratio collapse after a single insertion shifts the rest
    # of the string, which says nothing about transcription quality.
    matcher = difflib.SequenceMatcher(None, cpu_tokens, gpu_tokens, autojunk=False)
    ratio = matcher.ratio()
    start_diffs: list[float] = []
    end_diffs: list[float] = []
    matched = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "equal":
            continue
        for offset in range(i2 - i1):
            cw = cpu_words[i1 + offset]
            gw = gpu_words[j1 + offset]
            start_diffs.append(abs(cw.start - gw.start))
            end_diffs.append(abs(cw.end - gw.end))
            matched += 1
    start_mae = statistics.mean(start_diffs) if start_diffs else 0.0
    end_mae = statistics.mean(end_diffs) if end_diffs else 0.0
    return {
        "cpuSegments": len(cpu_segments),
        "gpuSegments": len(gpu_segments),
        "cpuWords": len(cpu_words),
        "gpuWords": len(gpu_words),
        "matchedWords": matched,
        "wordSimilarity": round(ratio, 4),
        "matchedWordStartMaeSec": round(start_mae, 4),
        "matchedWordEndMaeSec": round(end_mae, 4),
        "cpuTextSample": cpu_text[:160],
        "gpuTextSample": gpu_text[:160],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=Path(os.environ.get("QUICKCUTS_REAL_SPEECH_WAV", str(Path(tempfile.gettempdir()) / "quickcuts-bench" / "speech.wav"))))
    parser.add_argument("--minutes", default="1,5,15,30,60")
    parser.add_argument("--work-dir", type=Path, default=Path(os.environ.get("QUICKCUTS_BENCH_WORK_DIR", str(Path(tempfile.gettempdir()) / "quickcuts-bench" / "workloads"))))
    parser.add_argument("--json-out", type=Path)
    args = parser.parse_args()
    minutes_list = [int(x) for x in args.minutes.split(",") if x.strip()]
    args.work_dir.mkdir(parents=True, exist_ok=True)

    settings = Settings(
        data_dir=Path(os.environ.get("QUICKCUTS_DATA_DIR", str(Path(tempfile.gettempdir()) / "quickcuts-bench" / "data"))),
        work_dir=Path(os.environ.get("CLIPFORGE_WORK_DIR", str(Path(tempfile.gettempdir()) / "quickcuts-bench" / "work"))),
        model_cache_dir=Path(
            os.environ.get("CLIPFORGE_MODEL_CACHE", str(ROOT / "backend" / "models"))
        ),
        whisper_rocm_cache_dir=Path(
            os.environ.get("QUICKCUTS_WHISPER_ROCM_CACHE", str(Path(tempfile.gettempdir()) / "quickcuts-bench" / "whisper-cache"))
        ),
        rocm_python=os.environ.get("QUICKCUTS_ROCM_PYTHON", ""),
        whisper_model=os.environ.get("CLIPFORGE_WHISPER_MODEL", "base.en"),
        ffmpeg_bin="ffmpeg",
        ffprobe_bin="ffprobe",
    )
    settings.ensure_dirs()
    cpu = FasterWhisperCpuBackend(settings)
    gpu = WhisperRocmBackend(settings)
    rows: list[dict] = []
    try:
        for minutes in minutes_list:
            wav = args.work_dir / f"speech-{minutes}min.wav"
            if not wav.exists() or wav.stat().st_size < 1000:
                make_workload(args.source, wav, minutes)
            print(f"[{minutes}min] CPU...", flush=True)
            t0 = time.perf_counter()
            cpu_segments = cpu.transcribe(wav, model=settings.whisper_model)
            cpu_sec = time.perf_counter() - t0

            # Force an unload so the next call is a genuine cold start.
            worker = whisper_rocm._peek_worker(settings)
            if worker is not None:
                worker.unload_if_idle(time.monotonic() + worker.idle_unload_sec + 5)
            print(f"[{minutes}min] GPU cold...", flush=True)
            t0 = time.perf_counter()
            gpu_cold_segments = gpu.transcribe(wav, model=settings.whisper_model)
            gpu_cold_sec = time.perf_counter() - t0
            cold_status = gpu.status().get("worker", {})
            print(f"[{minutes}min] GPU warm...", flush=True)
            t0 = time.perf_counter()
            gpu_warm_segments = gpu.transcribe(wav, model=settings.whisper_model)
            gpu_warm_sec = time.perf_counter() - t0
            warm_status = gpu.status().get("worker", {})
            comparison = compare_segments(cpu_segments, gpu_warm_segments)
            row = {
                "minutes": minutes,
                "audioSeconds": minutes * 60,
                "cpuSeconds": round(cpu_sec, 3),
                "gpuColdSeconds": round(gpu_cold_sec, 3),
                "gpuWarmSeconds": round(gpu_warm_sec, 3),
                "gpuColdLoadSeconds": cold_status.get("lastLoadSeconds"),
                "gpuWarmLoadSeconds": warm_status.get("lastLoadSeconds"),
                "gpuColdWorkerStarts": cold_status.get("coldStarts"),
                "gpuWarmWorkerStarts": warm_status.get("warmStarts"),
                "cpuRealtimeFactor": round(minutes * 60 / cpu_sec, 2),
                "gpuWarmRealtimeFactor": round(minutes * 60 / gpu_warm_sec, 2),
                "comparison": comparison,
            }
            rows.append(row)
            print(json.dumps(row), flush=True)
    finally:
        shutdown_all_workers()
    payload = {"model": settings.whisper_model, "rows": rows}
    if args.json_out:
        args.json_out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
