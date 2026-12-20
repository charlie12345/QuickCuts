from __future__ import annotations

import importlib.util
import inspect
import io
import json
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from clipforge_backend import faces, render, transcribe
from clipforge_backend.config import Settings
from clipforge_backend.jobs import JobStore
from clipforge_backend.transcribe import Segment, Word

BACKEND_DIR = Path(__file__).resolve().parents[1]
FIXTURE_SCRIPT = BACKEND_DIR / "scripts" / "make_demo_fixture.py"


def _load_fixture_module():
    assert FIXTURE_SCRIPT.is_file(), f"missing fixture generator: {FIXTURE_SCRIPT}"
    spec = importlib.util.spec_from_file_location(
        "make_demo_fixture", FIXTURE_SCRIPT
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _ffmpeg() -> str:
    binary = shutil.which("ffmpeg")
    if not binary:
        pytest.skip("ffmpeg not available")
    return binary


def _ffprobe() -> str:
    binary = shutil.which("ffprobe")
    if not binary:
        pytest.skip("ffprobe not available")
    return binary


def _fixed_segments(duration: float) -> list[Segment]:
    segments: list[Segment] = []
    step = 4.0
    start = 0.0
    index = 0
    while start < duration:
        end = min(duration, start + step)
        text = f"Speaker line {index + 1} about the secret to better framing?"
        words = [
            Word(text=word, start=start + i * 0.2, end=start + (i + 1) * 0.2)
            for i, word in enumerate(text.split())
        ]
        segments.append(Segment(text=text, start=start, end=end, words=words))
        start = end
        index += 1
    return segments


def test_e2e_smart_reframe_switches_speaker(tmp_path: Path, monkeypatch) -> None:
    ffmpeg = _ffmpeg()
    ffprobe = _ffprobe()
    settings = Settings(
        work_dir=tmp_path / "work",
        model_cache_dir=tmp_path / "models",
        ffmpeg_bin=ffmpeg,
        ffprobe_bin=ffprobe,
    )
    settings.ensure_dirs()

    fixture_module = _load_fixture_module()
    fixture_path = tmp_path / "multi_face.mp4"
    fixture_module.generate_demo_fixture(
        fixture_path,
        duration=32.0,
        width=640,
        height=360,
        fps=30.0,
        ffmpeg_bin=ffmpeg,
    )
    assert fixture_path.is_file() and fixture_path.stat().st_size > 0

    # Keep the test offline: force the Haar cascade fallback.
    monkeypatch.setattr(faces, "_ensure_yunet_model", lambda _settings: None)

    segments = _fixed_segments(32.0)

    def fake_transcribe(video, settings, work_dir, cancel=None):
        return segments

    monkeypatch.setattr(transcribe, "transcribe", fake_transcribe)

    captured: dict = {}
    real_render = render.render_short

    def spy_render(*args, **kwargs):
        bound = inspect.signature(real_render).bind(*args, **kwargs)
        bound.apply_defaults()
        captured["trajectory"] = list(bound.arguments["trajectory"])
        captured["start"] = bound.arguments["start"]
        captured["end"] = bound.arguments["end"]
        return real_render(*args, **kwargs)

    monkeypatch.setattr(render, "render_short", spy_render)

    store = JobStore(settings)
    job_id = store.create_job(
        io.BytesIO(fixture_path.read_bytes()),
        "multi_face.mp4",
        {
            "smartFraming": True,
            "lengthSec": 30,
            "countMode": "auto",
            "styleId": "bold-pop",
        },
    )

    deadline = time.monotonic() + 120.0
    job = None
    while time.monotonic() < deadline:
        job = store.get_job(job_id)
        assert job is not None
        if job["status"] in ("done", "error", "cancelled"):
            break
        time.sleep(0.2)
    assert job is not None
    assert job["status"] == "done", f"job failed: {job}"
    assert len(job["shorts"]) == 1

    short = job["shorts"][0]
    out_path = store.short_file(job_id, short["id"])
    assert out_path is not None and out_path.is_file()

    proc = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(out_path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    data = json.loads(proc.stdout)
    streams = data["streams"]
    vstream = next(s for s in streams if s["codec_type"] == "video")
    astream = next((s for s in streams if s["codec_type"] == "audio"), None)
    assert vstream["width"] == 1080
    assert vstream["height"] == 1920
    assert vstream["codec_name"] == "h264"
    assert astream is not None
    assert astream["codec_name"] == "aac"
    assert abs(float(data["format"]["duration"]) - 30.0) <= 0.5

    trajectory = captured.get("trajectory")
    assert trajectory, "render did not receive a crop trajectory"
    centers = [rect.x + rect.w / 2.0 for _t, rect in trajectory]
    mid = 640.0 / 2.0
    left_indices = [i for i, cx in enumerate(centers) if cx < mid * 0.85]
    right_indices = [i for i, cx in enumerate(centers) if cx > mid * 1.15]
    assert left_indices, f"crop never centered on left face: {centers[:5]}"
    assert right_indices, f"crop never centered on right face: {centers[:5]}"
    # Fixture schedule: left speaks 0-4 s, right speaks 4-8 s. Check the
    # trajectory follows that schedule rather than incidental detection noise.
    times = [t for t, _rect in trajectory]
    early = [cx for t, cx in zip(times, centers) if 1.5 <= t < 3.5]
    switched = [cx for t, cx in zip(times, centers) if 5.5 <= t < 7.5]
    assert early and all(cx < mid for cx in early), early
    assert switched and all(cx > mid for cx in switched), switched
