import os
import stat
import threading
import time
from pathlib import Path

import pytest

from clipforge_backend import engines
from clipforge_backend.config import Settings


def _make_executable(path: Path, body: str) -> Path:
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def test_detect_ffmpeg_finds_binary(tmp_path: Path):
    script = _make_executable(
        tmp_path / "ffmpeg",
        "#!/bin/sh\necho 'ffmpeg version 9.1'\n",
    )
    settings = Settings(
        work_dir=tmp_path / "work",
        model_cache_dir=tmp_path / "models",
        ffmpeg_bin=str(script),
    )
    info = engines.detect_ffmpeg(settings)
    assert info["id"] == "ffmpeg"
    assert info["status"] == "installed"
    assert info["path"].endswith("ffmpeg")
    assert "ffmpeg version 9.1" in info["version"]


def test_detect_ffmpeg_missing(tmp_path: Path):
    settings = Settings(
        work_dir=tmp_path / "work",
        model_cache_dir=tmp_path / "models",
        ffmpeg_bin="definitely-not-ffmpeg",
    )
    info = engines.detect_ffmpeg(settings)
    assert info["id"] == "ffmpeg"
    assert info["status"] == "missing"


def test_whisper_status_missing_when_cache_empty(settings: Settings):
    info = engines.whisper_status(settings)
    assert info["id"] == "whisper"
    assert info["status"] == "missing"
    assert info["modelPath"]
    assert str(settings.model_cache_dir) in info["modelPath"]


def test_whisper_install_cancel_returns_to_missing(settings: Settings, monkeypatch):
    started = threading.Event()
    finished = threading.Event()

    def fake_download(model, dest, cancel_event, on_progress):
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "model.bin").write_bytes(b"partial")
        started.set()
        cancel_event.wait(timeout=5)
        finished.set()

    monkeypatch.setattr(engines, "_download_whisper_model", fake_download)

    engines.start_whisper_install(settings)
    assert started.wait(timeout=5)

    deadline = time.time() + 5
    while time.time() < deadline:
        if engines.whisper_status(settings)["status"] == "downloading":
            break
        time.sleep(0.02)
    assert engines.whisper_status(settings)["status"] == "downloading"

    engines.cancel_whisper_install(settings)
    assert finished.wait(timeout=5)

    info = engines.whisper_status(settings)
    assert info["status"] == "missing"
    assert not list(settings.model_cache_dir.glob("*.partial*"))
    assert not list(settings.model_cache_dir.glob(".partial*"))


def _wait_for_no_install_thread(timeout: float = 5.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not any(
            t.name == "whisper-model-install" and t.is_alive()
            for t in threading.enumerate()
        ):
            return
        time.sleep(0.02)
    raise AssertionError("install thread did not exit")


def test_whisper_cancel_ignoring_download_does_not_collide_with_reinstall(
    settings: Settings, monkeypatch
):
    import hashlib

    monkeypatch.setitem(
        engines.WHISPER_MODELS,
        "base.en",
        {
            "repo": "Systran/faster-whisper-base.en",
            "revision": "rev",
            "files": {
                "model.bin": {
                    "size": len(b"new-attempt"),
                    "sha256": hashlib.sha256(b"new-attempt").hexdigest(),
                }
            },
        },
    )
    release_old = threading.Event()
    started_old = threading.Event()
    calls: list[Path] = []

    def stubborn_download(model, dest, cancel_event, on_progress):
        calls.append(dest)
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "model.bin").write_bytes(b"old-attempt")
        started_old.set()
        # Deliberately ignores cancel_event, like an in-flight HTTP transfer.
        release_old.wait(timeout=5)

    monkeypatch.setattr(engines, "_download_whisper_model", stubborn_download)

    engines.start_whisper_install(settings)
    assert started_old.wait(timeout=5)
    old_thread = next(
        t for t in threading.enumerate() if t.name == "whisper-model-install"
    )
    old_partial = calls[0]
    assert old_partial.is_dir()

    engines.cancel_whisper_install(settings)
    assert engines.whisper_status(settings)["status"] == "missing"
    assert not old_partial.exists()

    # Old worker is still alive, but a reinstall must still start immediately
    # using its own partial directory rather than returning "missing".
    release_new = threading.Event()
    started_new = threading.Event()

    def new_download(model, dest, cancel_event, on_progress):
        calls.append(dest)
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "model.bin").write_bytes(b"new-attempt")
        started_new.set()
        release_new.wait(timeout=5)

    monkeypatch.setattr(engines, "_download_whisper_model", new_download)
    engines.start_whisper_install(settings)
    assert started_new.wait(timeout=5)
    assert len(calls) == 2
    assert calls[1] != old_partial
    assert calls[1].is_dir()
    assert (calls[1] / "model.bin").read_bytes() == b"new-attempt"
    assert engines.whisper_status(settings)["status"] == "downloading"

    # Let the old cancelled worker exit; it must not delete the new attempt.
    release_old.set()
    old_thread.join(timeout=2.0)
    assert not old_thread.is_alive()
    assert calls[1].is_dir()
    assert (calls[1] / "model.bin").read_bytes() == b"new-attempt"
    assert not old_partial.exists()

    release_new.set()
    deadline = time.time() + 5
    while time.time() < deadline:
        if engines.whisper_status(settings)["status"] == "installed":
            break
        time.sleep(0.02)
    info = engines.whisper_status(settings)
    assert info["status"] == "installed"
    assert (Path(info["modelPath"]) / "model.bin").read_bytes() == b"new-attempt"
    assert not list(settings.model_cache_dir.glob(".partial-*"))


