from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from clipforge_backend.config import Settings
from clipforge_backend.main import create_app


def _settings(tmp_path: Path) -> Settings:
    s = Settings(
        data_dir=tmp_path / "data",
        work_dir=tmp_path / "work",
        model_cache_dir=tmp_path / "models",
        whisper_rocm_cache_dir=tmp_path / "rocm",
        ffmpeg_bin="definitely-not-ffmpeg",
        ffprobe_bin="definitely-not-ffprobe",
    )
    s.ensure_dirs()
    return s


def _make_job(settings: Settings) -> str:
    job = settings.work_dir / "jobrestore1"
    job.mkdir(parents=True)
    (job / "source.mp4").write_bytes(b"source")
    (job / "short-1.mp4").write_bytes(b"one")
    (job / "short-2.mp4").write_bytes(b"two")
    meta = {
        "id": job.name,
        "sourceName": "v.mp4",
        "createdAt": 1,
        "status": "done",
        "progress": {"percent": 100, "stageIndex": 5, "foundCount": 2, "etaSec": 0},
        "settings": {},
        "shorts": [
            {"id": "short-1", "title": "One", "hookScore": 1, "durationSec": 30, "startAtSec": 0,
             "captionLines": [], "gradient": "g", "fileName": "one.mp4", "file": "short-1.mp4"},
            {"id": "short-2", "title": "Two", "hookScore": 1, "durationSec": 30, "startAtSec": 0,
             "captionLines": [], "gradient": "g", "fileName": "two.mp4", "file": "short-2.mp4"},
        ],
    }
    (job / "job.json").write_text(json.dumps(meta), encoding="utf-8")
    return job.name


def test_soft_delete_restore_preserves_order_and_survives_restart(tmp_path: Path):
    settings = _settings(tmp_path)
    job_id = _make_job(settings)
    client = TestClient(create_app(settings))
    assert client.delete(f"/api/jobs/{job_id}/shorts/short-1").status_code == 200
    assert [s["id"] for s in client.get("/api/jobs").json()["jobs"][0]["shorts"]] == ["short-2"]

    restarted = TestClient(create_app(_settings(tmp_path)))
    restored = restarted.post(f"/api/jobs/{job_id}/shorts/short-1/restore")
    assert restored.status_code == 200
    assert restored.json()["short"]["id"] == "short-1"
    ids = [s["id"] for s in restarted.get("/api/jobs").json()["jobs"][0]["shorts"]]
    assert ids == ["short-1", "short-2"]


def test_restore_after_all_shorts_deleted_survives_restart(tmp_path: Path):
    settings = _settings(tmp_path)
    job_id = _make_job(settings)
    client = TestClient(create_app(settings))
    client.delete(f"/api/jobs/{job_id}/shorts/short-1")
    client.delete(f"/api/jobs/{job_id}/shorts/short-2")
    assert client.get("/api/jobs").json()["jobs"] == []

    restarted = TestClient(create_app(_settings(tmp_path)))
    assert restarted.post(f"/api/jobs/{job_id}/shorts/short-2/restore").status_code == 200
    assert [s["id"] for s in restarted.get("/api/jobs").json()["jobs"][0]["shorts"]] == ["short-2"]


def test_storage_usage_reports_real_bytes_and_cleanup_only_caches(tmp_path: Path):
    settings = _settings(tmp_path)
    job_id = _make_job(settings)
    job = settings.work_dir / job_id
    cache = job / "short-1.download-abc123.mp4"
    cache.write_bytes(b"x" * 1000)
    (settings.model_cache_dir / "model.bin").write_bytes(b"m" * 500)
    client = TestClient(create_app(settings))
    usage = client.get("/api/storage").json()
    assert usage["breakdown"]["jobs"] >= 1000 + 6 + 3
    assert usage["breakdown"]["models"] == 500
    assert usage["jobs"][0]["id"] == job_id
    assert usage["disk"]["totalBytes"] > 0

    cleaned = client.post("/api/storage/cleanup").json()
    assert cleaned["removedFiles"] == 1
    assert cleaned["removedBytes"] == 1000
    assert not cache.exists()
    assert (job / "source.mp4").is_file()
    assert (job / "short-1.mp4").is_file()


