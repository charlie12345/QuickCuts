from __future__ import annotations

import hashlib
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from clipforge_backend import engines, faces, gpu_setup
from clipforge_backend.config import Settings
from clipforge_backend.main import create_app
from clipforge_backend.transcription import whisper_rocm


def _settings(tmp_path: Path, **kw) -> Settings:
    s = Settings(
        data_dir=tmp_path / "data",
        work_dir=tmp_path / "work",
        model_cache_dir=tmp_path / "models",
        static_dir=tmp_path / "dist",
        ffmpeg_bin="definitely-not-ffmpeg",
        ffprobe_bin="definitely-not-ffprobe",
        **kw,
    )
    s.ensure_dirs()
    return s


def test_source_only_licenses_never_fall_back_to_spa(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path)
    static = settings.static_dir
    static.mkdir(parents=True)
    (static / "index.html").write_text("<html>SPA</html>", encoding="utf-8")
    monkeypatch.delenv("QUICKCUTS_SOURCE_ARCHIVE", raising=False)
    monkeypatch.delenv("QUICKCUTS_SOURCE_URL", raising=False)
    client = TestClient(create_app(settings))

    index = client.get("/licenses/index.html")
    assert index.status_code == 200
    assert "AGPL-3.0-only" in index.text
    assert "/licenses/LICENSE" not in index.text or 'href="LICENSE"' in index.text
    assert 'href="LICENSE"' in index.text
    assert 'href="THIRD_PARTY_NOTICES.md"' in index.text
    assert 'href="DEPENDENCIES.md"' in index.text
    assert "licenses/" in index.text

    lic = client.get("/licenses/LICENSE")
    assert lic.status_code == 200
    assert "GNU AFFERO GENERAL PUBLIC LICENSE" in lic.text
    assert client.get("/licenses/THIRD_PARTY_NOTICES.md").status_code == 200
    assert client.get("/licenses/licenses/OPTIONAL_ENGINES.md").status_code == 200
    assert client.get("/licenses").status_code == 200

    # Missing archive and nonexistent paths must be 404, never 200 HTML.
    missing = client.get("/licenses/quickcuts-source.tar.gz")
    assert missing.status_code == 404
    assert "SPA" not in missing.text
    assert client.get("/licenses/does-not-exist.txt").status_code == 404
    assert client.get("/licenses/%2e%2e%2fLICENSE").status_code == 404
    assert client.get("/licenses/..%2fLICENSE").status_code == 404


def test_source_only_licenses_archive_and_url_env(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path)
    settings.static_dir.mkdir(parents=True)
    archive = tmp_path / "source.tar.gz"
    archive.write_bytes(b"archive-bytes")
    monkeypatch.setenv("QUICKCUTS_SOURCE_ARCHIVE", str(archive))
    monkeypatch.setenv("QUICKCUTS_SOURCE_URL", "https://example.org/quickcuts/source")
    client = TestClient(create_app(settings))

    index = client.get("/licenses/index.html")
    assert index.status_code == 200
    assert "quickcuts-source.tar.gz" in index.text
    assert "https://example.org/quickcuts/source" in index.text
    resp = client.get("/licenses/quickcuts-source.tar.gz")
    assert resp.status_code == 200
    assert resp.content == b"archive-bytes"


