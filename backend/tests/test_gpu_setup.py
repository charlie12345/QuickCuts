from __future__ import annotations

import errno
import hashlib
import io
import os
import threading
import time
from pathlib import Path

import pytest

from clipforge_backend import gpu_setup
from clipforge_backend.config import Settings


def _settings(tmp_path: Path, model: str = "tiny") -> Settings:
    data = tmp_path / "data"
    s = Settings(
        data_dir=data,
        work_dir=tmp_path / "work",
        model_cache_dir=tmp_path / "models",
        whisper_rocm_cache_dir=data / "models" / "whisper-rocm",
        rocm_python=str(data / "runtimes" / "rocm-whisper" / "bin" / "python3.12"),
        whisper_model=model,
        ffmpeg_bin="definitely-not-ffmpeg",
        ffprobe_bin="definitely-not-ffprobe",
    )
    s.ensure_dirs()
    return s


def _wait_for(predicate, timeout: float = 5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.02)
    return predicate()


def test_status_reports_actual_sizes_and_disk_requirements(tmp_path, monkeypatch):
    settings = _settings(tmp_path, "base.en")
    monkeypatch.setattr(gpu_setup, "_gpu_info", lambda s: {
        "detected": True, "count": 1, "names": ["AMD Radeon AI PRO R9700"],
        "devices": [],
    })
    monkeypatch.setattr(gpu_setup, "_probe_runtime", lambda s, use_cache=True: {"ok": False})
    monkeypatch.setattr(gpu_setup.shutil, "disk_usage", lambda p: type("D", (), {
        "free": 50_000_000_000, "total": 100_000_000_000,
    })())
    status = gpu_setup.gpu_setup_status(settings)
    assert status["status"] == "missing"
    assert status["ready"] is False
    assert status["model"]["downloadBytes"] == gpu_setup.WHISPER_MODELS["base.en"]["size"]
    assert status["runtime"]["downloadBytes"] == gpu_setup.ROCM_RUNTIME_DOWNLOAD_BYTES
    assert status["requirements"]["downloadBytes"] == (
        gpu_setup.ROCM_RUNTIME_DOWNLOAD_BYTES + gpu_setup.WHISPER_MODELS["base.en"]["size"]
    )
    assert status["requirements"]["diskBytes"] >= gpu_setup.ROCM_RUNTIME_DISK_BYTES
    assert status["requirements"]["enoughDisk"] is True
    assert status["canInstall"] is True


def test_status_reports_unsupported_when_no_amd_gpu(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    monkeypatch.setattr(gpu_setup, "_gpu_info", lambda s: {
        "detected": False, "count": 0, "names": [], "devices": [],
    })
    status = gpu_setup.gpu_setup_status(settings)
    assert status["status"] == "unsupported"
    assert status["ready"] is False
    assert status["canInstall"] is False
    assert "CPU" in (status["error"] or "")


def test_install_flow_verifies_real_inference_before_ready(tmp_path, monkeypatch):
    settings = _settings(tmp_path, "tiny")
    monkeypatch.setitem(gpu_setup.WHISPER_MODELS, "tiny", {
        "url": "https://example.invalid/" + hashlib.sha256(b"data").hexdigest() + "/tiny.pt",
        "size": 4,
    })
    monkeypatch.setattr(gpu_setup, "_gpu_info", lambda s: {
        "detected": True, "count": 1, "names": ["AMD GPU"], "devices": [],
    })
    monkeypatch.setattr(gpu_setup.shutil, "disk_usage", lambda p: type("D", (), {
        "free": 50_000_000_000, "total": 100_000_000_000,
    })())
    calls: list[str] = []

    def fake_install_runtime(settings, state, final_dir):
        calls.append("runtime")
        python = final_dir / "bin" / "python3.12"
        python.parent.mkdir(parents=True, exist_ok=True)
        python.write_text("#!/bin/sh\n", encoding="utf-8")
        python.chmod(0o755)
        gpu_setup._update_progress(state, 95.0)

    def fake_download_model(settings, model, state):
        calls.append("model")
        path = gpu_setup.model_path(settings, model)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"data")
        gpu_setup._update_progress(state, 98.0, downloaded=4)

    def fake_verify(settings, model, state):
        calls.append("verify")
        return {"ok": True, "device": "cuda:0", "torch": "2.10.0+rocm7.0", "hip": "7.0"}

    monkeypatch.setattr(gpu_setup, "_install_runtime", fake_install_runtime)
    monkeypatch.setattr(gpu_setup, "_download_model", fake_download_model)
    monkeypatch.setattr(gpu_setup, "_verify_inference", fake_verify)
    monkeypatch.setattr(gpu_setup, "_probe_runtime", lambda s, use_cache=True: {
        "ok": True, "gpuCount": 1, "torch": "2.10.0+rocm7.0", "hip": "7.0", "devices": [],
    })

    gpu_setup.start_gpu_setup(settings)
    status = _wait_for(lambda: (s := gpu_setup.gpu_setup_status(settings))["ready"] and s)
    assert status, gpu_setup.gpu_setup_status(settings)
    assert calls == ["runtime", "model", "verify"]
    assert status["status"] == "ready"
    assert status["model"]["verified"] is True
    marker = gpu_setup._read_marker(settings)
    assert "tiny" in marker["models"]


