"""Real storage usage accounting and safe cache cleanup."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from . import legacy_migration
from .config import Settings


def _dir_size(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    try:
        for item in path.rglob("*"):
            if item.is_symlink():
                continue
            try:
                if item.is_file():
                    total += item.stat().st_size
            except OSError:
                continue
    except OSError:
        pass
    return total


def _job_usage(settings: Settings, store) -> list[dict]:
    jobs: list[dict] = []
    for job in store.list_jobs():
        work_dir = Path(settings.work_dir) / job["id"]
        jobs.append(
            {
                "id": job["id"],
                "sourceName": job.get("sourceName", "upload.mp4"),
                "createdAt": job.get("createdAt"),
                "bytes": _dir_size(work_dir),
                "shortCount": len(job.get("shorts", [])),
            }
        )
    return jobs


def get_storage_usage(settings: Settings, store) -> dict:
    work = Path(settings.work_dir)
    models = Path(settings.model_cache_dir)
    rocm_models = Path(settings.whisper_rocm_cache_dir)
    engines = Path(settings.data_dir) / "engines"
    storage_root = getattr(settings, "storage_root", None)
    runtimes = (Path(storage_root) if storage_root else Path(settings.data_dir)) / "runtimes"
    jobs = _job_usage(settings, store)
    job_bytes = _dir_size(work)
    try:
        rocm_nested = rocm_models.resolve().is_relative_to(models.resolve())
    except (OSError, ValueError):
        rocm_nested = False
    model_bytes = _dir_size(models) + (0 if rocm_nested else _dir_size(rocm_models))
    engine_bytes = _dir_size(engines)
    runtime_bytes = _dir_size(runtimes)
    total = job_bytes + model_bytes + engine_bytes + runtime_bytes
    disk_path = Path(storage_root) if storage_root else Path(settings.data_dir)
    try:
        usage = shutil.disk_usage(disk_path)
        free_bytes = usage.free
        disk_total = usage.total
    except OSError:
        free_bytes = 0
        disk_total = 0
    state_home = os.environ.get("XDG_STATE_HOME")
    state_dir = Path(state_home).expanduser() if state_home else Path.home() / ".local" / "state"
    migration = legacy_migration.migration_status(state_dir / "quickcuts")
    migration_error = migration.get("error")
    return {
        "totalBytes": total,
        "breakdown": {
            "jobs": job_bytes,
            "models": model_bytes,
            "engines": engine_bytes,
            "runtimes": runtime_bytes,
        },
        "jobs": jobs,
        "disk": {"freeBytes": free_bytes, "totalBytes": disk_total},
        "storageLocation": str(storage_root) if storage_root else "",
        "storageError": getattr(settings, "storage_error", None),
        "migrationError": migration_error,
        "migration": migration,
        "paths": {
            "work": str(work),
            "models": str(models),
            "data": str(settings.data_dir),
            "storageRoot": str(storage_root) if storage_root else str(settings.data_dir),
        },
    }


def cleanup_caches(settings: Settings) -> dict:
    """Remove only regenerable caches; never delete sources or rendered shorts."""
    removed_bytes = 0
    removed_files = 0
    work = Path(settings.work_dir)
    if work.is_dir() and not work.is_symlink():
        for pattern in ("*.download-*.mp4", "*.tmp.mp4", "*.rerender.mp4"):
            for path in work.rglob(pattern):
                if path.is_symlink() or not path.is_file():
                    continue
                try:
                    size = path.stat().st_size
                    path.unlink()
                    removed_bytes += size
                    removed_files += 1
                except OSError:
                    continue
    return {"removedFiles": removed_files, "removedBytes": removed_bytes}
