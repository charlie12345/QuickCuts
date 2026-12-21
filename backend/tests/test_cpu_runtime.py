from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from clipforge_backend import cpu_runtime
from clipforge_backend.config import Settings


def _settings(tmp_path: Path) -> Settings:
    s = Settings(
        data_dir=tmp_path / "data",
        work_dir=tmp_path / "work",
        model_cache_dir=tmp_path / "models",
        ffmpeg_bin="definitely-not-ffmpeg",
        ffprobe_bin="definitely-not-ffprobe",
    )
    s.ensure_dirs()
    return s


def _wait_status(settings: Settings, wanted: str, timeout: float = 5.0) -> dict:
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = cpu_runtime.cpu_runtime_status(settings)
        if last.get("status") == wanted:
            return last
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for {wanted!r}; last={last!r}")


def _write_root_marker(settings: Settings) -> None:
    root = cpu_runtime.managed_root(settings)
    root.mkdir(parents=True, exist_ok=True)
    (root / cpu_runtime.MANAGED_ROOT_MARKER).write_text(
        json.dumps(
            {
                "schema": cpu_runtime.MANAGED_ROOT_SCHEMA,
                "kind": "quickcuts-managed-runtimes",
            }
        ),
        encoding="utf-8",
    )


def _make_verified_runtime(settings: Settings) -> Path:
    _write_root_marker(settings)
    final = cpu_runtime.managed_runtime_dir(settings)
    site = final / "site-packages"
    site.mkdir(parents=True, exist_ok=True)
    for package in cpu_runtime._REQUIRED_PACKAGES:
        (site / package).mkdir(exist_ok=True)
    (final / cpu_runtime.RUNTIME_MARKER).write_text(
        json.dumps(
            {
                "schema": cpu_runtime.RUNTIME_SCHEMA,
                "kind": cpu_runtime.RUNTIME_KIND,
                "manifestSha256": cpu_runtime._manifest_sha256(),
            }
        ),
        encoding="utf-8",
    )
    return site


def _patch_fake_install(
    monkeypatch: pytest.MonkeyPatch,
    *,
    verify_error: str | None = None,
) -> dict[str, int]:
    calls = {"download": 0, "install": 0, "verify": 0}

    def fake_run(
        cmd,
        *,
        env,
        state,
        key,
        log_path,
        monitor_dir=None,
        base_progress=0.0,
        span_progress=0.0,
        expected_bytes=0,
        progress_note="",
    ):
        if "download" in cmd:
            calls["download"] += 1
            if monitor_dir is not None:
                monitor_dir.mkdir(parents=True, exist_ok=True)
                (monitor_dir / "wheel.whl").write_bytes(b"x")
        elif "install" in cmd:
            calls["install"] += 1
            target = Path(cmd[cmd.index("--target") + 1])
            target.mkdir(parents=True, exist_ok=True)
            for package in cpu_runtime._REQUIRED_PACKAGES:
                (target / package).mkdir(exist_ok=True)
            (target / "evil.pth").write_text(
                "raise RuntimeError('pth must not execute')\n", encoding="utf-8"
            )
        else:
            raise AssertionError(f"unexpected command: {cmd}")

    def fake_verify(target: Path) -> dict:
        calls["verify"] += 1
        if verify_error and calls["verify"] == 1:
            raise RuntimeError(verify_error)
        return {"ok": True, "numpy": "2.5.5"}

    monkeypatch.setattr(cpu_runtime, "_run_cancellable", fake_run)
    monkeypatch.setattr(cpu_runtime, "_verify_target", fake_verify)
    monkeypatch.setattr(cpu_runtime, "_check_disk_space", lambda root: None)
    return calls


def test_resolve_pip_python_uses_current_interpreter_when_pip_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        cpu_runtime.importlib.util,
        "find_spec",
        lambda name: object() if name == "pip" else None,
    )
    monkeypatch.setattr(
        cpu_runtime.subprocess,
        "run",
        lambda *args, **kwargs: pytest.fail("should not probe candidates when pip is available"),
    )
    assert cpu_runtime._resolve_pip_python() == Path(sys.executable)