def test_packaged_licenses_served_with_404_for_missing(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    packaged = settings.static_dir / "licenses"
    packaged.mkdir(parents=True)
    (settings.static_dir / "index.html").write_text("<html>SPA</html>", encoding="utf-8")
    (packaged / "index.html").write_text("<html>licenses</html>", encoding="utf-8")
    (packaged / "LICENSE").write_text("license text", encoding="utf-8")
    (packaged / "quickcuts-source.tar.gz").write_bytes(b"pkg-source")
    client = TestClient(create_app(settings))

    assert client.get("/licenses").text == "<html>licenses</html>"
    assert client.get("/licenses/index.html").text == "<html>licenses</html>"
    assert client.get("/licenses/LICENSE").text == "license text"
    assert client.get("/licenses/quickcuts-source.tar.gz").content == b"pkg-source"
    assert client.get("/licenses/nope.txt").status_code == 404
    assert client.get("/licenses/%2e%2e/index.html").status_code == 404


def test_licenses_remain_public_when_remote_auth_enabled(tmp_path: Path) -> None:
    settings = _settings(tmp_path, remote_access=True, auth_token="secret-token")
    settings.static_dir.mkdir(parents=True)
    client = TestClient(create_app(settings))

    assert client.get("/licenses/index.html").status_code == 200
    assert client.get("/licenses/LICENSE").status_code == 200
    assert client.get("/api/jobs").status_code == 401
    assert client.get("/api/jobs", headers={"Authorization": "Bearer secret-token"}).status_code == 200


def test_yunet_status_and_explicit_opt_in_install(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path)
    payload = b"yunet-model-bytes"
    monkeypatch.setitem(engines.YUNET_MODEL, "size", len(payload))
    monkeypatch.setitem(engines.YUNET_MODEL, "sha256", hashlib.sha256(payload).hexdigest())
    monkeypatch.setitem(engines.YUNET_MODEL, "url", "https://example.invalid/yunet.onnx")
    monkeypatch.setattr(faces, "YUNET_MODEL_SHA256", hashlib.sha256(payload).hexdigest())

    def fake_download(url, dest, cancel_event, on_bytes, *, expected_size=0):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(payload)
        on_bytes(len(payload), len(payload))

    monkeypatch.setattr(engines, "_download_to_file", fake_download)
    client = TestClient(create_app(settings))
    status = client.get("/api/engines/yunet").json()
    assert status["status"] == "missing"
    assert status["provider"] == "OpenCV Zoo"
    assert status["license"] == "MIT"
    assert status["sizeBytes"] == len(payload)

    started = client.post("/api/engines/yunet/install").json()
    assert started["status"] in ("downloading", "installed")
    deadline = time.time() + 5
    final = {}
    while time.time() < deadline:
        final = client.get("/api/engines/yunet").json()
        if final["status"] == "installed":
            break
        time.sleep(0.02)
    assert final["status"] == "installed"
    assert Path(final["modelPath"]).read_bytes() == payload
    assert faces._ensure_yunet_model(settings) == Path(final["modelPath"])


def test_yunet_install_rejects_bad_sha(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path)
    payload = b"bad-yunet"
    monkeypatch.setitem(engines.YUNET_MODEL, "size", len(payload))
    monkeypatch.setitem(engines.YUNET_MODEL, "sha256", "0" * 64)
    monkeypatch.setitem(engines.YUNET_MODEL, "url", "https://example.invalid/yunet.onnx")

    def fake_download(url, dest, cancel_event, on_bytes, *, expected_size=0):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(payload)
        on_bytes(len(payload), len(payload))

    monkeypatch.setattr(engines, "_download_to_file", fake_download)
    engines.start_yunet_install(settings)
    deadline = time.time() + 5
    info = {}
    while time.time() < deadline:
        info = engines.yunet_status(settings)
        if info["status"] == "error":
            break
        time.sleep(0.02)
    assert info["status"] == "error"
    assert "SHA-256" in (info.get("error") or "")
    assert not (settings.model_cache_dir / str(engines.YUNET_MODEL["name"])).exists()


def test_rocm_model_present_rejects_corrupted_same_size_file(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path)
    good = b"good-whisper-model"
    bad = b"evil-whisper-model"
    assert len(good) == len(bad)
    sha = hashlib.sha256(good).hexdigest()
    monkeypatch.setitem(
        gpu_setup.WHISPER_MODELS,
        "tiny",
        {"url": f"https://example.invalid/{sha}/tiny.pt", "size": len(good)},
    )
    backend = whisper_rocm.WhisperRocmBackend(settings)
    path = backend._model_path("tiny")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bad)
    assert backend._model_present("tiny") is False
    path.write_bytes(good)
    assert backend._model_present("tiny") is True