def test_cancel_stops_install_and_cleans_staging(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    monkeypatch.setattr(gpu_setup, "_gpu_info", lambda s: {
        "detected": True, "count": 1, "names": ["AMD GPU"], "devices": [],
    })
    monkeypatch.setattr(gpu_setup.shutil, "disk_usage", lambda p: type("D", (), {
        "free": 50_000_000_000, "total": 100_000_000_000,
    })())
    started = threading.Event()

    def slow_install(settings, state, final_dir):
        staging = final_dir.parent / ".rocm-whisper-test"
        staging.mkdir(parents=True, exist_ok=True)
        state.staging_dir = staging
        started.set()
        while not state.cancel_event.is_set():
            time.sleep(0.01)
        raise gpu_setup._Cancelled()

    monkeypatch.setattr(gpu_setup, "_install_runtime", slow_install)
    gpu_setup.start_gpu_setup(settings)
    assert started.wait(2.0)
    gpu_setup.cancel_gpu_setup(settings)
    status = gpu_setup.gpu_setup_status(settings)
    assert status["status"] == "missing"
    assert not (gpu_setup.runtime_dir(settings).parent / ".rocm-whisper-test").exists()


def test_model_download_streams_verifies_sha_and_reports_bytes(tmp_path, monkeypatch):
    settings = _settings(tmp_path, "tiny")
    payload = b"x" * 1024
    sha = hashlib.sha256(payload).hexdigest()
    monkeypatch.setitem(gpu_setup.WHISPER_MODELS, "tiny", {
        "url": f"https://example.invalid/{sha}/tiny.pt",
        "size": len(payload),
    })

    class FakeResponse(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(gpu_setup.urllib.request, "urlopen", lambda req, timeout=60: FakeResponse(payload))
    state = gpu_setup._GpuSetupState()
    gpu_setup._download_model(settings, "tiny", state)
    target = gpu_setup.model_path(settings, "tiny")
    assert target.read_bytes() == payload
    assert state.downloaded_bytes == len(payload)
    assert state.progress >= 99.0


def test_model_download_rejects_bad_sha(tmp_path, monkeypatch):
    settings = _settings(tmp_path, "tiny")
    payload = b"x" * 1024
    monkeypatch.setitem(gpu_setup.WHISPER_MODELS, "tiny", {
        "url": "https://example.invalid/" + "0" * 64 + "/tiny.pt",
        "size": len(payload),
    })

    class FakeResponse(io.BytesIO):
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False

    monkeypatch.setattr(gpu_setup.urllib.request, "urlopen", lambda req, timeout=60: FakeResponse(payload))
    state = gpu_setup._GpuSetupState()
    with pytest.raises(RuntimeError, match="SHA-256"):
        gpu_setup._download_model(settings, "tiny", state)
    assert not gpu_setup.model_path(settings, "tiny").exists()
    assert not list(gpu_setup.model_path(settings, "tiny").parent.glob("*.partial-*"))


def test_gpu_setup_api_endpoints(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from clipforge_backend.main import create_app

    settings = _settings(tmp_path)
    monkeypatch.setattr(gpu_setup, "_gpu_info", lambda s: {
        "detected": False, "count": 0, "names": [], "devices": [],
    })
    client = TestClient(create_app(settings))
    resp = client.get("/api/gpu-setup")
    assert resp.status_code == 200
    assert resp.json()["status"] == "unsupported"
    assert client.post("/api/gpu-setup/install").status_code == 200
    assert client.post("/api/gpu-setup/cancel").status_code == 200


def test_worker_env_does_not_remap_selected_gpu_index(tmp_path, monkeypatch):
    from clipforge_backend.transcription import whisper_rocm

    settings = _settings(tmp_path)
    monkeypatch.delenv("HIP_VISIBLE_DEVICES", raising=False)
    monkeypatch.delenv("PYTORCH_ROCM_ARCH", raising=False)
    for env in (gpu_setup._worker_env(settings), whisper_rocm._worker_env(settings)):
        assert "HIP_VISIBLE_DEVICES" not in env
        assert "PYTORCH_ROCM_ARCH" not in env
    monkeypatch.setenv("HIP_VISIBLE_DEVICES", "1")
    assert gpu_setup._worker_env(settings)["HIP_VISIBLE_DEVICES"] == "1"
    assert whisper_rocm._worker_env(settings)["HIP_VISIBLE_DEVICES"] == "1"


def test_worker_env_exposes_managed_ffmpeg_directory(tmp_path, monkeypatch):
    from clipforge_backend.transcription import whisper_rocm

    settings = _settings(tmp_path)
    managed = tmp_path / "managed-ffmpeg" / "ffmpeg"
    managed.parent.mkdir(parents=True)
    managed.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    managed.chmod(0o755)
    settings.ffmpeg_bin = str(managed)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    for env in (gpu_setup._worker_env(settings), whisper_rocm._worker_env(settings)):
        assert env["PATH"].split(os.pathsep)[0] == str(managed.parent)


def test_progress_bytes_never_exceed_reported_total(tmp_path):
    state = gpu_setup._GpuSetupState(total_bytes=1000)
    gpu_setup._update_progress(state, 50.0, downloaded=2500)
    assert state.downloaded_bytes == 1000
    assert state.progress == 50.0


def test_external_runtime_is_read_only_and_records_live_in_data(tmp_path, monkeypatch):
    external = tmp_path / "external-runtime"
    python = external / "bin" / "python3.12"
    python.parent.mkdir(parents=True)
    python.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    python.chmod(0o755)
    sentinel = external / "SENTINEL.txt"
    sentinel.write_text("do not touch", encoding="utf-8")
    settings = _settings(tmp_path)
    settings.rocm_python = str(python)
    monkeypatch.setattr(gpu_setup, "_gpu_info", lambda s: {
        "detected": True, "count": 1, "names": ["AMD GPU"], "devices": [],
    })
    monkeypatch.setattr(gpu_setup, "_probe_runtime", lambda s, use_cache=True: {
        "ok": True, "gpuCount": 1, "torch": "2.10.0+rocm7.0", "hip": "7.0",
        "devices": [{"index": 0, "name": "AMD GPU", "arch": "gfx1201"}],
    })
    monkeypatch.setattr(gpu_setup.shutil, "disk_usage", lambda p: type("D", (), {
        "free": 50_000_000_000, "total": 100_000_000_000,
    })())
    monkeypatch.setitem(gpu_setup.WHISPER_MODELS, "tiny", {
        "url": "https://example.invalid/" + hashlib.sha256(b"data").hexdigest() + "/tiny.pt",
        "size": 4,
    })
    model = gpu_setup.model_path(settings, "tiny")
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_bytes(b"data")
    monkeypatch.setattr(gpu_setup, "_verify_inference", lambda s, m, st: {
        "ok": True, "device": "cuda:0", "torch": "2.10.0+rocm7.0", "hip": "7.0",
        "deviceName": "AMD GPU",
    })
    gpu_setup.start_gpu_setup(settings)
    status = _wait_for(lambda: (s := gpu_setup.gpu_setup_status(settings))["ready"] and s)
    assert status, gpu_setup.gpu_setup_status(settings)
    assert status["runtime"]["external"] is True
    assert sentinel.read_text(encoding="utf-8") == "do not touch"
    assert not (external / "gpu-verification.json").exists()
    assert (settings.data_dir / "gpu-verification.json").is_file()
    assert not gpu_setup.managed_runtime_dir(settings).exists()


def test_unmarked_managed_root_is_refused_and_symlink_escape_rejected(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    root = gpu_setup.managed_root(settings)
    root.mkdir(parents=True)
    (root / "someone-elses-file").write_text("keep", encoding="utf-8")
    ok, problem = gpu_setup._managed_root_owned(settings)
    assert ok is False and "unmarked" in (problem or "").lower()
    with pytest.raises(RuntimeError):
        gpu_setup._ensure_managed_root(settings)
    assert (root / "someone-elses-file").read_text(encoding="utf-8") == "keep"

    # A symlinked runtime directory must be rejected even with a valid root marker.
    other = tmp_path / "outside"
    other.mkdir()
    (other / "bin").mkdir()
    (other / "bin" / "python3.12").write_text("#!/bin/sh\n", encoding="utf-8")
    gpu_setup._write_json_atomic(
        gpu_setup._managed_root_marker_path(settings),
        {"schema": gpu_setup.MANAGED_ROOT_SCHEMA, "kind": "quickcuts-managed-runtimes"},
    )
    (root / "someone-elses-file").unlink()
    (root / "rocm-whisper").symlink_to(other, target_is_directory=True)
    assert gpu_setup._runtime_kind(settings, gpu_setup.managed_runtime_python(settings)) == "unsafe-managed"
    with pytest.raises(RuntimeError):
        gpu_setup._validate_managed_target(settings, gpu_setup.managed_runtime_dir(settings))


def test_failed_inference_rolls_back_activated_runtime_and_keeps_previous(tmp_path, monkeypatch):
    settings = _settings(tmp_path, "tiny")
    monkeypatch.setitem(gpu_setup.WHISPER_MODELS, "tiny", {
        "url": "https://example.invalid/" + hashlib.sha256(b"data").hexdigest() + "/tiny.pt",
        "size": 4,
    })
    monkeypatch.setattr(gpu_setup, "_gpu_info", lambda s: {
        "detected": True, "count": 1, "names": ["AMD GPU"], "devices": [],
    })
    monkeypatch.setattr(gpu_setup.shutil, "disk_usage", lambda p: type("D", (), {
        "free": 50_000_000_000, "total": 100_000_000_000,
    })())
    root = gpu_setup._ensure_managed_root(settings)
    final = gpu_setup.managed_runtime_dir(settings)
    (final / "bin").mkdir(parents=True)
    old_python = final / "bin" / "python3.12"
    old_python.write_text("#!/bin/sh\n# old\n", encoding="utf-8")
    old_python.chmod(0o755)
    (final / "OLD_SENTINEL").write_text("old", encoding="utf-8")

    def fake_install(settings, state, final_dir):
        staging = root / ".rocm-whisper-new"
        (staging / "bin").mkdir(parents=True)
        new_python = staging / "bin" / "python3.12"
        new_python.write_text("#!/bin/sh\n# new\n", encoding="utf-8")
        new_python.chmod(0o755)
        state.staging_dir = staging
        backup = root / ".rocm-whisper-old"
        final_dir.rename(backup)
        state.backup_dir = backup
        staging.rename(final_dir)
        state.staging_dir = None
        state.activated_runtime = True

    def fake_download(settings, model, state):
        path = gpu_setup.model_path(settings, model)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"data")

    def fail_verify(settings, model, state):
        raise RuntimeError("real inference failed")

    monkeypatch.setattr(gpu_setup, "_install_runtime", fake_install)
    monkeypatch.setattr(gpu_setup, "_download_model", fake_download)
    monkeypatch.setattr(gpu_setup, "_verify_inference", fail_verify)
    monkeypatch.setattr(gpu_setup, "_probe_runtime", lambda s, use_cache=True: {
        "ok": True, "gpuCount": 1, "torch": "2.10.0+rocm7.0", "hip": "7.0", "devices": [],
    })
    gpu_setup.start_gpu_setup(settings)
    status = _wait_for(lambda: (s := gpu_setup.gpu_setup_status(settings))["status"] == "error" and s)
    assert status and "real inference failed" in (status["error"] or "")
    assert (final / "OLD_SENTINEL").read_text(encoding="utf-8") == "old"
    assert "# old" in old_python.read_text(encoding="utf-8")


def test_same_size_corrupt_model_is_repaired_with_sha_verification(tmp_path, monkeypatch):
    settings = _settings(tmp_path, "tiny")
    payload = b"good-model-bytes"
    sha = hashlib.sha256(payload).hexdigest()
    monkeypatch.setitem(gpu_setup.WHISPER_MODELS, "tiny", {
        "url": f"https://example.invalid/{sha}/tiny.pt",
        "size": len(payload),
    })
    target = gpu_setup.model_path(settings, "tiny")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"X" * len(payload))  # same size, wrong digest

    class FakeResponse(io.BytesIO):
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False

    monkeypatch.setattr(gpu_setup.urllib.request, "urlopen", lambda req, timeout=60: FakeResponse(payload))
    state = gpu_setup._GpuSetupState()
    gpu_setup._download_model(settings, "tiny", state)
    assert target.read_bytes() == payload
    assert state.downloaded_bytes == len(payload)


def test_stale_verification_invalidated_by_gpu_switch_and_model_digest(tmp_path, monkeypatch):
    settings = _settings(tmp_path, "tiny")
    payload = b"data"
    sha = hashlib.sha256(payload).hexdigest()
    monkeypatch.setitem(gpu_setup.WHISPER_MODELS, "tiny", {
        "url": f"https://example.invalid/{sha}/tiny.pt",
        "size": len(payload),
    })
    monkeypatch.setattr(gpu_setup, "_gpu_info", lambda s: {
        "detected": True, "count": 2, "names": ["GPU0", "GPU1"], "devices": [],
    })
    monkeypatch.setattr(gpu_setup.shutil, "disk_usage", lambda p: type("D", (), {
        "free": 50_000_000_000, "total": 100_000_000_000,
    })())
    probe = {
        "ok": True, "gpuCount": 2, "torch": "2.10.0+rocm7.0", "hip": "7.0",
        "devices": [
            {"index": 0, "name": "GPU0", "arch": "gfx1201"},
            {"index": 1, "name": "GPU1", "arch": "gfx1201"},
        ],
    }
    monkeypatch.setattr(gpu_setup, "_probe_runtime", lambda s, use_cache=True: probe)
    py = gpu_setup.runtime_python(settings)
    py.parent.mkdir(parents=True, exist_ok=True)
    py.write_text("#!/bin/sh\n", encoding="utf-8")
    py.chmod(0o755)
    target = gpu_setup.model_path(settings, "tiny")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)
    monkeypatch.setattr(gpu_setup, "_verify_inference", lambda s, m, st: {
        "ok": True, "device": f"cuda:{s.rocm_device}", "torch": "2.10.0+rocm7.0", "hip": "7.0",
    })
    gpu_setup._write_marker(
        settings, "tiny",
        {"torch": "2.10.0+rocm7.0", "hip": "7.0", "device": "cuda:0"},
        runtime_python_path=str(gpu_setup.runtime_python(settings)),
        runtime_kind="managed", device_index="0",
        gpu_identity={"name": "GPU0", "arch": "gfx1201", "index": "0"},
        model_sha256=sha,
    )
    assert gpu_setup.gpu_setup_status(settings)["ready"] is True
    settings.rocm_device = "1"
    assert gpu_setup.gpu_setup_status(settings)["ready"] is False
    settings.rocm_device = "0"
    target.write_bytes(b"DATA")  # same size, different digest
    assert gpu_setup.gpu_setup_status(settings)["ready"] is False


def test_space_plan_fails_closed_when_disk_query_fails_and_uses_existing_ancestor(tmp_path, monkeypatch):
    settings = _settings(tmp_path, "tiny")
    # No monkeypatch of disk_usage: target directories do not exist yet, but
    # the plan must walk up to an existing ancestor instead of failing.
    plan = gpu_setup._space_plan(settings, "tiny", needs_runtime=True, needs_model=True)
    assert plan["filesystems"]
    assert plan["freeDiskBytes"] > 0

    def broken(path):
        raise OSError("statvfs unavailable")

    monkeypatch.setattr(gpu_setup.shutil, "disk_usage", broken)
    plan = gpu_setup._space_plan(settings, "tiny", needs_runtime=True, needs_model=True)
    assert plan["enoughDisk"] is False
    assert plan["error"]


def test_manifest_pins_torch_and_transitive_hashes():
    manifest = gpu_setup._manifest_path().read_text(encoding="utf-8")
    assert "torch==2.10.0+rocm7.0" in manifest
    assert "triton-rocm==3.6.0" in manifest
    assert "--hash=sha256:" in manifest
    assert "triton==3.9.0" not in manifest
    # openai-whisper ships only an sdist; its PEP 517 build dependency must be
    # pinned and hash-verified for offline installation.
    assert "openai-whisper==20250625" in manifest
    assert "setuptools==84.2.1" in manifest


def test_setup_serializes_attempts_and_reports_progress_after_refresh(tmp_path, monkeypatch):
    settings = _settings(tmp_path, "tiny")
    monkeypatch.setitem(gpu_setup.WHISPER_MODELS, "tiny", {
        "url": "https://example.invalid/" + hashlib.sha256(b"data").hexdigest() + "/tiny.pt",
        "size": 4,
    })
    monkeypatch.setattr(gpu_setup, "_gpu_info", lambda s: {
        "detected": True, "count": 1, "names": ["AMD GPU"], "devices": [],
    })
    monkeypatch.setattr(gpu_setup.shutil, "disk_usage", lambda p: type("D", (), {
        "free": 50_000_000_000, "total": 100_000_000_000,
    })())
    started = threading.Event()
    release = threading.Event()
    attempts: list[str] = []

    def slow_install(settings, state, final_dir):
        attempts.append(state.attempt_id)
        gpu_setup._set_phase(state, "downloading-runtime", 33.0, kind="bytes", total=1000, downloaded=330, total_is_estimate=True)
        started.set()
        release.wait(3.0)
        raise gpu_setup._Cancelled()

    monkeypatch.setattr(gpu_setup, "_install_runtime", slow_install)
    gpu_setup.start_gpu_setup(settings)
    assert started.wait(2.0)
    gpu_setup.start_gpu_setup(settings)  # must not start a second concurrent attempt
    status = gpu_setup.gpu_setup_status(settings)
    assert status["cancellable"] is True
    assert status["phase"] == "downloading-runtime"
    assert status["progress"] == 33.0
    assert status["totalIsEstimate"] is True
    assert len(attempts) == 1
    release.set()
    _wait_for(lambda: not gpu_setup.gpu_setup_status(settings)["cancellable"])
    # Retry after the first attempt finishes is allowed.
    started.clear()
    release.clear()
    gpu_setup.start_gpu_setup(settings)
    assert started.wait(2.0)
    assert len(attempts) == 2
    release.set()
    _wait_for(lambda: not gpu_setup.gpu_setup_status(settings)["cancellable"])


def test_cancel_during_repair_keeps_existing_runtime_and_cleans_staging(tmp_path, monkeypatch):
    settings = _settings(tmp_path, "tiny")
    monkeypatch.setitem(gpu_setup.WHISPER_MODELS, "tiny", {
        "url": "https://example.invalid/" + hashlib.sha256(b"data").hexdigest() + "/tiny.pt",
        "size": 4,
    })
    monkeypatch.setattr(gpu_setup, "_gpu_info", lambda s: {
        "detected": True, "count": 1, "names": ["AMD GPU"], "devices": [],
    })
    monkeypatch.setattr(gpu_setup.shutil, "disk_usage", lambda p: type("D", (), {
        "free": 50_000_000_000, "total": 100_000_000_000,
    })())
    root = gpu_setup._ensure_managed_root(settings)
    final = gpu_setup.managed_runtime_dir(settings)
    (final / "bin").mkdir(parents=True)
    (final / "KEEP").write_text("old", encoding="utf-8")
    started = threading.Event()

    def slow_install(settings, state, final_dir):
        staging = root / ".rocm-whisper-repair"
        staging.mkdir(parents=True)
        state.staging_dir = staging
        started.set()
        while not state.cancel_event.is_set():
            time.sleep(0.01)
        raise gpu_setup._Cancelled()

    monkeypatch.setattr(gpu_setup, "_install_runtime", slow_install)
    gpu_setup.start_gpu_setup(settings)
    assert started.wait(2.0)
    gpu_setup.cancel_gpu_setup(settings)
    assert (final / "KEEP").read_text(encoding="utf-8") == "old"
    assert not (root / ".rocm-whisper-repair").exists()


def test_space_plan_reports_insufficient_space_and_mid_install_enospc(tmp_path, monkeypatch):
    settings = _settings(tmp_path, "tiny")
    monkeypatch.setitem(gpu_setup.WHISPER_MODELS, "tiny", {
        "url": "https://example.invalid/" + hashlib.sha256(b"data").hexdigest() + "/tiny.pt",
        "size": 4,
    })
    monkeypatch.setattr(gpu_setup, "_gpu_info", lambda s: {
        "detected": True, "count": 1, "names": ["AMD GPU"], "devices": [],
    })
    monkeypatch.setattr(gpu_setup.shutil, "disk_usage", lambda p: type("D", (), {
        "free": 1024, "total": 100_000_000_000,
    })())
    plan = gpu_setup._space_plan(settings, "tiny", needs_runtime=True, needs_model=True)
    assert plan["enoughDisk"] is False
    assert "Not enough free disk space" in (plan["error"] or "")
    # Same filesystem must be counted once, not once per component.
    assert len(plan["filesystems"]) == 1
    assert plan["peakAdditionalBytes"] == gpu_setup.ROCM_RUNTIME_DISK_BYTES + gpu_setup.ROCM_RUNTIME_DOWNLOAD_BYTES + 4

    # Mid-install exhaustion surfaces an actionable error and cleans staging.
    monkeypatch.setattr(gpu_setup.shutil, "disk_usage", lambda p: type("D", (), {
        "free": 50_000_000_000, "total": 100_000_000_000,
    })())
    root = gpu_setup._ensure_managed_root(settings)

    def full_disk(settings, state, final_dir):
        staging = root / ".rocm-whisper-full"
        staging.mkdir(parents=True)
        state.staging_dir = staging
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(gpu_setup, "_install_runtime", full_disk)
    gpu_setup.start_gpu_setup(settings)
    status = _wait_for(lambda: (s := gpu_setup.gpu_setup_status(settings))["status"] == "error" and s)
    assert status and "Not enough disk space" in (status["error"] or "")
    assert "storage location" in (status["error"] or "").lower()
    assert not (root / ".rocm-whisper-full").exists()


def test_managed_runtime_upgrade_replaces_old_and_cleans_backup(tmp_path, monkeypatch):
    settings = _settings(tmp_path, "tiny")
    monkeypatch.setitem(gpu_setup.WHISPER_MODELS, "tiny", {
        "url": "https://example.invalid/" + hashlib.sha256(b"data").hexdigest() + "/tiny.pt",
        "size": 4,
    })
    monkeypatch.setattr(gpu_setup, "_gpu_info", lambda s: {
        "detected": True, "count": 1, "names": ["AMD GPU"], "devices": [],
    })
    monkeypatch.setattr(gpu_setup.shutil, "disk_usage", lambda p: type("D", (), {
        "free": 50_000_000_000, "total": 100_000_000_000,
    })())
    root = gpu_setup._ensure_managed_root(settings)
    final = gpu_setup.managed_runtime_dir(settings)
    (final / "bin").mkdir(parents=True)
    old_python = final / "bin" / "python3.12"
    old_python.write_text("#!/bin/sh\n# old\n", encoding="utf-8")
    old_python.chmod(0o755)
    (final / "OLD").write_text("old", encoding="utf-8")

    installed = {"done": False}

    def fake_install(settings, state, final_dir):
        installed["done"] = True
        staging = root / ".rocm-whisper-upgrade"
        (staging / "bin").mkdir(parents=True)
        new_python = staging / "bin" / "python3.12"
        new_python.write_text("#!/bin/sh\n# new\n", encoding="utf-8")
        new_python.chmod(0o755)
        state.staging_dir = staging
        backup = root / ".rocm-whisper-old"
        final_dir.rename(backup)
        state.backup_dir = backup
        staging.rename(final_dir)
        state.staging_dir = None
        state.activated_runtime = True

    def fake_download(settings, model, state):
        path = gpu_setup.model_path(settings, model)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"data")

    monkeypatch.setattr(gpu_setup, "_install_runtime", fake_install)
    monkeypatch.setattr(gpu_setup, "_download_model", fake_download)
    def probe_runtime(s, use_cache=True):
        if not installed["done"]:
            return {"ok": False, "gpuCount": 0}
        return {
            "ok": True, "gpuCount": 1, "torch": "2.10.0+rocm7.0", "hip": "7.0",
            "devices": [{"index": 0, "name": "AMD GPU", "arch": "gfx1201"}],
        }

    monkeypatch.setattr(gpu_setup, "_probe_runtime", probe_runtime)
    monkeypatch.setattr(gpu_setup, "_verify_inference", lambda s, m, st: {
        "ok": True, "device": "cuda:0", "torch": "2.10.0+rocm7.0", "hip": "7.0",
        "deviceName": "AMD GPU",
    })
    gpu_setup.start_gpu_setup(settings)
    status = _wait_for(lambda: (s := gpu_setup.gpu_setup_status(settings))["ready"] and s)
    assert status, gpu_setup.gpu_setup_status(settings)
    assert "# new" in old_python.read_text(encoding="utf-8")
    assert not (final / "OLD").exists()
    assert not list(root.glob(".rocm-whisper-old*"))
    assert not list(root.glob(".rocm-whisper-upgrade*"))


