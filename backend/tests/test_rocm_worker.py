from __future__ import annotations

import json
import os
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from clipforge_backend import gpu_setup
from clipforge_backend.config import Settings
from clipforge_backend.errors import CancelledError
from clipforge_backend.transcription import whisper_rocm

FAKE_WORKER = textwrap.dedent(
    """
    import json, os, sys, time
    if "--probe" in sys.argv:
        print(json.dumps({
            "ok": True, "gpuCount": 1, "torch": "2.10.0+rocm7.0", "hip": "7.0",
            "devices": [{"index": 0, "name": "Fake GPU", "arch": "gfx1201"}],
        }), flush=True)
        raise SystemExit(0)
    log = os.environ.get("FAKE_WORKER_LOG")
    crash_marker = os.environ.get("FAKE_WORKER_CRASH_ONCE")
    loaded = None
    def emit(obj):
        print(json.dumps(obj), flush=True)
    def log_event(event):
        if log:
            with open(log, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(event) + "\\n")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req = json.loads(line)
        rid = req.get("id")
        cmd = req.get("cmd")
        if cmd == "ping":
            emit({"id": rid, "ok": True, "loaded": loaded is not None, "model": loaded})
        elif cmd == "unload":
            log_event({"event": "unload", "model": loaded})
            loaded = None
            emit({"id": rid, "ok": True, "loaded": False, "model": None})
        elif cmd == "transcribe":
            if crash_marker and not os.path.exists(crash_marker):
                open(crash_marker, "w").write("1")
                sys.exit(7)
            model = req.get("model")
            cold = loaded != model
            if cold:
                log_event({"event": "load", "model": model})
                loaded = model
            log_event({"event": "transcribe", "model": model, "cold": cold})
            if os.environ.get("FAKE_WORKER_SLEEP"):
                time.sleep(float(os.environ["FAKE_WORKER_SLEEP"]))
            emit({
                "id": rid, "ok": True, "model": model, "coldStart": cold,
                "loadSeconds": 0.01 if cold else 0.0, "transcribeSeconds": 0.02,
                "segments": [{"text": "hello", "start": 0.0, "end": 1.0, "words": [{"word": "hello", "start": 0.0, "end": 1.0}]}],
            })
        elif cmd == "shutdown":
            emit({"id": rid, "ok": True, "shutdown": True})
            break
    """
)


def _settings(tmp_path: Path, **kw) -> Settings:
    data = tmp_path / "data"
    s = Settings(
        data_dir=data,
        work_dir=tmp_path / "work",
        model_cache_dir=tmp_path / "models",
        whisper_rocm_cache_dir=data / "models" / "whisper-rocm",
        rocm_python=sys.executable,
        whisper_model="tiny",
        ffmpeg_bin="definitely-not-ffmpeg",
        ffprobe_bin="definitely-not-ffprobe",
        **kw,
    )
    s.ensure_dirs()
    return s


@pytest.fixture
def fake_worker(tmp_path, monkeypatch):
    script = tmp_path / "fake_worker.py"
    script.write_text(FAKE_WORKER, encoding="utf-8")
    log = tmp_path / "worker.log"
    monkeypatch.setattr(whisper_rocm, "_HELPER", script)
    monkeypatch.setenv("FAKE_WORKER_LOG", str(log))
    monkeypatch.setitem(gpu_setup.WHISPER_MODELS, "tiny", {"url": "x", "size": 4})
    monkeypatch.setitem(gpu_setup.WHISPER_MODELS, "base.en", {"url": "x", "size": 4})
    monkeypatch.setattr(whisper_rocm, "_WORKERS", {})
    monkeypatch.setattr(whisper_rocm, "_MONITOR_STARTED", False)
    yield log
    whisper_rocm.shutdown_all_workers()


def _write_model(settings: Settings, model: str) -> None:
    path = gpu_setup.model_path(settings, model)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"data")


def _events(log: Path) -> list[dict]:
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line]


def test_persistent_worker_reuses_loaded_model_and_switches_models(tmp_path, fake_worker):
    settings = _settings(tmp_path)
    _write_model(settings, "tiny")
    _write_model(settings, "base.en")
    backend = whisper_rocm.WhisperRocmBackend(settings)
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"x")

    first = backend.transcribe(wav, model="tiny")
    second = backend.transcribe(wav, model="tiny")
    switched = backend.transcribe(wav, model="base.en")
    assert first[0].text == "hello"
    assert second[0].text == "hello"
    assert switched[0].text == "hello"

    events = _events(fake_worker)
    loads = [e for e in events if e["event"] == "load"]
    assert [e["model"] for e in loads] == ["tiny", "base.en"]
    status = backend.status()["worker"]
    assert status["alive"] is True
    assert status["loaded"] is True
    assert status["loadedModel"] == "base.en"
    assert status["coldStarts"] == 2
    assert status["warmStarts"] == 1


