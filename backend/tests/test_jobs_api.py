from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from clipforge_backend import faces, render, speakers, transcribe
from clipforge_backend.config import Settings
from clipforge_backend.errors import CancelledError
from clipforge_backend.faces import FaceDetection
from clipforge_backend.main import create_app
from clipforge_backend.transcribe import Segment, Word


def _ffmpeg() -> str:
    binary = shutil.which("ffmpeg")
    if not binary:
        pytest.skip("ffmpeg not available")
    return binary


def _ffprobe() -> str:
    binary = shutil.which("ffprobe")
    if not binary:
        pytest.skip("ffprobe not available")
    return binary


@pytest.fixture
def real_settings(tmp_path: Path) -> Settings:
    s = Settings(
        work_dir=tmp_path / "work",
        model_cache_dir=tmp_path / "models",
        ffmpeg_bin=_ffmpeg(),
        ffprobe_bin=_ffprobe(),
    )
    s.ensure_dirs()
    return s


def _make_video(path: Path, settings: Settings, duration: int) -> Path:
    cmd = [
        settings.ffmpeg_bin,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=duration={duration}:size=160x90:rate=10",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration}",
        "-shortest",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        str(path),
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    return path


def _fake_segments() -> list[Segment]:
    return [
        Segment(
            text="Secret one",
            start=0.0,
            end=1.0,
            words=[Word("Secret", 0.0, 0.5), Word("one", 0.5, 1.0)],
        ),
        Segment(
            text="Why two",
            start=1.0,
            end=2.0,
            words=[Word("Why", 1.0, 1.5), Word("two", 1.5, 2.0)],
        ),
        Segment(
            text="How to three",
            start=2.0,
            end=3.0,
            words=[
                Word("How", 2.0, 2.3),
                Word("to", 2.3, 2.6),
                Word("three", 2.6, 3.0),
            ],
        ),
    ]


def _fake_detections() -> list[FaceDetection]:
    return [
        FaceDetection(t=i * 0.2, x=20.0, y=10.0, w=30.0, h=30.0, mouth_open=0.4)
        for i in range(6)
    ]


def _install_fakes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        transcribe,
        "transcribe",
        lambda video, settings, work_dir, cancel=None: _fake_segments(),
    )
    monkeypatch.setattr(
        faces,
        "detect_faces",
        lambda video, start, end, sample_fps=5.0, cancel=None, settings=None: _fake_detections(),
    )
    monkeypatch.setattr(
        speakers,
        "audio_envelope",
        lambda video, start, end, settings, hop_sec=0.05, cancel=None: [],
    )

    def fake_render(
        video,
        out_path,
        start,
        end,
        video_info,
        trajectory,
        ass_path,
        settings,
        progress_cb=None,
        cancel=None,
        layout_trajectory=None,
        caption_renderer=None,
        burn_captions=True,
    ):
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                settings.ffmpeg_bin,
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=1:size=160x90:rate=10",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                str(out_path),
            ],
            check=True,
            capture_output=True,
        )
        if progress_cb is not None:
            progress_cb(1.0)

    monkeypatch.setattr(render, "render_short", fake_render)


