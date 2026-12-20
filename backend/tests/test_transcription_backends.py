from __future__ import annotations

import os
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from clipforge_backend import transcribe
from clipforge_backend.config import Settings
from clipforge_backend.errors import CancelledError, PipelineError
from clipforge_backend.transcription import (
    Segment,
    Word,
    get_backend_status,
    resolve_backend,
    transcribe_with_backend,
)
from clipforge_backend.transcription.base import TranscriptionBackend


def _settings(tmp_path: Path, **kw) -> Settings:
    base = dict(
        work_dir=tmp_path / "work",
        model_cache_dir=tmp_path / "models",
        whisper_rocm_cache_dir=tmp_path / "rocm-models",
        ffmpeg_bin="definitely-not-ffmpeg",
        ffprobe_bin="definitely-not-ffprobe",
    )
    base.update(kw)
    s = Settings(**base)
    s.ensure_dirs()
    return s


def test_auto_selects_cpu_when_rocm_runtime_missing(tmp_path: Path):
    settings = _settings(tmp_path, rocm_python=str(tmp_path / "missing-python"))
    selection = resolve_backend(settings)
    assert selection.backend.name == "faster-whisper-cpu"
    assert selection.fallback_reason


def test_explicit_rocm_missing_runtime_raises(tmp_path: Path):
    settings = _settings(tmp_path, transcription_backend="rocm", rocm_python=str(tmp_path / "missing"))
    with pytest.raises(PipelineError):
        resolve_backend(settings)


def test_auto_falls_back_to_cpu_when_gpu_backend_raises(tmp_path: Path, monkeypatch):
    settings = _settings(tmp_path)
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"x")

    class FakeGpu(TranscriptionBackend):
        name = "whisper-rocm"
        device_kind = "gpu"

        def is_available(self):
            return True

        def status(self):
            return {"name": self.name, "available": True}

        def transcribe(self, audio, *, model, cancel=None):
            raise PipelineError("hip out of memory")

    class FakeCpu(TranscriptionBackend):
        name = "faster-whisper-cpu"
        device_kind = "cpu"

        def is_available(self):
            return True

        def status(self):
            return {"name": self.name, "available": True}

        def transcribe(self, audio, *, model, cancel=None):
            return [Segment(text="cpu", start=0, end=1, words=[Word("cpu", 0, 1)])]

    from clipforge_backend.transcription import manager

    monkeypatch.setattr(manager, "_rocm", lambda s: FakeGpu())
    monkeypatch.setattr(manager, "_cpu", lambda s: FakeCpu())
    segments, selection = transcribe_with_backend(wav, settings)
    assert segments[0].text == "cpu"
    assert selection.backend.name == "faster-whisper-cpu"
    assert "hip out of memory" in (selection.fallback_reason or "")


def test_cancel_during_gpu_transcription_never_falls_back(tmp_path: Path, monkeypatch):
    settings = _settings(tmp_path)
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"x")
    cancel = threading.Event()
    cancel.set()

    class FakeGpu(TranscriptionBackend):
        name = "whisper-rocm"
        device_kind = "gpu"
        def is_available(self): return True
        def status(self): return {}
        def transcribe(self, audio, *, model, cancel=None):
            raise CancelledError("cancelled")

    class FailCpu(TranscriptionBackend):
        name = "faster-whisper-cpu"
        device_kind = "cpu"
        def is_available(self): return True
        def status(self): return {}
        def transcribe(self, audio, *, model, cancel=None):
            raise AssertionError("CPU fallback must not run after cancellation")

    from clipforge_backend.transcription import manager
    monkeypatch.setattr(manager, "_rocm", lambda s: FakeGpu())
    monkeypatch.setattr(manager, "_cpu", lambda s: FailCpu())
    with pytest.raises(CancelledError):
        transcribe_with_backend(wav, settings, cancel=cancel)


def test_status_lists_cpu_and_rocm_backends(tmp_path: Path):
    settings = _settings(tmp_path, rocm_python=str(tmp_path / "missing"))
    status = get_backend_status(settings)
    names = [b["name"] for b in status["backends"]]
    assert names == ["faster-whisper-cpu", "whisper-rocm"]
    assert status["selected"]["backend"] == "faster-whisper-cpu"


