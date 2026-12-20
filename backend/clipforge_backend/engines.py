"""Engine detection and Whisper model installation."""

from __future__ import annotations

import shutil
import subprocess
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, TypedDict

from .config import Settings
from .trusted_checksums import WHISPER_MODELS, YUNET_MODEL


class EngineInfoDict(TypedDict, total=False):
    id: str
    status: str
    version: str
    path: str
    modelPath: str
    model: str
    progress: float
    phase: str
    downloadedBytes: int
    totalBytes: int
    error: str


# Rough download sizes (bytes) used only to estimate progress while files land.
_MODEL_APPROX_BYTES = {
    "tiny": 75_000_000,
    "tiny.en": 75_000_000,
    "base": 145_000_000,
    "base.en": 145_000_000,
    "small": 484_000_000,
    "small.en": 484_000_000,
    "medium": 1_530_000_000,
    "medium.en": 1_530_000_000,
    "large-v1": 3_100_000_000,
    "large-v2": 3_100_000_000,
    "large-v3": 3_100_000_000,
    "large": 3_100_000_000,
}


@dataclass
class _InstallState:
    cancel_event: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None
    progress: float = 0.0
    phase: str = "downloading"
    downloaded_bytes: int = 0
    total_bytes: int = 0
    error: str | None = None
    partial_dir: Path | None = None
    cancelled: bool = False


_lock = threading.Lock()
_states: dict[tuple[str, str], _InstallState] = {}


def _model_dir_name(model: str) -> str:
    return f"models--Systran--faster-whisper-{model}"


def _model_path(settings: Settings) -> Path:
    return settings.model_cache_dir / _model_dir_name(settings.whisper_model)


def _state_key(settings: Settings) -> tuple[str, str]:
    return (str(settings.model_cache_dir.resolve()), settings.whisper_model)


def _model_from_repo_dir(path: Path) -> str | None:
    prefix = "models--Systran--faster-whisper-"
    if path.name.startswith(prefix):
        return path.name[len(prefix):]
    return None


def _verify_file(path: Path, expected_size: int, expected_sha256: str) -> bool:
    try:
        if not path.is_file():
            return False
        if expected_size > 0 and path.stat().st_size != expected_size:
            return False
        if len(expected_sha256) != 64:
            return False
        return _sha256_file(path).lower() == expected_sha256.lower()
    except OSError:
        return False


def _valid_model_snapshot(directory: Path, model: str | None = None) -> bool:
    if model is None:
        model = _model_from_repo_dir(directory.parent.parent)
    spec = WHISPER_MODELS.get(model) if model else None
    if not isinstance(spec, dict):
        return False
    files = spec.get("files")
    if not isinstance(files, dict) or not files:
        return False
    try:
        for rel, meta in files.items():
            if not isinstance(meta, dict):
                return False
            expected_size = int(meta.get("size") or 0)
            expected_sha = str(meta.get("sha256") or "")
            if not _verify_file(directory / str(rel), expected_size, expected_sha):
                return False
        return True
    except OSError:
        return False


def _verified_snapshot_path(path: Path, model: str | None = None) -> Path | None:
    if not path.is_dir():
        return None
    if model is None:
        model = _model_from_repo_dir(path)
    spec = WHISPER_MODELS.get(model) if model else None
    if not isinstance(spec, dict):
        return None
    rev = str(spec.get("revision") or "")
    if not rev:
        return None
    try:
        snapshots = path / "snapshots"
        if snapshots.is_dir():
            ref = path / "refs" / "main"
            if ref.is_file():
                ref_rev = ref.read_text(encoding="utf-8").strip()
                if ref_rev and ref_rev != rev:
                    return None
            candidate = snapshots / rev
            if candidate.is_dir() and _valid_model_snapshot(candidate, model):
                return candidate
            return None
        if _valid_model_snapshot(path, model):
            return path
        return None
    except OSError:
        return None


def _has_model_files(path: Path, model: str | None = None) -> bool:
    """Validate a cached Whisper model against pinned hashes and revision."""
    return _verified_snapshot_path(path, model) is not None


def verified_model_snapshot(
    settings: Settings, model: str | None = None
) -> Path | None:
    """Return the verified local snapshot directory for ``model``, if any."""
    selected = model or settings.whisper_model
    path = settings.model_cache_dir / _model_dir_name(selected)
    return _verified_snapshot_path(path, selected)


