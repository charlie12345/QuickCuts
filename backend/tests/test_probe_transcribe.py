from __future__ import annotations

import shutil
import subprocess
import threading
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from clipforge_backend import engines, proc, transcribe
from clipforge_backend.config import Settings
from clipforge_backend.errors import CancelledError, PipelineError, ProbeError
from clipforge_backend.probe import probe_video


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


def _install_fake_cpu_model(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, data: bytes = b"weights"
) -> Path:
    import hashlib

    monkeypatch.setitem(
        engines.WHISPER_MODELS,
        settings.whisper_model,
        {
            "repo": f"Systran/faster-whisper-{settings.whisper_model}",
            "revision": "testrev",
            "files": {
                "model.bin": {
                    "size": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
            },
        },
    )
    repo = settings.model_cache_dir / (
        f"models--Systran--faster-whisper-{settings.whisper_model}"
    )
    snap = repo / "snapshots" / "testrev"
    snap.mkdir(parents=True)
    (repo / "refs").mkdir()
    (repo / "refs" / "main").write_text("testrev", encoding="utf-8")
    (snap / "model.bin").write_bytes(data)
    return snap


@pytest.fixture
def video_with_audio(tmp_path: Path, real_settings: Settings) -> Path:
    out = tmp_path / "with_audio.mp4"
    subprocess.run(
        [
            real_settings.ffmpeg_bin,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=2:size=320x240:rate=30",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=2",
            "-shortest",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(out),
        ],
        check=True,
        capture_output=True,
    )
    return out


@pytest.fixture
def silent_video(tmp_path: Path, real_settings: Settings) -> Path:
    out = tmp_path / "silent.mp4"
    subprocess.run(
        [
            real_settings.ffmpeg_bin,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=2:size=320x240:rate=30",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(out),
        ],
        check=True,
        capture_output=True,
    )
    return out


def test_probe_generated_video(video_with_audio: Path, real_settings: Settings):
    info = probe_video(video_with_audio, real_settings)
    assert abs(info.duration_sec - 2.0) <= 0.2
    assert info.width == 320
    assert info.height == 240
    assert info.fps > 0
    assert info.has_audio is True


def test_probe_silent_video_has_no_audio(silent_video: Path, real_settings: Settings):
    info = probe_video(silent_video, real_settings)
    assert info.has_audio is False
    assert info.width == 320
    assert info.height == 240


def test_probe_invalid_file_raises(tmp_path: Path, real_settings: Settings):
    bad = tmp_path / "not_a_video.txt"
    bad.write_text("hello, not a video")
    with pytest.raises(ProbeError):
        probe_video(bad, real_settings)


def test_transcribe_silent_video_returns_empty(
    silent_video: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
):
    def fail_model(*args, **kwargs):
        raise AssertionError("WhisperModel should not be constructed for silent video")

    monkeypatch.setattr(transcribe, "WhisperModel", fail_model)
    result = transcribe.transcribe(silent_video, real_settings, real_settings.work_dir)
    assert result == []


def test_transcribe_maps_whisper_segments(
    video_with_audio: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
):
    created: dict = {}

    class FakeWhisperModel:
        def __init__(self, model_size_or_path, **kwargs):
            created["model"] = model_size_or_path
            created["kwargs"] = kwargs

        def transcribe(self, audio, **kwargs):
            created["audio"] = audio
            created["transcribe_kwargs"] = kwargs
            words = [
                SimpleNamespace(word=" Hello", start=0.1, end=0.4),
                SimpleNamespace(word=" world", start=0.5, end=0.9),
            ]
            segments = [
                SimpleNamespace(text=" Hello world", start=0.1, end=0.9, words=words)
            ]
            return iter(segments), SimpleNamespace(language="en")

    import faster_whisper.audio as fw_audio

    def fail_decode_audio(*args, **kwargs):
        raise AssertionError("faster_whisper.audio.decode_audio must not be called")

    monkeypatch.setattr(fw_audio, "decode_audio", fail_decode_audio)
    monkeypatch.setattr(transcribe, "WhisperModel", FakeWhisperModel)
    snapshot = _install_fake_cpu_model(real_settings, monkeypatch)
    # This test mocks the CPU faster-whisper path; do not let an available
    # ROCm runtime from the caller's environment change backend selection.
    real_settings.transcription_backend = "cpu"
    result = transcribe.transcribe(video_with_audio, real_settings, real_settings.work_dir)

    audio = created["audio"]
    assert isinstance(audio, np.ndarray)
    assert audio.dtype == np.float32
    assert audio.ndim == 1
    assert audio.size > 0
    assert float(np.max(np.abs(audio))) <= 1.0
    assert created["model"] == str(snapshot)
    assert created["kwargs"]["device"] == "auto"
    assert created["kwargs"]["compute_type"] == "int8"
    assert created["kwargs"]["download_root"] == str(real_settings.model_cache_dir)
    assert created["kwargs"]["local_files_only"] is True
    assert created["transcribe_kwargs"]["word_timestamps"] is True
    assert created["transcribe_kwargs"]["vad_filter"] is True

    assert len(result) == 1
    seg = result[0]
    assert seg.text == "Hello world"
    assert seg.start == 0.1
    assert seg.end == 0.9
    assert len(seg.words) == 2
    assert seg.words[0].text == "Hello"
    assert seg.words[0].start == 0.1
    assert seg.words[0].end == 0.4
    assert seg.words[1].text == "world"
    assert seg.words[1].start == 0.5
    assert seg.words[1].end == 0.9


def test_transcribe_cpu_missing_model_fails_closed_with_gui_instructions(
    video_with_audio: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
):
    def fail_model(*args, **kwargs):
        raise AssertionError("WhisperModel must not be constructed without a verified model")

    monkeypatch.setattr(transcribe, "WhisperModel", fail_model)
    real_settings.transcription_backend = "cpu"
    with pytest.raises(PipelineError, match="Engines in QuickCuts"):
        transcribe.transcribe(video_with_audio, real_settings, real_settings.work_dir)


def test_transcribe_cpu_corrupt_model_fails_closed_with_gui_instructions(
    video_with_audio: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
):
    snapshot = _install_fake_cpu_model(real_settings, monkeypatch)
    (snapshot / "model.bin").write_bytes(b"corrupt")

    def fail_model(*args, **kwargs):
        raise AssertionError("WhisperModel must not be constructed for a corrupt model")

    monkeypatch.setattr(transcribe, "WhisperModel", fail_model)
    real_settings.transcription_backend = "cpu"
    with pytest.raises(PipelineError, match="Engines in QuickCuts"):
        transcribe.transcribe(video_with_audio, real_settings, real_settings.work_dir)


def test_transcribe_empty_wav_returns_empty(
    video_with_audio: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
):
    wav_path = real_settings.work_dir / f"{video_with_audio.name}.wav"
    with wave.open(str(wav_path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"")

    assert transcribe.load_wav_float32(wav_path).size == 0

    def fail_model(*args, **kwargs):
        raise AssertionError("WhisperModel should not be constructed for empty audio")

    monkeypatch.setattr(transcribe, "extract_audio", lambda *a, **k: None)
    monkeypatch.setattr(transcribe, "WhisperModel", fail_model)
    result = transcribe.transcribe(video_with_audio, real_settings, real_settings.work_dir)
    assert result == []


def test_transcribe_real_whisper_with_cached_model(
    video_with_audio: Path, real_settings: Settings
):
    cache_dir = real_settings.model_cache_dir
    cached = cache_dir / "models--Systran--faster-whisper-base.en" / "snapshots"
    if not cached.exists() or not any(cached.iterdir()):
        pytest.skip("faster-whisper base.en model not cached offline")

    settings = real_settings
    result = transcribe.transcribe(video_with_audio, settings, settings.work_dir)
    assert isinstance(result, list)
    for seg in result:
        assert isinstance(seg.text, str)
        assert seg.end >= seg.start


def test_probe_timeout_raises_probe_error(
    video_with_audio: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
):
    def fake_run(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="ffprobe", timeout=60)

    monkeypatch.setattr("clipforge_backend.probe.subprocess.run", fake_run)
    with pytest.raises(ProbeError):
        probe_video(video_with_audio, real_settings)


def test_extract_audio_timeout_raises_pipeline_error(
    video_with_audio: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
):
    from clipforge_backend.errors import PipelineError

    def fake_run(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="ffmpeg", timeout=120)

    monkeypatch.setattr(transcribe.subprocess, "run", fake_run)
    with pytest.raises(PipelineError):
        transcribe.extract_audio(video_with_audio, real_settings.work_dir / "a.wav", real_settings)


def _install_fake_popen(monkeypatch, cancel_event, captured):
    class FakeProc:
        def __init__(self, cmd, **kwargs):
            captured["cmd"] = cmd
            captured["proc"] = self
            self.returncode = None
            self.terminated = False
            self.killed = False
            self.stdout = None
            self.stderr = None

        def communicate(self, timeout=None):
            if self.terminated or self.killed:
                return ("", "")
            cancel_event.set()
            raise subprocess.TimeoutExpired(cmd="fake", timeout=timeout)

        def poll(self):
            return self.returncode

        def terminate(self):
            self.terminated = True
            self.returncode = -15

        def kill(self):
            self.killed = True
            self.returncode = -9

        def wait(self, timeout=None):
            return self.returncode if self.returncode is not None else -15

    monkeypatch.setattr(proc.subprocess, "Popen", FakeProc)


def test_probe_cancel_terminates_subprocess(
    video_with_audio: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
):
    cancel = threading.Event()
    captured: dict = {}
    _install_fake_popen(monkeypatch, cancel, captured)
    with pytest.raises(CancelledError):
        probe_video(video_with_audio, real_settings, cancel=cancel)
    assert captured["proc"].terminated is True


def test_extract_audio_cancel_terminates_subprocess(
    video_with_audio: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
):
    cancel = threading.Event()
    captured: dict = {}
    _install_fake_popen(monkeypatch, cancel, captured)
    with pytest.raises(CancelledError):
        transcribe.extract_audio(
            video_with_audio,
            real_settings.work_dir / "a.wav",
            real_settings,
            cancel=cancel,
        )
    assert captured["proc"].terminated is True


def test_run_command_timeout_with_cancel_event(monkeypatch: pytest.MonkeyPatch):
    cancel = threading.Event()

    class HangingProc:
        returncode = None
        stdout = None
        stderr = None

        def communicate(self, timeout=None):
            raise subprocess.TimeoutExpired(cmd="fake", timeout=timeout)

        def poll(self):
            return None

        def terminate(self):
            self.returncode = -15

        def kill(self):
            self.returncode = -9

        def wait(self, timeout=None):
            return self.returncode if self.returncode is not None else -15

    monkeypatch.setattr(proc.subprocess, "Popen", lambda *a, **k: HangingProc())
    with pytest.raises(subprocess.TimeoutExpired):
        proc.run_command(["fake"], timeout=0.01, cancel=cancel)
