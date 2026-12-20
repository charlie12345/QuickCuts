from __future__ import annotations

import hashlib
import io
import tarfile
import threading
import time
from pathlib import Path

import pytest

from clipforge_backend import engines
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


def _make_tar(path: Path, members: dict[str, bytes], links: dict[str, str] | None = None) -> None:
    with tarfile.open(path, "w:xz") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755
            tar.addfile(info, io.BytesIO(data))
        for name, target in (links or {}).items():
            info = tarfile.TarInfo(name)
            info.type = tarfile.SYMTYPE
            info.linkname = target
            tar.addfile(info)


def test_safe_extract_rejects_traversal_and_escaping_symlink(tmp_path: Path):
    bad = tmp_path / "bad.tar.xz"
    _make_tar(bad, {"../evil": b"x"})
    with pytest.raises(ValueError):
        engines._safe_extract_tar(bad, tmp_path / "out")
    assert not (tmp_path / "evil").exists()

    link = tmp_path / "link.tar.xz"
    _make_tar(link, {"ok": b"x"}, links={"escape": "/etc/passwd"})
    with pytest.raises(ValueError):
        engines._safe_extract_tar(link, tmp_path / "out2")


def test_ffmpeg_install_verifies_sha_and_activates(tmp_path: Path, monkeypatch):
    settings = _settings(tmp_path)
    archive = tmp_path / "ffmpeg.tar.xz"
    _make_tar(
        archive,
        {
            "ffmpeg-build/bin/ffmpeg": b"#!/bin/sh\necho 'ffmpeg version test'\n",
            "ffmpeg-build/bin/ffprobe": b"#!/bin/sh\necho 'ffprobe version test'\n",
        },
    )
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    monkeypatch.setitem(engines.FFMPEG_RELEASE, "sha256", digest)
    monkeypatch.setitem(engines.FFMPEG_RELEASE, "url", "https://example.invalid/ffmpeg.tar.xz")
    monkeypatch.setitem(engines.FFMPEG_RELEASE, "size", archive.stat().st_size)

    def fake_download(url, dest, cancel_event, on_bytes, *, expected_size=0):
        data = archive.read_bytes()
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        on_bytes(len(data), len(data))

    monkeypatch.setattr(engines, "_download_to_file", fake_download)
    monkeypatch.setattr(engines, "_validate_ffmpeg_pair", lambda ff, fp: (True, None))

    engines.start_ffmpeg_install(settings)
    deadline = time.time() + 5
    while time.time() < deadline:
        info = engines.ffmpeg_status(settings)
        if info["status"] == "installed":
            break
        time.sleep(0.02)
    info = engines.ffmpeg_status(settings)
    assert info["status"] == "installed"
    assert info["managed"] is True
    assert Path(info["path"]).is_file()
    assert Path(info["ffprobePath"]).is_file()
    assert not list(engines._ffmpeg_root(settings).glob(".staging-*"))


def test_ffmpeg_install_rejects_bad_sha(tmp_path: Path, monkeypatch):
    settings = _settings(tmp_path)
    archive = tmp_path / "ffmpeg.tar.xz"
    _make_tar(archive, {"bin/ffmpeg": b"x", "bin/ffprobe": b"y"})
    monkeypatch.setitem(engines.FFMPEG_RELEASE, "sha256", "0" * 64)
    monkeypatch.setitem(engines.FFMPEG_RELEASE, "url", "https://example.invalid/x")
    def fake_download(url, dest, cancel, on_bytes, **kw):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(archive.read_bytes())
        on_bytes(1, 1)

    monkeypatch.setattr(engines, "_download_to_file", fake_download)
    engines.start_ffmpeg_install(settings)
    deadline = time.time() + 5
    while time.time() < deadline:
        info = engines.ffmpeg_status(settings)
        if info["status"] == "error":
            break
        time.sleep(0.02)
    info = engines.ffmpeg_status(settings)
    assert info["status"] == "error"
    assert "SHA-256" in info["error"]
    assert not list(engines._ffmpeg_root(settings).glob(".staging-*"))


def test_whisper_streaming_download_reports_real_bytes_and_cancel(tmp_path: Path, monkeypatch):
    settings = _settings(tmp_path)
    manifest = (
        "rev123",
        [
            {
                "path": "config.json",
                "size": 10,
                "sha256": hashlib.sha256(b"x" * 10).hexdigest(),
            },
            {
                "path": "model.bin",
                "size": 20,
                "sha256": hashlib.sha256(b"x" * 20).hexdigest(),
            },
        ],
    )
    monkeypatch.setattr(engines, "_fetch_model_manifest", lambda model: manifest)
    seen: list[tuple[int, int]] = []

    def fake_download(url, dest, cancel_event, on_bytes, *, expected_size=0):
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = b"x" * expected_size
        dest.write_bytes(data)
        on_bytes(len(data), len(data))

    monkeypatch.setattr(engines, "_download_to_file", fake_download)
    progress: list[float] = []
    dest = tmp_path / "partial"
    engines._download_whisper_model("base.en", dest, threading.Event(), progress.append)
    assert progress[-1] == 100.0
    repo = dest / "models--Systran--faster-whisper-base.en"
    assert (repo / "snapshots" / "rev123" / "model.bin").read_bytes() == b"x" * 20
    assert (repo / "refs" / "main").read_text() == "rev123"