def test_resolve_pip_python_falls_back_to_base_prefix_when_venv_lacks_pip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = tmp_path / "base"
    base_bin = base / "bin"
    base_bin.mkdir(parents=True)
    expected = base_bin / f"python{sys.version_info.major}.{sys.version_info.minor}"
    expected.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    expected.chmod(0o755)
    venv_python = tmp_path / "venv" / "bin" / "python"
    venv_python.parent.mkdir(parents=True)
    venv_python.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    venv_python.chmod(0o755)
    monkeypatch.setattr(sys, "executable", str(venv_python))
    monkeypatch.setattr(sys, "base_prefix", str(base))
    monkeypatch.setattr(
        cpu_runtime.importlib.util,
        "find_spec",
        lambda name: None if name == "pip" else object(),
    )
    probes: list[tuple[list[str], dict]] = []

    def fake_run(cmd, **kwargs):
        probes.append((cmd, kwargs))
        return SimpleNamespace(returncode=0 if cmd[0] == str(expected) else 1)

    monkeypatch.setattr(cpu_runtime.subprocess, "run", fake_run)
    assert cpu_runtime._resolve_pip_python() == expected
    assert probes
    assert probes[0][0] == [str(expected), "-m", "pip", "--version"]
    assert probes[0][1]["env"]["PYTHONDONTWRITEBYTECODE"] == "1"
    assert probes[0][1]["timeout"] == 10


def test_resolve_pip_python_raises_when_no_candidate_has_pip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = tmp_path / "base"
    base_bin = base / "bin"
    base_bin.mkdir(parents=True)
    candidate = base_bin / f"python{sys.version_info.major}.{sys.version_info.minor}"
    candidate.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    candidate.chmod(0o755)
    (base_bin / "python3").symlink_to(candidate)
    (base_bin / "python").symlink_to(candidate)
    venv_python = tmp_path / "venv" / "bin" / "python"
    venv_python.parent.mkdir(parents=True)
    venv_python.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    venv_python.chmod(0o755)
    monkeypatch.setattr(sys, "executable", str(venv_python))
    monkeypatch.setattr(sys, "base_prefix", str(base))
    monkeypatch.setattr(cpu_runtime.importlib.util, "find_spec", lambda name: None)
    probes: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        probes.append(cmd)
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(cpu_runtime.subprocess, "run", fake_run)
    with pytest.raises(RuntimeError, match="No Python interpreter with pip was found"):
        cpu_runtime._resolve_pip_python()
    assert len(probes) == 1


def test_install_worker_uses_resolved_pip_python_for_pip_commands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    monkeypatch.setattr(sys, "path", list(sys.path))
    pip_python = tmp_path / "base" / "bin" / "python3.12"
    resolved: list[Path] = []

    def fake_resolve() -> Path:
        resolved.append(pip_python)
        return pip_python

    monkeypatch.setattr(cpu_runtime, "_resolve_pip_python", fake_resolve)
    commands: list[list[str]] = []

    def fake_run(
        cmd,
        *,
        env,
        state,
        key,
        log_path,
        monitor_dir=None,
        base_progress=0.0,
        span_progress=0.0,
        expected_bytes=0,
        progress_note="",
    ):
        commands.append(cmd)
        if "download" in cmd:
            if monitor_dir is not None:
                monitor_dir.mkdir(parents=True, exist_ok=True)
                (monitor_dir / "wheel.whl").write_bytes(b"x")
        elif "install" in cmd:
            target = Path(cmd[cmd.index("--target") + 1])
            target.mkdir(parents=True, exist_ok=True)
            for package in cpu_runtime._REQUIRED_PACKAGES:
                (target / package).mkdir(exist_ok=True)
        else:
            raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(cpu_runtime, "_run_cancellable", fake_run)
    monkeypatch.setattr(cpu_runtime, "_verify_target", lambda target: {"ok": True})
    monkeypatch.setattr(cpu_runtime, "_check_disk_space", lambda root: None)
    cpu_runtime.start_cpu_runtime_install(settings)
    status = _wait_status(settings, "ready")
    assert status["ready"] is True
    assert len(resolved) == 1
    assert len(commands) == 2
    download = next(cmd for cmd in commands if "download" in cmd)
    install = next(cmd for cmd in commands if "install" in cmd)
    assert download[0] == str(pip_python)
    assert install[0] == str(pip_python)
    assert download[1:4] == ["-m", "pip", "download"]
    assert install[1:4] == ["-m", "pip", "install"]


