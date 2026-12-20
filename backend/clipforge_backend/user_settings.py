"""Persistent user preferences stored in the QuickCuts data directory."""

from __future__ import annotations

import json
import os
import shutil
import threading
import uuid
from pathlib import Path
from typing import Any

from .config import Settings

_LOCK = threading.Lock()
_ALLOWED_MODELS = {"tiny", "tiny.en", "base", "base.en", "small", "small.en", "medium", "medium.en"}
_ALLOWED_BACKENDS = {"auto", "cpu", "rocm"}
_ALLOWED_ENCODERS = {"auto", "libx264"}


def _path(settings: Settings) -> Path:
    return settings.data_dir / "settings.json"


def _defaults(settings: Settings) -> dict[str, Any]:
    return {
        "videoEncoder": settings.video_encoder,
        "transcriptionBackend": settings.transcription_backend,
        "whisperModel": settings.whisper_model,
        "allowCpuFallback": settings.allow_cpu_fallback,
        "allowTranscriptionFallback": settings.allow_transcription_fallback,
        "setupCompleted": False,
        "storageLocation": str(settings.storage_root) if settings.storage_root else "",
    }


def _restore_storage_defaults(settings: Settings) -> None:
    """Restore the initial constructor/env-derived storage paths."""
    settings.storage_root = getattr(settings, "_initial_storage_root", None)
    initial_models = getattr(settings, "_initial_model_cache_dir", None)
    if initial_models is not None:
        settings.model_cache_dir = initial_models
    initial_rocm_cache = getattr(settings, "_initial_whisper_rocm_cache_dir", None)
    if initial_rocm_cache is not None:
        settings.whisper_rocm_cache_dir = initial_rocm_cache
    initial_rocm_python = getattr(settings, "_initial_rocm_python", "")
    if initial_rocm_python:
        settings.rocm_python = initial_rocm_python


def _storage_location_available(root: Path) -> bool:
    """Return True only when an existing configured mount is usable.

    Never create directories here: if an external drive is unmounted, creating
    the configured path would silently write data to the root filesystem.
    """
    try:
        if not root.is_dir() or root.is_symlink():
            return False
        if not os.access(root, os.W_OK | os.X_OK):
            return False
        usage = shutil.disk_usage(root)
        return usage.free > 0
    except OSError:
        return False


def _apply_storage_location(settings: Settings, location: str) -> None:
    if not location or not location.strip():
        _restore_storage_defaults(settings)
        settings.storage_error = None
        return
    root = Path(location).expanduser()
    settings.storage_root = root
    settings.whisper_rocm_cache_dir = root / "models" / "whisper-rocm"
    settings.model_cache_dir = root / "models"
    if not os.environ.get("QUICKCUTS_ROCM_PYTHON"):
        settings.rocm_python = str(
            root / "runtimes" / "rocm-whisper" / "bin" / "python3.12"
        )
    else:
        # Keep the environment override even when a custom location is active.
        initial_rocm_python = getattr(settings, "_initial_rocm_python", "")
        if initial_rocm_python:
            settings.rocm_python = initial_rocm_python
    settings.storage_error = None


def validate_storage_location(raw: Any) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("storageLocation must be a non-empty absolute path")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise ValueError("storageLocation must be an absolute path")
    if path.exists() and not path.is_dir():
        raise ValueError("storageLocation must be a directory")
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".quickcuts-write-test-{uuid.uuid4().hex[:8]}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        usage = shutil.disk_usage(path)
    except OSError as exc:
        raise ValueError(f"storageLocation is not writable: {exc}") from exc
    if usage.free <= 0:
        raise ValueError("storageLocation has no free disk space")
    return str(path.resolve())


def load_user_settings(settings: Settings) -> dict[str, Any]:
    data = _defaults(settings)
    path = _path(settings)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = None
    if isinstance(raw, dict):
        for key in data:
            if key in raw:
                data[key] = raw[key]
    return data