def test_real_rocm_gpu_transcription_when_runtime_configured(tmp_path: Path):
    python = os.environ.get("QUICKCUTS_ROCM_PYTHON")
    if not python or not Path(python).exists():
        pytest.skip("QUICKCUTS_ROCM_PYTHON not configured")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg not available")
    cache = os.environ.get("QUICKCUTS_WHISPER_ROCM_CACHE")
    if not cache:
        pytest.skip("QUICKCUTS_WHISPER_ROCM_CACHE not configured")
    wav = tmp_path / "tone.wav"
    subprocess.run(
        [ffmpeg, "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
         "-ar", "16000", "-ac", "1", str(wav)],
        check=True, capture_output=True,
    )
    settings = _settings(
        tmp_path,
        transcription_backend="rocm",
        rocm_python=python,
        whisper_rocm_cache_dir=Path(cache),
        whisper_model="tiny",
    )
    selection = resolve_backend(settings)
    assert selection.backend.name == "whisper-rocm"
    status = selection.backend.status()
    assert status["available"] is True
    assert status["gpuCount"] >= 1
    segments = selection.backend.transcribe(wav, model="tiny")
    assert isinstance(segments, list)


def test_real_rocm_transcription_falls_back_from_broken_external_to_managed(
    tmp_path: Path,
):
    python = os.environ.get("QUICKCUTS_ROCM_PYTHON")
    if not python or not Path(python).exists():
        pytest.skip("QUICKCUTS_ROCM_PYTHON not configured")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg not available")
    cache = os.environ.get("QUICKCUTS_WHISPER_ROCM_CACHE")
    if not cache or not (Path(cache) / "tiny.pt").is_file():
        pytest.skip("QUICKCUTS_WHISPER_ROCM_CACHE with tiny.pt not configured")
    from clipforge_backend import runtime_resolver

    broken = tmp_path / "broken-external-python"
    broken.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    broken.chmod(0o755)
    data = tmp_path / "data"
    settings = _settings(
        tmp_path,
        data_dir=data,
        transcription_backend="rocm",
        rocm_python=str(broken),
        whisper_rocm_cache_dir=Path(cache),
        whisper_model="tiny",
    )
    managed = runtime_resolver.managed_runtime_python(settings)
    managed.parent.mkdir(parents=True, exist_ok=True)
    managed.write_text(
        f"#!/bin/sh\nexec {python!r} \"$@\"\n", encoding="utf-8"
    )
    managed.chmod(0o755)
    runtime_resolver.clear_probe_cache()
    wav = tmp_path / "speech.wav"
    source = Path(os.environ.get("QUICKCUTS_REAL_SPEECH_WAV", str(tmp_path / "jfk-16k.wav")))
    if source.is_file():
        shutil.copyfile(source, wav)
    else:
        subprocess.run(
            [ffmpeg, "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
             "-ar", "16000", "-ac", "1", str(wav)],
            check=True, capture_output=True,
        )
    selection = resolve_backend(settings)
    assert selection.backend.name == "whisper-rocm"
    status = selection.backend.status()
    assert status["available"] is True
    assert status["python"] == str(managed)
    assert status["runtimeKind"] == "managed"
    assert status["gpuCount"] >= 1
    segments = selection.backend.transcribe(wav, model="tiny")
    assert isinstance(segments, list)
    assert segments, "real GPU transcription returned no segments"
    assert broken.read_text(encoding="utf-8") == "#!/bin/sh\nexit 1\n"


@pytest.mark.parametrize("device_index", ["0", "1"])
def test_real_rocm_word_timestamps_on_each_gpu_without_fallback(
    tmp_path: Path, device_index: str
):
    python = os.environ.get("QUICKCUTS_ROCM_PYTHON")
    if not python or not Path(python).exists():
        pytest.skip("QUICKCUTS_ROCM_PYTHON not configured")
    cache = os.environ.get("QUICKCUTS_WHISPER_ROCM_CACHE")
    if not cache or not (Path(cache) / "base.en.pt").is_file():
        pytest.skip("QUICKCUTS_WHISPER_ROCM_CACHE with base.en.pt not configured")
    audio = os.environ.get("QUICKCUTS_REAL_SPEECH_WAV")
    if not audio or not Path(audio).is_file():
        pytest.skip("QUICKCUTS_REAL_SPEECH_WAV not configured")
    settings = _settings(
        tmp_path,
        transcription_backend="rocm",
        rocm_python=python,
        whisper_rocm_cache_dir=Path(cache),
        whisper_model="base.en",
        rocm_device=device_index,
        allow_transcription_fallback=False,
    )
    selection = resolve_backend(settings)
    assert selection.backend.name == "whisper-rocm"
    status = selection.backend.status()
    assert status["available"] is True
    assert status["deviceIndex"] == device_index
    segments = selection.backend.transcribe(Path(audio), model="base.en")
    assert segments, "real GPU transcription returned no segments"
    words = [word for segment in segments for word in segment.words]
    assert words, "real GPU transcription returned no word timestamps"
    text = " ".join(segment.text for segment in segments).lower()
    assert "fellow americans" in text