def test_alternate_storage_location_persists_and_keeps_projects_discoverable(tmp_path: Path, monkeypatch):
    # This test covers the default managed runtime path. Explicit runtime
    # overrides are covered separately in test_user_settings.py.
    for name in (
        "QUICKCUTS_ROCM_PYTHON",
        "QUICKCUTS_WHISPER_ROCM_CACHE",
        "CLIPFORGE_MODEL_CACHE",
    ):
        monkeypatch.delenv(name, raising=False)
    settings = _settings(tmp_path)
    job_id = _make_job(settings)
    alt = tmp_path / "alt-storage"
    client = TestClient(create_app(settings))
    resp = client.post("/api/storage/location", json={"location": str(alt)})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["location"] == str(alt.resolve())
    assert body["freeBytes"] > 0
    assert settings.storage_root == alt.resolve()
    assert settings.whisper_rocm_cache_dir == alt.resolve() / "models" / "whisper-rocm"
    assert settings.model_cache_dir == alt.resolve() / "models"
    assert settings.rocm_python == str(alt.resolve() / "runtimes" / "rocm-whisper" / "bin" / "python3.12")
    # Existing project remains in its original work directory and is discoverable.
    assert [j["id"] for j in client.get("/api/jobs").json()["jobs"]] == [job_id]

    restarted_settings = _settings(tmp_path)
    restarted = TestClient(create_app(restarted_settings))
    assert restarted_settings.storage_root == alt.resolve()
    assert restarted_settings.whisper_rocm_cache_dir == alt.resolve() / "models" / "whisper-rocm"
    assert [j["id"] for j in restarted.get("/api/jobs").json()["jobs"]] == [job_id]
    assert restarted.get("/api/storage/location").json()["location"] == str(alt.resolve())


def test_storage_location_rejects_invalid_unwritable_and_unavailable_paths(tmp_path: Path, monkeypatch):
    from clipforge_backend import user_settings

    settings = _settings(tmp_path)
    client = TestClient(create_app(settings))
    assert client.post("/api/storage/location", json={"location": "relative/path"}).status_code == 400
    not_dir = tmp_path / "a-file"
    not_dir.write_text("x", encoding="utf-8")
    assert client.post("/api/storage/location", json={"location": str(not_dir)}).status_code == 400
    # Unwritable parent (a file used as a directory component).
    assert client.post("/api/storage/location", json={"location": str(not_dir / "child")}).status_code == 400

    monkeypatch.setattr(
        user_settings.shutil, "disk_usage",
        lambda p: type("D", (), {"free": 0, "total": 100})(),
    )
    assert client.post("/api/storage/location", json={"location": str(tmp_path / "full")}).status_code == 400

    def broken(p):
        raise OSError("volume unavailable")

    monkeypatch.setattr(user_settings.shutil, "disk_usage", broken)
    assert client.post("/api/storage/location", json={"location": str(tmp_path / "gone")}).status_code == 400


def test_storage_usage_does_not_double_count_nested_rocm_models_and_uses_alt_runtime(tmp_path: Path):
    settings = _settings(tmp_path)
    alt = tmp_path / "alt"
    settings.storage_root = alt
    settings.whisper_rocm_cache_dir = alt / "models" / "whisper-rocm"
    settings.model_cache_dir = alt / "models"
    settings.ensure_dirs()
    settings.whisper_rocm_cache_dir.mkdir(parents=True, exist_ok=True)
    (settings.model_cache_dir / "cpu.bin").write_bytes(b"c" * 100)
    (settings.whisper_rocm_cache_dir / "tiny.pt").write_bytes(b"g" * 200)
    runtime = alt / "runtimes" / "rocm-whisper"
    runtime.mkdir(parents=True)
    (runtime / "python").write_bytes(b"r" * 300)
    client = TestClient(create_app(settings))
    usage = client.get("/api/storage").json()
    assert usage["breakdown"]["models"] == 300
    assert usage["breakdown"]["runtimes"] == 300
    assert usage["storageLocation"] == str(alt)
