from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from clipforge_backend.config import Settings
from clipforge_backend.jobs import JobStore
from clipforge_backend.main import create_app


def _settings(tmp_path: Path, **overrides) -> Settings:
    s = Settings(
        work_dir=tmp_path / "work",
        model_cache_dir=tmp_path / "models",
        ffmpeg_bin="definitely-not-ffmpeg",
        ffprobe_bin="definitely-not-ffprobe",
        **overrides,
    )
    s.ensure_dirs()
    return s


def test_startup_preserves_unrelated_files_directories_malformed_jobs_and_symlinks(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    work = settings.work_dir
    (work / "notes.txt").write_text("keep me", encoding="utf-8")
    unrelated = work / "my-project"
    unrelated.mkdir()
    (unrelated / "important.mov").write_bytes(b"video")
    malformed = work / "malformed-job"
    malformed.mkdir()
    (malformed / "job.json").write_text("{not json", encoding="utf-8")
    (malformed / "source.mp4").write_bytes(b"source")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious.txt").write_text("precious", encoding="utf-8")
    (work / "link-to-outside").symlink_to(outside, target_is_directory=True)
    (work / "link-file").symlink_to(outside / "precious.txt")

    create_app(settings)

    assert (work / "notes.txt").read_text(encoding="utf-8") == "keep me"
    assert (unrelated / "important.mov").read_bytes() == b"video"
    assert (malformed / "job.json").read_text(encoding="utf-8") == "{not json"
    assert (malformed / "source.mp4").read_bytes() == b"source"
    assert (work / "link-to-outside").is_symlink()
    assert (work / "link-file").is_symlink()
    assert (outside / "precious.txt").read_text(encoding="utf-8") == "precious"


def test_startup_removes_only_marker_verified_incomplete_job_dir(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    work = settings.work_dir
    owned = work / "abc123def456"
    owned.mkdir()
    (owned / ".quickcuts-owner.json").write_text(
        json.dumps({"schema": 1, "jobId": owned.name}), encoding="utf-8"
    )
    (owned / "partial.tmp").write_bytes(b"partial")
    # A legacy incomplete directory without an ownership marker is preserved.
    legacy = work / "legacy123"
    legacy.mkdir()
    (legacy / "job.json").write_text(
        json.dumps({"id": legacy.name, "status": "running"}), encoding="utf-8"
    )

    create_app(settings)

    assert not owned.exists()
    assert legacy.is_dir()
    assert (legacy / "job.json").is_file()


def test_startup_preserves_malformed_marker_owned_job_for_recovery(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    work = settings.work_dir
    broken = work / "broken123456"
    broken.mkdir()
    (broken / ".quickcuts-owner.json").write_text(
        json.dumps({"schema": 1, "jobId": broken.name}), encoding="utf-8"
    )
    (broken / "job.json").write_text("{broken", encoding="utf-8")
    (broken / "source.mp4").write_bytes(b"source")

    create_app(settings)

    assert broken.is_dir()
    assert (broken / "job.json").read_text(encoding="utf-8") == "{broken"
    assert (broken / "source.mp4").read_bytes() == b"source"


def test_startup_loads_valid_legacy_done_job_and_ignores_symlinked_short(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    work = settings.work_dir
    job = work / "legacyjob123"
    job.mkdir()
    (job / "source.mp4").write_bytes(b"source")
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"outside")
    (job / "short-1.mp4").write_bytes(b"short")
    (job / "short-2.mp4").symlink_to(outside)
    meta = {
        "id": job.name,
        "sourceName": "legacy.mp4",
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

    client = TestClient(create_app(settings))
    jobs = client.get("/api/jobs").json()["jobs"]
    assert [j["id"] for j in jobs] == [job.name]
    assert [s["id"] for s in jobs[0]["shorts"]] == ["short-1"]
    assert outside.read_bytes() == b"outside"


def test_cleanup_protects_active_job_directory(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    store = JobStore(settings)
    active = settings.work_dir / "active123456"
    active.mkdir()
    (active / ".quickcuts-owner.json").write_text(
        json.dumps({"schema": 1, "jobId": active.name}), encoding="utf-8"
    )
    # Simulate an active in-memory job whose directory is not yet complete.
    from clipforge_backend.jobs import _JobState

    store._jobs[active.name] = _JobState(
        id=active.name,
        work_dir=active,
        source_path=active / "source.mp4",
        payload={},
    )
    store.cleanup_stale()
    assert active.is_dir()


def test_state_changing_requests_reject_untrusted_origin(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    client = TestClient(create_app(settings))
    evil = client.delete("/api/jobs/nope", headers={"Origin": "https://evil.example"})
    assert evil.status_code == 403
    allowed = client.delete("/api/jobs/nope", headers={"Origin": "http://localhost:5173"})
    assert allowed.status_code == 404


def test_state_changing_same_origin_request_is_allowed(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    client = TestClient(create_app(settings))
    resp = client.put(
        "/api/settings",
        json={"whisperModel": "tiny.en"},
        headers={"Origin": "http://testserver"},
    )
    assert resp.status_code == 200
    assert resp.json()["whisperModel"] == "tiny.en"


def test_remote_access_requires_token_for_api_but_not_health(tmp_path: Path) -> None:
    settings = _settings(tmp_path, remote_access=True, auth_token="s3cret-token")
    client = TestClient(create_app(settings))
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/jobs").status_code == 401
    assert client.get("/api/jobs", headers={"Authorization": "Bearer wrong"}).status_code == 401
    ok = client.get("/api/jobs", headers={"Authorization": "Bearer s3cret-token"})
    assert ok.status_code == 200
    # Query token is accepted for media/download URLs loaded by the browser.
    assert client.get("/api/jobs?token=s3cret-token").status_code == 200


def test_referrer_policy_header_and_auth_responses_do_not_echo_token(tmp_path: Path) -> None:
    settings = _settings(tmp_path, remote_access=True, auth_token="s3cret-token")
    client = TestClient(create_app(settings))
    responses = [
        client.get("/api/health"),
        client.get("/api/jobs"),
        client.get("/api/jobs", headers={"Authorization": "Bearer s3cret-token"}),
        client.get("/api/jobs", headers={"X-QuickCuts-Token": "s3cret-token"}),
        client.get("/api/jobs?token=s3cret-token"),
    ]
    for response in responses:
        assert response.headers.get("Referrer-Policy") == "no-referrer"
        assert "s3cret-token" not in response.text


def test_uvicorn_access_log_redacts_auth_tokens(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    settings = _settings(tmp_path, remote_access=True, auth_token="s3cret-token")
    create_app(settings)
    logger = logging.getLogger("uvicorn.access")
    with caplog.at_level(logging.INFO, logger="uvicorn.access"):
        logger.info(
            '%s - "%s %s HTTP/%s" %d',
            "127.0.0.1:1234",
            "GET",
            "/api/jobs?token=s3cret-token",
            "1.1",
            200,
        )
        logger.info("literal token s3cret-token should not appear")
    assert "s3cret-token" not in caplog.text
    assert "[REDACTED]" in caplog.text