def test_stale_attempt_guard_rejects_superseded_attempt(tmp_path):
    settings = _settings(tmp_path, "tiny")
    key = gpu_setup._key(settings)
    old = gpu_setup._GpuSetupState(attempt_id="old", key=key)
    new = gpu_setup._GpuSetupState(attempt_id="new", key=key)
    gpu_setup._states[key] = new
    try:
        with pytest.raises(gpu_setup._StaleAttempt):
            gpu_setup._check_current(key, old)
        gpu_setup._check_current(key, new)
    finally:
        gpu_setup._states.pop(key, None)


def test_pip_commands_put_subcommand_before_install_options_and_parse(tmp_path):
    import shutil
    import subprocess
    import sys

    python = Path(sys.executable)
    manifest = tmp_path / "requirements.txt"
    manifest.write_text("", encoding="utf-8")
    wheels = tmp_path / "wheels"
    wheels.mkdir()

    install = gpu_setup._pip_install_command(python, wheels, manifest)
    assert install[1:4] == ["-m", "pip", "install"]
    assert "--break-system-packages" not in install
    assert install.index("install") < install.index("--no-compile")
    assert install.index("install") < install.index("--no-index")
    assert "--require-hashes" in install and "--no-deps" in install

    download = gpu_setup._pip_download_command(python, wheels, manifest)
    assert download[1:4] == ["-m", "pip", "download"]
    assert download.index("download") < download.index("--dest")
    assert "--require-hashes" in download and "--no-deps" in download

    # Execute the actual pip argument parser.  Prefer the packaged interpreter
    # when the verification environment provides one; otherwise create a
    # disposable venv with the system Python.
    packaged = os.environ.get("QUICKCUTS_PACKAGED_PYTHON")
    if packaged and Path(packaged).is_file():
        parser_python = Path(packaged)
        cleanup = None
    else:
        system_python = shutil.which("python3")
        if not system_python:
            pytest.skip("no Python interpreter with pip available")
        venv = tmp_path / "pip-venv"
        proc = subprocess.run(
            [system_python, "-m", "venv", str(venv)],
            capture_output=True, text=True, check=False,
        )
        if proc.returncode != 0:
            pytest.skip("could not create a disposable venv for pip parser test")
        parser_python = venv / "bin" / "python"
        cleanup = venv
    try:
        install_cmd = gpu_setup._pip_install_command(parser_python, wheels, manifest)
        proc = subprocess.run(install_cmd, capture_output=True, text=True, check=False)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "no such option" not in (proc.stdout + proc.stderr).lower()
        download_cmd = gpu_setup._pip_download_command(parser_python, wheels, manifest)
        proc = subprocess.run(download_cmd, capture_output=True, text=True, check=False)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "no such option" not in (proc.stdout + proc.stderr).lower()
    finally:
        if cleanup is not None:
            shutil.rmtree(cleanup, ignore_errors=True)