def test_whisper_status_ignores_stray_files_without_model_bin(settings: Settings, monkeypatch):
    import hashlib

    monkeypatch.setitem(
        engines.WHISPER_MODELS,
        "base.en",
        {
            "repo": "Systran/faster-whisper-base.en",
            "revision": "abc123",
            "files": {
                "model.bin": {
                    "size": 7,
                    "sha256": hashlib.sha256(b"weights").hexdigest(),
                }
            },
        },
    )
    model_dir = engines._model_path(settings)
    model_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / "README.txt").write_text("not a model")
    info = engines.whisper_status(settings)
    assert info["status"] == "missing"

    snapshot = model_dir / "snapshots" / "abc123"
    snapshot.mkdir(parents=True)
    (snapshot / "model.bin").write_bytes(b"weights")
    info = engines.whisper_status(settings)
    assert info["status"] == "installed"


def test_whisper_corrupt_offline_cache_is_not_trusted(settings: Settings, monkeypatch):
    import hashlib

    files = {
        "config.json": b"{}",
        "model.bin": b"weights",
    }
    monkeypatch.setitem(
        engines.WHISPER_MODELS,
        "base.en",
        {
            "repo": "Systran/faster-whisper-base.en",
            "revision": "rev",
            "files": {
                name: {
                    "size": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
                for name, data in files.items()
            },
        },
    )
    repo = engines._model_path(settings)
    snap = repo / "snapshots" / "rev"
    snap.mkdir(parents=True)
    (repo / "refs").mkdir()
    (repo / "refs" / "main").write_text("rev", encoding="utf-8")
    for name, data in files.items():
        (snap / name).write_bytes(data)
    assert engines.whisper_status(settings)["status"] == "installed"

    (snap / "model.bin").write_bytes(b"corrupt")
    assert engines.whisper_status(settings)["status"] == "missing"
    assert engines._has_model_files(repo, "base.en") is False


def test_whisper_download_rejects_bad_hash_and_preserves_existing(
    tmp_path: Path, monkeypatch
):
    import hashlib

    manifest = (
        "rev",
        [
            {
                "path": "model.bin",
                "size": 7,
                "sha256": hashlib.sha256(b"weights").hexdigest(),
            }
        ],
    )
    monkeypatch.setattr(engines, "_fetch_model_manifest", lambda model: manifest)

    def fake_download(url, dest, cancel_event, on_bytes, *, expected_size=0):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"corrupt")
        on_bytes(len(b"corrupt"), len(b"corrupt"))

    monkeypatch.setattr(engines, "_download_to_file", fake_download)
    dest = tmp_path / "partial"
    target = (
        dest
        / "models--Systran--faster-whisper-base.en"
        / "snapshots"
        / "rev"
        / "model.bin"
    )
    target.parent.mkdir(parents=True)
    target.write_bytes(b"old-corrupt")
    with pytest.raises(RuntimeError, match="integrity verification"):
        engines._download_whisper_model(
            "base.en", dest, threading.Event(), lambda p: None
        )
    assert target.read_bytes() == b"old-corrupt"
    assert not list(target.parent.glob("*.part"))


def test_whisper_install_preserves_hf_shared_blobs_layout(
    settings: Settings, monkeypatch
):
    import hashlib

    sha = "a" * 64
    monkeypatch.setitem(
        engines.WHISPER_MODELS,
        "base.en",
        {
            "repo": "Systran/faster-whisper-base.en",
            "revision": "rev",
            "files": {
                "model.bin": {
                    "size": 7,
                    "sha256": hashlib.sha256(b"weights").hexdigest(),
                }
            },
        },
    )
    started = threading.Event()
    release = threading.Event()

    def fake_download(model, dest, cancel_event, on_progress):
        repo = dest / engines._model_dir_name(model)
        shared = dest / "blobs" / "fb" / sha
        shared.parent.mkdir(parents=True)
        shared.write_bytes(b"weights")
        (repo / "blobs").mkdir(parents=True)
        (repo / "blobs" / sha).symlink_to(f"../../blobs/fb/{sha}")
        snap = repo / "snapshots" / "rev"
        snap.mkdir(parents=True)
        (snap / "model.bin").symlink_to(f"../../blobs/{sha}")
        started.set()
        release.wait(timeout=5)

    monkeypatch.setattr(engines, "_download_whisper_model", fake_download)
    engines.start_whisper_install(settings)
    assert started.wait(timeout=5)
    release.set()

    deadline = time.time() + 5
    while time.time() < deadline:
        info = engines.whisper_status(settings)
        if info["status"] == "installed":
            break
        time.sleep(0.02)
    info = engines.whisper_status(settings)
    assert info["status"] == "installed"
    model_path = Path(info["modelPath"])
    assert (model_path / "snapshots" / "rev" / "model.bin").read_bytes() == b"weights"
    assert not list(settings.model_cache_dir.glob(".partial-*"))
