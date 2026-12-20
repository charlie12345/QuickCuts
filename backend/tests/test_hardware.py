from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from clipforge_backend import hardware, render
from clipforge_backend.captions import Cue, build_ass
from clipforge_backend.config import Settings
from clipforge_backend.errors import CancelledError, PipelineError
from clipforge_backend.probe import probe_video
from clipforge_backend.speakers import CropRect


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


@pytest.fixture
def real_settings(tmp_path: Path) -> Settings:
    s = Settings(
        work_dir=tmp_path / "work",
        model_cache_dir=tmp_path / "models",
        ffmpeg_bin=_ffmpeg(),
        ffprobe_bin=_ffprobe(),
    )
    s.ensure_dirs()
    return s


def _make_video(path: Path, settings: Settings) -> Path:
    subprocess.run(
        [
            settings.ffmpeg_bin, "-y", "-f", "lavfi",
            "-i", "testsrc=duration=2:size=320x360:rate=30",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
            "-shortest", "-c:v", "libx264", "-preset", "ultrafast",
            "-pix_fmt", "yuv420p", "-c:a", "aac", str(path),
        ],
        check=True, capture_output=True,
    )
    return path


def _trajectory(duration: float) -> list[tuple[float, CropRect]]:
    rect = CropRect(x=0.0, y=0.0, w=320.0, h=360.0)
    return [(0.0, rect), (duration, rect)]


def test_discover_gpus_reports_stable_pci_and_render_devices() -> None:
    gpus = hardware.discover_gpus(_ffmpeg())
    if not gpus:
        pytest.skip("no DRM render devices on this machine")
    for gpu in gpus:
        assert gpu.render_device.startswith("/dev/dri/renderD")
        assert gpu.pci_bus
        assert gpu.id == gpu.pci_bus.lower()
        assert gpu.name
        assert gpu.permissions in ("ok", "denied", "missing")


def test_vaapi_encoder_real_bgr24_pipeline_on_each_gpu() -> None:
    gpus = [g for g in hardware.discover_gpus(_ffmpeg()) if g.permissions == "ok"]
    if not gpus:
        pytest.skip("no accessible VAAPI render devices")
    for gpu in gpus:
        result = hardware.test_vaapi_encoder(
            gpu.render_device, _ffmpeg(), raw_bgr=True, frames=8
        )
        assert result.ok, f"{gpu.render_device}: {result.error}"


def test_select_video_encoder_auto_and_explicit(real_settings: Settings) -> None:
    auto = hardware.select_video_encoder("auto", real_settings)
    assert auto.kind in ("vaapi", "libx264")
    if auto.kind == "vaapi":
        assert auto.device.startswith("/dev/dri/renderD")
    cpu = hardware.select_video_encoder("libx264", real_settings)
    assert cpu.kind == "libx264" and cpu.encoder == "libx264"
    with pytest.raises(hardware.HardwareSelectionError):
        hardware.select_video_encoder("/dev/dri/does-not-exist", real_settings)


def test_render_uses_vaapi_on_each_available_gpu(tmp_path: Path, real_settings: Settings) -> None:
    gpus = [
        g for g in hardware.discover_gpus(real_settings.ffmpeg_bin)
        if g.permissions == "ok" and hardware.test_vaapi_encoder(g.render_device, real_settings.ffmpeg_bin, frames=4).ok
    ]
    if not gpus:
        pytest.skip("no working VAAPI devices")
    video = _make_video(tmp_path / "src.mp4", real_settings)
    info = probe_video(video, real_settings)
    ass = tmp_path / "c.ass"
    ass.write_text(build_ass([Cue(text="GPU", start=0.1, end=1.5)], "bold-pop"), encoding="utf-8")
    for index, gpu in enumerate(gpus):
        settings = Settings(
            work_dir=real_settings.work_dir,
            model_cache_dir=real_settings.model_cache_dir,
            ffmpeg_bin=real_settings.ffmpeg_bin,
            ffprobe_bin=real_settings.ffprobe_bin,
            video_encoder=gpu.id,
        )
        out = tmp_path / f"gpu-{index}.mp4"
        outcome = render.render_short(
            video, out, 0.0, 1.5, info, _trajectory(1.5), ass, settings
        )
        assert out.is_file() and out.stat().st_size > 0
        assert outcome.encoder == "h264_vaapi"
        assert outcome.device == gpu.render_device
        assert outcome.fallback_reason is None


def test_render_auto_falls_back_to_cpu_and_reports_reason(
    tmp_path: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = _make_video(tmp_path / "src.mp4", real_settings)
    info = probe_video(video, real_settings)
    ass = tmp_path / "c.ass"
    ass.write_text(build_ass([Cue(text="Fallback", start=0.1, end=1.5)], "bold-pop"), encoding="utf-8")
    bad = hardware.EncoderChoice(
        kind="vaapi", encoder="h264_vaapi", device="/dev/dri/does-not-exist",
        gpu_id="bad", label="Bad GPU",
    )
    monkeypatch.setattr(hardware, "select_video_encoder", lambda *a, **k: bad)
    settings = Settings(
        work_dir=real_settings.work_dir,
        model_cache_dir=real_settings.model_cache_dir,
        ffmpeg_bin=real_settings.ffmpeg_bin,
        ffprobe_bin=real_settings.ffprobe_bin,
        video_encoder="auto",
        allow_cpu_fallback=True,
    )
    out = tmp_path / "fallback.mp4"
    outcome = render.render_short(video, out, 0.0, 1.5, info, _trajectory(1.5), ass, settings)
    assert out.is_file() and out.stat().st_size > 0
    assert outcome.encoder == "libx264"
    assert outcome.fallback_reason


def test_render_explicit_bad_gpu_fails_without_silent_fallback(
    tmp_path: Path, real_settings: Settings
) -> None:
    video = _make_video(tmp_path / "src.mp4", real_settings)
    info = probe_video(video, real_settings)
    ass = tmp_path / "c.ass"
    ass.write_text(build_ass([Cue(text="No", start=0.1, end=1.5)], "bold-pop"), encoding="utf-8")
    settings = Settings(
        work_dir=real_settings.work_dir,
        model_cache_dir=real_settings.model_cache_dir,
        ffmpeg_bin=real_settings.ffmpeg_bin,
        ffprobe_bin=real_settings.ffprobe_bin,
        video_encoder="/dev/dri/does-not-exist",
        allow_cpu_fallback=True,
    )
    out = tmp_path / "bad.mp4"
    with pytest.raises(hardware.HardwareSelectionError):
        render.render_short(video, out, 0.0, 1.5, info, _trajectory(1.5), ass, settings)
    assert not out.exists()


def test_render_cancel_never_retries_cpu(tmp_path: Path, real_settings: Settings) -> None:
    video = _make_video(tmp_path / "src.mp4", real_settings)
    info = probe_video(video, real_settings)
    ass = tmp_path / "c.ass"
    ass.write_text(build_ass([Cue(text="Cancel", start=0.1, end=1.5)], "bold-pop"), encoding="utf-8")
    cancel = __import__("threading").Event()
    cancel.set()
    with pytest.raises(CancelledError):
        render.render_short(
            video, tmp_path / "c.mp4", 0.0, 1.5, info, _trajectory(1.5), ass,
            real_settings, cancel=cancel,
        )
