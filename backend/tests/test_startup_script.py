from __future__ import annotations

import json
import os
import shutil
import socket
import stat
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "start-quickcuts.sh"


def _base_env(tmp_path: Path, port: int, **extra: str) -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        {
            "QUICKCUTS_BACKEND_PORT": str(port),
            "QUICKCUTS_NO_BROWSER": "1",
            "XDG_STATE_HOME": str(tmp_path / "state"),
            "QUICKCUTS_DATA_DIR": str(tmp_path / "data"),
            "CLIPFORGE_WORK_DIR": str(tmp_path / "work"),
            "CLIPFORGE_MODEL_CACHE": str(tmp_path / "models"),
        }
    )
    env.update(extra)
    return env


def test_start_script_reports_port_conflict(tmp_path: Path) -> None:
    if not shutil.which("curl") or not shutil.which("ss"):
        pytest.skip("curl and ss are required for startup script checks")
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    port = sock.getsockname()[1]
    try:
        proc = subprocess.run(
            ["bash", str(SCRIPT)],
            env=_base_env(tmp_path, port, QUICKCUTS_DEV="1"),
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    finally:
        sock.close()
    assert proc.returncode != 0
    assert f"Port {port} is already in use" in proc.stderr


def test_start_script_reuses_existing_instance_without_duplicate(tmp_path: Path) -> None:
    if not shutil.which("curl"):
        pytest.skip("curl is required for startup script checks")
    if not (ROOT / "dist" / "index.html").is_file():
        pytest.skip("production frontend build is not present")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = json.dumps({"ok": True}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # noqa: D401
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        proc = subprocess.run(
            ["bash", str(SCRIPT)],
            env=_base_env(tmp_path, port, QUICKCUTS_DEV="0"),
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    finally:
        server.shutdown()
        server.server_close()
    assert proc.returncode == 0, proc.stderr
    assert not (tmp_path / "state" / "quickcuts" / "backend.pid").exists()


def _health_server():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = json.dumps({"ok": True}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # noqa: D401
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def _remote_env(tmp_path: Path, port: int, home: Path, capture: Path) -> dict[str, str]:
    env = _base_env(
        tmp_path,
        port,
        QUICKCUTS_DEV="0",
        QUICKCUTS_REMOTE="1",
        QUICKCUTS_NO_BROWSER="0",
        HOME=str(home),
        CAPTURE_DIR=str(capture),
    )
    env.pop("QUICKCUTS_AUTH_TOKEN", None)
    return env


def _install_fake_tools(home: Path) -> None:
    bin_dir = home / ".local" / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    scripts = {
        "xdg-open": '#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "$CAPTURE_DIR/xdg-open"\n',
        "notify-send": '#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "$CAPTURE_DIR/notify-send"\n',
        "tailscale": "#!/usr/bin/env bash\nexit 1\n",
    }
    for name, body in scripts.items():
        path = bin_dir / name
        path.write_text(body, encoding="utf-8")
        path.chmod(0o755)


def test_remote_launcher_uses_fragment_bootstrap_and_never_prints_token(tmp_path: Path) -> None:
    if not shutil.which("curl"):
        pytest.skip("curl is required for startup script checks")
    if not (ROOT / "dist" / "index.html").is_file():
        pytest.skip("production frontend build is not present")
    home = tmp_path / "home"
    capture = tmp_path / "capture"
    capture.mkdir()
    _install_fake_tools(home)
    server = _health_server()
    port = server.server_address[1]
    try:
        proc = subprocess.run(
            ["bash", str(SCRIPT)],
            env=_remote_env(tmp_path, port, home, capture),
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    finally:
        server.shutdown()
        server.server_close()
    assert proc.returncode == 0, proc.stderr
    token_file = tmp_path / "state" / "quickcuts" / "auth-token"
    assert token_file.is_file() and not token_file.is_symlink()
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600
    token = token_file.read_text(encoding="utf-8").strip()
    assert token and len(token) >= 32
    assert token not in proc.stdout and token not in proc.stderr
    xdg_file = capture / "xdg-open"
    for _ in range(40):
        if xdg_file.is_file():
            break
        time.sleep(0.05)
    xdg_args = xdg_file.read_text(encoding="utf-8")
    assert f"#token={token}" in xdg_args
    assert f"?token={token}" not in xdg_args
    notify_args = (capture / "notify-send").read_text(encoding="utf-8")
    assert token not in notify_args


def test_remote_launcher_rejects_symlink_token_file(tmp_path: Path) -> None:
    state = tmp_path / "state" / "quickcuts"
    state.mkdir(parents=True)
    outside = tmp_path / "outside-token"
    outside.write_text("outside-secret", encoding="utf-8")
    outside.chmod(0o600)
    link = state / "auth-token"
    link.symlink_to(outside)
    env = _base_env(tmp_path, 9, QUICKCUTS_REMOTE="1")
    env.pop("QUICKCUTS_AUTH_TOKEN", None)
    proc = subprocess.run(
        ["bash", str(SCRIPT)],
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode != 0
    assert "symlink" in proc.stderr.lower() or "unsafe" in proc.stderr.lower()
    assert link.is_symlink()
    assert outside.read_text(encoding="utf-8") == "outside-secret"
    assert "outside-secret" not in proc.stdout and "outside-secret" not in proc.stderr


def test_remote_launcher_rejects_group_readable_token_file(tmp_path: Path) -> None:
    state = tmp_path / "state" / "quickcuts"
    state.mkdir(parents=True)
    token_file = state / "auth-token"
    token_file.write_text("existing-secret", encoding="utf-8")
    token_file.chmod(0o644)
    env = _base_env(tmp_path, 9, QUICKCUTS_REMOTE="1")
    env.pop("QUICKCUTS_AUTH_TOKEN", None)
    proc = subprocess.run(
        ["bash", str(SCRIPT)],
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode != 0
    assert "owner-only" in proc.stderr.lower() or "unsafe" in proc.stderr.lower()
    assert token_file.read_text(encoding="utf-8") == "existing-secret"
    assert "existing-secret" not in proc.stdout and "existing-secret" not in proc.stderr
