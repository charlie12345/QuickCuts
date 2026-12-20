from __future__ import annotations

import json
import shutil
from pathlib import Path

from fastapi.testclient import TestClient

from clipforge_backend.config import Settings
from clipforge_backend.main import create_app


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


def test_settings_persist_and_apply_across_restart(tmp_path: Path):
    settings = _settings(tmp_path)
    client = TestClient(create_app(settings))
    assert client.get("/api/settings").json()["setupCompleted"] is False
    resp = client.put("/api/settings", json={
        "videoEncoder": "libx264",
        "transcriptionBackend": "cpu",
        "whisperModel": "small.en",
        "allowCpuFallback": False,
        "setupCompleted": True,
    })
    assert resp.status_code == 200
    assert resp.json()["whisperModel"] == "small.en"
    assert settings.video_encoder == "libx264"
    assert settings.transcription_backend == "cpu"

    restarted_settings = _settings(tmp_path)
    client2 = TestClient(create_app(restarted_settings))
    data = client2.get("/api/settings").json()
    assert data["setupCompleted"] is True
    assert restarted_settings.whisper_model == "small.en"
    assert restarted_settings.allow_cpu_fallback is False


def test_settings_reject_invalid_values(tmp_path: Path):
    client = TestClient(create_app(_settings(tmp_path)))
    assert client.put("/api/settings", json={"whisperModel": "bogus"}).status_code == 400
    assert client.put("/api/settings", json={"transcriptionBackend": "cuda"}).status_code == 400
    assert client.put("/api/settings", json={"videoEncoder": "h264_nvenc"}).status_code == 400


def test_settings_roundtrip_with_default_storage_location(tmp_path: Path):
    settings = _settings(tmp_path)
    client = TestClient(create_app(settings))
    current = client.get("/api/settings").json()
    assert current["storageLocation"] == ""
    # The setup wizard sends the fetched settings object back with
    # setupCompleted set; the empty default location must not be rejected.
    current["setupCompleted"] = True
    resp = client.put("/api/settings", json=current)
    assert resp.status_code == 200, resp.text
    assert resp.json()["setupCompleted"] is True
    assert resp.json()["storageLocation"] == ""


