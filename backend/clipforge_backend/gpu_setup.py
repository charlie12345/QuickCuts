"""Automatic AMD GPU (ROCm) Whisper runtime and model setup.

The installer creates an isolated, relocatable Python runtime under a
QuickCuts-managed storage root, installs a hash-pinned ROCm PyTorch + OpenAI
Whisper environment there, streams the selected Whisper model with SHA-256
verification, and finally runs a real GPU inference check before reporting
Ready.  Externally configured runtimes are treated as strictly read-only:
verification records live under QuickCuts data, never inside the external
environment.  CPU transcription remains available if setup is skipped.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import hardware, runtime_resolver
from .config import Settings

# Pinned upstream packages.  ROCm PyTorch wheels are large; sizes below are
# measured from the published wheels and are shown to the user before install.
ROCM_TORCH_VERSION = "2.10.0+rocm7.0"
ROCM_TRITON_VERSION = "3.6.0"
ROCM_INDEX_URL = "https://download.pytorch.org/whl/rocm7.0"
PYPI_INDEX_URL = "https://pypi.org/simple"
WHISPER_VERSION = "20250625"

ROCM_RUNTIME_DOWNLOAD_BYTES = 5_200_000_000
ROCM_RUNTIME_DISK_BYTES = 16_000_000_000
HEADROOM_BYTES = 512_000_000

RUNTIME_MANIFEST = Path(__file__).with_name("gpu_runtime_manifest.txt")
MANAGED_ROOT_MARKER = ".quickcuts-managed-root.json"
MANAGED_ROOT_SCHEMA = 1
VERIFICATION_FILE = "gpu-verification.json"
BACKEND_NAME = "whisper-rocm"

# OpenAI Whisper checkpoints: URL embeds the expected SHA-256 of the file.
WHISPER_MODELS: dict[str, dict[str, Any]] = {
    "tiny": {
        "url": "https://openaipublic.azureedge.net/main/whisper/models/65147644a518d12f04e32d6f3b26facc3f8dd46e5390956a9424a650c0ce22b9/tiny.pt",
        "size": 75_572_083,
    },
    "tiny.en": {
        "url": "https://openaipublic.azureedge.net/main/whisper/models/d3dd57d32accea0b295c96e26691aa14d8822fac7d9d27d5dc00b4ca2826dd03/tiny.en.pt",
        "size": 75_571_315,
    },
    "base": {
        "url": "https://openaipublic.azureedge.net/main/whisper/models/ed3a0b6b1c0edf879ad9b11b1af5a0e6ab5db9205f891f668f8b0e6c6326e34e/base.pt",
        "size": 145_262_807,
    },
    "base.en": {
        "url": "https://openaipublic.azureedge.net/main/whisper/models/25a8566e1d0c1e2231d1c762132cd20e0f96a85d16145c3a00adf5d1ac670ead/base.en.pt",
        "size": 145_261_783,
    },
    "small": {
        "url": "https://openaipublic.azureedge.net/main/whisper/models/9ecf779972d90ba49c06d968637d720dd632c55bbf19d441fb42bf17a411e794/small.pt",
        "size": 483_617_219,
    },
    "small.en": {
        "url": "https://openaipublic.azureedge.net/main/whisper/models/f953ad0fd29cacd07d5a9eda5624af0f6bcf2258be67c92b79389873d91e0872/small.en.pt",
        "size": 483_615_683,
    },
    "medium": {
        "url": "https://openaipublic.azureedge.net/main/whisper/models/345ae4da62f9b3d59415adc60127b97c714f32e89e936602e85993674d08dcb1/medium.pt",
        "size": 1_528_008_539,
    },
    "medium.en": {
        "url": "https://openaipublic.azureedge.net/main/whisper/models/d7440d1dc186f76616474e0ff0b3b6b879abc9d1a4926b7adfa41db2d497ab4f/medium.en.pt",
        "size": 1_528_006_491,
    },
}

_HELPER = Path(__file__).with_name("transcription") / "_whisper_rocm_worker.py"


@dataclass(frozen=True)
class _InstallSnapshot:
    """Immutable paths and selections captured when an attempt starts.

    Rollback and cleanup must only ever operate on these captured paths, never
    on values recalculated from mutable application settings.
    """

    attempt_id: str
    data_dir: Path
    managed_root: Path
    managed_root_marker_path: Path
    final_runtime_dir: Path
    managed_runtime_python: Path
    staging_dir: Path
    backup_dir: Path
    model_cache_dir: Path
    model_path: Path
    marker_path: Path
    selected_gpu: str
    selected_model: str
    configured_runtime_python: Path
    configured_runtime_kind: str
    managed_runtime_kind: str


@dataclass
class _GpuSetupState:
    cancel_event: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None
    active: bool = False
    progress: float = 0.0
    phase: str = "preparing"
    progress_kind: str = "indeterminate"
    progress_note: str = ""
    downloaded_bytes: int = 0
    total_bytes: int = 0
    total_is_estimate: bool = False
    error: str | None = None
    cancelled: bool = False
    staging_dir: Path | None = None
    staging_model_dir: Path | None = None
    partial_file: Path | None = None
    backup_dir: Path | None = None
    backup_model: Path | None = None
    activated_runtime: bool = False
    proc: subprocess.Popen[bytes] | None = None
    model: str = ""
    attempt_id: str = ""
    key: str = ""
    runtime_python: str = ""
    runtime_kind: str = "managed"
    snapshot: _InstallSnapshot | None = None


_lock = threading.Lock()
_states: dict[str, _GpuSetupState] = {}
_probe_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_digest_cache: dict[tuple[str, int, int], str] = {}


class _Cancelled(Exception):
    pass


class _StaleAttempt(Exception):
    pass


def _key(settings: Settings) -> str:
    return str(settings.data_dir.resolve())


def _storage_base(settings: Settings) -> Path:
    return runtime_resolver.storage_base(settings)


def managed_root(settings: Settings) -> Path:
    return runtime_resolver.managed_root(settings)


def managed_runtime_dir(settings: Settings) -> Path:
    return runtime_resolver.managed_runtime_dir(settings)


def managed_runtime_python(settings: Settings) -> Path:
    return runtime_resolver.managed_runtime_python(settings)


def runtime_dir(settings: Settings) -> Path:
    return runtime_resolver.runtime_dir(settings)


def runtime_python(settings: Settings) -> Path:
    return runtime_resolver.runtime_python(settings)


def model_path(settings: Settings, model: str | None = None) -> Path:
    return runtime_resolver.model_path(settings, model)


def _marker_path(settings: Settings) -> Path:
    # Verification records always live under QuickCuts data, including for
    # externally configured runtimes that must remain read-only.
    return Path(settings.data_dir).expanduser() / VERIFICATION_FILE


def _managed_root_marker_path(settings: Settings) -> Path:
    return managed_root(settings) / MANAGED_ROOT_MARKER


def _read_json(path: Path) -> dict[str, Any]:
    try:
        if path.is_symlink() or not path.is_file():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _read_marker(settings: Settings) -> dict[str, Any]:
    return _read_json(_marker_path(settings))


def _write_marker(
    settings: Settings,
    model: str,
    payload: dict[str, Any],
    *,
    runtime_python_path: str | None = None,
    runtime_kind: str = "managed",
    device_index: str | None = None,
    gpu_identity: dict[str, Any] | None = None,
    model_sha256: str | None = None,
    marker_path: Path | None = None,
) -> None:
    path = Path(marker_path) if marker_path is not None else _marker_path(settings)
    data = _read_json(path)
    models = data.get("models")
    if not isinstance(models, dict):
        models = {}
    identity = gpu_identity or {}
    models[model] = {
        "verifiedAt": time.time(),
        "torch": payload.get("torch"),
        "hip": payload.get("hip"),
        "device": payload.get("device"),
        "deviceName": payload.get("deviceName"),
        "backend": BACKEND_NAME,
        "runtimePath": str(Path(runtime_python_path or runtime_python(settings)).expanduser()),
        "runtimeKind": runtime_kind,
        "deviceIndex": str(device_index if device_index is not None else settings.rocm_device),
        "gpuName": identity.get("name"),
        "gpuArch": identity.get("arch"),
        "gpuIdentity": identity,
        "modelSha256": model_sha256,
        "model": model,
    }
    data["models"] = models
    data["schema"] = 2
    _write_json_atomic(path, data)


def _worker_env(settings: Settings) -> dict[str, str]:
    return runtime_resolver.worker_env(settings)


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def _has_symlink_component(path: Path, stop: Path) -> bool:
    return runtime_resolver.has_symlink_component(path, stop)


def _runtime_kind(settings: Settings, python: Path | None = None) -> str:
    return runtime_resolver.runtime_kind(settings, python)


def _managed_root_owned(
    settings: Settings,
    *,
    base: Path | None = None,
    root: Path | None = None,
    marker_path: Path | None = None,
) -> tuple[bool, str | None]:
    base = Path(base) if base is not None else _storage_base(settings)
    if base.is_symlink():
        return False, f"Refusing symlinked storage location: {base}"
    root = Path(root) if root is not None else managed_root(settings)
    if not root.exists() and not root.is_symlink():
        return True, None
    if root.is_symlink() or not root.is_dir():
        return False, f"Managed runtime root is not a real directory: {root}"
    marker = _read_json(Path(marker_path) if marker_path is not None else _managed_root_marker_path(settings))
    if (
        marker.get("schema") == MANAGED_ROOT_SCHEMA
        and marker.get("kind") == "quickcuts-managed-runtimes"
    ):
        return True, None
    # Adopt a legacy QuickCuts-managed runtime only when the root contains
    # nothing except our own verified runtime directory.
    try:
        entries = list(root.iterdir())
    except OSError as exc:
        return False, f"Could not inspect managed runtime root: {exc}"
    if not entries:
        return True, None
    legacy = root / "rocm-whisper"
    if (
        len(entries) == 1
        and entries[0] == legacy
        and legacy.is_dir()
        and not legacy.is_symlink()
        and (legacy / ".quickcuts-verified.json").is_file()
    ):
        return True, None
    return (
        False,
        "Refusing to modify an unmarked runtime directory. "
        f"Move or remove {root} manually, or choose a different storage location.",
    )


def _ensure_managed_root(
    settings: Settings,
    *,
    base: Path | None = None,
    root: Path | None = None,
    marker_path: Path | None = None,
) -> Path:
    root_path = Path(root) if root is not None else managed_root(settings)
    base_path = Path(base) if base is not None else _storage_base(settings)
    marker = Path(marker_path) if marker_path is not None else _managed_root_marker_path(settings)
    ok, problem = _managed_root_owned(
        settings, base=base_path, root=root_path, marker_path=marker
    )
    if not ok:
        raise RuntimeError(problem or "Managed runtime root is not owned by QuickCuts")
    if root_path.is_symlink():
        raise RuntimeError(f"Refusing symlinked managed runtime root: {root_path}")
    root_path.mkdir(parents=True, exist_ok=True)
    if not marker.is_file():
        _write_json_atomic(
            marker,
            {
                "schema": MANAGED_ROOT_SCHEMA,
                "kind": "quickcuts-managed-runtimes",
                "createdAt": time.time(),
            },
        )
    return root_path


def _validate_managed_target(
    settings: Settings,
    final_dir: Path,
    *,
    base: Path | None = None,
    root: Path | None = None,
    expected: Path | None = None,
    marker_path: Path | None = None,
) -> None:
    root_path = _ensure_managed_root(
        settings, base=base, root=root, marker_path=marker_path
    )
    expected_path = Path(expected) if expected is not None else managed_runtime_dir(settings)
    try:
        same = os.path.abspath(str(final_dir)) == os.path.abspath(str(expected_path))
    except OSError:
        same = False
    if not same:
        raise RuntimeError(f"Refusing to modify non-managed runtime path: {final_dir}")
    if final_dir.is_symlink():
        raise RuntimeError(f"Refusing symlinked runtime directory: {final_dir}")
    if _has_symlink_component(final_dir, root_path):
        raise RuntimeError(f"Runtime path escapes managed root: {final_dir}")
    if final_dir.exists() and not final_dir.is_dir():
        raise RuntimeError(f"Runtime path is not a directory: {final_dir}")


def _safe_remove_tree(
    path: Path, snapshot: _InstallSnapshot, *, require_marker: bool = True
) -> bool:
    """Remove a path only when it is a real directory inside the owned root."""
    if path is None:
        return False
    try:
        if path.is_symlink() or not path.exists():
            return False
        if not path.is_dir():
            return False
        if os.path.abspath(str(path)) == os.path.abspath(str(snapshot.managed_root)):
            return False
        if not _is_within(path, snapshot.managed_root):
            return False
        if snapshot.managed_root.is_symlink():
            return False
        if require_marker:
            ok, _ = _managed_root_owned(
                None,  # type: ignore[arg-type]
                base=snapshot.managed_root.parent,
                root=snapshot.managed_root,
                marker_path=snapshot.managed_root_marker_path,
            )
            if not ok:
                return False
        else:
            # Staging/backup directories are uniquely named by QuickCuts.
            if not path.name.startswith(".rocm-whisper-"):
                return False
        shutil.rmtree(path, ignore_errors=False)
        return True
    except OSError:
        return False


def _probe_python(
    python: Path,
    settings: Settings,
    *,
    use_cache: bool = True,
) -> dict[str, Any]:
    return runtime_resolver.probe_python(
        python,
        settings,
        use_cache=use_cache,
        helper=_HELPER,
        env=_worker_env(settings),
    )


def _probe_runtime(settings: Settings, *, use_cache: bool = True) -> dict[str, Any]:
    return _probe_python(runtime_python(settings), settings, use_cache=use_cache)


def _resolve_runtime(
    settings: Settings,
    *,
    use_cache: bool = True,
    snapshot: "_InstallSnapshot | None" = None,
) -> runtime_resolver.RuntimeResolution:
    configured = (
        snapshot.configured_runtime_python
        if snapshot is not None
        else runtime_python(settings)
    )

    def probe(py: Path, s: Settings, use_cache: bool = True) -> dict[str, Any]:
        if os.path.abspath(str(py)) == os.path.abspath(str(runtime_python(s))):
            return _probe_runtime(s, use_cache=use_cache)
        return _probe_python(py, s, use_cache=use_cache)

    if snapshot is not None:
        return runtime_resolver.resolve_runtime(
            settings,
            use_cache=use_cache,
            probe=probe,
            configured_python=snapshot.configured_runtime_python,
            managed_python=snapshot.managed_runtime_python,
            configured_kind=snapshot.configured_runtime_kind,
            managed_kind=snapshot.managed_runtime_kind,
            managed_root_path=snapshot.managed_root,
        )
    return runtime_resolver.resolve_runtime(settings, use_cache=use_cache, probe=probe)


def _selected_gpu(probe: dict[str, Any], device_index: str) -> tuple[dict[str, Any] | None, str | None]:
    try:
        index = int(str(device_index))
    except (TypeError, ValueError):
        return None, f"Invalid ROCm device index: {device_index}"
    devices = probe.get("devices")
    if not isinstance(devices, list) or not devices:
        # A successful probe with no device metadata cannot identify the GPU;
        # callers that only have a count still need a valid index.
        count = int(probe.get("gpuCount") or 0)
        if count <= 0:
            return None, "No ROCm GPU is visible to the runtime"
        if index < 0 or index >= count:
            return None, f"Requested GPU index {index} is not available (found {count})"
        return {"index": index}, None
    if index < 0 or index >= len(devices):
        return None, f"Requested GPU index {index} is not available (found {len(devices)})"
    device = devices[index]
    return (device if isinstance(device, dict) else {"index": index}), None


def _gpu_info(settings: Settings) -> dict[str, Any]:
    try:
        gpus = hardware.discover_gpus(settings.ffmpeg_bin)
    except Exception:
        gpus = []
    names = [f"{gpu.name} ({gpu.render_device})" for gpu in gpus]
    detected = bool(gpus) or Path("/dev/kfd").exists()
    return {
        "detected": detected,
        "count": len(gpus),
        "names": names,
        "devices": [
            {
                "id": gpu.id,
                "name": gpu.name,
                "renderDevice": gpu.render_device,
                "permissions": gpu.permissions,
            }
            for gpu in gpus
        ],
    }


def _dir_size(path: Path) -> int:
    total = 0
    if not path.exists():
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


def _sha256_file(path: Path, *, force: bool = False) -> str:
    try:
        stat = path.stat()
    except OSError:
        return ""
    cache_key = (str(path), int(stat.st_size), int(stat.st_mtime_ns))
    if not force:
        with _lock:
            cached = _digest_cache.get(cache_key)
        if cached is not None:
            return cached
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        return ""
    value = digest.hexdigest()
    with _lock:
        _digest_cache[cache_key] = value
    return value


def _model_expected_sha(model: str) -> str:
    info = WHISPER_MODELS.get(model) or {}
    url = str(info.get("url") or "")
    parts = url.rstrip("/").split("/")
    if len(parts) >= 2 and len(parts[-2]) == 64:
        return parts[-2].lower()
    return ""


def _set_state(state: _GpuSetupState, **values: Any) -> None:
    with _lock:
        for key, value in values.items():
            setattr(state, key, value)


def _update_progress(
    state: _GpuSetupState,
    progress: float,
    *,
    downloaded: int | None = None,
    total: int | None = None,
    kind: str | None = None,
    note: str | None = None,
    total_is_estimate: bool | None = None,
) -> None:
    with _lock:
        state.progress = max(state.progress, min(100.0, progress))
        if downloaded is not None:
            value = max(state.downloaded_bytes, downloaded)
            if state.total_bytes > 0:
                value = min(value, state.total_bytes)
            state.downloaded_bytes = value
        if total is not None:
            state.total_bytes = max(0, int(total))
        if kind is not None:
            state.progress_kind = kind
        if note is not None:
            state.progress_note = note
        if total_is_estimate is not None:
            state.total_is_estimate = bool(total_is_estimate)


def _set_phase(
    state: _GpuSetupState,
    phase: str,
    progress: float,
    *,
    kind: str = "indeterminate",
    note: str = "",
    total: int | None = None,
    downloaded: int | None = None,
    total_is_estimate: bool = False,
) -> None:
    with _lock:
        state.phase = phase
        state.progress = max(state.progress, min(100.0, progress))
        state.progress_kind = kind
        state.progress_note = note
        state.total_is_estimate = total_is_estimate
        if total is not None:
            state.total_bytes = max(0, int(total))
        if downloaded is not None:
            state.downloaded_bytes = max(0, int(downloaded))


def _is_current(key: str, state: _GpuSetupState) -> bool:
    if not key:
        return True
    with _lock:
        return _states.get(key) is state and not state.cancelled and not state.cancel_event.is_set()


def _check_current(key: str, state: _GpuSetupState) -> None:
    if state.cancel_event.is_set():
        raise _Cancelled()
    if not _is_current(key, state):
        raise _StaleAttempt("GPU setup attempt was superseded")


def _run_cancellable(
    cmd: list[str],
    *,
    env: dict[str, str],
    state: _GpuSetupState,
    log_path: Path,
    monitor_dir: Path | None = None,
    base_progress: float = 0.0,
    span_progress: float = 0.0,
    expected_bytes: int = 0,
    progress_kind: str = "bytes",
    progress_note: str = "",
) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("wb") as log:
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=log,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                env=env,
            )
        except OSError as exc:
            raise RuntimeError(f"Could not start {cmd[0]}: {exc}") from exc
        _set_state(state, proc=proc)
        try:
            while proc.poll() is None:
                if state.cancel_event.is_set():
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=5)
                    raise _Cancelled()
                if monitor_dir is not None and expected_bytes > 0 and span_progress > 0:
                    size = _dir_size(monitor_dir)
                    pct = min(1.0, size / expected_bytes)
                    _update_progress(
                        state,
                        base_progress + pct * span_progress,
                        downloaded=size,
                        kind=progress_kind,
                        note=progress_note,
                    )
                time.sleep(0.25)
        finally:
            _set_state(state, proc=None)
        if proc.returncode != 0:
            detail = ""
            try:
                detail = log_path.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                pass
            tail = "\n".join(detail.splitlines()[-12:])
            if "no space left on device" in detail.lower():
                raise OSError(errno.ENOSPC, "No space left on device while installing")
            raise RuntimeError(
                f"Command failed ({proc.returncode}): {' '.join(cmd[:4])}"
                + (f"\n{tail}" if tail else "")
            )


def _copy_base_python(dest: Path) -> None:
    base = Path(sys.base_prefix)
    if not (base / "bin" / "python3.12").is_file():
        # Fall back to the directory containing the current interpreter.
        base = Path(sys.executable).resolve().parent.parent
    if not (base / "bin" / "python3.12").is_file():
        raise RuntimeError(f"Could not locate a standalone Python 3.12 runtime at {base}")
    shutil.copytree(base, dest, symlinks=True, dirs_exist_ok=True)
    for cache in dest.rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)
    # The base interpreter may come from a uv-managed standalone CPython that
    # carries PEP 668's EXTERNALLY-MANAGED marker.  The staged copy is an
    # application-owned runtime, so remove the marker instead of passing
    # --break-system-packages to pip.
    for marker in dest.glob("lib/python*/EXTERNALLY-MANAGED"):
        marker.unlink(missing_ok=True)


def _manifest_path() -> Path:
    return RUNTIME_MANIFEST


def _pip_download_command(
    python: Path, wheel_dir: Path, manifest: Path
) -> list[str]:
    return [
        str(python), "-m", "pip", "download",
        "--no-cache-dir", "--progress-bar", "off",
        "--dest", str(wheel_dir),
        "--require-hashes",
        "--no-deps",
        "--index-url", ROCM_INDEX_URL,
        "--extra-index-url", PYPI_INDEX_URL,
        "-r", str(manifest),
    ]


def _pip_install_command(
    python: Path, wheel_dir: Path, manifest: Path
) -> list[str]:
    # `install` must come immediately after `-m pip`; installation-specific
    # options such as --no-compile are only valid after the subcommand.  The
    # staged runtime is an app-owned copy of standalone CPython, not an
    # externally managed system Python, so --break-system-packages is neither
    # needed nor passed.
    return [
        str(python), "-m", "pip", "install",
        "--no-index",
        "--find-links", str(wheel_dir),
        "--require-hashes",
        "--no-deps",
        "--no-cache-dir",
        "--no-compile",
        "--progress-bar", "off",
        "-r", str(manifest),
    ]


def _snapshot_from_settings(
    settings: Settings, model: str, attempt_id: str = ""
) -> _InstallSnapshot:
    attempt = attempt_id or uuid.uuid4().hex
    root = managed_root(settings)
    configured = runtime_python(settings)
    managed_py = managed_runtime_python(settings)
    return _InstallSnapshot(
        attempt_id=attempt,
        data_dir=Path(settings.data_dir).expanduser(),
        managed_root=root,
        managed_root_marker_path=_managed_root_marker_path(settings),
        final_runtime_dir=managed_runtime_dir(settings),
        managed_runtime_python=managed_py,
        staging_dir=root / f".rocm-whisper-{attempt[:10]}",
        backup_dir=root / f".rocm-whisper-old-{attempt[:8]}",
        model_cache_dir=Path(settings.whisper_rocm_cache_dir).expanduser(),
        model_path=model_path(settings, model),
        marker_path=_marker_path(settings),
        selected_gpu=str(settings.rocm_device),
        selected_model=model,
        configured_runtime_python=configured,
        configured_runtime_kind=_runtime_kind(settings, configured),
        managed_runtime_kind=_runtime_kind(settings, managed_py),
    )


def _install_runtime(settings: Settings, state: _GpuSetupState, final_dir: Path) -> None:
    snapshot = state.snapshot
    if snapshot is None:
        snapshot = _snapshot_from_settings(
            settings, state.model or settings.whisper_model, state.attempt_id
        )
        _set_state(state, snapshot=snapshot)
    root = snapshot.managed_root
    _validate_managed_target(
        settings,
        snapshot.final_runtime_dir,
        base=root.parent,
        root=root,
        expected=snapshot.final_runtime_dir,
        marker_path=snapshot.managed_root_marker_path,
    )
    _set_phase(
        state,
        "preparing-runtime",
        0.0,
        kind="indeterminate",
        note="Preparing staged runtime",
        total=ROCM_RUNTIME_DOWNLOAD_BYTES,
        total_is_estimate=True,
    )
    staging = snapshot.staging_dir
    _set_state(state, staging_dir=staging)
    if staging.exists() or staging.is_symlink():
        _safe_remove_tree(staging, snapshot, require_marker=False)
    staging.mkdir(parents=True, exist_ok=False)
    _copy_base_python(staging)
    _check_current(state.key, state)
    python = staging / "bin" / "python3.12"
    tmp_dir = staging / "tmp"
    wheel_dir = staging / "wheels"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    wheel_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.update(
        {
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PIP_NO_INPUT": "1",
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "TMPDIR": str(tmp_dir),
        }
    )
    manifest = _manifest_path()
    if not manifest.is_file():
        raise RuntimeError(f"Trusted GPU runtime manifest is missing: {manifest}")
    log = staging / "install.log"
    _set_phase(
        state,
        "downloading-runtime",
        2.0,
        kind="bytes",
        note="Measuring downloaded wheel bytes; total is an estimate",
        total=ROCM_RUNTIME_DOWNLOAD_BYTES,
        downloaded=0,
        total_is_estimate=True,
    )
    _run_cancellable(
        _pip_download_command(python, wheel_dir, manifest),
        env=env,
        state=state,
        log_path=log,
        monitor_dir=wheel_dir,
        base_progress=2.0,
        span_progress=68.0,
        expected_bytes=ROCM_RUNTIME_DOWNLOAD_BYTES,
        progress_kind="bytes",
        progress_note="Measuring downloaded wheel bytes; total is an estimate",
    )
    _check_current(state.key, state)
    _set_phase(
        state,
        "installing-runtime",
        72.0,
        kind="indeterminate",
        note="Installing verified wheels into staged runtime",
    )
    _run_cancellable(
        _pip_install_command(python, wheel_dir, manifest),
        env=env,
        state=state,
        log_path=log,
    )
    shutil.rmtree(wheel_dir, ignore_errors=True)
    shutil.rmtree(tmp_dir, ignore_errors=True)
    _check_current(state.key, state)
    _set_phase(
        state,
        "verifying-runtime",
        88.0,
        kind="indeterminate",
        note="Checking imports and selected AMD GPU in staged runtime",
    )
    probe = _probe_python(python, settings, use_cache=False)
    if not probe.get("ok") or int(probe.get("gpuCount") or 0) <= 0:
        detail = probe.get("error") or "no GPU visible"
        raise RuntimeError(f"Installed ROCm runtime failed validation: {detail}")
    _selected, gpu_error = _selected_gpu(probe, snapshot.selected_gpu)
    if gpu_error:
        raise RuntimeError(f"Installed ROCm runtime failed GPU validation: {gpu_error}")
    _check_current(state.key, state)
    _set_phase(
        state,
        "activating-runtime",
        94.0,
        kind="indeterminate",
        note="Activating verified runtime with rollback backup",
    )
    backup: Path | None = None
    if snapshot.final_runtime_dir.exists():
        _validate_managed_target(
            settings,
            snapshot.final_runtime_dir,
            base=root.parent,
            root=root,
            expected=snapshot.final_runtime_dir,
            marker_path=snapshot.managed_root_marker_path,
        )
        backup = snapshot.backup_dir
        if backup.exists() or backup.is_symlink():
            _safe_remove_tree(backup, snapshot, require_marker=False)
        snapshot.final_runtime_dir.rename(backup)
        _set_state(state, backup_dir=backup)
    try:
        staging.rename(snapshot.final_runtime_dir)
    except Exception:
        if backup is not None and backup.exists() and not snapshot.final_runtime_dir.exists():
            backup.rename(snapshot.final_runtime_dir)
            _set_state(state, backup_dir=None)
        raise
    _set_state(state, staging_dir=None, activated_runtime=True)
    runtime_resolver.clear_probe_cache()
    with _lock:
        _probe_cache.pop(f"{snapshot.configured_runtime_python}:{snapshot.selected_gpu}", None)
        _probe_cache.pop(f"{snapshot.managed_runtime_python}:{snapshot.selected_gpu}", None)
    _update_progress(state, 95.0, kind="indeterminate", note="Runtime activated; verifying model and inference")


def _finalize_runtime(state: _GpuSetupState) -> None:
    backup = state.backup_dir
    if backup is not None:
        snapshot = state.snapshot
        if snapshot is not None:
            _safe_remove_tree(backup, snapshot)
        else:
            shutil.rmtree(backup, ignore_errors=True)
        _set_state(state, backup_dir=None)


def _rollback_runtime(settings: Settings, state: _GpuSetupState) -> None:
    snapshot = state.snapshot
    if snapshot is not None:
        final_dir = snapshot.final_runtime_dir
        root = snapshot.managed_root
    else:
        final_dir = managed_runtime_dir(settings)
        root = managed_root(settings)
    backup = state.backup_dir
    if backup is not None and backup.exists():
        removed = True
        if final_dir.exists():
            if snapshot is not None:
                removed = _safe_remove_tree(final_dir, snapshot)
            elif final_dir.is_dir() and not final_dir.is_symlink() and _is_within(final_dir, root):
                shutil.rmtree(final_dir, ignore_errors=True)
            else:
                removed = False
        if removed and not final_dir.exists():
            backup.rename(final_dir)
            _set_state(state, backup_dir=None, activated_runtime=False)
    elif state.activated_runtime:
        if final_dir.exists():
            if snapshot is not None:
                removed = _safe_remove_tree(final_dir, snapshot)
            elif final_dir.is_dir() and not final_dir.is_symlink() and _is_within(final_dir, root):
                shutil.rmtree(final_dir, ignore_errors=True)
                removed = True
            else:
                removed = False
            if removed:
                _set_state(state, activated_runtime=False)
        else:
            _set_state(state, activated_runtime=False)
    runtime_resolver.clear_probe_cache()
    with _lock:
        _probe_cache.pop(f"{runtime_python(settings)}:{settings.rocm_device}", None)
        _probe_cache.pop(f"{managed_runtime_python(settings)}:{settings.rocm_device}", None)


def _download_model(settings: Settings, model: str, state: _GpuSetupState) -> None:
    info = WHISPER_MODELS.get(model)
    if info is None:
        raise RuntimeError(f"Unsupported Whisper model: {model}")
    target = state.snapshot.model_path if state.snapshot is not None else model_path(settings, model)
    expected = int(info["size"])
    expected_sha = _model_expected_sha(model)
    if target.is_file() and target.stat().st_size == expected:
        # Repair must verify the digest even when the size already matches.
        if not expected_sha or _sha256_file(target, force=True).lower() == expected_sha:
            _update_progress(
                state,
                95.0,
                downloaded=expected,
                total=expected,
                kind="bytes",
                note="Existing model verified by SHA-256",
            )
            return
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f".{target.name}.partial-{uuid.uuid4().hex[:8]}")
    _set_state(state, partial_file=partial)
    url = str(info["url"])
    _set_phase(
        state,
        "downloading-model",
        95.0,
        kind="bytes",
        note="Measuring downloaded model bytes",
        total=expected,
        downloaded=0,
    )
    request = urllib.request.Request(url, headers={"User-Agent": "QuickCuts/0.1"})
    digest = hashlib.sha256()
    done = 0
    try:
        with urllib.request.urlopen(request, timeout=60) as response, partial.open("wb") as out:
            while True:
                if state.cancel_event.is_set():
                    raise _Cancelled()
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                pct = 95.0 + min(1.0, done / expected) * 4.0 if expected else 95.0
                _update_progress(state, pct, downloaded=done, kind="bytes", note="Measuring downloaded model bytes")
        if state.cancel_event.is_set():
            raise _Cancelled()
        if expected and done != expected:
            raise RuntimeError(
                f"Whisper model download size mismatch: expected {expected} bytes, got {done}"
            )
        actual_sha = digest.hexdigest()
        if expected_sha and actual_sha.lower() != expected_sha.lower():
            raise RuntimeError(
                "Whisper model failed SHA-256 verification "
                f"(expected {expected_sha}, got {actual_sha})"
            )
        _set_phase(
            state,
            "verifying-model",
            99.0,
            kind="indeterminate",
            note="Model SHA-256 verified; activating staged checkpoint",
            total=expected,
            downloaded=expected,
        )
        partial.replace(target)
        _set_state(state, partial_file=None)
    except _Cancelled:
        partial.unlink(missing_ok=True)
        raise
    except OSError as exc:
        partial.unlink(missing_ok=True)
        if getattr(exc, "errno", None) == errno.ENOSPC:
            raise OSError(
                errno.ENOSPC,
                "Not enough disk space while downloading the Whisper model. "
                "Free space or choose another storage location, then retry.",
            ) from exc
        raise
    except Exception:
        partial.unlink(missing_ok=True)
        raise


def _verify_inference(settings: Settings, model: str, state: _GpuSetupState) -> dict[str, Any]:
    _set_phase(
        state,
        "verifying-inference",
        99.0,
        kind="indeterminate",
        note="Running real GPU inference on the requested device",
    )
    snapshot = state.snapshot
    python = (
        Path(state.runtime_python)
        if state.runtime_python
        else (snapshot.configured_runtime_python if snapshot is not None else runtime_python(settings))
    )
    cache_dir = snapshot.model_cache_dir if snapshot is not None else Path(settings.whisper_rocm_cache_dir).expanduser()
    device_index = snapshot.selected_gpu if snapshot is not None else str(settings.rocm_device)
    cmd = [
        str(python), str(_HELPER), "--verify",
        "--model", model,
        "--cache-dir", str(cache_dir),
        "--device-index", str(device_index),
    ]
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=_worker_env(settings),
        )
    except OSError as exc:
        raise RuntimeError(f"Could not start GPU verification: {exc}") from exc
    _set_state(state, proc=proc)
    try:
        while True:
            if state.cancel_event.is_set():
                proc.kill()
                proc.communicate()
                raise _Cancelled()
            try:
                out, err = proc.communicate(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                continue
    finally:
        _set_state(state, proc=None)
    if proc.returncode != 0:
        detail = (err or out or "").strip()
        raise RuntimeError(f"GPU inference verification failed: {detail or proc.returncode}")
    try:
        payload = json.loads(out.strip().splitlines()[-1])
    except Exception as exc:
        raise RuntimeError(f"GPU inference verification returned invalid output: {exc}") from exc
    if not payload.get("ok"):
        raise RuntimeError(f"GPU inference verification failed: {payload.get('error')}")
    expected_device = f"cuda:{device_index}"
    if payload.get("device") and str(payload.get("device")) != expected_device:
        raise RuntimeError(
            f"GPU inference ran on {payload.get('device')} instead of requested {expected_device}"
        )
    return payload


def _space_plan(
    settings: Settings,
    model: str,
    *,
    needs_runtime: bool,
    needs_model: bool,
    snapshot: _InstallSnapshot | None = None,
) -> dict[str, Any]:
    model_info = WHISPER_MODELS.get(model, {"size": 0})
    model_size = int(model_info.get("size") or 0)
    runtime_target = snapshot.managed_root if snapshot is not None else managed_root(settings)
    model_target = (
        snapshot.model_path.parent if snapshot is not None else model_path(settings, model).parent
    )
    data_dir = snapshot.data_dir if snapshot is not None else Path(settings.data_dir).expanduser()
    groups: dict[str, dict[str, Any]] = {}

    def _existing_ancestor(path: Path) -> Path:
        candidate = Path(path)
        while not candidate.exists() and candidate.parent != candidate:
            candidate = candidate.parent
        return candidate

    def _fs_key(path: Path) -> str:
        candidate = _existing_ancestor(path)
        try:
            return f"{candidate.stat().st_dev}"
        except OSError:
            return str(candidate)

    def _add(path: Path, amount: int, label: str) -> None:
        if amount <= 0:
            return
        key = _fs_key(path)
        group = groups.setdefault(
            key,
            {"key": key, "path": str(path), "requiredBytes": 0, "components": {}},
        )
        group["requiredBytes"] += amount
        group["components"][label] = group["components"].get(label, 0) + amount

    if needs_runtime:
        # Staging runtime plus downloaded wheels coexist on the target
        # filesystem. Existing runtimes are renamed, not copied, so their
        # already-occupied bytes are not double counted.
        _add(
            runtime_target,
            ROCM_RUNTIME_DISK_BYTES + ROCM_RUNTIME_DOWNLOAD_BYTES,
            "runtimeStagingAndWheels",
        )
    if needs_model:
        _add(model_target, model_size, "modelStaging")

    filesystems: list[dict[str, Any]] = []
    total_required = 0
    total_disk = 0
    download_bytes = (ROCM_RUNTIME_DOWNLOAD_BYTES if needs_runtime else 0) + (
        model_size if needs_model else 0
    )
    data_free: int | None = None
    data_total: int | None = None
    error: str | None = None
    enough = True
    for group in groups.values():
        required = int(group["requiredBytes"])
        headroom = max(HEADROOM_BYTES, int(required * 0.05))
        peak = required + headroom
        try:
            usage = shutil.disk_usage(_existing_ancestor(Path(group["path"])))
            free = int(usage.free)
            total = int(usage.total)
        except Exception as exc:
            free = None
            total = 0
            enough = False
            error = (
                "Could not determine free disk space for "
                f"{group['path']}: {exc}. Choose a writable storage location and retry."
            )
        if free is not None and free < peak:
            enough = False
            if error is None:
                error = (
                    f"Not enough free disk space at {group['path']}: need "
                    f"{peak} bytes, only {free} bytes available. "
                    "Free space or choose another storage location."
                )
        filesystems.append(
            {
                "path": group["path"],
                "requiredBytes": required,
                "headroomBytes": headroom,
                "peakBytes": peak,
                "freeBytes": free,
                "totalBytes": total,
                "components": group["components"],
                "enough": bool(free is not None and free >= peak),
            }
        )
        total_required += required
        total_disk += peak
        if _fs_key(data_dir) == group["key"]:
            data_free = free
            data_total = total
    if data_free is None:
        try:
            usage = shutil.disk_usage(_existing_ancestor(data_dir))
            data_free = int(usage.free)
            data_total = int(usage.total)
        except Exception as exc:
            data_free = None
            data_total = 0
            enough = False
            if error is None:
                error = (
                    "Could not determine free disk space for QuickCuts data: "
                    f"{exc}. Choose a writable storage location and retry."
                )
    return {
        "downloadBytes": download_bytes,
        "diskBytes": total_disk,
        "peakAdditionalBytes": total_required,
        "headroomBytes": sum(int(f["headroomBytes"]) for f in filesystems),
        "freeDiskBytes": data_free if data_free is not None else 0,
        "totalDiskBytes": data_total or 0,
        "enoughDisk": enough,
        "error": error,
        "filesystems": filesystems,
        "backupBytes": 0,
    }


def _record_matches(
    settings: Settings,
    model: str,
    *,
    runtime_python_path: str,
    runtime_kind: str,
    probe: dict[str, Any],
    gpu_identity: dict[str, Any],
    model_sha256: str,
) -> bool:
    marker = _read_marker(settings)
    models = marker.get("models")
    if not isinstance(models, dict):
        return False
    record = models.get(model)
    if not isinstance(record, dict):
        return False
    expected: dict[str, Any] = {
        "backend": BACKEND_NAME,
        "runtimePath": str(Path(runtime_python_path).expanduser()),
        "runtimeKind": runtime_kind,
        "deviceIndex": str(settings.rocm_device),
        "torch": probe.get("torch"),
        "hip": probe.get("hip"),
        "modelSha256": model_sha256,
    }
    # GPU identity is only available when the probe reports device metadata.
    # When it does, require an exact match so switching cards invalidates Ready.
    if gpu_identity.get("name") is not None:
        expected["gpuName"] = gpu_identity.get("name")
    if gpu_identity.get("arch") is not None:
        expected["gpuArch"] = gpu_identity.get("arch")
    for key, value in expected.items():
        if record.get(key) != value:
            return False
    return bool(model_sha256)


def _preflight_error(
    settings: Settings, model: str, snapshot: _InstallSnapshot | None = None
) -> str | None:
    gpu = _gpu_info(settings)
    if not gpu.get("detected"):
        return "No AMD GPU detected on this computer. CPU transcription remains available."
    resolution = _resolve_runtime(settings, use_cache=False, snapshot=snapshot)
    runtime_ok = resolution.ok
    needs_runtime = not runtime_ok
    if needs_runtime:
        if snapshot is not None:
            ok, problem = _managed_root_owned(
                settings,
                base=snapshot.managed_root.parent,
                root=snapshot.managed_root,
                marker_path=snapshot.managed_root_marker_path,
            )
        else:
            ok, problem = _managed_root_owned(settings)
        if not ok:
            return problem
    mpath = snapshot.model_path if snapshot is not None else model_path(settings, model)
    info = WHISPER_MODELS.get(model, {"size": 0})
    model_size = int(info.get("size") or 0)
    model_present = mpath.is_file() and mpath.stat().st_size == model_size
    model_integrity = False
    if model_present:
        expected_sha = _model_expected_sha(model)
        model_integrity = bool(
            expected_sha and _sha256_file(mpath, force=True).lower() == expected_sha
        )
    needs_model = not model_present or not model_integrity
    plan = _space_plan(
        settings,
        model,
        needs_runtime=needs_runtime,
        needs_model=needs_model,
        snapshot=snapshot,
    )
    if not plan["enoughDisk"]:
        return plan.get("error") or "Not enough free disk space for AMD GPU support."
    return None


def _worker(
    settings: Settings,
    key: str,
    state: _GpuSetupState,
    model: str,
    snapshot: _InstallSnapshot,
) -> None:
    try:
        _set_phase(
            state,
            "preparing",
            0.0,
            kind="indeterminate",
            note="Checking AMD GPU support",
        )
        preflight_error = _preflight_error(settings, model, snapshot)
        if preflight_error:
            with _lock:
                state.error = preflight_error
                state.phase = "error"
            return
        _check_current(key, state)
        resolution = _resolve_runtime(settings, use_cache=False, snapshot=snapshot)
        if not resolution.ok:
            # Never touch an externally configured runtime. Install a separate
            # managed runtime under QuickCuts data instead.
            _install_runtime(settings, state, snapshot.final_runtime_dir)
            resolution = _resolve_runtime(settings, use_cache=False, snapshot=snapshot)
            if not resolution.ok:
                raise RuntimeError(
                    f"Installed ROCm runtime is not usable: {resolution.error or 'no GPU visible'}"
                )
        active_py = resolution.python
        active_kind = resolution.kind
        probe = resolution.probe
        _selected, gpu_error = _selected_gpu(probe, snapshot.selected_gpu)
        if gpu_error:
            raise RuntimeError(gpu_error)
        _set_state(state, runtime_python=str(active_py), runtime_kind=active_kind)
        _check_current(key, state)
        _download_model(settings, model, state)
        _check_current(key, state)
        payload = _verify_inference(settings, model, state)
        _check_current(key, state)
        model_file = snapshot.model_path
        model_sha = _sha256_file(model_file, force=True)
        expected_sha = _model_expected_sha(model)
        if expected_sha and model_sha.lower() != expected_sha.lower():
            raise RuntimeError("Whisper model failed SHA-256 verification after activation")
        selected, _ = _selected_gpu(probe, snapshot.selected_gpu)
        gpu_identity = {
            "name": (selected or {}).get("name") or payload.get("deviceName"),
            "arch": (selected or {}).get("arch") or payload.get("arch"),
            "index": snapshot.selected_gpu,
        }
        _write_marker(
            settings,
            model,
            payload,
            runtime_python_path=str(active_py),
            runtime_kind=active_kind,
            device_index=snapshot.selected_gpu,
            gpu_identity=gpu_identity,
            model_sha256=model_sha,
            marker_path=snapshot.marker_path,
        )
        _finalize_runtime(state)
        with _lock:
            state.phase = "done"
            state.progress = 100.0
            state.progress_kind = "indeterminate"
            state.progress_note = "Verified"
            state.error = None
    except _Cancelled:
        _rollback_runtime(settings, state)
        with _lock:
            state.error = None
    except _StaleAttempt:
        _rollback_runtime(settings, state)
        with _lock:
            state.error = None
    except Exception as exc:
        _rollback_runtime(settings, state)
        if not state.cancel_event.is_set():
            message = str(exc)
            if isinstance(exc, OSError) and getattr(exc, "errno", None) == errno.ENOSPC:
                message = (
                    "Not enough disk space while installing AMD GPU support. "
                    "Free space or choose another storage location, then retry."
                )
            with _lock:
                state.error = message
    finally:
        staging = state.staging_dir
        staging_model = state.staging_model_dir
        partial = state.partial_file
        if staging is not None:
            if state.snapshot is not None:
                _safe_remove_tree(staging, state.snapshot, require_marker=False)
            else:
                shutil.rmtree(staging, ignore_errors=True)
        if staging_model is not None:
            shutil.rmtree(staging_model, ignore_errors=True)
        if partial is not None:
            partial.unlink(missing_ok=True)
        with _lock:
            if _states.get(key) is state:
                # Keep the thread reference until the OS thread has actually
                # exited; start_gpu_setup checks thread.is_alive() so a new
                # attempt can never overlap the tail of the previous one.
                state.active = False


def is_gpu_setup_active(settings: Settings) -> bool:
    key = _key(settings)
    with _lock:
        state = _states.get(key)
        return bool(
            state is not None
            and (
                state.active
                or (state.thread is not None and state.thread.is_alive())
            )
        )


def start_gpu_setup(settings: Settings) -> None:
    settings.ensure_dirs()
    key = _key(settings)
    model = settings.whisper_model
    with _lock:
        existing = _states.get(key)
        if existing is not None and (
            existing.active
            or (existing.thread is not None and existing.thread.is_alive())
        ):
            # The previous attempt must fully terminate and finish cleanup
            # before a new attempt may begin.
            return
        attempt_id = uuid.uuid4().hex
        snapshot = _snapshot_from_settings(settings, model, attempt_id)
        state = _GpuSetupState(
            model=model,
            attempt_id=attempt_id,
            key=key,
            active=True,
            runtime_python=str(snapshot.configured_runtime_python),
            runtime_kind=snapshot.configured_runtime_kind,
            snapshot=snapshot,
        )
        _states[key] = state
        thread = threading.Thread(
            target=_worker,
            args=(settings, key, state, model, snapshot),
            name="gpu-setup",
            daemon=True,
        )
        state.thread = thread
    try:
        thread.start()
    except Exception as exc:
        with _lock:
            state.error = f"Could not start GPU setup: {exc}"
            state.phase = "error"
            state.thread = None
            state.active = False


def cancel_gpu_setup(settings: Settings) -> None:
    key = _key(settings)
    with _lock:
        state = _states.get(key)
        if state is None:
            return
        state.cancelled = True
        state.cancel_event.set()
        proc = state.proc
        thread = state.thread
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
        except OSError:
            pass
    if thread is not None and thread is not threading.current_thread():
        thread.join(timeout=10.0)
    with _lock:
        current = _states.get(key)
        if current is state and not state.active and (thread is None or not thread.is_alive()):
            _states.pop(key, None)


def gpu_setup_status(settings: Settings) -> dict[str, Any]:
    key = _key(settings)
    model = settings.whisper_model
    gpu = _gpu_info(settings)
    configured_py = runtime_python(settings)
    configured_kind = _runtime_kind(settings, configured_py)
    managed_py = managed_runtime_python(settings)
    mpath = model_path(settings, model)
    model_info = WHISPER_MODELS.get(model, {"size": 0, "url": ""})
    model_size = int(model_info.get("size") or 0)
    expected_sha = _model_expected_sha(model)
    model_present = bool(mpath.is_file() and mpath.stat().st_size == model_size)
    model_sha = _sha256_file(mpath) if model_present else ""
    model_integrity = bool(model_present and expected_sha and model_sha.lower() == expected_sha.lower())

    # Shared resolver: configured runtime first, then a valid managed runtime
    # when an external runtime is broken or missing.
    resolution = _resolve_runtime(settings, use_cache=True)
    active_py = resolution.python
    active_kind = resolution.kind
    probe = resolution.probe
    runtime_ok = resolution.ok
    selected, gpu_error = _selected_gpu(probe, settings.rocm_device) if runtime_ok else (None, None)
    if runtime_ok and gpu_error:
        runtime_ok = False
    gpu_identity = {
        "name": (selected or {}).get("name"),
        "arch": (selected or {}).get("arch"),
        "index": str(settings.rocm_device),
    }
    marker = _read_marker(settings)
    verified_models = marker.get("models") if isinstance(marker.get("models"), dict) else {}
    model_verified = bool(
        model_present
        and model_integrity
        and runtime_ok
        and _record_matches(
            settings,
            model,
            runtime_python_path=str(active_py),
            runtime_kind=active_kind,
            probe=probe,
            gpu_identity=gpu_identity,
            model_sha256=model_sha,
        )
    )

    with _lock:
        state = _states.get(key)
        busy = bool(
            state is not None
            and (
                state.active
                or (state.thread is not None and state.thread.is_alive())
            )
        )
        if busy:
            snapshot = {
                "phase": state.phase,
                "progress": round(state.progress, 1),
                "progressKind": state.progress_kind,
                "progressNote": state.progress_note,
                "totalIsEstimate": state.total_is_estimate,
                "downloadedBytes": state.downloaded_bytes,
                "totalBytes": state.total_bytes,
            }
        else:
            snapshot = None
        last_error = state.error if state is not None else None

    needs_runtime = not runtime_ok
    needs_model = not model_present or not model_integrity
    managed_problem: str | None = None
    if needs_runtime:
        ok, managed_problem = _managed_root_owned(settings)
        if ok:
            managed_problem = None
    plan = _space_plan(settings, model, needs_runtime=needs_runtime, needs_model=needs_model)
    enough_disk = bool(plan["enoughDisk"])
    if managed_problem:
        enough_disk = False

    if busy and snapshot is not None:
        status = snapshot["phase"]
        progress = snapshot["progress"]
        downloaded = snapshot["downloadedBytes"]
        total = snapshot["totalBytes"]
        error = None
    elif not gpu["detected"]:
        status = "unsupported"
        progress = 0.0
        downloaded = 0
        total = plan["downloadBytes"]
        error = "No AMD GPU detected on this computer. CPU transcription remains available."
    elif last_error:
        status = "error"
        progress = 0.0
        downloaded = 0
        total = plan["downloadBytes"]
        error = last_error
    elif managed_problem:
        status = "error"
        progress = 0.0
        downloaded = 0
        total = plan["downloadBytes"]
        error = managed_problem
    elif needs_runtime:
        if configured_py.is_file() or managed_py.is_file():
            status = "error"
            error = str(probe.get("error") or gpu_error or "ROCm runtime is not usable")
        else:
            status = "missing"
            error = None
        progress = 0.0
        downloaded = 0
        total = plan["downloadBytes"]
    elif gpu_error:
        status = "error"
        progress = 0.0
        downloaded = 0
        total = plan["downloadBytes"]
        error = gpu_error
    elif needs_model:
        status = "missing-model" if not model_present else "needs-verification"
        progress = 0.0
        downloaded = 0
        total = model_size
        error = (
            "Whisper model failed SHA-256 integrity verification. Repair will download a verified replacement."
            if model_present and not model_integrity
            else None
        )
    elif not model_verified:
        status = "needs-verification"
        progress = 0.0
        downloaded = 0
        total = 0
        error = None
    else:
        status = "ready"
        progress = 100.0
        downloaded = model_size
        total = model_size
        error = None

    ready = bool(
        gpu["detected"]
        and runtime_ok
        and selected is not None
        and model_present
        and model_integrity
        and model_verified
        and not busy
    )
    runtime_present = bool(active_py.is_file() and os.access(active_py, os.X_OK))
    needs_repair = bool(
        (runtime_present and not runtime_ok)
        or (model_present and not model_integrity)
        or (runtime_ok and model_present and not model_verified and model_integrity)
    )
    return {
        "status": status,
        "ready": ready,
        "phase": snapshot["phase"] if snapshot else status,
        "progress": progress,
        "progressKind": snapshot["progressKind"] if snapshot else "indeterminate",
        "progressNote": snapshot["progressNote"] if snapshot else "",
        "totalIsEstimate": snapshot["totalIsEstimate"] if snapshot else False,
        "downloadedBytes": downloaded,
        "totalBytes": total,
        "error": error,
        "cancellable": busy,
        "gpu": gpu,
        "runtime": {
            "path": str(active_py.parent.parent if active_py.parent.name == "bin" else runtime_dir(settings)),
            "python": str(active_py),
            "configuredPython": str(configured_py),
            "managedPython": str(managed_py),
            "kind": active_kind,
            "external": active_kind == "external",
            "present": runtime_present,
            "ok": runtime_ok,
            "torch": probe.get("torch"),
            "hip": probe.get("hip"),
            "gpuCount": int(probe.get("gpuCount") or 0),
            "devices": probe.get("devices") or [],
            "error": resolution.error or gpu_error,
            "downloadBytes": ROCM_RUNTIME_DOWNLOAD_BYTES,
            "diskBytes": ROCM_RUNTIME_DISK_BYTES,
        },
        "model": {
            "name": model,
            "path": str(mpath),
            "present": model_present,
            "integrity": model_integrity,
            "sha256": model_sha,
            "expectedSha256": expected_sha,
            "verified": model_verified,
            "downloadBytes": model_size,
            "available": sorted(WHISPER_MODELS),
        },
        "requirements": {
            **plan,
            "freeDiskBytes": plan["freeDiskBytes"],
            "totalDiskBytes": plan["totalDiskBytes"],
            "enoughDisk": enough_disk,
        },
        "canInstall": bool(
            gpu["detected"]
            and enough_disk
            and not busy
            and not managed_problem
        ),
        "needsRepair": needs_repair,
    }