def test_copy_base_python_removes_externally_managed_marker(tmp_path, monkeypatch):
    fake_base = tmp_path / "base"
    (fake_base / "bin").mkdir(parents=True)
    (fake_base / "bin" / "python3.12").write_text("#!/bin/sh\n", encoding="utf-8")
    (fake_base / "lib" / "python3.12").mkdir(parents=True)
    marker = fake_base / "lib" / "python3.12" / "EXTERNALLY-MANAGED"
    marker.write_text("[externally-managed]\n", encoding="utf-8")
    monkeypatch.setattr(gpu_setup.sys, "base_prefix", str(fake_base))
    dest = tmp_path / "staged"
    gpu_setup._copy_base_python(dest)
    assert (dest / "bin" / "python3.12").is_file()
    assert not (dest / "lib" / "python3.12" / "EXTERNALLY-MANAGED").exists()


def test_storage_location_change_blocked_during_install_and_snapshot_is_immutable(
    tmp_path, monkeypatch
):
    from clipforge_backend import user_settings

    settings = _settings(tmp_path, "tiny")
    monkeypatch.setitem(gpu_setup.WHISPER_MODELS, "tiny", {
        "url": "https://example.invalid/" + hashlib.sha256(b"data").hexdigest() + "/tiny.pt",
        "size": 4,
    })
    monkeypatch.setattr(gpu_setup, "_gpu_info", lambda s: {
        "detected": True, "count": 1, "names": ["AMD GPU"], "devices": [],
    })
    monkeypatch.setattr(gpu_setup.shutil, "disk_usage", lambda p: type("D", (), {
        "free": 50_000_000_000, "total": 100_000_000_000,
    })())
    root = gpu_setup._ensure_managed_root(settings)
    final = gpu_setup.managed_runtime_dir(settings)
    (final / "bin").mkdir(parents=True)
    old_python = final / "bin" / "python3.12"
    old_python.write_text("#!/bin/sh\n# old\n", encoding="utf-8")
    old_python.chmod(0o755)
    (final / "OLD").write_text("old", encoding="utf-8")
    started = threading.Event()
    release = threading.Event()

    def fake_install(settings, state, final_dir):
        staging = state.snapshot.staging_dir
        staging.mkdir(parents=True, exist_ok=True)
        state.staging_dir = staging
        started.set()
        release.wait(3.0)
        raise gpu_setup._Cancelled()

    monkeypatch.setattr(gpu_setup, "_install_runtime", fake_install)
    gpu_setup.start_gpu_setup(settings)
    assert started.wait(2.0)
    alt = tmp_path / "alt-storage"
    with pytest.raises(ValueError, match="Cannot change the storage location"):
        user_settings.save_user_settings(settings, {"storageLocation": str(alt)})
    # Even if settings are mutated directly, cancellation must clean the
    # captured staging directory and leave the alternate location untouched.
    settings.storage_root = alt
    settings.whisper_rocm_cache_dir = alt / "models" / "whisper-rocm"
    settings.rocm_python = str(alt / "runtimes" / "rocm-whisper" / "bin" / "python3.12")
    release.set()
    _wait_for(lambda: not gpu_setup.gpu_setup_status(settings)["cancellable"])
    assert not list(root.glob(".rocm-whisper-*"))
    assert not alt.exists()
    assert (final / "OLD").read_text(encoding="utf-8") == "old"