def test_reset_storage_location_restores_env_defaults_immediately_and_after_restart(
    tmp_path: Path, monkeypatch
):
    env_models = tmp_path / "env-models"
    env_rocm_cache = tmp_path / "env-rocm-cache"
    env_rocm_python = tmp_path / "env-rocm-python" / "bin" / "python3.12"
    monkeypatch.setenv("CLIPFORGE_MODEL_CACHE", str(env_models))
    monkeypatch.setenv("QUICKCUTS_WHISPER_ROCM_CACHE", str(env_rocm_cache))
    monkeypatch.setenv("QUICKCUTS_ROCM_PYTHON", str(env_rocm_python))

    def make_settings() -> Settings:
        s = Settings(
            data_dir=tmp_path / "data",
            work_dir=tmp_path / "work",
            ffmpeg_bin="definitely-not-ffmpeg",
            ffprobe_bin="definitely-not-ffprobe",
        )
        s.ensure_dirs()
        return s

    settings = make_settings()
    job = settings.work_dir / "keep-job"
    job.mkdir(parents=True)
    (job / "job.json").write_text(
        json.dumps(
            {
                "id": "keep-job",
                "sourceName": "v.mp4",
                "createdAt": 1,
                "status": "done",
                "progress": {"percent": 100, "stageIndex": 5, "foundCount": 1, "etaSec": 0},
                "settings": {},
                "shorts": [
                    {
                        "id": "short-1",
                        "title": "One",
                        "hookScore": 1,
                        "durationSec": 30,
                        "startAtSec": 0,
                        "captionLines": [],
                        "gradient": "g",
                        "fileName": "one.mp4",
                        "file": "one.mp4",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (job / "one.mp4").write_bytes(b"one")
    client = TestClient(create_app(settings))
    alt = tmp_path / "alt-storage"
    resp = client.post("/api/storage/location", json={"location": str(alt)})
    assert resp.status_code == 200, resp.text
    assert settings.storage_root == alt.resolve()
    assert settings.model_cache_dir == alt.resolve() / "models"
    assert settings.whisper_rocm_cache_dir == alt.resolve() / "models" / "whisper-rocm"
    assert settings.rocm_python == str(env_rocm_python)
    (alt / "models" / "keep-model.bin").write_bytes(b"model")

    reset = client.post("/api/storage/location", json={"location": ""})
    assert reset.status_code == 200, reset.text
    assert reset.json()["location"] == ""
    assert settings.storage_root is None
    assert settings.model_cache_dir == env_models
    assert settings.whisper_rocm_cache_dir == env_rocm_cache
    assert settings.rocm_python == str(env_rocm_python)
    assert settings.storage_error is None
    # Projects and old storage data are untouched.
    assert (job / "job.json").is_file()
    assert (alt / "models" / "keep-model.bin").read_bytes() == b"model"

    restarted_settings = make_settings()
    restarted = TestClient(create_app(restarted_settings))
    assert restarted_settings.storage_root is None
    assert restarted_settings.model_cache_dir == env_models
    assert restarted_settings.whisper_rocm_cache_dir == env_rocm_cache
    assert restarted_settings.rocm_python == str(env_rocm_python)
    assert restarted.get("/api/settings").json()["storageLocation"] == ""
    assert [j["id"] for j in restarted.get("/api/jobs").json()["jobs"]] == ["keep-job"]


def test_reset_storage_location_restores_default_rocm_runtime_without_env(tmp_path: Path, monkeypatch):
    for name in ("CLIPFORGE_MODEL_CACHE", "QUICKCUTS_WHISPER_ROCM_CACHE", "QUICKCUTS_ROCM_PYTHON"):
        monkeypatch.delenv(name, raising=False)
    settings = _settings(tmp_path)
    initial_models = settings.model_cache_dir
    initial_rocm_cache = settings.whisper_rocm_cache_dir
    initial_rocm_python = settings.rocm_python
    client = TestClient(create_app(settings))
    alt = tmp_path / "alt"
    assert client.post("/api/storage/location", json={"location": str(alt)}).status_code == 200
    assert settings.rocm_python == str(alt.resolve() / "runtimes" / "rocm-whisper" / "bin" / "python3.12")
    assert client.put("/api/settings", json={"storageLocation": ""}).status_code == 200
    assert settings.storage_root is None
    assert settings.model_cache_dir == initial_models
    assert settings.whisper_rocm_cache_dir == initial_rocm_cache
    assert settings.rocm_python == initial_rocm_python


def test_unavailable_storage_mount_does_not_create_dirs_and_can_reset(tmp_path: Path, monkeypatch):
    for name in ("CLIPFORGE_MODEL_CACHE", "QUICKCUTS_WHISPER_ROCM_CACHE", "QUICKCUTS_ROCM_PYTHON"):
        monkeypatch.delenv(name, raising=False)
    settings = _settings(tmp_path)
    initial_models = settings.model_cache_dir
    initial_rocm_cache = settings.whisper_rocm_cache_dir
    initial_rocm_python = settings.rocm_python
    client = TestClient(create_app(settings))
    alt = tmp_path / "removable-drive" / "quickcuts"
    assert client.post("/api/storage/location", json={"location": str(alt)}).status_code == 200
    shutil.rmtree(alt.parent)  # simulate the drive being unmounted

    restarted_settings = _settings(tmp_path)
    restarted = TestClient(create_app(restarted_settings))
    assert restarted_settings.storage_root is None
    assert restarted_settings.model_cache_dir == initial_models
    assert restarted_settings.whisper_rocm_cache_dir == initial_rocm_cache
    assert restarted_settings.rocm_python == initial_rocm_python
    assert restarted_settings.storage_error and "unavailable" in restarted_settings.storage_error.lower()
    assert not alt.parent.exists(), "startup must not recreate an unavailable mount path"
    info = restarted.get("/api/storage/location").json()
    assert info["available"] is False
    assert info["storageError"]
    assert info["location"] == str(alt)

    reset = restarted.post("/api/storage/location", json={"location": ""})
    assert reset.status_code == 200, reset.text
    assert restarted_settings.storage_error is None
    assert restarted.get("/api/storage/location").json()["available"] is True
    assert restarted.get("/api/settings").json()["storageLocation"] == ""


def test_unavailable_storage_mount_disk_usage_error_uses_safe_defaults(tmp_path: Path, monkeypatch):
    from clipforge_backend import user_settings

    settings = _settings(tmp_path)
    client = TestClient(create_app(settings))
    alt = tmp_path / "mounted-drive"
    assert client.post("/api/storage/location", json={"location": str(alt)}).status_code == 200
    real_disk_usage = user_settings.shutil.disk_usage

    def broken(path):
        if Path(path).resolve() == alt.resolve():
            raise OSError("mount unavailable")
        return real_disk_usage(path)

    monkeypatch.setattr(user_settings.shutil, "disk_usage", broken)
    restarted_settings = _settings(tmp_path)
    restarted = TestClient(create_app(restarted_settings))
    assert restarted_settings.storage_root is None
    assert restarted_settings.model_cache_dir == tmp_path / "models"
    assert restarted_settings.storage_error and "unavailable" in restarted_settings.storage_error.lower()
    assert restarted.get("/api/storage/location").json()["available"] is False