def test_whisper_download_cancel_aborts_mid_stream(tmp_path: Path, monkeypatch):
    cancel = threading.Event()
    cancel.set()
    monkeypatch.setattr(
        engines, "_fetch_model_manifest",
        lambda model: (
            "rev",
            [
                {
                    "path": "model.bin",
                    "size": 5,
                    "sha256": hashlib.sha256(b"x" * 5).hexdigest(),
                }
            ],
        ),
    )
    with pytest.raises(engines._DownloadCancelled):
        engines._download_whisper_model("base.en", tmp_path / "p", cancel, lambda p: None)


def test_whisper_download_uses_exact_hf_url_without_duplicate_repo(
    tmp_path: Path, monkeypatch
):
    manifest = (
        "rev123",
        [
            {
                "path": "model.bin",
                "size": 7,
                "sha256": hashlib.sha256(b"weights").hexdigest(),
            }
        ],
    )
    monkeypatch.setattr(engines, "_fetch_model_manifest", lambda model: manifest)
    urls: list[str] = []

    def fake_download(url, dest, cancel_event, on_bytes, *, expected_size=0):
        urls.append(url)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"weights")
        on_bytes(7, 7)

    monkeypatch.setattr(engines, "_download_to_file", fake_download)
    engines._download_whisper_model(
        "base.en", tmp_path / "partial", threading.Event(), lambda p: None
    )
    assert urls == [
        "https://huggingface.co/Systran/faster-whisper-base.en/resolve/rev123/model.bin"
    ]