def _resolve_binary(binary: str) -> str | None:
    candidate = Path(binary).expanduser()
    if candidate.is_file():
        return str(candidate)
    return shutil.which(binary)


def detect_ffmpeg(settings: Settings) -> EngineInfoDict:
    resolved = _resolve_binary(settings.ffmpeg_bin)
    if not resolved:
        return {
            "id": "ffmpeg",
            "status": "missing",
            "error": f"FFmpeg binary not found: {settings.ffmpeg_bin}",
        }
    try:
        proc = subprocess.run(
            [resolved, "-version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except Exception as exc:  # pragma: no cover - defensive
        return {
            "id": "ffmpeg",
            "status": "error",
            "path": resolved,
            "error": str(exc),
        }
    output = (proc.stdout or proc.stderr or "").strip()
    first_line = output.splitlines()[0].strip() if output else ""
    if proc.returncode != 0 and not first_line:
        return {
            "id": "ffmpeg",
            "status": "error",
            "path": resolved,
            "error": f"ffmpeg -version exited with {proc.returncode}",
        }
    info: EngineInfoDict = {
        "id": "ffmpeg",
        "status": "installed",
        "path": resolved,
    }
    if first_line:
        info["version"] = first_line
    return info


def whisper_status(settings: Settings) -> EngineInfoDict:
    model_path = _model_path(settings)
    key = _state_key(settings)
    with _lock:
        state = _states.get(key)
        if state is not None and state.thread is not None and state.thread.is_alive():
            if not state.cancelled:
                info: EngineInfoDict = {
                    "id": "whisper",
                    "status": "downloading",
                    "modelPath": str(model_path),
                    "model": settings.whisper_model,
                    "progress": round(state.progress, 1),
                    "phase": state.phase,
                    "downloadedBytes": state.downloaded_bytes,
                    "totalBytes": state.total_bytes,
                }
                return info
            state = None
        error = state.error if state is not None else None

    if _has_model_files(model_path, settings.whisper_model):
        return {
            "id": "whisper",
            "status": "installed",
            "modelPath": str(model_path),
            "model": settings.whisper_model,
        }
    if error:
        return {
            "id": "whisper",
            "status": "error",
            "modelPath": str(model_path),
            "model": settings.whisper_model,
            "error": error,
        }
    return {
        "id": "whisper",
        "status": "missing",
        "modelPath": str(model_path),
        "model": settings.whisper_model,
    }


def _dir_size(path: Path) -> int:
    total = 0
    try:
        for p in path.rglob("*"):
            if p.is_file():
                try:
                    total += p.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


def _merge_shared_blobs(partial_root: Path, cache_root: Path) -> None:
    """Move HF 2.x shared blobs from a partial cache root into the real cache."""
    src_blobs = partial_root / "blobs"
    if not src_blobs.is_dir():
        return
    dst_blobs = cache_root / "blobs"
    for src in sorted(src_blobs.rglob("*")):
        rel = src.relative_to(src_blobs)
        dst = dst_blobs / rel
        if src.is_dir() and not src.is_symlink():
            dst.mkdir(parents=True, exist_ok=True)
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists() or dst.is_symlink():
            try:
                if (
                    dst.is_file()
                    and not dst.is_symlink()
                    and src.is_file()
                    and dst.stat().st_size == src.stat().st_size
                ):
                    continue
            except OSError:
                pass
            raise RuntimeError(
                f"Refusing to overwrite existing model cache file: {dst}"
            )
        shutil.move(str(src), str(dst))


def _activate_model_dir(staged: Path, final: Path) -> None:
    """Activate a verified model tree without deleting an existing one.

    Any existing tree is moved to a unique sibling backup and kept. If the
    activation fails, the backup is restored.
    """
    backup: Path | None = None
    if final.exists() or final.is_symlink():
        backup = final.parent / f".backup-{final.name}-{uuid.uuid4().hex[:12]}"
        final.rename(backup)
    try:
        staged.rename(final)
    except Exception:
        if backup is not None and not final.exists() and not final.is_symlink():
            try:
                backup.rename(final)
            except Exception:
                pass
        raise


def _install_worker(
    settings: Settings,
    key: tuple[str, str],
    state: _InstallState,
    partial: Path,
    final: Path,
) -> None:
    model = key[1]
    expected = _MODEL_APPROX_BYTES.get(model, 145_000_000)
    done = threading.Event()

    def monitor() -> None:
        while not done.wait(0.2):
            if state.cancel_event.is_set():
                return
            size = _dir_size(partial)
            pct = min(99.0, (size / expected) * 100.0)
            with _lock:
                state.downloaded_bytes = max(state.downloaded_bytes, size)
                if state.total_bytes == 0:
                    state.total_bytes = expected
                if state.progress < pct:
                    state.progress = pct

    monitor_thread = threading.Thread(target=monitor, daemon=True)
    monitor_thread.start()
    try:
        _download_whisper_model(
            model,
            partial,
            state.cancel_event,
            lambda pct: _set_progress(state, pct),
        )
        if state.cancel_event.is_set():
            shutil.rmtree(partial, ignore_errors=True)
            return
        inner = partial / final.name
        if inner.is_dir():
            if not _has_model_files(inner, model):
                raise RuntimeError(
                    f"Downloaded Whisper model '{model}' failed "
                    "integrity verification against trusted checksums."
                )
            if _has_model_files(final, model):
                shutil.rmtree(partial, ignore_errors=True)
                with _lock:
                    state.progress = 100.0
                    state.error = None
                return
            _merge_shared_blobs(partial, final.parent)
            _activate_model_dir(inner, final)
            shutil.rmtree(partial, ignore_errors=True)
        else:
            if not _has_model_files(partial, model):
                raise RuntimeError(
                    f"Downloaded Whisper model '{model}' failed "
                    "integrity verification against trusted checksums."
                )
            if _has_model_files(final, model):
                shutil.rmtree(partial, ignore_errors=True)
                with _lock:
                    state.progress = 100.0
                    state.error = None
                return
            _activate_model_dir(partial, final)
        with _lock:
            state.progress = 100.0
            state.error = None
    except Exception as exc:
        if state.cancel_event.is_set():
            shutil.rmtree(partial, ignore_errors=True)
            return
        with _lock:
            state.error = str(exc)
        shutil.rmtree(partial, ignore_errors=True)
    finally:
        done.set()
        monitor_thread.join(timeout=1.0)
        with _lock:
            if _states.get(key) is state:
                if state.cancelled:
                    _states.pop(key, None)
                else:
                    state.thread = None


def _set_progress(state: _InstallState, pct: float) -> None:
    with _lock:
        if pct >= 100.0:
            state.phase = "installing"
        state.progress = max(state.progress, min(100.0, pct))


def start_whisper_install(settings: Settings) -> None:
    settings.ensure_dirs()
    key = _state_key(settings)
    final = _model_path(settings)
    with _lock:
        existing = _states.get(key)
        if (
            existing is not None
            and not existing.cancelled
            and existing.thread is not None
            and existing.thread.is_alive()
        ):
            return
        if _has_model_files(final, settings.whisper_model):
            return
        attempt = uuid.uuid4().hex[:12]
        partial = settings.model_cache_dir / (
            f".partial-{_model_dir_name(settings.whisper_model)}-{attempt}"
        )
        state = _InstallState(partial_dir=partial)
        _states[key] = state
        thread = threading.Thread(
            target=_install_worker,
            args=(settings, key, state, partial, final),
            name="whisper-model-install",
            daemon=True,
        )
        state.thread = thread
        thread.start()


def cancel_whisper_install(settings: Settings) -> None:
    key = _state_key(settings)
    with _lock:
        state = _states.get(key)
        if state is None:
            return
        state.cancelled = True
        state.cancel_event.set()
        partial = state.partial_dir
        thread = state.thread
    if thread is not None and thread is not threading.current_thread():
        thread.join(timeout=1.0)
    if partial is not None:
        shutil.rmtree(partial, ignore_errors=True)
    with _lock:
        current = _states.get(key)
        if current is state and (thread is None or not thread.is_alive()):
            _states.pop(key, None)


# ---------------------------------------------------------------------------
# Phase 4/5: managed FFmpeg installation and genuine streaming Whisper download
# ---------------------------------------------------------------------------

import hashlib
import json
import os
import re
import tarfile
import urllib.request
from typing import Any

# Pinned, trusted upstream build.  The SHA-256 is verified before extraction;
# if upstream replaces the asset the install fails closed instead of running
# an unverified binary.
FFMPEG_RELEASE: dict[str, Any] = {
    "version": "n9.1-54-gc04ebf51dc",
    "url": (
        "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/"
        "autobuild-2026-12-17-12-44/"
        "ffmpeg-n9.1-54-gc04ebf51dc-linux64-gpl-9.1.tar.xz"
    ),
    "sha256": "a1ca783619386ba677bc751b77d3835588e7f8a501004ca20d3fb241f8c9d3e6",
    "size": 64495584,
}


@dataclass
class _DownloadState:
    cancel_event: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None
    progress: float = 0.0
    phase: str = "downloading"
    downloaded_bytes: int = 0
    total_bytes: int = 0
    error: str | None = None
    partial_dir: Path | None = None
    cancelled: bool = False


_ffmpeg_states: dict[str, _DownloadState] = {}


def _ffmpeg_root(settings: Settings) -> Path:
    return settings.data_dir / "engines" / "ffmpeg"


def _ffmpeg_install_dir(settings: Settings, version: str | None = None) -> Path:
    return _ffmpeg_root(settings) / (version or FFMPEG_RELEASE["version"])


def _managed_ffmpeg_paths(settings: Settings) -> tuple[Path, Path] | None:
    root = _ffmpeg_root(settings)
    if not root.is_dir():
        return None
    candidates = sorted(
        (p for p in root.iterdir() if p.is_dir() and not p.is_symlink()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for directory in candidates:
        ffmpeg = directory / "ffmpeg"
        ffprobe = directory / "ffprobe"
        if ffmpeg.is_file() and os.access(ffmpeg, os.X_OK):
            return ffmpeg, ffprobe
    return None


def apply_managed_ffmpeg(settings: Settings) -> bool:
    """Point runtime settings at a verified managed FFmpeg install, if present."""
    managed = _managed_ffmpeg_paths(settings)
    if managed is None:
        return False
    ffmpeg, ffprobe = managed
    ok, _problem = _validate_ffmpeg_pair(ffmpeg, ffprobe)
    if not ok:
        return False
    settings.ffmpeg_bin = str(ffmpeg)
    settings.ffprobe_bin = str(ffprobe)
    return True


def _validate_ffmpeg_pair(ffmpeg: Path, ffprobe: Path) -> tuple[bool, str | None]:
    try:
        ff = subprocess.run(
            [str(ffmpeg), "-hide_banner", "-version"],
            capture_output=True, text=True, timeout=10, check=False,
        )
        if ff.returncode != 0:
            return False, (ff.stderr or ff.stdout or "ffmpeg -version failed").strip()
        fp = subprocess.run(
            [str(ffprobe), "-hide_banner", "-version"],
            capture_output=True, text=True, timeout=10, check=False,
        )
        if fp.returncode != 0:
            return False, (fp.stderr or fp.stdout or "ffprobe -version failed").strip()
        enc = subprocess.run(
            [str(ffmpeg), "-hide_banner", "-encoders"],
            capture_output=True, text=True, timeout=15, check=False,
        )
        if enc.returncode != 0:
            return False, "ffmpeg -encoders failed"
        text = enc.stdout or ""
        if "libx264" not in text and "h264_vaapi" not in text:
            return False, "FFmpeg build has neither libx264 nor h264_vaapi"
    except Exception as exc:
        return False, str(exc)
    return True, None


def _safe_extract_tar(archive: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest.resolve()
    with tarfile.open(archive, "r:*") as tar:
        for member in tar.getmembers():
            name = member.name
            if name.startswith("/") or ".." in Path(name).parts:
                raise ValueError(f"Unsafe archive member: {name}")
            target = (dest / name).resolve()
            try:
                target.relative_to(dest_resolved)
            except ValueError as exc:
                raise ValueError(f"Archive member escapes destination: {name}") from exc
            if member.issym() or member.islnk():
                link_target = (target.parent / member.linkname).resolve()
                try:
                    link_target.relative_to(dest_resolved)
                except ValueError as exc:
                    raise ValueError(f"Unsafe archive link: {name}") from exc
            if member.isdev() or member.isfifo():
                raise ValueError(f"Unsafe archive member type: {name}")
        tar.extractall(dest, filter="data")


def _download_to_file(
    url: str,
    dest: Path,
    cancel_event: threading.Event,
    on_bytes: Callable[[int, int], None],
    *,
    expected_size: int = 0,
) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "QuickCuts/0.1"})
    with urllib.request.urlopen(request, timeout=30) as response:
        total = int(response.headers.get("Content-Length") or expected_size or 0)
        done = 0
        with dest.open("wb") as out:
            while True:
                if cancel_event.is_set():
                    raise _DownloadCancelled()
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                on_bytes(done, total)


class _DownloadCancelled(Exception):
    pass


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ffmpeg_status(settings: Settings) -> EngineInfoDict:
    key = str(settings.data_dir.resolve())
    with _lock:
        state = _ffmpeg_states.get(key)
        if state is not None and state.thread is not None and state.thread.is_alive():
            return {
                "id": "ffmpeg",
                "status": "installing",
                "phase": state.phase,
                "progress": round(state.progress, 1),
                "downloadedBytes": state.downloaded_bytes,
                "totalBytes": state.total_bytes,
                "path": str(_ffmpeg_install_dir(settings)),
            }
        error = state.error if state is not None else None
    managed = _managed_ffmpeg_paths(settings)
    if managed is not None:
        ffmpeg, ffprobe = managed
        ok, problem = _validate_ffmpeg_pair(ffmpeg, ffprobe)
        if ok:
            return {
                "id": "ffmpeg",
                "status": "installed",
                "path": str(ffmpeg),
                "ffprobePath": str(ffprobe),
                "managed": True,
                "version": FFMPEG_RELEASE["version"],
                "progress": 100.0,
            }
        error = error or problem
    if error:
        return {"id": "ffmpeg", "status": "error", "error": error}
    return {"id": "ffmpeg", "status": "missing"}


def _ffmpeg_install_worker(
    settings: Settings, key: str, state: _DownloadState, staging: Path
) -> None:
    archive = staging / "ffmpeg.tar.xz"
    try:
        def on_bytes(done: int, total: int) -> None:
            with _lock:
                state.downloaded_bytes = done
                state.total_bytes = total
                if total > 0:
                    state.progress = min(90.0, (done / total) * 90.0)

        _download_to_file(
            FFMPEG_RELEASE["url"], archive, state.cancel_event, on_bytes,
            expected_size=int(FFMPEG_RELEASE.get("size") or 0),
        )
        if state.cancel_event.is_set():
            raise _DownloadCancelled()
        with _lock:
            state.phase = "verifying"
            state.progress = 92.0
        actual = _sha256_file(archive)
        if actual.lower() != str(FFMPEG_RELEASE["sha256"]).lower():
            raise RuntimeError(
                "FFmpeg download failed SHA-256 verification "
                f"(expected {FFMPEG_RELEASE['sha256']}, got {actual})"
            )
        with _lock:
            state.phase = "extracting"
            state.progress = 95.0
        extracted = staging / "extracted"
        _safe_extract_tar(archive, extracted)
        ffmpeg_src = next(extracted.rglob("ffmpeg"), None)
        ffprobe_src = next(extracted.rglob("ffprobe"), None)
        if ffmpeg_src is None or ffprobe_src is None or not ffmpeg_src.is_file() or not ffprobe_src.is_file():
            raise RuntimeError("Downloaded archive did not contain ffmpeg and ffprobe")
        final_dir = _ffmpeg_install_dir(settings)
        final_dir.parent.mkdir(parents=True, exist_ok=True)
        staged_dir = staging / "active"
        staged_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ffmpeg_src, staged_dir / "ffmpeg")
        shutil.copy2(ffprobe_src, staged_dir / "ffprobe")
        for binary in ("ffmpeg", "ffprobe"):
            path = staged_dir / binary
            path.chmod(path.stat().st_mode | 0o111)
        ok, problem = _validate_ffmpeg_pair(staged_dir / "ffmpeg", staged_dir / "ffprobe")
        if not ok:
            raise RuntimeError(f"Installed FFmpeg failed validation: {problem}")
        with _lock:
            state.phase = "activating"
            state.progress = 98.0
        if final_dir.exists():
            shutil.rmtree(final_dir, ignore_errors=True)
        staged_dir.rename(final_dir)
        settings.ffmpeg_bin = str(final_dir / "ffmpeg")
        settings.ffprobe_bin = str(final_dir / "ffprobe")
        with _lock:
            state.phase = "done"
            state.progress = 100.0
            state.error = None
    except _DownloadCancelled:
        pass
    except Exception as exc:
        if not state.cancel_event.is_set():
            with _lock:
                state.error = str(exc)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        with _lock:
            if _ffmpeg_states.get(key) is state:
                state.thread = None


def start_ffmpeg_install(settings: Settings) -> None:
    settings.ensure_dirs()
    key = str(settings.data_dir.resolve())
    with _lock:
        existing = _ffmpeg_states.get(key)
        if (
            existing is not None
            and not existing.cancelled
            and existing.thread is not None
            and existing.thread.is_alive()
        ):
            return
        staging = _ffmpeg_root(settings) / f".staging-{uuid.uuid4().hex[:12]}"
        state = _DownloadState(partial_dir=staging)
        _ffmpeg_states[key] = state
        thread = threading.Thread(
            target=_ffmpeg_install_worker,
            args=(settings, key, state, staging),
            name="ffmpeg-install",
            daemon=True,
        )
        state.thread = thread
        thread.start()


def cancel_ffmpeg_install(settings: Settings) -> None:
    key = str(settings.data_dir.resolve())
    with _lock:
        state = _ffmpeg_states.get(key)
        if state is None:
            return
        state.cancelled = True
        state.cancel_event.set()
        staging = state.partial_dir
        thread = state.thread
    if thread is not None and thread is not threading.current_thread():
        thread.join(timeout=2.0)
    if staging is not None:
        shutil.rmtree(staging, ignore_errors=True)
    with _lock:
        current = _ffmpeg_states.get(key)
        if current is state and (thread is None or not thread.is_alive()):
            _ffmpeg_states.pop(key, None)


# --- Whisper streaming downloader -----------------------------------------

_HF_API = "https://huggingface.co/api/models/Systran/faster-whisper-{model}"
_HF_RESOLVE = "https://huggingface.co/{repo}/resolve/{rev}/{path}"


def _fetch_model_manifest(model: str) -> tuple[str, list[dict[str, Any]]]:
    """Return the pinned upstream revision and verified file list for ``model``."""
    spec = WHISPER_MODELS.get(model)
    if not isinstance(spec, dict):
        supported = ", ".join(sorted(WHISPER_MODELS))
        raise RuntimeError(
            f"Unsupported Whisper model '{model}'. Supported models: {supported}."
        )
    rev = str(spec.get("revision") or "")
    files_meta = spec.get("files")
    if not rev or not isinstance(files_meta, dict) or not files_meta:
        raise RuntimeError(
            f"Trusted metadata for Whisper model '{model}' is incomplete. "
            "Reinstall QuickCuts to restore verified model metadata."
        )
    files: list[dict[str, Any]] = []
    for rel in sorted(files_meta):
        meta = files_meta[rel]
        if not isinstance(meta, dict):
            raise RuntimeError(
                f"Trusted metadata for Whisper model '{model}' file '{rel}' is invalid."
            )
        sha = str(meta.get("sha256") or "").lower()
        size = int(meta.get("size") or 0)
        if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
            raise RuntimeError(
                f"Trusted metadata for Whisper model '{model}' file '{rel}' "
                "is missing a valid SHA-256 digest."
            )
        files.append({"path": str(rel), "size": size, "sha256": sha})
    return rev, files


def _download_whisper_model(
    model: str,
    dest: Path,
    cancel_event: threading.Event,
    on_progress: Callable[[float], None],
) -> None:
    """Stream a pinned faster-whisper model and verify every file before use.

    Kept as a module-level function so tests can monkeypatch it.
    """
    repo_name = _model_dir_name(model)
    rev, files = _fetch_model_manifest(model)
    if not rev or not files:
        raise RuntimeError(
            f"Trusted metadata for Whisper model '{model}' is incomplete. "
            "Reinstall QuickCuts to restore verified model metadata."
        )
    spec = WHISPER_MODELS.get(model)
    repo = (
        str(spec.get("repo"))
        if isinstance(spec, dict) and spec.get("repo")
        else f"Systran/faster-whisper-{model}"
    )
    repo_dir = dest / repo_name
    snapshot = repo_dir / "snapshots" / rev
    snapshot.mkdir(parents=True, exist_ok=True)
    total_known = sum(int(f.get("size") or 0) for f in files)
    downloaded = 0
    for entry in files:
        if cancel_event.is_set():
            raise _DownloadCancelled()
        rel = str(entry["path"])
        if rel.startswith("/") or ".." in Path(rel).parts:
            raise RuntimeError(f"Unsafe model file path: {rel}")
        expected_size = int(entry.get("size") or 0)
        expected_sha = str(entry.get("sha256") or "").lower()
        if len(expected_sha) != 64:
            raise RuntimeError(
                f"Trusted metadata for Whisper model '{model}' file '{rel}' "
                "is missing a valid SHA-256 digest."
            )
        target = snapshot / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if _verify_file(target, expected_size, expected_sha):
            downloaded += target.stat().st_size
            continue
        url = _HF_RESOLVE.format(repo=repo, rev=rev, path=rel)
        base = downloaded

        def on_bytes(done: int, total: int, *, _base: int = base) -> None:
            if total_known > 0:
                pct = min(99.0, ((_base + done) / total_known) * 100.0)
            elif total > 0:
                pct = min(99.0, (done / total) * 100.0)
            else:
                pct = 0.0
            on_progress(pct)

        tmp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.part")
        try:
            _download_to_file(
                url, tmp, cancel_event, on_bytes,
                expected_size=expected_size,
            )
            if cancel_event.is_set():
                raise _DownloadCancelled()
            if not _verify_file(tmp, expected_size, expected_sha):
                actual_size = tmp.stat().st_size if tmp.is_file() else 0
                actual_sha = _sha256_file(tmp) if tmp.is_file() else "missing"
                raise RuntimeError(
                    f"Downloaded Whisper file '{rel}' for model '{model}' failed "
                    f"integrity verification (expected size {expected_size}, "
                    f"sha256 {expected_sha}; got size {actual_size}, "
                    f"sha256 {actual_sha}). Check your network or mirror and retry."
                )
            os.replace(tmp, target)
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except Exception:
                pass
            raise
        downloaded += target.stat().st_size
    refs = repo_dir / "refs"
    refs.mkdir(parents=True, exist_ok=True)
    ref_path = refs / "main"
    tmp_ref = refs / f".main.{uuid.uuid4().hex}.part"
    try:
        tmp_ref.write_text(rev, encoding="utf-8")
        os.replace(tmp_ref, ref_path)
    except Exception:
        try:
            tmp_ref.unlink(missing_ok=True)
        except Exception:
            pass
        raise
    if not cancel_event.is_set():
        on_progress(100.0)


# ---------------------------------------------------------------------------
# Optional opt-in YuNet face detector model
# ---------------------------------------------------------------------------

YUNET_PROVIDER = "OpenCV Zoo"
YUNET_LICENSE = "MIT"
_yunet_states: dict[str, _DownloadState] = {}


def _yunet_model_path(settings: Settings) -> Path:
    return Path(settings.model_cache_dir) / str(YUNET_MODEL["name"])


def _yunet_key(settings: Settings) -> str:
    return str(Path(settings.model_cache_dir).resolve())


def _yunet_valid(path: Path) -> bool:
    try:
        if not path.is_file() or path.is_symlink():
            return False
        expected_size = int(YUNET_MODEL.get("size") or 0)
        if expected_size and path.stat().st_size != expected_size:
            return False
        return _sha256_file(path).lower() == str(YUNET_MODEL["sha256"]).lower()
    except OSError:
        return False


def yunet_status(settings: Settings) -> EngineInfoDict:
    key = _yunet_key(settings)
    model_path = _yunet_model_path(settings)
    size = int(YUNET_MODEL.get("size") or 0)
    with _lock:
        state = _yunet_states.get(key)
        if state is not None and state.thread is not None and state.thread.is_alive():
            return {
                "id": "yunet",
                "status": "downloading",
                "sizeBytes": size,
                "provider": YUNET_PROVIDER,
                "license": YUNET_LICENSE,
                "progress": round(state.progress, 1),
                "downloadedBytes": state.downloaded_bytes,
                "totalBytes": state.total_bytes or size,
                "error": None,
            }
        cancelled = bool(state is not None and state.cancelled)
        error = state.error if state is not None else None
    if _yunet_valid(model_path):
        return {
            "id": "yunet",
            "status": "installed",
            "sizeBytes": size,
            "provider": YUNET_PROVIDER,
            "license": YUNET_LICENSE,
            "modelPath": str(model_path),
            "progress": 100.0,
            "downloadedBytes": size,
            "totalBytes": size,
            "error": None,
        }
    if error:
        return {
            "id": "yunet",
            "status": "error",
            "sizeBytes": size,
            "provider": YUNET_PROVIDER,
            "license": YUNET_LICENSE,
            "progress": 0.0,
            "downloadedBytes": 0,
            "totalBytes": size,
            "error": error,
        }
    if cancelled:
        return {
            "id": "yunet",
            "status": "cancelled",
            "sizeBytes": size,
            "provider": YUNET_PROVIDER,
            "license": YUNET_LICENSE,
            "progress": 0.0,
            "downloadedBytes": 0,
            "totalBytes": size,
            "error": None,
        }
    return {
        "id": "yunet",
        "status": "missing",
        "sizeBytes": size,
        "provider": YUNET_PROVIDER,
        "license": YUNET_LICENSE,
        "progress": 0.0,
        "downloadedBytes": 0,
        "totalBytes": size,
        "error": None,
    }


def _yunet_install_worker(
    settings: Settings, key: str, state: _DownloadState, model_path: Path
) -> None:
    size = int(YUNET_MODEL.get("size") or 0)
    tmp = model_path.with_name(f".{model_path.name}.{uuid.uuid4().hex}.part")
    try:
        model_path.parent.mkdir(parents=True, exist_ok=True)

        def on_bytes(done: int, total: int) -> None:
            with _lock:
                state.downloaded_bytes = done
                state.total_bytes = total or size
                if state.total_bytes > 0:
                    state.progress = min(99.0, (done / state.total_bytes) * 100.0)

        _download_to_file(
            str(YUNET_MODEL["url"]),
            tmp,
            state.cancel_event,
            on_bytes,
            expected_size=size,
        )
        if state.cancel_event.is_set():
            raise _DownloadCancelled()
        with _lock:
            state.phase = "verifying"
        if not _yunet_valid(tmp):
            actual_size = tmp.stat().st_size if tmp.is_file() else 0
            actual_sha = _sha256_file(tmp) if tmp.is_file() else "missing"
            raise RuntimeError(
                "YuNet model failed SHA-256 verification "
                f"(expected {YUNET_MODEL['sha256']}, got {actual_sha}; "
                f"expected size {size}, got {actual_size})"
            )
        os.replace(tmp, model_path)
        with _lock:
            state.phase = "done"
            state.progress = 100.0
            state.downloaded_bytes = size
            state.total_bytes = size
            state.error = None
    except _DownloadCancelled:
        with _lock:
            state.cancelled = True
    except Exception as exc:
        if not state.cancel_event.is_set():
            with _lock:
                state.error = str(exc)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
        with _lock:
            if _yunet_states.get(key) is state:
                state.thread = None


def start_yunet_install(settings: Settings) -> None:
    settings.ensure_dirs()
    key = _yunet_key(settings)
    model_path = _yunet_model_path(settings)
    with _lock:
        existing = _yunet_states.get(key)
        if (
            existing is not None
            and not existing.cancelled
            and existing.thread is not None
            and existing.thread.is_alive()
        ):
            return
        if _yunet_valid(model_path):
            return
        state = _DownloadState(total_bytes=int(YUNET_MODEL.get("size") or 0))
        _yunet_states[key] = state
        thread = threading.Thread(
            target=_yunet_install_worker,
            args=(settings, key, state, model_path),
            name="yunet-install",
            daemon=True,
        )
        state.thread = thread
        thread.start()


def cancel_yunet_install(settings: Settings) -> None:
    key = _yunet_key(settings)
    with _lock:
        state = _yunet_states.get(key)
        if state is None:
            return
        state.cancelled = True
        state.cancel_event.set()
        thread = state.thread
    if thread is not None and thread is not threading.current_thread():
        thread.join(timeout=2.0)
