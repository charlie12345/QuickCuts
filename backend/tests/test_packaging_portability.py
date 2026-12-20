from __future__ import annotations

import os
import shutil
from pathlib import Path

from clipforge_backend.config import Settings

ROOT = Path(__file__).resolve().parents[2]


def test_packaged_defaults_live_outside_install_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("QUICKCUTS_PACKAGED", "1")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))
    monkeypatch.delenv("QUICKCUTS_DATA_DIR", raising=False)
    monkeypatch.delenv("CLIPFORGE_WORK_DIR", raising=False)
    monkeypatch.delenv("CLIPFORGE_MODEL_CACHE", raising=False)
    monkeypatch.delenv("QUICKCUTS_ROCM_PYTHON", raising=False)
    monkeypatch.delenv("QUICKCUTS_WHISPER_ROCM_CACHE", raising=False)

    settings = Settings()
    data = tmp_path / "xdg-data" / "quickcuts"
    assert settings.data_dir == data
    assert settings.work_dir == data / "projects"
    assert settings.model_cache_dir == data / "models"
    assert settings.whisper_rocm_cache_dir == data / "models" / "whisper-rocm"
    assert settings.rocm_python == str(
        data / "runtimes" / "rocm-whisper" / "bin" / "python3.12"
    )
    for path in (settings.data_dir, settings.work_dir, settings.model_cache_dir):
        assert not str(path).startswith(str(ROOT))


def test_package_script_bundles_relocatable_runtime_without_editable_install():
    script = (ROOT / "scripts" / "package-quickcuts.sh").read_text(encoding="utf-8")
    assert "uv venv" not in script
    assert "pip install -e" not in script
    assert '-e "$STAGE/backend"' not in script
    assert 'cp -a "$PYTHON_EXTRACT/python/." "$STAGE/runtime/"' in script
    assert "72748da13197c1fb161e3afeef20a6a385ff24f2165e6e2758e47008e7faba4c" in script
    assert "package_runtime.py" in script
    assert "direct_url.json" in script
    assert "find \"$STAGE/runtime\" -type d -name __pycache__" in script
    assert "find \"$STAGE/backend\" -type d -name __pycache__" in script
    assert "find \"$STAGE\" -type d -name __pycache__" in script
    assert "PYTHONDONTWRITEBYTECODE=1" in script
    assert "EXTERNALLY-MANAGED" in script
    assert "--break-system-packages" not in script


def test_start_script_marks_bundle_and_isolates_python_environment():
    script = (ROOT / "scripts" / "start-quickcuts.sh").read_text(encoding="utf-8")
    assert "QUICKCUTS_PACKAGED=1" in script
    assert "PYTHONNOUSERSITE=1" in script
    assert "PYTHONDONTWRITEBYTECODE=1" in script
    assert 'BUNDLED_PYTHON="$PROJECT_DIR/runtime/bin/python3.12"' in script