def apply_user_settings(settings: Settings) -> dict[str, Any]:
    data = load_user_settings(settings)
    if isinstance(data.get("videoEncoder"), str):
        settings.video_encoder = data["videoEncoder"]
    if isinstance(data.get("transcriptionBackend"), str):
        settings.transcription_backend = data["transcriptionBackend"]
    if isinstance(data.get("whisperModel"), str):
        settings.whisper_model = data["whisperModel"]
    if isinstance(data.get("allowCpuFallback"), bool):
        settings.allow_cpu_fallback = data["allowCpuFallback"]
    if isinstance(data.get("allowTranscriptionFallback"), bool):
        settings.allow_transcription_fallback = data["allowTranscriptionFallback"]
    location = data.get("storageLocation")
    if isinstance(location, str) and location.strip():
        root = Path(location).expanduser()
        if _storage_location_available(root):
            _apply_storage_location(settings, location)
        else:
            # Protect an unavailable mount: keep using the safe initial
            # defaults instead of creating directories on the root filesystem.
            _restore_storage_defaults(settings)
            settings.storage_error = (
                f"Configured storage location is unavailable: {root}. "
                "Reconnect the drive or reset to the default location."
            )
    else:
        _restore_storage_defaults(settings)
        settings.storage_error = None
    return data


def validate_update(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("Settings must be a JSON object")
    out: dict[str, Any] = {}
    if "videoEncoder" in payload:
        value = payload["videoEncoder"]
        if not isinstance(value, str) or not value.strip():
            raise ValueError("videoEncoder must be a string")
        value = value.strip()
        if value not in _ALLOWED_ENCODERS and not value.startswith("/dev/dri/renderD"):
            raise ValueError("videoEncoder must be auto, libx264, or a render device path")
        out["videoEncoder"] = value
    if "transcriptionBackend" in payload:
        value = payload["transcriptionBackend"]
        if not isinstance(value, str) or value.strip().lower() not in _ALLOWED_BACKENDS:
            raise ValueError("transcriptionBackend must be auto, cpu, or rocm")
        out["transcriptionBackend"] = value.strip().lower()
    if "whisperModel" in payload:
        value = payload["whisperModel"]
        if not isinstance(value, str) or value not in _ALLOWED_MODELS:
            raise ValueError("Unsupported whisperModel")
        out["whisperModel"] = value
    for key in ("allowCpuFallback", "allowTranscriptionFallback", "setupCompleted"):
        if key in payload:
            if not isinstance(payload[key], bool):
                raise ValueError(f"{key} must be a boolean")
            out[key] = payload[key]
    if "storageLocation" in payload:
        value = payload["storageLocation"]
        # GET /api/settings returns the current location (possibly empty for
        # the default).  Clients that round-trip the settings object must not
        # fail validation or trigger a filesystem probe for the default.
        if value == "":
            out["storageLocation"] = ""
        else:
            out["storageLocation"] = validate_storage_location(value)
    return out


def _same_location(a: str, b: str) -> bool:
    try:
        return (
            bool(a)
            and bool(b)
            and Path(str(a)).expanduser().resolve()
            == Path(str(b)).expanduser().resolve()
        )
    except OSError:
        return False


def save_user_settings(settings: Settings, payload: dict[str, Any]) -> dict[str, Any]:
    # Reject conflicting storage-location changes before validation creates
    # the new directory or touches the filesystem.
    if isinstance(payload, dict) and "storageLocation" in payload:
        from . import gpu_setup

        if gpu_setup.is_gpu_setup_active(settings):
            current_location = load_user_settings(settings).get("storageLocation") or ""
            requested = payload.get("storageLocation")
            if not isinstance(requested, str) or not _same_location(
                current_location, requested
            ):
                raise ValueError(
                    "Cannot change the storage location while AMD GPU setup is running. "
                    "Wait for setup to finish or cancel it, then try again."
                )
    update = validate_update(payload)
    with _LOCK:
        current = load_user_settings(settings)
        current.update(update)
        path = _path(settings)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(current, indent=2), encoding="utf-8")
        tmp.replace(path)
    apply_user_settings(settings)
    return current
