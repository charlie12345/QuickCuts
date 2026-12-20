from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from clipforge_backend.config import Settings
from clipforge_backend.main import create_app


def test_serves_built_frontend_and_spa_fallback(tmp_path: Path):
    static = tmp_path / "dist"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<html>QuickCuts UI</html>", encoding="utf-8")
    (static / "assets" / "app.js").write_text("console.log('ok')", encoding="utf-8")
    settings = Settings(
        data_dir=tmp_path / "data",
        work_dir=tmp_path / "work",
        model_cache_dir=tmp_path / "models",
        static_dir=static,
        ffmpeg_bin="definitely-not-ffmpeg",
        ffprobe_bin="definitely-not-ffprobe",
    )
    settings.ensure_dirs()
    client = TestClient(create_app(settings))
    assert client.get("/").text == "<html>QuickCuts UI</html>"
    assert client.get("/results/abc").text == "<html>QuickCuts UI</html>"
    assert client.get("/assets/app.js").text == "console.log('ok')"
    assert client.get("/api/does-not-exist").status_code == 404
    assert client.get("/api/health").json()["ok"] is True