def _wait_terminal(client: TestClient, job_id: str, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    last: dict = {}
    while time.monotonic() < deadline:
        resp = client.get(f"/api/jobs/{job_id}")
        assert resp.status_code == 200
        last = resp.json()
        if last["status"] in ("done", "error", "cancelled"):
            return last
        time.sleep(0.05)
    raise AssertionError(f"job did not finish in time: {last}")


def _post_job(
    client: TestClient,
    video: Path,
    *,
    length_sec: int = 30,
    smart_framing: bool = True,
):
    payload = {
        "styleId": "bold-pop",
        "lengthSec": length_sec,
        "countMode": "auto",
        "customCount": 1,
        "smartFraming": smart_framing,
    }
    with video.open("rb") as fh:
        return client.post(
            "/api/jobs",
            files={"file": ("clip.mp4", fh, "video/mp4")},
            data={"settings": json.dumps(payload)},
        )


def test_job_lifecycle_renders_short(
    tmp_path: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fakes(monkeypatch)
    video = _make_video(tmp_path / "src.mp4", real_settings, 32)
    client = TestClient(create_app(real_settings))

    resp = _post_job(client, video, length_sec=30)
    assert resp.status_code == 202
    job_id = resp.json()["jobId"]

    job = _wait_terminal(client, job_id)
    assert job["status"] == "done", job
    assert job["progress"]["percent"] == 100
    assert len(job["shorts"]) == 1
    short = job["shorts"][0]
    assert short["id"] == "short-1"
    assert short["title"]
    assert isinstance(short["hookScore"], int)
    assert short["durationSec"] == 30
    assert short["startAtSec"] == 0
    assert short["captionLines"]
    assert all(
        {"text", "startSec", "endSec"} <= set(line) for line in short["captionLines"]
    )
    assert isinstance(short["gradient"], str) and short["gradient"]
    assert short["fileName"].endswith(".mp4")
    assert short["videoUrl"] == f"/api/jobs/{job_id}/shorts/short-1/file"

    file_resp = client.get(short["videoUrl"])
    assert file_resp.status_code == 200
    assert file_resp.headers["content-type"].startswith("video/mp4")
    assert len(file_resp.content) > 0

    range_resp = client.get(short["videoUrl"], headers={"Range": "bytes=0-99"})
    assert range_resp.status_code == 206
    assert len(range_resp.content) == 100
    assert range_resp.headers["content-range"].startswith("bytes 0-99/")


def test_job_too_short_errors(
    tmp_path: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fakes(monkeypatch)
    video = _make_video(tmp_path / "short.mp4", real_settings, 5)
    client = TestClient(create_app(real_settings))

    resp = _post_job(client, video, length_sec=30)
    assert resp.status_code == 202
    job = _wait_terminal(client, resp.json()["jobId"])
    assert job["status"] == "error"
    assert "too short" in job["error"].lower()
    assert job["error"] == "This video is too short for a 30s short."


def test_failed_job_retry_reuses_upload_and_settings_once_after_restart(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from clipforge_backend import pipeline

    started = threading.Event()
    release = threading.Event()
    attempts = []

    def run(job_id, source_path, payload, work_dir, settings, store, cancel):
        attempts.append((job_id, source_path.read_bytes(), payload))
        if len(attempts) == 1:
            store.update_progress(
                job_id, percent=40, stage_index=3, found_count=2, detail={"encoder": "cpu"}
            )
            raise RuntimeError("Transcription failed")
        started.set()
        release.wait(timeout=5)
        raise RuntimeError("Second attempt failed")

    monkeypatch.setattr(pipeline, "run_pipeline", run)
    client = TestClient(create_app(settings))
    payload = {"lengthSec": 60, "smartFraming": False, "styleId": "bold-pop"}
    response = client.post(
        "/api/jobs",
        files={"file": ("recording.WEBM", b"original", "video/webm")},
        data={"settings": json.dumps(payload)},
    )
    job_id = response.json()["jobId"]
    failed = _wait_terminal(client, job_id)
    assert failed["status"] == "error"
    assert failed["error"] == "Transcription failed"
    assert failed["progress"]["percent"] == 40
    assert failed["progress"]["etaSec"] == 0
    # A leftover WAV must never be mistaken for the original WEBM on restart.
    (settings.work_dir / job_id / "source.wav").write_bytes(b"extracted")
    restarted = TestClient(create_app(settings))
    assert restarted.get("/api/jobs").json()["jobs"] == [failed]
    url = f"/api/jobs/{job_id}"
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(restarted.post, [f"{url}/retry"] * 2))
        assert sorted(r.status_code for r in results) == [202, 409]
        assert next(r for r in results if r.status_code == 202).json() == {"jobId": job_id}
        assert started.wait(timeout=2)
        running = restarted.get(url).json()
        assert running["status"] == "running"
        assert running["createdAt"] == failed["createdAt"]
        assert running["sourceName"] == "recording.WEBM"
        assert "error" not in running
        assert running["progress"] == {
            "percent": 0, "stageIndex": 0, "foundCount": 0, "etaSec": 0, "detail": {}
        }
        assert restarted.get("/api/jobs").json()["jobs"] == [running]
        assert attempts == [(job_id, b"original", payload)] * 2
    finally:
        release.set()
    assert _wait_terminal(restarted, job_id)["error"] == "Second attempt failed"


def _post_youtube_job(client: TestClient) -> str:
    response = client.post(
        "/api/jobs",
        files={
            "youtubeUrl": (None, "https://youtu.be/dQw4w9WgXcQ"),
            "settings": (None, json.dumps({"lengthSec": 60, "smartFraming": False})),
        },
    )
    assert response.status_code == 202
    return response.json()["jobId"]


def test_youtube_retry_after_restart_downloads_only_until_source_is_ready(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from clipforge_backend import pipeline, youtube

    downloads = []
    attempts = []

    def download(video_id, destination, cancel_event):
        downloads.append((video_id, destination))
        if len(downloads) == 1:
            raise RuntimeError("Download failed")
        destination.write_bytes(b"downloaded video")

    def run(job_id, source_path, payload, work_dir, settings, store, cancel):
        progress = store.get_job(job_id)["progress"]
        attempts.append((source_path.read_bytes(), payload, progress["detail"]))
        if len(attempts) == 1:
            raise RuntimeError("Transcription failed")

    monkeypatch.setattr(youtube, "download", download)
    monkeypatch.setattr(pipeline, "run_pipeline", run)
    client = TestClient(create_app(settings))
    job_id = _post_youtube_job(client)
    failed = _wait_terminal(client, job_id)
    assert failed["sourceName"] == "YouTube dQw4w9WgXcQ.mkv"
    assert failed["error"] == "Download failed"
    assert "phase" not in failed["progress"]["detail"]
    assert not attempts

    retry = f"/api/jobs/{job_id}/retry"
    restarted = TestClient(create_app(settings))
    assert restarted.post(retry).status_code == 202
    assert _wait_terminal(restarted, job_id)["error"] == "Transcription failed"
    source = settings.work_dir / job_id / "source.mkv"
    assert source.read_bytes() == b"downloaded video"

    restarted = TestClient(create_app(settings))
    assert restarted.post(retry).status_code == 202
    assert _wait_terminal(restarted, job_id)["status"] == "done"
    assert downloads == [("dQw4w9WgXcQ", source)] * 2
    assert attempts == [
        (b"downloaded video", {"lengthSec": 60, "smartFraming": False}, {})
    ] * 2


def test_cancel_youtube_download_does_not_start_pipeline(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from clipforge_backend import pipeline, youtube

    started = threading.Event()
    stopped = threading.Event()
    attempts = []

    def download(video_id, destination, cancel_event):
        started.set()
        if cancel_event.wait(timeout=5):
            stopped.set()
            raise CancelledError("cancelled")

    monkeypatch.setattr(youtube, "download", download)
    monkeypatch.setattr(pipeline, "run_pipeline", lambda *args: attempts.append(args))
    client = TestClient(create_app(settings))
    job_id = _post_youtube_job(client)
    url = f"/api/jobs/{job_id}"
    try:
        assert started.wait(timeout=2)
        job = client.get(url).json()
        assert job["status"] == "running"
        assert job["progress"]["detail"]["phase"] == "downloading"
    finally:
        assert client.post(f"{url}/cancel").status_code == 200
    assert stopped.is_set()
    assert not attempts
    cancelled = TestClient(create_app(settings)).get(url).json()
    assert cancelled["status"] == "cancelled"
    assert "phase" not in cancelled["progress"]["detail"]


def test_interrupted_youtube_download_requires_explicit_retry_and_safe_destination(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from clipforge_backend import pipeline, youtube

    job = settings.work_dir / "interrupted"
    job.mkdir()
    meta = {
        "id": job.name,
        "status": "running",
        "youtubeId": "dQw4w9WgXcQ",
        "sourceName": "YouTube dQw4w9WgXcQ.mkv",
        "settings": {"lengthSec": 30},
        "progress": {"detail": {"phase": "downloading"}},
    }
    (job / "job.json").write_text(json.dumps(meta), encoding="utf-8")
    outside = tmp_path / "private.mkv"
    outside.write_bytes(b"private")
    source = job / "source.mkv"
    source.symlink_to(outside)
    downloads = []
    attempts = []

    def download(video_id, destination, cancel_event):
        downloads.append(video_id)
        destination.write_bytes(b"complete")

    def run(job_id, source_path, *args):
        attempts.append(source_path.read_bytes())

    monkeypatch.setattr(youtube, "download", download)
    monkeypatch.setattr(pipeline, "run_pipeline", run)
    client = TestClient(create_app(settings))
    url = f"/api/jobs/{job.name}"
    recovered = client.get(url).json()
    assert recovered["status"] == "error"
    assert "phase" not in recovered["progress"]["detail"]
    assert client.post(f"{url}/retry").status_code == 409
    assert not downloads and not attempts
    assert outside.read_bytes() == b"private"
    source.unlink()
    assert client.post(f"{url}/retry").status_code == 202
    assert _wait_terminal(client, job.name)["status"] == "done"
    assert downloads == ["dQw4w9WgXcQ"]
    assert attempts == [b"complete"]


@pytest.mark.parametrize("status", ["queued", "running"])
def test_restart_marks_interrupted_job_failed_until_explicit_retry(
    settings: Settings, status: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from clipforge_backend import pipeline

    job = settings.work_dir / "interrupted"
    job.mkdir()
    source = job / "source.wav"
    source.write_bytes(b"original")
    meta = {
        "id": job.name,
        "status": status,
        "sourceName": "upload.wav",
        "settings": {"lengthSec": 30},
        "createdAt": 10,
        "progress": {"percent": 35, "stageIndex": 2, "foundCount": 1, "etaSec": 90},
    }
    path = job / "job.json"
    path.write_text(json.dumps(meta), encoding="utf-8")
    calls = []

    def run(job_id, source_path, payload, work_dir, settings, store, cancel):
        calls.append(source_path.read_bytes())
        raise RuntimeError("No video")

    monkeypatch.setattr(pipeline, "run_pipeline", run)
    client = TestClient(create_app(settings))
    recovered = client.get("/api/jobs").json()["jobs"][0]
    assert recovered["status"] == "error"
    assert "interrupted" in recovered["error"].lower()
    assert recovered["progress"]["percent"] == 35
    assert recovered["progress"]["etaSec"] == 0
    assert json.loads(path.read_text())["status"] == "error"
    assert client.get(f"/api/jobs/{job.name}").json() == recovered
    assert calls == []
    assert client.post(f"/api/jobs/{job.name}/retry").status_code == 202
    assert _wait_terminal(client, job.name)["error"] == "No video"
    assert calls == [b"original"]
    assert source.read_bytes() == b"original"


def test_retry_refuses_missing_source_and_unsafe_paths(settings: Settings, tmp_path: Path):
    job = settings.work_dir / "failed"
    job.mkdir()
    meta = {
        "id": job.name, "status": "error", "sourceName": "clip.mp4",
        "settings": {}, "error": "Failed to render",
    }
    (job / "job.json").write_text(json.dumps(meta), encoding="utf-8")
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"private")
    source = job / "source.mp4"
    (job / "source.wav").write_bytes(b"not a video")
    client = TestClient(create_app(settings))
    url = f"/api/jobs/{job.name}/retry"
    assert client.post(url).status_code == 409
    source.symlink_to(outside)
    assert client.post(url).status_code == 409
    source.unlink()
    source.write_bytes(b"original")
    (job / "short-1.mp4").symlink_to(outside)
    assert client.post(url).status_code == 409
    assert client.get("/api/jobs").json()["jobs"][0]["error"] == meta["error"]
    assert outside.read_bytes() == b"private"
    assert source.read_bytes() == b"original"


def test_cancel_job_preserves_source_and_marks_cancelled(
    tmp_path: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = threading.Event()

    def blocking_transcribe(video, settings, work_dir, cancel=None):
        started.set()
        while True:
            if cancel is not None and cancel.is_set():
                raise CancelledError("cancelled")
            time.sleep(0.01)

    monkeypatch.setattr(transcribe, "transcribe", blocking_transcribe)
    video = _make_video(tmp_path / "src.mp4", real_settings, 32)
    client = TestClient(create_app(real_settings))

    resp = _post_job(client, video, length_sec=30)
    assert resp.status_code == 202
    job_id = resp.json()["jobId"]
    assert started.wait(10)

    cancel_resp = client.post(f"/api/jobs/{job_id}/cancel")
    assert cancel_resp.status_code == 200
    assert cancel_resp.json() == {"ok": True}

    job = _wait_terminal(client, job_id)
    assert job["status"] == "cancelled"
    assert (real_settings.work_dir / job_id / "source.mp4").is_file()
    restarted = TestClient(create_app(real_settings))
    assert restarted.get("/api/jobs").json()["jobs"] == [job]
    _install_fakes(monkeypatch)
    assert restarted.post(f"/api/jobs/{job_id}/retry").status_code == 202
    retried = _wait_terminal(restarted, job_id)
    assert retried["status"] == "done"
    assert retried["shorts"][0]["videoUrl"].startswith(f"/api/jobs/{job_id}/")
    assert restarted.post(f"/api/jobs/{job_id}/retry").status_code == 409


def test_delete_short_hides_but_keeps_file_then_delete_job_removes(
    tmp_path: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fakes(monkeypatch)
    video = _make_video(tmp_path / "src.mp4", real_settings, 32)
    client = TestClient(create_app(real_settings))

    resp = _post_job(client, video, length_sec=30)
    job_id = resp.json()["jobId"]
    job = _wait_terminal(client, job_id)
    assert job["status"] == "done"
    short = job["shorts"][0]
    job_dir = real_settings.work_dir / job_id
    rendered = job_dir / "short-1.mp4"
    assert rendered.is_file()

    del_resp = client.delete(f"/api/jobs/{job_id}/shorts/{short['id']}")
    assert del_resp.status_code == 200
    assert del_resp.json() == {"ok": True}

    job_after = client.get(f"/api/jobs/{job_id}").json()
    assert job_after["shorts"] == []
    file_resp = client.get(short["videoUrl"])
    assert file_resp.status_code == 200
    assert file_resp.headers["content-type"] == "video/mp4"
    assert rendered.is_file()

    job_del = client.delete(f"/api/jobs/{job_id}")
    assert job_del.status_code == 200
    assert job_del.json() == {"ok": True}
    assert not job_dir.exists()
    assert client.get(f"/api/jobs/{job_id}").status_code == 404


def test_get_unknown_job_404(real_settings: Settings) -> None:
    client = TestClient(create_app(real_settings))
    assert client.get("/api/jobs/does-not-exist").status_code == 404
    assert client.post("/api/jobs/does-not-exist/cancel").status_code == 404
    assert client.post("/api/jobs/does-not-exist/retry").status_code == 404
    assert client.delete("/api/jobs/does-not-exist").status_code == 404


def test_smart_framing_false_uses_center_crop(
    tmp_path: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fakes(monkeypatch)
    calls: list[bool] = []
    orig = speakers.build_crop_trajectory

    def spy(*args, **kwargs):
        calls.append(kwargs.get("smart", True))
        return orig(*args, **kwargs)

    monkeypatch.setattr(speakers, "build_crop_trajectory", spy)
    detect_calls: list[object] = []
    monkeypatch.setattr(
        faces,
        "detect_faces",
        lambda *args, **kwargs: detect_calls.append((args, kwargs)) or [],
    )

    video = _make_video(tmp_path / "src.mp4", real_settings, 32)
    client = TestClient(create_app(real_settings))
    resp = _post_job(client, video, length_sec=30, smart_framing=False)
    job = _wait_terminal(client, resp.json()["jobId"])
    assert job["status"] == "done", job
    assert calls
    assert all(smart is False for smart in calls)
    assert detect_calls == []


def test_smart_framing_string_false_uses_center_crop(
    tmp_path: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fakes(monkeypatch)
    calls: list[bool] = []
    orig = speakers.build_crop_trajectory

    def spy(*args, **kwargs):
        calls.append(kwargs.get("smart", True))
        return orig(*args, **kwargs)

    monkeypatch.setattr(speakers, "build_crop_trajectory", spy)
    detect_calls: list[object] = []
    monkeypatch.setattr(
        faces,
        "detect_faces",
        lambda *args, **kwargs: detect_calls.append((args, kwargs)) or [],
    )

    video = _make_video(tmp_path / "src.mp4", real_settings, 32)
    client = TestClient(create_app(real_settings))
    resp = _post_job(client, video, length_sec=30, smart_framing="false")  # type: ignore[arg-type]
    job = _wait_terminal(client, resp.json()["jobId"])
    assert job["status"] == "done", job
    assert calls
    assert all(smart is False for smart in calls)
    assert detect_calls == []


def test_create_job_rejects_non_positive_length(real_settings: Settings) -> None:
    client = TestClient(create_app(real_settings))
    for bad_length in (0, -30, "abc", True, 30.5, 45):
        payload = {
            "styleId": "bold-pop",
            "lengthSec": bad_length,
            "countMode": "auto",
            "customCount": 1,
            "smartFraming": True,
        }
        resp = client.post(
            "/api/jobs",
            files={"file": ("clip.mp4", b"not-a-video", "video/mp4")},
            data={"settings": json.dumps(payload)},
        )
        assert resp.status_code == 400
        assert "lengthSec" in resp.json()["detail"]


def test_third_concurrent_job_stays_queued_until_slot_frees(
    tmp_path: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fakes(monkeypatch)
    gate = threading.Event()
    lock = threading.Lock()
    calls: list[Path] = []
    two_started = threading.Event()

    def gated_transcribe(video, settings, work_dir, cancel=None):
        with lock:
            calls.append(Path(work_dir))
            if len(calls) >= 2:
                two_started.set()
            position = len(calls)
        if position <= 2:
            while not gate.is_set():
                if cancel is not None and cancel.is_set():
                    raise CancelledError("cancelled")
                time.sleep(0.01)
        return _fake_segments()

    monkeypatch.setattr(transcribe, "transcribe", gated_transcribe)
    video = _make_video(tmp_path / "src.mp4", real_settings, 32)
    client = TestClient(create_app(real_settings))
    ids = [
        _post_job(client, video, length_sec=30).json()["jobId"] for _ in range(3)
    ]
    try:
        assert two_started.wait(10)
        time.sleep(0.15)
        assert client.get(f"/api/jobs/{ids[0]}").json()["status"] == "running"
        assert client.get(f"/api/jobs/{ids[1]}").json()["status"] == "running"
        third = client.get(f"/api/jobs/{ids[2]}").json()
        assert third["status"] == "queued"
        assert third["progress"]["percent"] == 0
        history = client.get("/api/jobs").json()["jobs"]
        assert [job["id"] for job in history] == list(reversed(ids))
        assert [job["status"] for job in history] == ["queued", "running", "running"]
        assert history[0] == third
        assert client.post(f"/api/jobs/{ids[2]}/retry").status_code == 409
        assert len(calls) == 2

        gate.set()
        for job_id in ids:
            assert _wait_terminal(client, job_id)["status"] == "done"
        assert len(calls) == 3
    finally:
        gate.set()


def test_cancel_and_delete_queued_jobs_do_not_block(
    tmp_path: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fakes(monkeypatch)
    gate = threading.Event()
    lock = threading.Lock()
    calls: list[Path] = []
    two_started = threading.Event()

    def gated_transcribe(video, settings, work_dir, cancel=None):
        with lock:
            calls.append(Path(work_dir))
            if len(calls) >= 2:
                two_started.set()
            position = len(calls)
        if position <= 2:
            while not gate.is_set():
                if cancel is not None and cancel.is_set():
                    raise CancelledError("cancelled")
                time.sleep(0.01)
        return _fake_segments()

    monkeypatch.setattr(transcribe, "transcribe", gated_transcribe)
    video = _make_video(tmp_path / "src.mp4", real_settings, 32)
    client = TestClient(create_app(real_settings))
    first_two = [
        _post_job(client, video, length_sec=30).json()["jobId"] for _ in range(2)
    ]
    try:
        assert two_started.wait(10)
        queued_cancel = _post_job(client, video, length_sec=30).json()["jobId"]
        queued_delete = _post_job(client, video, length_sec=30).json()["jobId"]
        time.sleep(0.15)
        assert client.get(f"/api/jobs/{queued_cancel}").json()["status"] == "queued"
        assert client.get(f"/api/jobs/{queued_delete}").json()["status"] == "queued"

        started = time.monotonic()
        cancel_resp = client.post(f"/api/jobs/{queued_cancel}/cancel")
        cancel_elapsed = time.monotonic() - started
        assert cancel_resp.status_code == 200
        assert cancel_elapsed < 2.0
        assert client.get(f"/api/jobs/{queued_cancel}").json()["status"] == "cancelled"
        assert (real_settings.work_dir / queued_cancel / "source.mp4").is_file()
        assert client.post(f"/api/jobs/{queued_cancel}/retry").status_code == 202
        assert client.get(f"/api/jobs/{queued_cancel}").json()["status"] == "queued"
        assert client.post(f"/api/jobs/{queued_cancel}/cancel").status_code == 200

        started = time.monotonic()
        delete_resp = client.delete(f"/api/jobs/{queued_delete}")
        delete_elapsed = time.monotonic() - started
        assert delete_resp.status_code == 200
        assert delete_elapsed < 2.0
        assert client.get(f"/api/jobs/{queued_delete}").status_code == 404
        assert not (real_settings.work_dir / queued_delete).exists()

        gate.set()
        for job_id in first_two:
            assert _wait_terminal(client, job_id)["status"] == "done"
        assert len(calls) == 2
    finally:
        gate.set()


def test_create_job_removes_work_dir_when_upload_copy_fails(
    real_settings: Settings,
) -> None:
    from clipforge_backend.jobs import JobStore

    class FailingUpload:
        def read(self, size: int = -1) -> bytes:
            raise OSError("disk read failed")

    store = JobStore(real_settings)
    with pytest.raises(OSError):
        store.create_job(FailingUpload(), "clip.mp4", {})
    work_root = Path(real_settings.work_dir)
    assert list(work_root.iterdir()) == []


def test_cancel_keeps_work_dir_until_worker_exits(
    tmp_path: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import io

    from clipforge_backend import jobs, pipeline
    from clipforge_backend.jobs import JobStore

    monkeypatch.setattr(jobs, "_CANCEL_JOIN_TIMEOUT", 0.05, raising=False)
    started = threading.Event()
    release = threading.Event()

    def slow_pipeline(job_id, source_path, payload, work_dir, settings, store, cancel):
        started.set()
        release.wait(timeout=5.0)
        store.update_progress(job_id, percent=90, stage_index=5)
        raise CancelledError("Job cancelled")

    monkeypatch.setattr(pipeline, "run_pipeline", slow_pipeline)
    store = JobStore(real_settings)
    job_id = store.create_job(io.BytesIO(b"data"), "clip.mp4", {})
    assert started.wait(timeout=2.0)
    work_dir = Path(real_settings.work_dir) / job_id
    assert work_dir.is_dir()

    assert store.cancel_job(job_id) is True
    # Worker is still alive, so its directory must not be removed underneath it.
    assert work_dir.is_dir()

    with pytest.raises(ValueError, match="still stopping"):
        store.retry_job(job_id)
    thread = store._jobs[job_id].thread
    release.set()
    thread.join(timeout=2.0)
    assert not thread.is_alive()
    assert store.get_job(job_id)["progress"]["percent"] == 0
    assert (work_dir / "source.mp4").read_bytes() == b"data"
    assert store.delete_job(job_id)
    assert not work_dir.exists()


def test_delete_during_slow_cancel_removes_only_after_worker_exits(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import io

    from clipforge_backend import jobs, pipeline

    started = threading.Event()
    release = threading.Event()

    def run(job_id, source_path, payload, work_dir, settings, store, cancel):
        started.set()
        release.wait(timeout=5)

    monkeypatch.setattr(pipeline, "run_pipeline", run)
    monkeypatch.setattr(jobs, "_CANCEL_JOIN_TIMEOUT", 0.01)
    store = jobs.JobStore(settings)
    job_id = store.create_job(io.BytesIO(b"video"), "source.mp4", {})
    assert started.wait(timeout=2)
    thread = store._jobs[job_id].thread
    job = settings.work_dir / job_id
    try:
        assert store.cancel_job(job_id)
        assert store.delete_job(job_id)
        assert store.get_job(job_id) is None
        with pytest.raises(KeyError):
            store.retry_job(job_id)
        assert (job / "source.mp4").is_file()
    finally:
        release.set()
        thread.join(timeout=2)
    assert not job.exists()
    assert TestClient(create_app(settings)).get("/api/jobs").json()["jobs"] == []


def test_found_count_reported_when_moments_finish(
    tmp_path: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from clipforge_backend import moments, pipeline, probe

    _install_fakes(monkeypatch)
    video = _make_video(tmp_path / "src.mp4", real_settings, 32)
    events: list[tuple[float, int, int | None]] = []

    class RecordingStore:
        def update_progress(self, job_id, *, percent, stage_index, found_count=None, detail=None):
            events.append((percent, stage_index, found_count))

        def set_shorts(self, job_id, shorts):
            pass

    pipeline.run_pipeline(
        "job-1",
        video,
        {"styleId": "bold-pop", "lengthSec": 30, "countMode": "auto", "customCount": 1, "smartFraming": False},
        tmp_path / "work",
        real_settings,
        RecordingStore(),
        None,
    )
    moment_events = [e for e in events if e[1] == pipeline.STAGE_MOMENTS]
    assert moment_events
    # As soon as moments are selected (still at 25%), foundCount is known.
    assert any(pct == 25 and found == 1 for pct, _, found in moment_events)


def test_completed_jobs_persist_across_restart_and_are_listed(
    tmp_path: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fakes(monkeypatch)
    video = _make_video(tmp_path / "src.mp4", real_settings, 32)
    client = TestClient(create_app(real_settings))
    resp = _post_job(client, video, length_sec=30)
    job_id = resp.json()["jobId"]
    job = _wait_terminal(client, job_id)
    assert job["status"] == "done", job
    assert job["sourceName"] == "clip.mp4"
    assert job["createdAt"]
    short = job["shorts"][0]

    # Source uploads are retained so captions can be re-rendered later.
    job_dir = real_settings.work_dir / job_id
    assert list(job_dir.glob("source.*"))

    # A fresh app instance (simulating a backend restart) restores the job.
    restarted = TestClient(create_app(real_settings))
    listed = restarted.get("/api/jobs")
    assert listed.status_code == 200
    jobs = listed.json()["jobs"]
    assert [item["id"] for item in jobs] == [job_id]
    restored = jobs[0]
    assert restored["sourceName"] == "clip.mp4"
    assert restored["settings"]["lengthSec"] == 30
    assert restored["shorts"][0]["id"] == short["id"]
    assert restored["shorts"][0]["title"] == short["title"]
    file_resp = restarted.get(restored["shorts"][0]["videoUrl"])
    assert file_resp.status_code == 200
    assert len(file_resp.content) > 0


def test_deleted_short_stays_hidden_after_restart(
    tmp_path: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fakes(monkeypatch)
    video = _make_video(tmp_path / "src.mp4", real_settings, 32)
    client = TestClient(create_app(real_settings))
    job_id = _post_job(client, video, length_sec=30).json()["jobId"]
    job = _wait_terminal(client, job_id)
    assert job["status"] == "done"
    short_id = job["shorts"][0]["id"]
    assert client.delete(f"/api/jobs/{job_id}/shorts/{short_id}").status_code == 200

    restarted = TestClient(create_app(real_settings))
    assert restarted.get("/api/jobs").json()["jobs"] == []
    assert restarted.get(f"/api/jobs/{job_id}").status_code == 404


def test_cleanup_removes_incomplete_job_dirs_but_keeps_done(
    tmp_path: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fakes(monkeypatch)
    video = _make_video(tmp_path / "src.mp4", real_settings, 32)
    client = TestClient(create_app(real_settings))
    job_id = _post_job(client, video, length_sec=30).json()["jobId"]
    assert _wait_terminal(client, job_id)["status"] == "done"

    stale = real_settings.work_dir / "stale123"
    stale.mkdir(parents=True)
    (stale / ".quickcuts-owner.json").write_text(
        json.dumps({"schema": 1, "jobId": "stale123"}), encoding="utf-8"
    )
    legacy = real_settings.work_dir / "legacy-stale"
    legacy.mkdir(parents=True)
    (legacy / "job.json").write_text(json.dumps({"id": "legacy-stale", "status": "running"}))

    restarted = TestClient(create_app(real_settings))
    assert not stale.exists()
    assert legacy.is_dir()
    assert [item["id"] for item in restarted.get("/api/jobs").json()["jobs"]] == [job_id]


def test_caption_style_update_saves_metadata_and_download_bakes_captions(
    tmp_path: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fakes(monkeypatch)
    captured: list[object] = []

    def capturing_render(
        video,
        out_path,
        start,
        end,
        video_info,
        trajectory,
        ass_path,
        settings,
        progress_cb=None,
        cancel=None,
        layout_trajectory=None,
        caption_renderer=None,
        burn_captions=True,
    ):
        captured.append(caption_renderer)
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                settings.ffmpeg_bin,
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=1:size=160x90:rate=10",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                str(out_path),
            ],
            check=True,
            capture_output=True,
        )
        if progress_cb is not None:
            progress_cb(1.0)

    monkeypatch.setattr(render, "render_short", capturing_render)
    video = _make_video(tmp_path / "src.mp4", real_settings, 32)
    client = TestClient(create_app(real_settings))
    job_id = _post_job(client, video, length_sec=30).json()["jobId"]
    job = _wait_terminal(client, job_id)
    assert job["status"] == "done", job
    short = job["shorts"][0]
    assert short["captionsBaked"] is False
    assert short["downloadUrl"] == f"/api/jobs/{job_id}/shorts/short-1/download"
    assert short["captionOffsetX"] == 0.0
    assert short["captionOffsetY"] == 0.0
    assert short["captionScale"] == 1.0
    # The pipeline renders a clean base video without captions.
    assert len(captured) == 1
    assert captured[-1] is None

    resp = client.post(
        f"/api/jobs/{job_id}/shorts/short-1/caption-style",
        json={"offsetX": 0.1, "offsetY": -0.2, "scale": 1.4},
    )
    assert resp.status_code == 200, resp.text
    updated = resp.json()["short"]
    assert updated["captionOffsetX"] == 0.1
    assert updated["captionOffsetY"] == -0.2
    assert updated["captionScale"] == 1.4
    # Saving the caption layout does not re-encode the preview video.
    assert len(captured) == 1

    download = client.get(short["downloadUrl"])
    assert download.status_code == 200, download.text
    assert download.headers["content-type"].startswith("video/mp4")
    assert "attachment" in download.headers.get("content-disposition", "")
    assert len(download.content) > 0
    # Downloading bakes the current caption layout into a separate file.
    assert len(captured) == 2
    renderer = captured[-1]
    assert renderer.offset_x == 0.1
    assert renderer.offset_y == -0.2
    assert renderer.font_scale == 1.4
    assert (real_settings.work_dir / job_id / "short-1.mp4").is_file()

    # A second download with the same layout reuses the baked file.
    again = client.get(short["downloadUrl"])
    assert again.status_code == 200
    assert len(captured) == 2

    # Persisted metadata keeps the adjustment across restarts.
    restarted = TestClient(create_app(real_settings))
    restored = restarted.get(f"/api/jobs/{job_id}").json()["shorts"][0]
    assert restored["captionOffsetX"] == 0.1
    assert restored["captionOffsetY"] == -0.2
    assert restored["captionScale"] == 1.4
    assert restored["captionsBaked"] is False
    assert (real_settings.work_dir / job_id / "short-1.render.json").is_file()


def test_legacy_baked_job_downloads_existing_file_without_rerender(
    tmp_path: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fakes(monkeypatch)
    video = _make_video(tmp_path / "src.mp4", real_settings, 32)
    client = TestClient(create_app(real_settings))
    job_id = _post_job(client, video, length_sec=30).json()["jobId"]
    job = _wait_terminal(client, job_id)
    assert job["status"] == "done"

    # Simulate an older saved job whose MP4 already has captions burned in.
    meta_path = real_settings.work_dir / job_id / "job.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["shorts"][0].pop("captionsBaked", None)
    meta_path.write_text(json.dumps(meta), encoding="utf-8")

    calls: list[object] = []
    monkeypatch.setattr(
        render,
        "render_short",
        lambda *args, **kwargs: calls.append(kwargs) or (_ for _ in ()).throw(
            AssertionError("legacy download should not re-render")
        ),
    )
    restarted = TestClient(create_app(real_settings))
    restored = restarted.get(f"/api/jobs/{job_id}").json()["shorts"][0]
    assert restored["captionsBaked"] is True
    download = restarted.get(restored["downloadUrl"])
    assert download.status_code == 200
    assert len(download.content) > 0
    assert calls == []

def test_caption_style_update_validates_and_handles_missing_source(
    tmp_path: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fakes(monkeypatch)
    video = _make_video(tmp_path / "src.mp4", real_settings, 32)
    client = TestClient(create_app(real_settings))
    job_id = _post_job(client, video, length_sec=30).json()["jobId"]
    job = _wait_terminal(client, job_id)
    assert job["status"] == "done"

    for bad in (
        {"offsetX": 2.0, "offsetY": 0.0, "scale": 1.0},
        {"offsetX": 0.0, "offsetY": -2.0, "scale": 1.0},
        {"offsetX": 0.0, "offsetY": 0.0, "scale": 5.0},
        {"offsetX": 0.0, "offsetY": 0.0, "scale": 0.1},
    ):
        resp = client.post(
            f"/api/jobs/{job_id}/shorts/short-1/caption-style", json=bad
        )
        assert resp.status_code == 400

    missing = client.post(
        "/api/jobs/nope/shorts/short-1/caption-style",
        json={"offsetX": 0.0, "offsetY": 0.0, "scale": 1.0},
    )
    assert missing.status_code == 404

    job_dir = real_settings.work_dir / job_id
    for source in job_dir.glob("source.*"):
        source.unlink()
    gone = client.post(
        f"/api/jobs/{job_id}/shorts/short-1/caption-style",
        json={"offsetX": 0.0, "offsetY": 0.0, "scale": 1.0},
    )
    assert gone.status_code == 409


def test_pipeline_progress_never_goes_backwards_across_multiple_shorts(
    tmp_path: Path, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from clipforge_backend import moments, pipeline, probe

    _install_fakes(monkeypatch)
    video = _make_video(tmp_path / "src.mp4", real_settings, 92)
    info = probe.probe_video(video, real_settings)
    monkeypatch.setattr(
        pipeline.moments,
        "select_moments",
        lambda segments, duration, length_sec, count: [
            moments.Moment(start=0.0, end=30.0, title="One", hook_score=90),
            moments.Moment(start=30.0, end=60.0, title="Two", hook_score=80),
            moments.Moment(start=60.0, end=90.0, title="Three", hook_score=70),
        ],
    )
    events: list[tuple[float, int]] = []

    class RecordingStore:
        def update_progress(self, job_id, *, percent, stage_index, found_count=None, detail=None):
            events.append((float(percent), int(stage_index)))

        def set_shorts(self, job_id, shorts):
            pass

    pipeline.run_pipeline(
        "job-progress",
        video,
        {
            "styleId": "bold-pop",
            "lengthSec": 30,
            "countMode": "custom",
            "customCount": 3,
            "smartFraming": True,
        },
        tmp_path / "work-progress",
        real_settings,
        RecordingStore(),
        None,
    )
    percents = [pct for pct, _ in events]
    stages = [stage for _, stage in events]
    assert all(b >= a - 1e-6 for a, b in zip(percents, percents[1:])), percents
    assert stages == sorted(stages), stages
    assert percents[-1] == 100.0