def test_manifest_is_hash_pinned_and_packaged() -> None:
    manifest = cpu_runtime.MANIFEST_PATH
    text = manifest.read_text(encoding="utf-8")
    assert "faster-whisper==" in text
    assert "opencv-python-headless==" in text
    assert "--hash=sha256:" in text
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    assert "cpu_runtime_manifest.txt" in pyproject.read_text(encoding="utf-8")


def test_status_missing_and_api_routes(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path)
    monkeypatch.setattr(sys, "path", list(sys.path))
    _patch_fake_install(monkeypatch)
    from clipforge_backend.main import create_app

    client = TestClient(create_app(settings))
    resp = client.get("/api/cpu-runtime")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "missing"
    assert data["ready"] is False
    assert isinstance(data["message"], str)

    resp = client.post("/api/cpu-runtime/install")
    assert resp.status_code == 200
    assert resp.json()["status"] in ("installing", "ready")
    deadline = time.time() + 5
    data = {}
    while time.time() < deadline:
        data = client.get("/api/cpu-runtime").json()
        if data["status"] == "ready":
            break
        time.sleep(0.02)
    assert data["status"] == "ready"
    assert data["ready"] is True
    assert isinstance(data["message"], str)
    assert client.post("/api/cpu-runtime/cancel").status_code == 200


def test_install_verifies_activates_and_status_ready(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path)
    monkeypatch.setattr(sys, "path", list(sys.path))
    calls = _patch_fake_install(monkeypatch)
    cpu_runtime.start_cpu_runtime_install(settings)
    status = _wait_status(settings, "ready")
    assert status["ready"] is True
    assert calls == {"download": 1, "install": 1, "verify": 1}
    site = cpu_runtime.managed_site_packages(settings)
    assert site.is_dir()
    assert not (site / "evil.pth").exists()
    assert sys.path[-1] == str(site)
    marker = json.loads(
        (cpu_runtime.managed_runtime_dir(settings) / cpu_runtime.RUNTIME_MARKER).read_text(
            encoding="utf-8"
        )
    )
    assert marker["schema"] == cpu_runtime.RUNTIME_SCHEMA
    assert marker["kind"] == cpu_runtime.RUNTIME_KIND
    assert marker["manifestSha256"] == cpu_runtime._manifest_sha256()
    assert not list(cpu_runtime.managed_root(settings).glob(".cpu-runtime-*"))


def test_failure_then_retry(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path)
    monkeypatch.setattr(sys, "path", list(sys.path))
    calls = _patch_fake_install(monkeypatch, verify_error="broken import")
    cpu_runtime.start_cpu_runtime_install(settings)
    status = _wait_status(settings, "error")
    assert status["ready"] is False
    assert "broken import" in status["message"]
    assert not cpu_runtime.managed_runtime_dir(settings).exists()
    assert not list(cpu_runtime.managed_root(settings).glob(".cpu-runtime-*"))

    cpu_runtime.start_cpu_runtime_install(settings)
    status = _wait_status(settings, "ready")
    assert status["ready"] is True
    assert calls["verify"] == 2