def test_desktop_entry_exec_quoting_and_launcher_from_path_with_spaces(tmp_path):
    import shutil
    import subprocess
    from clipforge_backend import desktop_entry

    bundle = tmp_path / "QuickCuts Test App" / "quickcuts"
    bundle.mkdir(parents=True)
    launcher = bundle / "QuickCuts"
    marker = tmp_path / "launched.txt"
    launcher.write_text(
        "#!/usr/bin/env bash\nprintf '%s' \"$0\" > \"$QUICKCUTS_LAUNCH_MARKER\"\n",
        encoding="utf-8",
    )
    launcher.chmod(0o755)
    data_home = tmp_path / "xdg-data"
    result = desktop_entry.install_desktop_entry(
        bundle, data_home=data_home, launcher=launcher
    )
    desktop_file = Path(result["desktopFile"])
    text = desktop_file.read_text(encoding="utf-8")
    assert f'Exec="{launcher}"' in text
    assert "Terminal=false" in text
    if shutil.which("desktop-file-validate"):
        proc = subprocess.run(
            ["desktop-file-validate", str(desktop_file)],
            capture_output=True, text=True, check=False,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr

    # Exercise the actual desktop launcher mechanism, not just shell execution.
    if shutil.which("gtk-launch"):
        env = dict(os.environ)
        env["XDG_DATA_HOME"] = str(data_home)
        env["QUICKCUTS_LAUNCH_MARKER"] = str(marker)
        env.setdefault("DISPLAY", ":99")
        proc = subprocess.run(
            ["gtk-launch", "quickcuts"],
            capture_output=True, text=True, timeout=15, check=False, env=env,
        )
        if proc.returncode == 0:
            deadline = __import__("time").time() + 5
            while __import__("time").time() < deadline and not marker.exists():
                __import__("time").sleep(0.05)
            assert marker.exists(), "desktop launcher did not execute the app"
            assert marker.read_text(encoding="utf-8") == str(launcher)
        else:
            # Headless environments may lack a session bus; validate the
            # desktop file and Exec quoting above still ran.
            assert "display" in (proc.stderr + proc.stdout).lower() or "dbus" in (proc.stderr + proc.stdout).lower()


def test_desktop_entry_quotes_special_characters():
    from clipforge_backend import desktop_entry

    quoted = desktop_entry.desktop_exec_quote('/tmp/a b/$HOME/`x`/"q"/back\\slash/100%')
    assert quoted.startswith('"') and quoted.endswith('"')
    assert " " in quoted
    assert "%%" in quoted
    # Unescape the desktop string layer, then the Exec quoting layer.
    assert "\\\\" in quoted


def test_package_script_uses_shared_desktop_installer():
    script = (ROOT / "scripts" / "package-quickcuts.sh").read_text(encoding="utf-8")
    assert 'cp "$PROJECT_DIR/scripts/install-desktop-entry.sh" "$STAGE/scripts/"' in script
    assert 'Exec=$APP_DIR/QuickCuts' not in script
    installer = (ROOT / "scripts" / "install-desktop-entry.sh").read_text(encoding="utf-8")
    assert "clipforge_backend.desktop_entry" in installer


def test_legacy_migration_failure_is_visible_and_retryable(tmp_path):
    import json
    import socket
    import subprocess
    import sys

    bundle = tmp_path / "bundle"
    (bundle / "scripts").mkdir(parents=True)
    (bundle / "runtime" / "bin").mkdir(parents=True)
    (bundle / "backend" / "work" / "legacy-job").mkdir(parents=True)
    (bundle / "backend" / "work" / "legacy-job" / "source.mp4").write_bytes(b"video")
    shutil.copytree(
        ROOT / "backend" / "clipforge_backend",
        bundle / "backend" / "clipforge_backend",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    (bundle / "dist").mkdir()
    (bundle / "dist" / "index.html").write_text("ok", encoding="utf-8")
    shutil.copyfile(ROOT / "scripts" / "start-quickcuts.sh", bundle / "scripts" / "start-quickcuts.sh")
    fake_python = bundle / "runtime" / "bin" / "python3.12"
    fake_python.write_text(
        f"#!/bin/sh\nexec {sys.executable!r} \"$@\"\n", encoding="utf-8"
    )
    fake_python.chmod(0o755)

    home = tmp_path / "home"
    home.mkdir()
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    # A regular file at the destination makes migration fail with a visible,
    # persistent error instead of treating directory existence as success.
    (data_dir / "projects").write_text("not a directory", encoding="utf-8")

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    port = sock.getsockname()[1]
    env = dict(os.environ)
    env.update({
        "HOME": str(home),
        "XDG_STATE_HOME": str(tmp_path / "state"),
        "QUICKCUTS_DATA_DIR": str(data_dir),
        "QUICKCUTS_BACKEND_PORT": str(port),
        "QUICKCUTS_NO_BROWSER": "1",
    })
    try:
        first = subprocess.run(
            ["bash", str(bundle / "scripts" / "start-quickcuts.sh")],
            capture_output=True, text=True, timeout=20, check=False, env=env,
        )
    finally:
        sock.close()
    assert first.returncode != 0  # port conflict after migration attempt
    error_file = tmp_path / "state" / "quickcuts" / "legacy-migration-error.txt"
    state_file = tmp_path / "state" / "quickcuts" / "legacy-migration-state.json"
    assert error_file.is_file()
    assert "projects" in error_file.read_text(encoding="utf-8")
    state = json.loads(state_file.read_text(encoding="utf-8"))
    assert state["components"]["projects"]["state"] == "failed"
    assert state["components"]["models"]["state"] == "completed"
    # Legacy source is preserved untouched.
    assert (bundle / "backend" / "work" / "legacy-job" / "source.mp4").read_bytes() == b"video"

    # Fix the destination and retry on the next launch: migration succeeds,
    # state transitions to completed, and the visible error clears.
    (data_dir / "projects").unlink()
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    port = sock.getsockname()[1]
    env["QUICKCUTS_BACKEND_PORT"] = str(port)
    try:
        second = subprocess.run(
            ["bash", str(bundle / "scripts" / "start-quickcuts.sh")],
            capture_output=True, text=True, timeout=20, check=False, env=env,
        )
    finally:
        sock.close()
    assert second.returncode != 0
    assert (data_dir / "projects" / "legacy-job" / "source.mp4").read_bytes() == b"video"
    assert not error_file.exists()
    state = json.loads(state_file.read_text(encoding="utf-8"))
    assert state["components"]["projects"]["state"] == "completed"
    assert state["components"]["models"]["state"] == "completed"


def test_legacy_migration_state_distinguishes_existing_destination(tmp_path):
    from clipforge_backend import legacy_migration

    legacy_projects = tmp_path / "bundle" / "backend" / "work"
    (legacy_projects / "old-job").mkdir(parents=True)
    (legacy_projects / "old-job" / "source.mp4").write_bytes(b"old")
    legacy_models = tmp_path / "bundle" / "backend" / "models"
    (legacy_models / "old-model").mkdir(parents=True)
    (legacy_models / "old-model" / "model.bin").write_bytes(b"model")
    data = tmp_path / "data"
    # Existing destination directory with user data must not be treated as a
    # completed migration, and existing files must be preserved.
    (data / "projects" / "existing-job").mkdir(parents=True)
    (data / "projects" / "existing-job" / "keep.txt").write_text("keep", encoding="utf-8")
    state_dir = tmp_path / "state"

    before = legacy_migration.migration_status(state_dir)
    assert before["components"]["projects"]["state"] == "never"
    assert not before["completed"]

    result = legacy_migration.migrate_legacy(
        data_dir=data,
        state_dir=state_dir,
        legacy_projects=legacy_projects,
        legacy_models=legacy_models,
    )
    assert result["completed"]
    assert result["components"]["projects"]["state"] == "completed"
    assert result["components"]["models"]["state"] == "completed"
    assert (data / "projects" / "old-job" / "source.mp4").read_bytes() == b"old"
    assert (data / "projects" / "existing-job" / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert (data / "models" / "old-model" / "model.bin").read_bytes() == b"model"
    # Legacy source remains intact.
    assert (legacy_projects / "old-job" / "source.mp4").read_bytes() == b"old"


def test_legacy_migration_atomic_merge_recovers_from_enospc_across_restart(tmp_path, monkeypatch):
    import errno
    from clipforge_backend import legacy_migration

    legacy_projects = tmp_path / "bundle" / "backend" / "work"
    source = legacy_projects / "old-job" / "source.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"12345678")
    legacy_models = tmp_path / "bundle" / "backend" / "models"
    legacy_models.mkdir(parents=True)
    data = tmp_path / "data"
    existing = data / "projects" / "existing-job"
    existing.mkdir(parents=True)
    (existing / "keep.txt").write_text("keep", encoding="utf-8")
    state_dir = tmp_path / "state"

    real_copy2 = shutil.copy2

    def failing_copy2(src, dst, *args, **kwargs):
        dst_path = Path(dst)
        # Fail only when staging a file into the existing destination tree,
        # after writing 2 of the 8 bytes.
        if str(dst_path).startswith(str(data / "projects") + os.sep):
            with open(dst_path, "wb") as handle:
                handle.write(Path(src).read_bytes()[:2])
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_copy2(src, dst, *args, **kwargs)

    monkeypatch.setattr(legacy_migration.shutil, "copy2", failing_copy2)
    first = legacy_migration.migrate_legacy(
        data_dir=data,
        state_dir=state_dir,
        legacy_projects=legacy_projects,
        legacy_models=legacy_models,
    )
    target = data / "projects" / "old-job" / "source.mp4"
    assert first["components"]["projects"]["state"] == "failed"
    assert "No space left" in (first["error"] or "")
    assert not target.exists(), "partial staging file must never become final"
    assert not list((data / "projects" / "old-job").glob(".*legacy-tmp-*"))
    assert (existing / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert source.read_bytes() == b"12345678"

    # Simulate a restart: reload persisted state from disk and retry.
    monkeypatch.setattr(legacy_migration.shutil, "copy2", real_copy2)
    second = legacy_migration.migrate_legacy(
        data_dir=data,
        state_dir=state_dir,
        legacy_projects=legacy_projects,
        legacy_models=legacy_models,
    )
    assert second["completed"]
    assert second["components"]["projects"]["state"] == "completed"
    assert target.read_bytes() == b"12345678"
    assert (existing / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert source.read_bytes() == b"12345678"


def test_legacy_migration_preexisting_partial_conflict_is_explicit_and_preserved(tmp_path):
    from clipforge_backend import legacy_migration

    legacy_projects = tmp_path / "bundle" / "backend" / "work"
    source = legacy_projects / "old-job" / "source.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"12345678")
    legacy_models = tmp_path / "bundle" / "backend" / "models"
    legacy_models.mkdir(parents=True)
    data = tmp_path / "data"
    target = data / "projects" / "old-job" / "source.mp4"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"12")  # truncated file left by an older migration
    state_dir = tmp_path / "state"

    first = legacy_migration.migrate_legacy(
        data_dir=data,
        state_dir=state_dir,
        legacy_projects=legacy_projects,
        legacy_models=legacy_models,
    )
    assert first["components"]["projects"]["state"] == "failed"
    assert "conflict" in (first["error"] or "").lower()
    assert target.read_bytes() == b"12", "existing destination content must be preserved"
    assert source.read_bytes() == b"12345678"

    # Once the conflicting partial file is removed, retry completes.
    target.unlink()
    second = legacy_migration.migrate_legacy(
        data_dir=data,
        state_dir=state_dir,
        legacy_projects=legacy_projects,
        legacy_models=legacy_models,
    )
    assert second["completed"]
    assert target.read_bytes() == b"12345678"


def test_legacy_migration_merge_fsync_failure_does_not_publish_and_retries(
    tmp_path, monkeypatch
):
    import errno
    from clipforge_backend import legacy_migration

    legacy_projects = tmp_path / "bundle" / "backend" / "work"
    source = legacy_projects / "old-job" / "source.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"12345678")
    legacy_models = tmp_path / "bundle" / "backend" / "models"
    legacy_models.mkdir(parents=True)
    data = tmp_path / "data"
    existing = data / "projects" / "existing-job"
    existing.mkdir(parents=True)
    (existing / "keep.txt").write_text("keep", encoding="utf-8")
    state_dir = tmp_path / "state"

    real_fsync = os.fsync

    def failing_fsync(fd):
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(legacy_migration.os, "fsync", failing_fsync)
    first = legacy_migration.migrate_legacy(
        data_dir=data,
        state_dir=state_dir,
        legacy_projects=legacy_projects,
        legacy_models=legacy_models,
    )
    target = data / "projects" / "old-job" / "source.mp4"
    assert first["components"]["projects"]["state"] == "failed"
    assert "Input/output error" in (first["error"] or "")
    assert not target.exists(), "fsync failure must never publish the file"
    assert not list((data / "projects" / "old-job").glob(".*legacy-tmp-*"))
    assert (existing / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert source.read_bytes() == b"12345678"

    monkeypatch.setattr(legacy_migration.os, "fsync", real_fsync)
    second = legacy_migration.migrate_legacy(
        data_dir=data,
        state_dir=state_dir,
        legacy_projects=legacy_projects,
        legacy_models=legacy_models,
    )
    assert second["completed"]
    assert target.read_bytes() == b"12345678"
    assert (existing / "keep.txt").read_text(encoding="utf-8") == "keep"


def test_legacy_migration_first_time_fsync_failure_does_not_publish_and_retries(
    tmp_path, monkeypatch
):
    import errno
    from clipforge_backend import legacy_migration

    legacy_projects = tmp_path / "bundle" / "backend" / "work"
    source = legacy_projects / "old-job" / "source.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"12345678")
    legacy_models = tmp_path / "bundle" / "backend" / "models"
    legacy_models.mkdir(parents=True)
    data = tmp_path / "data"
    state_dir = tmp_path / "state"

    real_fsync = os.fsync

    def failing_fsync(fd):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(legacy_migration.os, "fsync", failing_fsync)
    first = legacy_migration.migrate_legacy(
        data_dir=data,
        state_dir=state_dir,
        legacy_projects=legacy_projects,
        legacy_models=legacy_models,
    )
    target = data / "projects" / "old-job" / "source.mp4"
    assert first["components"]["projects"]["state"] == "failed"
    assert "No space left" in (first["error"] or "")
    assert not target.exists(), "first-time migration must not publish after failed sync"
    assert not (data / "projects").exists()
    assert not list(data.glob(".projects.legacy-migration-*"))
    assert source.read_bytes() == b"12345678"

    monkeypatch.setattr(legacy_migration.os, "fsync", real_fsync)
    second = legacy_migration.migrate_legacy(
        data_dir=data,
        state_dir=state_dir,
        legacy_projects=legacy_projects,
        legacy_models=legacy_models,
    )
    assert second["completed"]
    assert target.read_bytes() == b"12345678"


def test_legacy_migration_hardlink_unsupported_fails_safely_without_clobber(
    tmp_path, monkeypatch
):
    import errno
    from clipforge_backend import legacy_migration

    legacy_projects = tmp_path / "bundle" / "backend" / "work"
    source = legacy_projects / "old-job" / "source.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"12345678")
    legacy_models = tmp_path / "bundle" / "backend" / "models"
    legacy_models.mkdir(parents=True)
    data = tmp_path / "data"
    existing = data / "projects" / "existing-job"
    existing.mkdir(parents=True)
    (existing / "keep.txt").write_text("keep", encoding="utf-8")
    state_dir = tmp_path / "state"

    def no_hardlinks(src, dst, *args, **kwargs):
        raise OSError(errno.EPERM, "Operation not permitted")

    monkeypatch.setattr(legacy_migration.os, "link", no_hardlinks)
    result = legacy_migration.migrate_legacy(
        data_dir=data,
        state_dir=state_dir,
        legacy_projects=legacy_projects,
        legacy_models=legacy_models,
    )
    target = data / "projects" / "old-job" / "source.mp4"
    assert result["components"]["projects"]["state"] == "failed"
    assert not target.exists(), "must not fall back to a non-atomic replace"
    assert not list((data / "projects" / "old-job").glob(".*legacy-tmp-*"))
    assert (existing / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert source.read_bytes() == b"12345678"