def test_rollback_uses_captured_snapshot_after_storage_location_mutation(
    tmp_path, monkeypatch
):
    settings = _settings(tmp_path, "tiny")
    monkeypatch.setitem(gpu_setup.WHISPER_MODELS, "tiny", {
        "url": "https://example.invalid/" + hashlib.sha256(b"data").hexdigest() + "/tiny.pt",
        "size": 4,
    })
    monkeypatch.setattr(gpu_setup, "_gpu_info", lambda s: {
        "detected": True, "count": 1, "names": ["AMD GPU"], "devices": [],
    })
    monkeypatch.setattr(gpu_setup.shutil, "disk_usage", lambda p: type("D", (), {
        "free": 50_000_000_000, "total": 100_000_000_000,
    })())
    root = gpu_setup._ensure_managed_root(settings)
    final = gpu_setup.managed_runtime_dir(settings)
    (final / "bin").mkdir(parents=True)
    old_python = final / "bin" / "python3.12"
    old_python.write_text("#!/bin/sh\n# old\n", encoding="utf-8")
    old_python.chmod(0o755)
    (final / "OLD").write_text("old", encoding="utf-8")

    def fake_install(settings, state, final_dir):
        snapshot = state.snapshot
        staging = snapshot.staging_dir
        (staging / "bin").mkdir(parents=True)
        new_python = staging / "bin" / "python3.12"
        new_python.write_text("#!/bin/sh\n# new\n", encoding="utf-8")
        new_python.chmod(0o755)
        state.staging_dir = staging
        backup = snapshot.backup_dir
        final_dir.rename(backup)
        state.backup_dir = backup
        staging.rename(final_dir)
        state.staging_dir = None
        state.activated_runtime = True

    def fake_download(settings, model, state):
        path = state.snapshot.model_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"data")

    def fail_verify(settings, model, state):
        raise RuntimeError("real inference failed")

    monkeypatch.setattr(gpu_setup, "_install_runtime", fake_install)
    monkeypatch.setattr(gpu_setup, "_download_model", fake_download)
    monkeypatch.setattr(gpu_setup, "_verify_inference", fail_verify)
    monkeypatch.setattr(gpu_setup, "_probe_runtime", lambda s, use_cache=True: {
        "ok": True, "gpuCount": 1, "torch": "2.10.0+rocm7.0", "hip": "7.0", "devices": [],
    })
    gpu_setup.start_gpu_setup(settings)
    _wait_for(lambda: gpu_setup.gpu_setup_status(settings)["status"] == "error")
    # Mutate settings while the attempt is failing; rollback must still use
    # the captured managed root and restore the old runtime there.
    alt = tmp_path / "alt-storage"
    settings.storage_root = alt
    settings.rocm_python = str(alt / "runtimes" / "rocm-whisper" / "bin" / "python3.12")
    status = _wait_for(lambda: (s := gpu_setup.gpu_setup_status(settings))["status"] == "error" and s)
    assert status and "real inference failed" in (status["error"] or "")
    assert (final / "OLD").read_text(encoding="utf-8") == "old"
    assert "# old" in old_python.read_text(encoding="utf-8")
    assert not alt.exists()
    assert not list(root.glob(".rocm-whisper-old*"))


