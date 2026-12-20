from fastapi.testclient import TestClient

from clipforge_backend.config import Settings
from clipforge_backend.main import create_app


def test_health_ok(settings: Settings):
    client = TestClient(create_app(settings))
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["version"] == "0.1.0"
    assert isinstance(data["gpu"], dict)
    assert isinstance(data["gpu"]["available"], bool)
    assert isinstance(data["gpu"]["devices"], list)


def test_engines_lists_ffmpeg_and_whisper(settings: Settings):
    client = TestClient(create_app(settings))
    resp = client.get("/api/engines")
    assert resp.status_code == 200
    data = resp.json()
    entries = data["engines"] if isinstance(data, dict) else data
    ids = [entry["id"] for entry in entries]
    assert ids == ["ffmpeg", "whisper"]


def test_gpu_detection_is_cached_across_requests(settings: Settings, monkeypatch) -> None:
    from clipforge_backend import main

    calls = {"n": 0}

    def fake_detect():
        calls["n"] += 1
        return {"available": False, "devices": []}

    monkeypatch.setattr(main, "_detect_gpu", fake_detect)
    client = TestClient(create_app(settings))
    for _ in range(3):
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/engines").status_code == 200
    assert calls["n"] == 1
