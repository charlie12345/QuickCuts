"""Runtime configuration for the QuickCuts backend."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent


def _env_path(name: str, default: Path) -> Path:
    raw = os.environ.get(name)
    return Path(raw).expanduser() if raw else default


def _env_str(name: str, default: str) -> str:
    return os.environ.get(name) or default


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_list(name: str, default: list[str]) -> list[str]:
    raw = os.environ.get(name)
    if not raw:
        return list(default)
    return [item.strip() for item in raw.split(",") if item.strip()]


def _default_data_dir() -> Path:
    return _env_path(
        "QUICKCUTS_DATA_DIR",
        Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share")))
        / "quickcuts",
    )


def _is_packaged() -> bool:
    if _env_bool("QUICKCUTS_PACKAGED", False):
        return True
    return (BACKEND_DIR.parent / "runtime" / "bin" / "python3.12").is_file()


def _default_work_dir() -> Path:
    raw = os.environ.get("CLIPFORGE_WORK_DIR")
    if raw:
        return Path(raw).expanduser()
    legacy = BACKEND_DIR / "work"
    # Preserve existing development-checkout projects, but never store new
    # projects inside an installed production bundle.
    if not _is_packaged() and legacy.is_dir():
        return legacy
    return _default_data_dir() / "projects"


def _default_model_cache_dir() -> Path:
    raw = os.environ.get("CLIPFORGE_MODEL_CACHE")
    if raw:
        return Path(raw).expanduser()
    legacy = BACKEND_DIR / "models"
    if not _is_packaged() and legacy.is_dir():
        return legacy
    return _default_data_dir() / "models"


def _default_rocm_python() -> str:
    raw = os.environ.get("QUICKCUTS_ROCM_PYTHON")
    if raw:
        return raw
    return str(_default_data_dir() / "runtimes" / "rocm-whisper" / "bin" / "python3.12")


def _default_rocm_cache_dir() -> Path:
    raw = os.environ.get("QUICKCUTS_WHISPER_ROCM_CACHE")
    if raw:
        return Path(raw).expanduser()
    return _default_data_dir() / "models" / "whisper-rocm"


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass
class Settings:
    data_dir: Path = field(default_factory=_default_data_dir)
    storage_root: Path | None = None
    static_dir: Path = field(
        default_factory=lambda: _env_path(
            "QUICKCUTS_STATIC_DIR", BACKEND_DIR.parent / "dist"
        )
    )
    work_dir: Path = field(default_factory=_default_work_dir)
    model_cache_dir: Path = field(default_factory=_default_model_cache_dir)
    whisper_model: str = field(
        default_factory=lambda: _env_str("CLIPFORGE_WHISPER_MODEL", "base.en")
    )
    ffmpeg_bin: str = field(
        default_factory=lambda: _env_str("CLIPFORGE_FFMPEG", "ffmpeg")
    )
    ffprobe_bin: str = field(
        default_factory=lambda: _env_str("CLIPFORGE_FFPROBE", "ffprobe")
    )
    transcription_backend: str = field(
        default_factory=lambda: _env_str("QUICKCUTS_TRANSCRIPTION_BACKEND", "auto")
    )
    allow_transcription_fallback: bool = field(
        default_factory=lambda: _env_bool("QUICKCUTS_ALLOW_TRANSCRIPTION_FALLBACK", True)
    )
    rocm_python: str = field(default_factory=_default_rocm_python)
    rocm_device: str = field(
        default_factory=lambda: _env_str("QUICKCUTS_ROCM_DEVICE", "0")
    )
    rocm_idle_unload_sec: int = field(
        default_factory=lambda: _env_int("QUICKCUTS_ROCM_IDLE_UNLOAD_SEC", 300)
    )
    whisper_rocm_cache_dir: Path = field(default_factory=_default_rocm_cache_dir)
    video_encoder: str = field(
        default_factory=lambda: _env_str("QUICKCUTS_VIDEO_ENCODER", "auto")
    )
    allow_cpu_fallback: bool = field(
        default_factory=lambda: _env_bool("QUICKCUTS_ALLOW_CPU_FALLBACK", True)
    )
    remote_access: bool = field(
        default_factory=lambda: _env_bool("QUICKCUTS_REMOTE_ACCESS", False)
    )
    auth_token: str = field(
        default_factory=lambda: _env_str("QUICKCUTS_AUTH_TOKEN", "")
    )
    allowed_origins: list[str] = field(
        default_factory=lambda: _env_list(
            "QUICKCUTS_ALLOWED_ORIGINS",
            ["http://localhost:5173", "http://127.0.0.1:5173"],
        )
    )
    storage_error: str | None = field(default=None, init=False)
    _initial_storage_root: Path | None = field(default=None, init=False, repr=False)
    _initial_model_cache_dir: Path = field(default=None, init=False, repr=False)  # type: ignore[assignment]
    _initial_whisper_rocm_cache_dir: Path = field(default=None, init=False, repr=False)  # type: ignore[assignment]
    _initial_rocm_python: str = field(default="", init=False, repr=False)

    def __post_init__(self) -> None:
        # Capture the environment/constructor defaults before any persisted
        # storage-location override is applied, so resetting to the default
        # restores the exact initial paths (including env overrides).
        self._initial_storage_root = self.storage_root
        self._initial_model_cache_dir = self.model_cache_dir
        self._initial_whisper_rocm_cache_dir = self.whisper_rocm_cache_dir
        self._initial_rocm_python = self.rocm_python

    def ensure_dirs(self) -> None:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.model_cache_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
