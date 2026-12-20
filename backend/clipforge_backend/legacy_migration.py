"""Persistent, retryable migration of legacy in-bundle projects and models.

Older QuickCuts bundles stored projects under ``backend/work`` and models under
``backend/models`` inside the application directory.  Production bundles now
store user data under the XDG data directory.  Migration is copy-only: the
legacy source is never moved or deleted, and existing destination files are
never overwritten.

State is persisted per component (``never``, ``pending``, ``failed``,
``completed``) so a destination directory merely existing is never mistaken
for a completed migration.  A failed or interrupted migration is retried on
the next launch and can also be retried from the Storage panel.
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import shutil
import sys
import time
import uuid
from pathlib import Path
from typing import Any

STATE_FILE = "legacy-migration-state.json"
ERROR_FILE = "legacy-migration-error.txt"
SCHEMA = 1
COMPONENTS = ("projects", "models")
VALID_STATES = ("never", "pending", "failed", "completed")


def default_state_dir() -> Path:
    raw = os.environ.get("XDG_STATE_HOME")
    base = Path(raw).expanduser() if raw else Path.home() / ".local" / "state"
    return base / "quickcuts"


def default_data_dir() -> Path:
    raw = os.environ.get("QUICKCUTS_DATA_DIR")
    if raw:
        return Path(raw).expanduser()
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "share"
    return base / "quickcuts"


def bundle_root() -> Path:
    # backend/clipforge_backend/legacy_migration.py -> bundle root
    return Path(__file__).resolve().parents[2]


def _state_path(state_dir: Path) -> Path:
    return Path(state_dir) / STATE_FILE


def _error_path(state_dir: Path) -> Path:
    return Path(state_dir) / ERROR_FILE


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def load_state(state_dir: Path | None = None) -> dict[str, Any]:
    directory = Path(state_dir) if state_dir is not None else default_state_dir()
    data: dict[str, Any] = {"schema": SCHEMA, "components": {}}
    try:
        raw = json.loads(_state_path(directory).read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            components = raw.get("components")
            if isinstance(components, dict):
                data["components"] = components
    except (OSError, ValueError):
        pass
    for name in COMPONENTS:
        entry = data["components"].get(name)
        if not isinstance(entry, dict):
            entry = {}
        state = entry.get("state")
        if state not in VALID_STATES:
            state = "never"
        data["components"][name] = {
            "state": state,
            "source": entry.get("source"),
            "destination": entry.get("destination"),
            "error": entry.get("error"),
            "updatedAt": entry.get("updatedAt"),
        }
    return data


def _combined_error(state: dict[str, Any]) -> str | None:
    messages = []
    for name in COMPONENTS:
        entry = state["components"][name]
        if entry.get("state") == "failed" and entry.get("error"):
            messages.append(f"{name}: {entry['error']}")
    return "; ".join(messages) if messages else None


def _sync_error_file(state_dir: Path, state: dict[str, Any]) -> None:
    error = _combined_error(state)
    path = _error_path(state_dir)
    try:
        if error:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(error + "\n", encoding="utf-8")
        else:
            path.unlink(missing_ok=True)
    except OSError:
        pass


def migration_status(state_dir: Path | None = None) -> dict[str, Any]:
    directory = Path(state_dir) if state_dir is not None else default_state_dir()
    state = load_state(directory)
    error = _combined_error(state)
    if error is None:
        try:
            text = _error_path(directory).read_text(encoding="utf-8", errors="replace").strip()
            error = text or None
        except OSError:
            error = None
    return {
        "stateFile": str(_state_path(directory)),
        "components": state["components"],
        "error": error,
        "pending": any(
            state["components"][name]["state"] in ("pending", "failed")
            for name in COMPONENTS
        ),
        "completed": all(
            state["components"][name]["state"] == "completed" for name in COMPONENTS
        ),
    }


def _files_identical(first: Path, second: Path) -> bool:
    try:
        if first.stat().st_size != second.stat().st_size:
            return False
        with first.open("rb") as left, second.open("rb") as right:
            while True:
                a = left.read(1024 * 1024)
                b = right.read(1024 * 1024)
                if a != b:
                    return False
                if not a:
                    return True
    except OSError:
        return False


def _conflict(path: Path) -> OSError:
    return OSError(
        f"Legacy migration conflict at {path}: existing destination content "
        "differs from the legacy source; existing content was preserved"
    )


def _fsync_file(path: Path) -> None:
    """Flush one regular file and propagate genuine sync failures."""
    with path.open("rb") as handle:
        os.fsync(handle.fileno())


def _fsync_tree(root: Path) -> None:
    """Flush every regular file in a staged tree before publishing it."""
    for current, _dirs, files in os.walk(root, followlinks=False):
        current_path = Path(current)
        for name in files:
            path = current_path / name
            if path.is_symlink() or not path.is_file():
                continue
            _fsync_file(path)


def _copy_file_atomic(source: Path, target: Path) -> None:
    """Copy one file via a same-directory temp file and atomic no-clobber link.

    The staged file is fsynced before publication. A sync failure is fatal and
    never publishes the file. Publication uses a hard link so an existing
    destination can never be replaced; if hard links are unsupported the
    migration fails safely instead of falling back to a racy replace.
    """
    tmp = target.with_name(f".{target.name}.legacy-tmp-{uuid.uuid4().hex[:8]}")
    try:
        shutil.copy2(source, tmp)
        _fsync_file(tmp)
        try:
            os.link(tmp, target)
        except FileExistsError as exc:
            raise _conflict(target) from exc
        except OSError as exc:
            if exc.errno in (errno.EPERM, errno.EOPNOTSUPP, errno.ENOSYS, errno.EXDEV):
                raise OSError(
                    f"Cannot publish {target} without overwriting: hard links "
                    f"are not supported ({exc})"
                ) from exc
            raise
    finally:
        tmp.unlink(missing_ok=True)


def _merge_no_clobber(src: Path, dest: Path) -> None:
    """Copy missing entries from src into dest atomically without clobbering.

    Existing destination files are preserved. If a destination file at the
    same relative path differs from the legacy source (including a truncated
    file left by an older non-atomic migration), migration fails explicitly
    instead of silently reporting success.
    """
    for root, dirs, files in os.walk(src, followlinks=False):
        root_path = Path(root)
        rel = root_path.relative_to(src)
        target_root = dest / rel
        if target_root.is_symlink():
            raise OSError(f"Refusing to merge into symlinked destination: {target_root}")
        if target_root.exists() and not target_root.is_dir():
            raise _conflict(target_root)
        target_root.mkdir(parents=True, exist_ok=True)
        for name in list(dirs):
            source_dir = root_path / name
            target_dir = target_root / name
            if source_dir.is_symlink():
                if target_dir.is_symlink():
                    if os.readlink(target_dir) != os.readlink(source_dir):
                        raise _conflict(target_dir)
                elif target_dir.exists():
                    raise _conflict(target_dir)
                else:
                    target_dir.symlink_to(os.readlink(source_dir))
                dirs.remove(name)
            elif target_dir.exists() and not target_dir.is_dir():
                raise _conflict(target_dir)
            elif target_dir.is_symlink():
                raise _conflict(target_dir)
        for name in files:
            source_file = root_path / name
            target_file = target_root / name
            if source_file.is_symlink():
                if target_file.is_symlink():
                    if os.readlink(target_file) != os.readlink(source_file):
                        raise _conflict(target_file)
                elif target_file.exists():
                    raise _conflict(target_file)
                else:
                    target_file.symlink_to(os.readlink(source_file))
                continue
            if target_file.exists() or target_file.is_symlink():
                if target_file.is_symlink() or not target_file.is_file():
                    raise _conflict(target_file)
                if _files_identical(source_file, target_file):
                    continue
                raise _conflict(target_file)
            _copy_file_atomic(source_file, target_file)


def _migrate_component(
    name: str,
    source: Path,
    destination: Path,
    state: dict[str, Any],
) -> None:
    entry = state["components"][name]
    if entry.get("state") == "completed":
        return
    entry["source"] = str(source)
    entry["destination"] = str(destination)
    if not source.exists():
        entry["state"] = "completed"
        entry["error"] = None
        entry["updatedAt"] = time.time()
        return
    if source.is_symlink() or not source.is_dir():
        entry["state"] = "failed"
        entry["error"] = f"Legacy source is not a real directory: {source}"
        entry["updatedAt"] = time.time()
        return

    entry["state"] = "pending"
    entry["error"] = None
    entry["updatedAt"] = time.time()
    tmp: Path | None = None
    try:
        if destination.is_symlink():
            raise OSError(f"Destination is a symlink: {destination}")
        if destination.exists() and not destination.is_dir():
            raise OSError(f"Destination exists and is not a directory: {destination}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        tmp = destination.parent / f".{destination.name}.legacy-migration-{uuid.uuid4().hex[:8]}"
        shutil.copytree(source, tmp, symlinks=True, dirs_exist_ok=False)
        if not destination.exists():
            # First-time migration: flush every staged file before the atomic
            # directory rename. A sync error leaves the destination absent and
            # the migration failed/retryable.
            _fsync_tree(tmp)
            try:
                tmp.rename(destination)
            except OSError:
                # Another writer may have created the destination while we
                # staged. Merge without clobbering it instead of replacing it.
                if destination.is_dir() and not destination.is_symlink():
                    _merge_no_clobber(tmp, destination)
                    shutil.rmtree(tmp, ignore_errors=True)
                    tmp = None
                else:
                    raise
            else:
                tmp = None
        else:
            _merge_no_clobber(tmp, destination)
            shutil.rmtree(tmp, ignore_errors=True)
            tmp = None
        entry["state"] = "completed"
        entry["error"] = None
        entry["updatedAt"] = time.time()
    except Exception as exc:  # noqa: BLE001 - persist actionable failure
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)
        entry["state"] = "failed"
        entry["error"] = str(exc)
        entry["updatedAt"] = time.time()


def migrate_legacy(
    *,
    data_dir: Path | None = None,
    state_dir: Path | None = None,
    legacy_projects: Path | None = None,
    legacy_models: Path | None = None,
) -> dict[str, Any]:
    data = Path(data_dir) if data_dir is not None else default_data_dir()
    state_directory = Path(state_dir) if state_dir is not None else default_state_dir()
    root = bundle_root()
    sources = {
        "projects": Path(legacy_projects) if legacy_projects is not None else root / "backend" / "work",
        "models": Path(legacy_models) if legacy_models is not None else root / "backend" / "models",
    }
    state = load_state(state_directory)
    for name in COMPONENTS:
        destination = data / name
        _migrate_component(name, sources[name], destination, state)
        # Persist after every component so an interruption cannot lose the
        # pending/failed/completed transition.
        _write_json_atomic(_state_path(state_directory), state)
        _sync_error_file(state_directory, state)
    return migration_status(state_directory)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--state-dir", default=None)
    parser.add_argument("--legacy-projects", default=None)
    parser.add_argument("--legacy-models", default=None)
    args = parser.parse_args(argv)
    try:
        result = migrate_legacy(
            data_dir=Path(args.data_dir) if args.data_dir else None,
            state_dir=Path(args.state_dir) if args.state_dir else None,
            legacy_projects=Path(args.legacy_projects) if args.legacy_projects else None,
            legacy_models=Path(args.legacy_models) if args.legacy_models else None,
        )
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"error": str(exc)}))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