def test_rapid_cancel_and_retry_waits_for_previous_worker_cleanup(tmp_path, monkeypatch):
    settings = _settings(tmp_path, "tiny")
    monkeypatch.setitem(gpu_setup.WHISPER_MODELS, "tiny", {
        "url": "https://example.invalid/" + hashlib.sha256(b"data").hexdigest() + "/tiny.pt",
        "size": 4,
    })
    monkeypatch.setattr(gpu_setup, "_gpu_info", lambda s: {
        "detected": True, "count": 1, "names": ["AMD GPU"], "devices": [],
    })
    monkeypatch.setattr(gpu_setup.shutil, "disk_usage", lambda p: type("D", (), {
        "free": 50_000_000_000, "total": 100_000_000_000,
    })())
    attempts: list[str] = []
    started = threading.Event()
    release = threading.Event()

    def slow_install(settings, state, final_dir):
        attempts.append(state.attempt_id)
        started.set()
        while not state.cancel_event.is_set():
            time.sleep(0.01)
        time.sleep(0.35)  # simulate cleanup/rollback still running
        raise gpu_setup._Cancelled()

    monkeypatch.setattr(gpu_setup, "_install_runtime", slow_install)
    gpu_setup.start_gpu_setup(settings)
    assert started.wait(2.0)
    cancel_thread = threading.Thread(target=gpu_setup.cancel_gpu_setup, args=(settings,))
    cancel_thread.start()
    time.sleep(0.05)
    # Previous worker is still cleaning up: a new attempt must not start.
    gpu_setup.start_gpu_setup(settings)
    assert len(attempts) == 1
    cancel_thread.join(timeout=5.0)
    assert len(attempts) == 1
    assert not gpu_setup.is_gpu_setup_active(settings)
    started.clear()
    release.set()
    gpu_setup.start_gpu_setup(settings)
    assert started.wait(2.0)
    assert len(attempts) == 2
    gpu_setup.cancel_gpu_setup(settings)