def test_whisper_repair_preserves_existing_model_tree_as_backup(
    tmp_path: Path, monkeypatch
):
    settings = _settings(tmp_path)
    data = b"weights"
    monkeypatch.setitem(
        engines.WHISPER_MODELS,
        "base.en",
        {
            "repo": "Systran/faster-whisper-base.en",
            "revision": "rev",
            "files": {
                "model.bin": {
                    "size": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
            },
        },
    )
    final = engines._model_path(settings)
    final.mkdir(parents=True)
    (final / "user-sentinel.txt").write_text("keep me", encoding="utf-8")

    def fake_download(model, dest, cancel_event, on_progress):
        repo = dest / engines._model_dir_name(model)
        snap = repo / "snapshots" / "rev"
        snap.mkdir(parents=True)
        (repo / "refs").mkdir()
        (repo / "refs" / "main").write_text("rev", encoding="utf-8")
        (snap / "model.bin").write_bytes(data)
        on_progress(100.0)

    monkeypatch.setattr(engines, "_download_whisper_model", fake_download)
    engines.start_whisper_install(settings)
    deadline = time.time() + 5
    while time.time() < deadline:
        if engines.whisper_status(settings)["status"] == "installed":
            break
        time.sleep(0.02)
    assert engines.whisper_status(settings)["status"] == "installed"
    assert (final / "snapshots" / "rev" / "model.bin").read_bytes() == data
    backups = list(
        settings.model_cache_dir.glob(
            ".backup-models--Systran--faster-whisper-base.en-*"
        )
    )
    assert len(backups) == 1
    assert (backups[0] / "user-sentinel.txt").read_text(encoding="utf-8") == "keep me"


def test_whisper_install_uses_model_captured_at_start_when_setting_changes(
    tmp_path: Path, monkeypatch
):
    settings = _settings(tmp_path)
    data = b"weights"
    monkeypatch.setitem(
        engines.WHISPER_MODELS,
        "base.en",
        {
            "repo": "Systran/faster-whisper-base.en",
            "revision": "rev",
            "files": {
                "model.bin": {
                    "size": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
            },
        },
    )
    started = threading.Event()
    release = threading.Event()
    seen_models: list[str] = []

    def fake_download(model, dest, cancel_event, on_progress):
        seen_models.append(model)
        repo = dest / engines._model_dir_name(model)
        snap = repo / "snapshots" / "rev"
        snap.mkdir(parents=True)
        (repo / "refs").mkdir()
        (repo / "refs" / "main").write_text("rev", encoding="utf-8")
        (snap / "model.bin").write_bytes(data)
        started.set()
        release.wait(timeout=5)
        on_progress(100.0)

    monkeypatch.setattr(engines, "_download_whisper_model", fake_download)
    engines.start_whisper_install(settings)
    assert started.wait(timeout=5)
    settings.whisper_model = "tiny"
    release.set()
    deadline = time.time() + 5
    base_repo = settings.model_cache_dir / "models--Systran--faster-whisper-base.en"
    while time.time() < deadline:
        if engines._has_model_files(base_repo, "base.en"):
            break
        time.sleep(0.02)
    assert seen_models == ["base.en"]
    assert engines._has_model_files(base_repo, "base.en")
    assert not (
        settings.model_cache_dir / "models--Systran--faster-whisper-tiny"
    ).exists()


def test_existing_system_ffmpeg_is_preserved_when_no_managed_install(tmp_path: Path):
    import shutil
    from fastapi.testclient import TestClient
    from clipforge_backend.main import create_app

    system_ffmpeg = shutil.which("ffmpeg")
    if not system_ffmpeg:
        pytest.skip("system ffmpeg not available")
    settings = _settings(tmp_path)
    settings.ffmpeg_bin = system_ffmpeg
    settings.ffprobe_bin = shutil.which("ffprobe") or "ffprobe"
    client = TestClient(create_app(settings))
    ffmpeg = next(e for e in client.get("/api/engines").json()["engines"] if e["id"] == "ffmpeg")
    assert ffmpeg["status"] == "installed"
    assert ffmpeg["path"] == system_ffmpeg
    assert not ffmpeg.get("managed", False)


def test_whisper_status_detects_incomplete_model_and_allows_repair(
    tmp_path: Path, monkeypatch
):
    settings = _settings(tmp_path)
    expected = {
        "model.bin": b"partial",
        "config.json": b"{}",
        "tokenizer.json": b"{}",
        "vocabulary.txt": b"a\n",
    }
    monkeypatch.setitem(
        engines.WHISPER_MODELS,
        "base.en",
        {
            "repo": "Systran/faster-whisper-base.en",
            "revision": "rev1",
            "files": {
                name: {
                    "size": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
                for name, data in expected.items()
            },
        },
    )
    repo = settings.model_cache_dir / "models--Systran--faster-whisper-base.en"
    snap = repo / "snapshots" / "rev1"
    snap.mkdir(parents=True)
    (repo / "refs").mkdir()
    (repo / "refs" / "main").write_text("rev1", encoding="utf-8")
    (snap / "model.bin").write_bytes(expected["model.bin"])
    (snap / "config.json").write_bytes(expected["config.json"])
    # Missing tokenizer/vocabulary must be treated as not installed.
    assert engines.whisper_status(settings)["status"] == "missing"
    (snap / "tokenizer.json").write_bytes(expected["tokenizer.json"])
    (snap / "vocabulary.txt").write_bytes(expected["vocabulary.txt"])
    assert engines.whisper_status(settings)["status"] == "installed"
    # Corrupting a cached file must make it untrusted again.
    (snap / "model.bin").write_bytes(b"corrupt")
    assert engines.whisper_status(settings)["status"] == "missing"


def test_managed_ffmpeg_becomes_active_for_rendering_after_install(tmp_path: Path, monkeypatch):
    from fastapi.testclient import TestClient
    from clipforge_backend.main import create_app

    settings = _settings(tmp_path)
    client = TestClient(create_app(settings))
    assert settings.ffmpeg_bin == "definitely-not-ffmpeg"

    archive = tmp_path / "ffmpeg.tar.xz"
    _make_tar(
        archive,
        {
            "ffmpeg-build/bin/ffmpeg": b"#!/bin/sh\necho 'ffmpeg version test'\n",
            "ffmpeg-build/bin/ffprobe": b"#!/bin/sh\necho 'ffprobe version test'\n",
        },
    )
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    monkeypatch.setitem(engines.FFMPEG_RELEASE, "sha256", digest)
    monkeypatch.setitem(engines.FFMPEG_RELEASE, "url", "https://example.invalid/ffmpeg.tar.xz")
    monkeypatch.setitem(engines.FFMPEG_RELEASE, "size", archive.stat().st_size)

    def fake_download(url, dest, cancel_event, on_bytes, *, expected_size=0):
        data = archive.read_bytes()
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        on_bytes(len(data), len(data))

    monkeypatch.setattr(engines, "_download_to_file", fake_download)
    monkeypatch.setattr(engines, "_validate_ffmpeg_pair", lambda ff, fp: (True, None))

    engines.start_ffmpeg_install(settings)
    deadline = time.time() + 5
    while time.time() < deadline:
        info = engines.ffmpeg_status(settings)
        if info["status"] == "installed":
            break
        time.sleep(0.02)
    assert settings.ffmpeg_bin == str(engines._ffmpeg_install_dir(settings) / "ffmpeg")
    assert settings.ffprobe_bin == str(engines._ffmpeg_install_dir(settings) / "ffprobe")

    # A fresh app instance also picks up the managed install on startup.
    fresh = _settings(tmp_path / "fresh")
    fresh.data_dir = settings.data_dir
    fresh.ensure_dirs()
    create_app(fresh)
    assert fresh.ffmpeg_bin == settings.ffmpeg_bin
    assert fresh.ffprobe_bin == settings.ffprobe_bin