def test_real_rocm_one_shot_and_verify_on_device_1(tmp_path: Path):
    python = os.environ.get("QUICKCUTS_ROCM_PYTHON")
    if not python or not Path(python).exists():
        pytest.skip("QUICKCUTS_ROCM_PYTHON not configured")
    cache = os.environ.get("QUICKCUTS_WHISPER_ROCM_CACHE")
    if not cache or not (Path(cache) / "base.en.pt").is_file():
        pytest.skip("QUICKCUTS_WHISPER_ROCM_CACHE with base.en.pt not configured")
    audio = os.environ.get("QUICKCUTS_REAL_SPEECH_WAV")
    if not audio or not Path(audio).is_file():
        pytest.skip("QUICKCUTS_REAL_SPEECH_WAV not configured")
    helper = Path(__file__).resolve().parents[1] / "clipforge_backend" / "transcription" / "_whisper_rocm_worker.py"
    verify = subprocess.run(
        [python, str(helper), "--verify", "--model", "base.en", "--cache-dir", cache, "--device-index", "1"],
        capture_output=True, text=True, timeout=240, check=False,
    )
    assert verify.returncode == 0, verify.stderr
    verify_payload = __import__("json").loads(verify.stdout.strip().splitlines()[-1])
    assert verify_payload["ok"] is True
    assert verify_payload["device"] == "cuda:1"

    one_shot = subprocess.run(
        [python, str(helper), "--audio", audio, "--model", "base.en", "--cache-dir", cache, "--device-index", "1"],
        capture_output=True, text=True, timeout=240, check=False,
    )
    assert one_shot.returncode == 0, one_shot.stderr
    payload = __import__("json").loads(one_shot.stdout.strip().splitlines()[-1])
    assert payload["device"] == "cuda:1"
    assert payload["segments"]
    assert any(seg.get("words") for seg in payload["segments"])
    assert "fellow americans" in " ".join(seg["text"] for seg in payload["segments"]).lower()


def test_worker_env_limits_crash_dumps(tmp_path: Path):
    from clipforge_backend.transcription import whisper_rocm

    settings = _settings(tmp_path)
    env = whisper_rocm._worker_env(settings)
    assert env["HSA_DISABLE_COREDUMP_ON_EXCEPTION"] == "1"
    assert env["HSA_ENABLE_LIGHTWEIGHT_COREDUMP"] == "0"


@pytest.mark.parametrize("device_index", ["0", "1"])
def test_real_rocm_repeated_runs_are_deterministic_on_each_gpu(
    tmp_path: Path, device_index: str
):
    python = os.environ.get("QUICKCUTS_ROCM_PYTHON")
    if not python or not Path(python).exists():
        pytest.skip("QUICKCUTS_ROCM_PYTHON not configured")
    cache = os.environ.get("QUICKCUTS_WHISPER_ROCM_CACHE")
    if not cache or not (Path(cache) / "base.en.pt").is_file():
        pytest.skip("QUICKCUTS_WHISPER_ROCM_CACHE with base.en.pt not configured")
    audio = os.environ.get("QUICKCUTS_REAL_SPEECH_WAV")
    if not audio or not Path(audio).is_file():
        pytest.skip("QUICKCUTS_REAL_SPEECH_WAV not configured")
    settings = _settings(
        tmp_path,
        transcription_backend="rocm",
        rocm_python=python,
        whisper_rocm_cache_dir=Path(cache),
        whisper_model="base.en",
        rocm_device=device_index,
        allow_transcription_fallback=False,
    )
    selection = resolve_backend(settings)
    assert selection.backend.name == "whisper-rocm"
    texts = []
    for _ in range(3):
        segments = selection.backend.transcribe(Path(audio), model="base.en")
        assert segments, "real GPU transcription returned no segments"
        words = [word for segment in segments for word in segment.words]
        assert words, "real GPU transcription returned no word timestamps"
        text = " ".join(segment.text for segment in segments).strip()
        assert "fellow americans" in text.lower()
        texts.append(text)
    assert len(set(texts)) == 1, f"non-deterministic transcriptions: {texts}"