def test_cancel_install_cleans_staging(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path)
    monkeypatch.setattr(sys, "path", list(sys.path))
    started = threading.Event()

    def slow_run(cmd, *, env, state, key, log_path, **kwargs):
        started.set()
        while not state.cancel_event.is_set():
            time.sleep(0.02)
        raise cpu_runtime._Cancelled()

    monkeypatch.setattr(cpu_runtime, "_run_cancellable", slow_run)
    monkeypatch.setattr(cpu_runtime, "_check_disk_space", lambda root: None)
    cpu_runtime.start_cpu_runtime_install(settings)
    assert started.wait(2)
    assert cpu_runtime.cpu_runtime_status(settings)["status"] == "installing"
    cpu_runtime.cancel_cpu_runtime_install(settings)
    status = _wait_status(settings, "cancelled")
    assert status["ready"] is False
    assert isinstance(status["message"], str)
    assert not list(cpu_runtime.managed_root(settings).glob(".cpu-runtime-*"))


def test_unmarked_final_sentinel_under_marked_root_is_preserved(
    tmp_path: Path, monkeypatch
) -> None:
    settings = _settings(tmp_path)
    _write_root_marker(settings)
    final = cpu_runtime.managed_runtime_dir(settings)
    final.mkdir(parents=True)
    sentinel = final / "user-sentinel.txt"
    sentinel.write_text("keep me", encoding="utf-8")
    calls = _patch_fake_install(monkeypatch)
    cpu_runtime.start_cpu_runtime_install(settings)
    status = _wait_status(settings, "error")
    assert "unmarked CPU runtime directory" in status["message"]
    assert sentinel.read_text(encoding="utf-8") == "keep me"
    assert calls == {"download": 0, "install": 0, "verify": 0}


def test_preexisting_staging_collision_is_not_deleted(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path)
    _write_root_marker(settings)
    fixed = SimpleNamespace(hex="a" * 32)
    monkeypatch.setattr(cpu_runtime.uuid, "uuid4", lambda: fixed)
    staging = cpu_runtime.managed_root(settings) / f".cpu-runtime-{'a' * 10}"
    staging.mkdir(parents=True)
    sentinel = staging / "sentinel.txt"
    sentinel.write_text("keep", encoding="utf-8")
    _patch_fake_install(monkeypatch)
    cpu_runtime.start_cpu_runtime_install(settings)
    status = _wait_status(settings, "error")
    assert "staging path" in status["message"]
    assert sentinel.read_text(encoding="utf-8") == "keep"


def test_preexisting_backup_collision_is_not_deleted(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path)
    _write_root_marker(settings)
    final = cpu_runtime.managed_runtime_dir(settings)
    final.mkdir(parents=True)
    (final / cpu_runtime.RUNTIME_MARKER).write_text(
        json.dumps(
            {
                "schema": cpu_runtime.RUNTIME_SCHEMA,
                "kind": cpu_runtime.RUNTIME_KIND,
            }
        ),
        encoding="utf-8",
    )
    snapshot = cpu_runtime._snapshot_from_settings(settings, "b" * 32)
    backup = snapshot.backup_dir
    backup.mkdir(parents=True)
    sentinel = backup / "sentinel.txt"
    sentinel.write_text("keep", encoding="utf-8")
    staging = snapshot.staging_dir
    staging.mkdir(parents=True)
    (staging / cpu_runtime.RUNTIME_MARKER).write_text(
        json.dumps(
            {
                "schema": cpu_runtime.RUNTIME_SCHEMA,
                "kind": cpu_runtime.RUNTIME_KIND,
            }
        ),
        encoding="utf-8",
    )
    state = cpu_runtime._CpuRuntimeState(key="test", staging_dir=staging)
    with pytest.raises(RuntimeError, match="backup path"):
        cpu_runtime._activate_staged(settings, state, snapshot, staging)
    assert sentinel.read_text(encoding="utf-8") == "keep"
    assert final.is_dir()
    assert staging.is_dir()