def test_idle_unload_releases_model(tmp_path, fake_worker):
    settings = _settings(tmp_path, rocm_idle_unload_sec=1)
    _write_model(settings, "tiny")
    backend = whisper_rocm.WhisperRocmBackend(settings)
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"x")
    backend.transcribe(wav, model="tiny")
    worker = whisper_rocm._peek_worker(settings)
    assert worker is not None
    worker.unload_if_idle(time.monotonic() + 5)
    assert worker.status()["loaded"] is False
    assert any(e["event"] == "unload" for e in _events(fake_worker))


def test_cancel_kills_worker_and_raises_cancelled(tmp_path, fake_worker, monkeypatch):
    monkeypatch.setenv("FAKE_WORKER_SLEEP", "5")
    settings = _settings(tmp_path)
    _write_model(settings, "tiny")
    backend = whisper_rocm.WhisperRocmBackend(settings)
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"x")
    cancel = threading.Event()
    result: list[object] = []

    def run():
        try:
            backend.transcribe(wav, model="tiny", cancel=cancel)
        except Exception as exc:  # noqa: BLE001
            result.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    time.sleep(0.4)
    cancel.set()
    thread.join(timeout=5)
    assert result and isinstance(result[0], CancelledError)
    worker = whisper_rocm._peek_worker(settings)
    assert worker is not None
    assert worker.status()["alive"] is False


def test_worker_crash_is_recovered_once(tmp_path, fake_worker, monkeypatch):
    marker = tmp_path / "crashed"
    monkeypatch.setenv("FAKE_WORKER_CRASH_ONCE", str(marker))
    settings = _settings(tmp_path)
    _write_model(settings, "tiny")
    backend = whisper_rocm.WhisperRocmBackend(settings)
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"x")
    segments = backend.transcribe(wav, model="tiny")
    assert segments[0].text == "hello"
    assert marker.exists()
    assert backend.status()["worker"]["alive"] is True


def test_broken_external_runtime_uses_valid_managed_runtime_for_worker(
    tmp_path, fake_worker, monkeypatch
):
    from clipforge_backend import runtime_resolver

    settings = _settings(tmp_path)
    broken = tmp_path / "broken-external-python"
    broken.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    broken.chmod(0o755)
    settings.rocm_python = str(broken)
    managed = runtime_resolver.managed_runtime_python(settings)
    managed.parent.mkdir(parents=True, exist_ok=True)
    managed.write_text(
        f"#!/bin/sh\nexec {sys.executable!r} \"$@\"\n", encoding="utf-8"
    )
    managed.chmod(0o755)
    runtime_resolver.clear_probe_cache()
    _write_model(settings, "tiny")
    backend = whisper_rocm.WhisperRocmBackend(settings)
    status = backend.status()
    assert status["available"] is True
    assert status["python"] == str(managed)
    assert status["runtimeKind"] == "managed"
    assert status["configuredPython"] == str(broken)
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"x")
    segments = backend.transcribe(wav, model="tiny")
    assert segments[0].text == "hello"
    worker = whisper_rocm._peek_worker(settings)
    assert worker is not None
    assert worker.python == str(managed)
    # The broken external runtime must never be modified or executed as worker.
    assert broken.read_text(encoding="utf-8") == "#!/bin/sh\nexit 1\n"


def test_worker_modes_use_deterministic_decoding(monkeypatch):
    import argparse
    import types

    from clipforge_backend.transcription import _whisper_rocm_worker as worker

    selected: list[int] = []
    calls: list[dict] = []

    class FakeCuda:
        def is_available(self):
            return True

        def device_count(self):
            return 2

        def set_device(self, index):
            selected.append(index)

        def empty_cache(self):
            pass

    class FakeModel:
        def transcribe(self, audio, **kwargs):
            calls.append({"audio": audio, **kwargs})
            return {
                "segments": [
                    {
                        "text": "hello",
                        "start": 0.0,
                        "end": 1.0,
                        "words": [{"word": "hello", "start": 0.0, "end": 1.0}],
                    }
                ]
            }

    fake_torch = types.SimpleNamespace(
        __version__="fake-torch",
        version=types.SimpleNamespace(hip="fake-hip"),
        cuda=FakeCuda(),
    )
    fake_whisper = types.SimpleNamespace(load_model=lambda *a, **k: FakeModel())
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "whisper", fake_whisper)

    verified = worker.verify(
        argparse.Namespace(model="base.en", cache_dir="/tmp/cache", device_index=1)
    )
    assert verified["ok"] is True
    one_shot = worker.transcribe(
        argparse.Namespace(
            audio="/tmp/a.wav", model="base.en", cache_dir="/tmp/cache", device_index=1
        )
    )
    assert one_shot["segments"][0]["words"]
    state = worker._ServeState("/tmp/cache", 1)
    served = state.handle(
        {"cmd": "transcribe", "audio": "/tmp/a.wav", "model": "base.en"}
    )
    assert served["ok"] is True
    assert served["segments"][0]["words"]

    assert selected and all(index == 1 for index in selected)
    assert len(calls) == 3
    for call in calls:
        assert call["temperature"] == 0.0
        assert call["condition_on_previous_text"] is True
        assert call["fp16"] is True
    assert calls[1]["word_timestamps"] is True
    assert calls[2]["word_timestamps"] is True