def test_symlinked_root_and_low_disk_are_rejected(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path)
    target = tmp_path / "outside"
    target.mkdir()
    root = cpu_runtime.managed_root(settings)
    root.parent.mkdir(parents=True, exist_ok=True)
    root.symlink_to(target, target_is_directory=True)
    original_check_disk = cpu_runtime._check_disk_space
    _patch_fake_install(monkeypatch)
    cpu_runtime.start_cpu_runtime_install(settings)
    status = _wait_status(settings, "error")
    assert "symlink" in status["message"].lower() or "real directory" in status["message"]
    assert list(target.iterdir()) == []

    settings2 = _settings(tmp_path / "second")
    monkeypatch.setattr(cpu_runtime, "_check_disk_space", original_check_disk)
    monkeypatch.setattr(
        cpu_runtime.shutil,
        "disk_usage",
        lambda path: SimpleNamespace(free=100, total=1000),
    )
    cpu_runtime.start_cpu_runtime_install(settings2)
    status = _wait_status(settings2, "error")
    assert "Not enough free disk space" in status["message"]


def test_concurrent_start_runs_one_install(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path)
    monkeypatch.setattr(sys, "path", list(sys.path))
    release = threading.Event()
    started = threading.Event()
    calls = {"download": 0}

    def blocking_run(cmd, *, env, state, key, log_path, **kwargs):
        if "download" in cmd:
            calls["download"] += 1
            started.set()
            release.wait(5)
        elif "install" in cmd:
            target = Path(cmd[cmd.index("--target") + 1])
            target.mkdir(parents=True, exist_ok=True)
            for package in cpu_runtime._REQUIRED_PACKAGES:
                (target / package).mkdir(exist_ok=True)

    monkeypatch.setattr(cpu_runtime, "_run_cancellable", blocking_run)
    monkeypatch.setattr(cpu_runtime, "_verify_target", lambda target: {"ok": True})
    monkeypatch.setattr(cpu_runtime, "_check_disk_space", lambda root: None)
    cpu_runtime.start_cpu_runtime_install(settings)
    assert started.wait(2)
    cpu_runtime.start_cpu_runtime_install(settings)
    time.sleep(0.05)
    assert calls["download"] == 1
    release.set()
    assert _wait_status(settings, "ready")["ready"] is True


def test_activation_appends_verified_path_and_startup_reuses(
    tmp_path: Path, monkeypatch
) -> None:
    settings = _settings(tmp_path)
    site = _make_verified_runtime(settings)
    monkeypatch.setattr(sys, "path", list(sys.path))
    original = list(sys.path)
    assert cpu_runtime.activate_cpu_runtime(settings) is True
    assert sys.path[-1] == str(site)
    assert sys.path[: len(original)] == original
    assert cpu_runtime.activate_cpu_runtime(settings) is True
    assert sys.path.count(str(site)) == 1
    assert not (cpu_runtime.managed_root(settings) / "rocm-whisper").exists()

    monkeypatch.setattr(sys, "path", list(sys.path))
    from clipforge_backend.main import create_app

    create_app(settings)
    assert str(site) in sys.path
    assert sys.path[-1] == str(site)


def test_activation_does_not_execute_pth(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path)
    site = _make_verified_runtime(settings)
    marker = tmp_path / "pth-executed"
    (site / "evil.pth").write_text(
        f"import pathlib; pathlib.Path({str(marker)!r}).write_text('bad')\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "path", list(sys.path))
    assert cpu_runtime.activate_cpu_runtime(settings) is True
    assert not marker.exists()


def test_activation_rejects_unverified_or_symlinked_runtime(
    tmp_path: Path, monkeypatch
) -> None:
    settings = _settings(tmp_path)
    _write_root_marker(settings)
    final = cpu_runtime.managed_runtime_dir(settings)
    final.mkdir(parents=True)
    monkeypatch.setattr(sys, "path", list(sys.path))
    assert cpu_runtime.activate_cpu_runtime(settings) is False
    assert str(final / "site-packages") not in sys.path

    settings2 = _settings(tmp_path / "symlink")
    site = _make_verified_runtime(settings2)
    final2 = cpu_runtime.managed_runtime_dir(settings2)
    outside = tmp_path / "outside-site"
    site.rename(outside)
    site.symlink_to(outside, target_is_directory=True)
    assert cpu_runtime.activate_cpu_runtime(settings2) is False
    assert str(site) not in sys.path
