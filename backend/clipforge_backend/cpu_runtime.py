"""Managed optional CPU runtime for speech (faster-whisper) and vision (OpenCV).

The production bundle intentionally ships neither speech nor vision engines.
This module installs one shared, hash-pinned CPU runtime from PyPI into a
private QuickCuts-managed directory outside the application bundle, verifies
it in an isolated subprocess, and enables it by safely appending its
site-packages directory to ``sys.path``.  Existing development imports and
bundled libraries are never overridden.
"""

from __future__ import annotations

import errno
import hashlib
import importlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import Settings
from .runtime_resolver import has_symlink_component

PYPI_INDEX_URL = "https://pypi.org/simple"
MANIFEST_PATH = Path(__file__).with_name("cpu_runtime_manifest.txt")
MANAGED_ROOT_MARKER = ".quickcuts-managed-root.json"
MANAGED_ROOT_SCHEMA = 1
RUNTIME_MARKER = ".quickcuts-cpu-runtime.json"
RUNTIME_SCHEMA = 1
RUNTIME_KIND = "quickcuts-cpu-runtime"

# Conservative estimates used for preflight disk checks and progress display.
CPU_RUNTIME_DOWNLOAD_BYTES = 350_000_000
CPU_RUNTIME_DISK_BYTES = 900_000_000
HEADROOM_BYTES = 128_000_000

_REQUIRED_PACKAGES = (
    "faster_whisper",
    "cv2",
    "ctranslate2",
    "av",
    "tokenizers",
    "onnxruntime",
)

_VERIFY_SCRIPT = r"""
import importlib.metadata as md
import json
import os
import sys

target = os.path.realpath(sys.argv[1])

# Import the already-bundled NumPy first so verification proves the staged
# speech/vision packages are compatible with the libraries QuickCuts ships.
import numpy
numpy_version = numpy.__version__
numpy_file = os.path.realpath(numpy.__file__)
if int(str(numpy_version).split(".", 1)[0]) < 2:
    raise RuntimeError(f"Bundled NumPy {numpy_version} is too old for OpenCV")

# Insert the staged target ahead of any development copies only for this
# isolated verification process, then require the target's modules to load.
sys.path.insert(0, target)
import faster_whisper
import cv2
import ctranslate2
import av
import tokenizers
import onnxruntime
import huggingface_hub
from faster_whisper import WhisperModel


def _under(path, root):
    return os.path.realpath(path).startswith(root + os.sep)


for module in (faster_whisper, cv2):
    if not _under(module.__file__, target):
        raise RuntimeError(f"{module.__name__} did not load from staged target: {module.__file__}")
if not callable(WhisperModel):
    raise RuntimeError("faster_whisper.WhisperModel is not callable")
if not hasattr(cv2, "VideoCapture"):
    raise RuntimeError("OpenCV VideoCapture is unavailable")


def _version(name):
    try:
        return md.version(name)
    except Exception:
        return ""


print(json.dumps({
    "ok": True,
    "numpy": numpy_version,
    "numpyPath": numpy_file,
    "fasterWhisper": _version("faster-whisper"),
    "ctranslate2": _version("ctranslate2"),
    "opencv": getattr(cv2, "__version__", ""),
    "av": _version("av"),
    "tokenizers": _version("tokenizers"),
    "onnxruntime": _version("onnxruntime"),
    "huggingfaceHub": _version("huggingface-hub"),
}))
"""


@dataclass(frozen=True)
class _InstallSnapshot:
    attempt_id: str
    base: Path
    root: Path
    root_marker: Path
    final_dir: Path
    site_packages: Path
    staging_dir: Path
    backup_dir: Path
    manifest_path: Path


@dataclass
class _CpuRuntimeState:
    cancel_event: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None
    active: bool = False
    progress: float = 0.0
    phase: str = "preparing"
    progress_note: str = ""
    downloaded_bytes: int = 0
    total_bytes: int = 0
    error: str | None = None
    cancelled: bool = False
    proc: subprocess.Popen[bytes] | None = None
    attempt_id: str = ""
    key: str = ""
    staging_dir: Path | None = None
    backup_dir: Path | None = None
    snapshot: _InstallSnapshot | None = None


class _Cancelled(Exception):
    pass


class _StaleAttempt(Exception):
    pass


_lock = threading.Lock()
_states: dict[str, _CpuRuntimeState] = {}


def _storage_base(settings: Settings) -> Path:
    root = getattr(settings, "storage_root", None)
    if root:
        return Path(root).expanduser()
    return Path(settings.data_dir).expanduser()


def managed_root(settings: Settings) -> Path:
    return _storage_base(settings) / "runtimes"


def managed_runtime_dir(settings: Settings) -> Path:
    return managed_root(settings) / "cpu-runtime"


def managed_site_packages(settings: Settings) -> Path:
    return managed_runtime_dir(settings) / "site-packages"


def _marker_path(settings: Settings) -> Path:
    return managed_runtime_dir(settings) / RUNTIME_MARKER


def _root_marker_path(settings: Settings) -> Path:
    return managed_root(settings) / MANAGED_ROOT_MARKER


def _key(settings: Settings) -> str:
    return os.path.abspath(str(managed_root(settings)))


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def _read_json(path: Path) -> dict[str, Any]:
    try:
        if path.is_symlink() or not path.is_file():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    if path.is_symlink():
        raise RuntimeError(f"Refusing to write through symlinked marker: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _manifest_sha256(path: Path | None = None) -> str:
    manifest = Path(path or MANIFEST_PATH)
    try:
        if manifest.is_symlink() or not manifest.is_file():
            return ""
        return hashlib.sha256(manifest.read_bytes()).hexdigest()
    except OSError:
        return ""


def _validate_manifest(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise RuntimeError(f"Trusted CPU runtime manifest is missing: {path}")
    try:
        raw = path.read_bytes()
        text = raw.decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise RuntimeError(f"Could not read CPU runtime manifest: {exc}") from exc
    if (
        "--hash=sha256:" not in text
        or "faster-whisper==" not in text
        or "opencv-python-headless==" not in text
    ):
        raise RuntimeError("CPU runtime manifest is not hash-pinned for speech and vision")
    return hashlib.sha256(raw).hexdigest()


def _managed_root_owned(
    settings: Settings,
    *,
    base: Path | None = None,
    root: Path | None = None,
    marker_path: Path | None = None,
) -> tuple[bool, str | None]:
    base_path = Path(base) if base is not None else _storage_base(settings)
    if base_path.is_symlink():
        return False, f"Refusing symlinked storage location: {base_path}"
    root_path = Path(root) if root is not None else managed_root(settings)
    if not root_path.exists() and not root_path.is_symlink():
        return True, None
    if root_path.is_symlink() or not root_path.is_dir():
        return False, f"Managed runtime root is not a real directory: {root_path}"
    if has_symlink_component(root_path, base_path):
        return False, f"Managed runtime root escapes storage location: {root_path}"
    marker = _read_json(
        Path(marker_path) if marker_path is not None else root_path / MANAGED_ROOT_MARKER
    )
    if (
        marker.get("schema") == MANAGED_ROOT_SCHEMA
        and marker.get("kind") == "quickcuts-managed-runtimes"
    ):
        return True, None
    try:
        entries = list(root_path.iterdir())
    except OSError as exc:
        return False, f"Could not inspect managed runtime root: {exc}"
    if not entries:
        return True, None
    known = {"cpu-runtime", "rocm-whisper"}
    for entry in entries:
        if (
            entry.name not in known
            or entry.is_symlink()
            or not entry.is_dir()
            or not (
                (entry / RUNTIME_MARKER).is_file()
                or (entry / ".quickcuts-verified.json").is_file()
            )
        ):
            return (
                False,
                "Refusing to modify an unmarked runtime directory. "
                f"Move or remove {root_path} manually, or choose a different storage location.",
            )
    return True, None


def _ensure_managed_root(
    settings: Settings,
    *,
    base: Path | None = None,
    root: Path | None = None,
    marker_path: Path | None = None,
) -> Path:
    root_path = Path(root) if root is not None else managed_root(settings)
    base_path = Path(base) if base is not None else _storage_base(settings)
    marker = Path(marker_path) if marker_path is not None else root_path / MANAGED_ROOT_MARKER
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


def _cpu_runtime_dir_owned(final_dir: Path) -> bool:
    """Return True only for a real directory carrying our CPU runtime marker."""
    try:
        if final_dir.is_symlink() or not final_dir.is_dir():
            return False
        marker = _read_json(final_dir / RUNTIME_MARKER)
        return (
            marker.get("schema") == RUNTIME_SCHEMA
            and marker.get("kind") == RUNTIME_KIND
        )
    except OSError:
        return False


def _validate_final_target(
    settings: Settings,
    final_dir: Path,
    *,
    base: Path | None = None,
    root: Path | None = None,
    marker_path: Path | None = None,
) -> None:
    root_path = _ensure_managed_root(
        settings, base=base, root=root, marker_path=marker_path
    )
    expected = managed_runtime_dir(settings)
    try:
        same = os.path.abspath(str(final_dir)) == os.path.abspath(str(expected))
    except OSError:
        same = False
    if not same:
        raise RuntimeError(f"Refusing to modify non-managed runtime path: {final_dir}")
    if final_dir.is_symlink():
        raise RuntimeError(f"Refusing symlinked runtime directory: {final_dir}")
    if has_symlink_component(final_dir, root_path):
        raise RuntimeError(f"Runtime path escapes managed root: {final_dir}")
    if final_dir.exists():
        if not final_dir.is_dir():
            raise RuntimeError(f"Runtime path is not a directory: {final_dir}")
        if not _cpu_runtime_dir_owned(final_dir):
            raise RuntimeError(
                "Refusing to modify an unmarked CPU runtime directory: "
                f"{final_dir}. Move or remove it manually, or choose a different storage location."
            )


def _safe_remove_tree(path: Path | None, root: Path, *, prefix: str | None = None) -> bool:
    if path is None:
        return False
    try:
        if path.is_symlink() or not path.exists() or not path.is_dir():
            return False
        if os.path.abspath(str(path)) == os.path.abspath(str(root)):
            return False
        if not _is_within(path, root) or root.is_symlink():
            return False
        if prefix is not None and not path.name.startswith(prefix):
            return False
        shutil.rmtree(path)
        return True
    except OSError:
        return False


def _dir_size(path: Path) -> int:
    total = 0
    try:
        for root, _dirs, files in os.walk(path, followlinks=False):
            for name in files:
                try:
                    item = Path(root) / name
                    if not item.is_symlink():
                        total += item.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


def _existing_ancestor(path: Path) -> Path:
    candidate = Path(path)
    while not candidate.exists() and candidate.parent != candidate:
        candidate = candidate.parent
    return candidate


def _check_disk_space(root: Path) -> None:
    ancestor = _existing_ancestor(root)
    try:
        usage = shutil.disk_usage(ancestor)
        free = int(usage.free)
    except Exception as exc:
        raise RuntimeError(
            f"Could not determine free disk space for {root}: {exc}. "
            "Choose a writable storage location and retry."
        ) from exc
    required = CPU_RUNTIME_DISK_BYTES + CPU_RUNTIME_DOWNLOAD_BYTES + HEADROOM_BYTES
    if free < required:
        raise RuntimeError(
            f"Not enough free disk space at {root}: need {required} bytes, "
            f"only {free} bytes available. Free space or choose another storage location."
        )


def _resolve_pip_python() -> Path:
    if importlib.util.find_spec("pip") is not None:
        return Path(sys.executable)
    base_bin = Path(sys.base_prefix) / "bin"
    major, minor = sys.version_info[:2]
    candidates = (
        base_bin / f"python{major}.{minor}",
        base_bin / "python3",
        base_bin / "python",
    )
    executable = Path(sys.executable)
    executable_path = os.path.abspath(str(executable))
    seen: set[Path] = set()
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            resolved = candidate
        if resolved in seen:
            continue
        seen.add(resolved)
        if os.path.abspath(str(candidate)) == executable_path:
            continue
        try:
            proc = subprocess.run(
                [str(candidate), "-m", "pip", "--version"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
                stdin=subprocess.DEVNULL,
                env=env,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if proc.returncode == 0:
            return candidate
    raise RuntimeError(
        "No Python interpreter with pip was found in the current environment "
        "or its base prefix. Install pip in the active Python environment and retry."
    )


def _pip_download_command(python: Path, wheel_dir: Path, manifest: Path) -> list[str]:
    return [
        str(python), "-m", "pip", "download",
        "--no-cache-dir", "--progress-bar", "off",
        "--dest", str(wheel_dir),
        "--require-hashes",
        "--no-deps",
        "--only-binary=:all:",
        "--index-url", PYPI_INDEX_URL,
        "-r", str(manifest),
    ]


def _pip_install_command(
    python: Path, wheel_dir: Path, manifest: Path, target: Path
) -> list[str]:
    return [
        str(python), "-m", "pip", "install",
        "--no-index",
        "--find-links", str(wheel_dir),
        "--require-hashes",
        "--no-deps",
        "--no-cache-dir",
        "--no-compile",
        "--progress-bar", "off",
        "--target", str(target),
        "-r", str(manifest),
    ]


def _set_state(state: _CpuRuntimeState, **values: Any) -> None:
    with _lock:
        for key, value in values.items():
            setattr(state, key, value)


def _update_progress(
    state: _CpuRuntimeState,
    progress: float,
    *,
    downloaded: int | None = None,
    total: int | None = None,
    note: str | None = None,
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
        if note is not None:
            state.progress_note = note


def _set_phase(
    state: _CpuRuntimeState,
    phase: str,
    progress: float,
    *,
    note: str = "",
    total: int | None = None,
    downloaded: int | None = None,
) -> None:
    with _lock:
        state.phase = phase
        state.progress = max(state.progress, min(100.0, progress))
        state.progress_note = note
        if total is not None:
            state.total_bytes = max(0, int(total))
        if downloaded is not None:
            state.downloaded_bytes = max(0, int(downloaded))


def _is_current(key: str, state: _CpuRuntimeState) -> bool:
    with _lock:
        return _states.get(key) is state and not state.cancelled and not state.cancel_event.is_set()


def _check_current(key: str, state: _CpuRuntimeState) -> None:
    if state.cancel_event.is_set():
        raise _Cancelled()
    if not _is_current(key, state):
        raise _StaleAttempt("CPU runtime installation was superseded")


def _run_cancellable(
    cmd: list[str],
    *,
    env: dict[str, str],
    state: _CpuRuntimeState,
    key: str,
    log_path: Path,
    monitor_dir: Path | None = None,
    base_progress: float = 0.0,
    span_progress: float = 0.0,
    expected_bytes: int = 0,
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
                if not _is_current(key, state):
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=5)
                    raise _StaleAttempt("CPU runtime installation was superseded")
                if monitor_dir is not None and expected_bytes > 0 and span_progress > 0:
                    size = _dir_size(monitor_dir)
                    pct = min(1.0, size / expected_bytes)
                    _update_progress(
                        state,
                        base_progress + pct * span_progress,
                        downloaded=size,
                        note=progress_note,
                    )
                time.sleep(0.2)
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


def _sanitize_target(target: Path) -> None:
    target_resolved = target.resolve()
    for root, dirs, files in os.walk(target, followlinks=False):
        for name in list(dirs) + list(files):
            item = Path(root) / name
            if item.is_symlink():
                raise RuntimeError(
                    f"Installed CPU runtime contains a symlink, refusing activation: {item}"
                )
        for name in files:
            if name.endswith(".pth"):
                (Path(root) / name).unlink(missing_ok=True)
    if not _is_within(target, target_resolved):
        raise RuntimeError("Installed CPU runtime target escaped staging directory")


def _verify_target(target: Path) -> dict[str, Any]:
    env = dict(os.environ)
    env.update(
        {
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        }
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-c", _VERIFY_SCRIPT, str(target)],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
            stdin=subprocess.DEVNULL,
            env=env,
        )
    except Exception as exc:
        raise RuntimeError(f"CPU runtime verification could not run: {exc}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        tail = "\n".join(detail.splitlines()[-12:])
        raise RuntimeError(
            "Installed CPU runtime failed import verification"
            + (f": {tail}" if tail else "")
        )
    lines = (proc.stdout or "").strip().splitlines()
    try:
        payload = json.loads(lines[-1]) if lines else {}
    except ValueError as exc:
        raise RuntimeError("CPU runtime verification returned invalid output") from exc
    if not isinstance(payload, dict) or not payload.get("ok"):
        raise RuntimeError("CPU runtime verification did not report success")
    return payload


def _append_runtime_path(site_packages: Path, root: Path, final_dir: Path) -> bool:
    try:
        if root.is_symlink() or final_dir.is_symlink() or site_packages.is_symlink():
            return False
        if not root.is_dir() or not final_dir.is_dir() or not site_packages.is_dir():
            return False
        if not _is_within(final_dir, root) or not _is_within(site_packages, final_dir):
            return False
        if has_symlink_component(final_dir, root):
            return False
        if has_symlink_component(site_packages, final_dir):
            return False
        path = os.path.abspath(str(site_packages))
        if path in sys.path:
            return True
        # Append, never prepend: bundled and existing development libraries keep
        # precedence, while missing speech/vision modules resolve from here.
        sys.path.append(path)
        importlib.invalidate_caches()
        return True
    except OSError:
        return False


def _verified_marker(settings: Settings) -> dict[str, Any] | None:
    try:
        base = _storage_base(settings)
        root = managed_root(settings)
        final = managed_runtime_dir(settings)
        site = final / "site-packages"
        if base.is_symlink() or root.is_symlink() or final.is_symlink() or site.is_symlink():
            return None
        if not root.is_dir() or not final.is_dir() or not site.is_dir():
            return None
        if has_symlink_component(final, root) or has_symlink_component(site, final):
            return None
        marker = _read_json(final / RUNTIME_MARKER)
        if marker.get("schema") != RUNTIME_SCHEMA or marker.get("kind") != RUNTIME_KIND:
            return None
        manifest_sha = _manifest_sha256()
        if not manifest_sha or marker.get("manifestSha256") != manifest_sha:
            return None
        for package in _REQUIRED_PACKAGES:
            if not (site / package).exists():
                return None
        return marker
    except OSError:
        return None


def activate_cpu_runtime(settings: Settings) -> bool:
    """Safely append a verified managed CPU runtime to ``sys.path``."""
    try:
        if _verified_marker(settings) is None:
            return False
        return _append_runtime_path(
            managed_site_packages(settings),
            managed_root(settings),
            managed_runtime_dir(settings),
        )
    except Exception:
        return False


def _snapshot_from_settings(settings: Settings, attempt_id: str) -> _InstallSnapshot:
    base = _storage_base(settings)
    root = managed_root(settings)
    return _InstallSnapshot(
        attempt_id=attempt_id,
        base=base,
        root=root,
        root_marker=root / MANAGED_ROOT_MARKER,
        final_dir=managed_runtime_dir(settings),
        site_packages=managed_site_packages(settings),
        staging_dir=root / f".cpu-runtime-{attempt_id[:10]}",
        backup_dir=root / f".cpu-runtime-old-{attempt_id[:8]}",
        manifest_path=MANIFEST_PATH,
    )


def _cleanup_staging(
    snapshot: _InstallSnapshot | None, state: _CpuRuntimeState | None = None
) -> None:
    if snapshot is None:
        return
    if state is not None and state.staging_dir != snapshot.staging_dir:
        return
    _safe_remove_tree(snapshot.staging_dir, snapshot.root, prefix=".cpu-runtime-")
    if state is not None:
        _set_state(state, staging_dir=None)


def _activate_staged(
    settings: Settings,
    state: _CpuRuntimeState,
    snapshot: _InstallSnapshot,
    staging: Path,
) -> None:
    final = snapshot.final_dir
    _validate_final_target(
        settings,
        final,
        base=snapshot.base,
        root=snapshot.root,
        marker_path=snapshot.root_marker,
    )
    backup = snapshot.backup_dir
    if final.exists():
        if final.is_symlink() or not final.is_dir():
            raise RuntimeError(f"Refusing to replace invalid runtime path: {final}")
        if not _cpu_runtime_dir_owned(final):
            raise RuntimeError(f"Refusing to replace unmarked CPU runtime directory: {final}")
        if backup.exists() or backup.is_symlink():
            raise RuntimeError(
                f"Refusing to overwrite existing runtime backup path: {backup}"
            )
        final.rename(backup)
        _set_state(state, backup_dir=backup)
    try:
        staging.rename(final)
    except Exception:
        if backup.exists() and not final.exists():
            backup.rename(final)
            _set_state(state, backup_dir=None)
        raise
    _set_state(state, staging_dir=None)
    try:
        if not _append_runtime_path(final / "site-packages", snapshot.root, final):
            raise RuntimeError("Could not activate verified CPU runtime path")
    except Exception:
        if (
            final.is_dir()
            and not final.is_symlink()
            and _is_within(final, snapshot.root)
            and _cpu_runtime_dir_owned(final)
        ):
            shutil.rmtree(final, ignore_errors=True)
        if backup.exists() and not final.exists():
            backup.rename(final)
            _set_state(state, backup_dir=None)
        raise
    if backup.exists():
        _safe_remove_tree(backup, snapshot.root, prefix=".cpu-runtime-old-")
        _set_state(state, backup_dir=None)


def _worker(
    settings: Settings,
    key: str,
    state: _CpuRuntimeState,
    snapshot: _InstallSnapshot,
) -> None:
    staging = snapshot.staging_dir
    try:
        _check_current(key, state)
        _validate_final_target(
            settings,
            snapshot.final_dir,
            base=snapshot.base,
            root=snapshot.root,
            marker_path=snapshot.root_marker,
        )
        _ensure_managed_root(
            settings,
            base=snapshot.base,
            root=snapshot.root,
            marker_path=snapshot.root_marker,
        )
        manifest_sha = _validate_manifest(snapshot.manifest_path)
        _check_disk_space(snapshot.root)
        _check_current(key, state)

        if staging.exists() or staging.is_symlink():
            raise RuntimeError(
                f"Refusing to overwrite existing CPU runtime staging path: {staging}"
            )
        staging.mkdir(parents=True, exist_ok=False)
        _set_state(state, staging_dir=staging)
        target = staging / "site-packages"
        wheel_dir = staging / "wheels"
        tmp_dir = staging / "tmp"
        target.mkdir(parents=True, exist_ok=True)
        wheel_dir.mkdir(parents=True, exist_ok=True)
        tmp_dir.mkdir(parents=True, exist_ok=True)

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
        log = staging / "install.log"
        pip_python = _resolve_pip_python()
        _set_phase(
            state,
            "downloading",
            2.0,
            note="Downloading verified CPU runtime wheels",
            total=CPU_RUNTIME_DOWNLOAD_BYTES,
            downloaded=0,
        )
        _run_cancellable(
            _pip_download_command(pip_python, wheel_dir, snapshot.manifest_path),
            env=env,
            state=state,
            key=key,
            log_path=log,
            monitor_dir=wheel_dir,
            base_progress=2.0,
            span_progress=58.0,
            expected_bytes=CPU_RUNTIME_DOWNLOAD_BYTES,
            progress_note="Downloading verified CPU runtime wheels",
        )
        _check_current(key, state)
        _set_phase(
            state,
            "installing",
            62.0,
            note="Installing verified CPU runtime wheels into staged target",
        )
        _run_cancellable(
            _pip_install_command(
                pip_python, wheel_dir, snapshot.manifest_path, target
            ),
            env=env,
            state=state,
            key=key,
            log_path=log,
        )
        _check_current(key, state)
        _sanitize_target(target)
        shutil.rmtree(wheel_dir, ignore_errors=True)
        shutil.rmtree(tmp_dir, ignore_errors=True)
        _set_phase(
            state,
            "verifying",
            85.0,
            note="Verifying speech and vision imports in isolated subprocess",
        )
        info = _verify_target(target)
        _check_current(key, state)
        marker = {
            "schema": RUNTIME_SCHEMA,
            "kind": RUNTIME_KIND,
            "manifestSha256": manifest_sha,
            "createdAt": time.time(),
            "verifiedAt": time.time(),
            "python": sys.version.split()[0],
            "packages": info,
        }
        _write_json_atomic(staging / RUNTIME_MARKER, marker)
        _set_phase(
            state,
            "activating",
            95.0,
            note="Activating verified CPU runtime",
        )
        _activate_staged(settings, state, snapshot, staging)
        with _lock:
            state.active = False
            state.proc = None
            state.progress = 100.0
            state.phase = "ready"
            state.progress_note = "CPU runtime ready"
            state.error = None
            state.cancelled = False
    except _Cancelled:
        _cleanup_staging(snapshot, state)
        with _lock:
            state.active = False
            state.proc = None
            state.cancelled = True
            state.error = None
            state.phase = "cancelled"
            state.progress_note = "CPU runtime installation cancelled"
    except _StaleAttempt:
        _cleanup_staging(snapshot, state)
        with _lock:
            state.active = False
            state.proc = None
    except Exception as exc:
        _cleanup_staging(snapshot, state)
        with _lock:
            state.active = False
            state.proc = None
            state.error = str(exc) or exc.__class__.__name__
            state.phase = "error"
            state.progress_note = ""
    finally:
        with _lock:
            state.active = False
            state.proc = None


def start_cpu_runtime_install(settings: Settings) -> None:
    settings.ensure_dirs()
    key = _key(settings)
    with _lock:
        existing = _states.get(key)
        if existing is not None and (
            existing.active
            or (existing.thread is not None and existing.thread.is_alive())
        ):
            return
        attempt_id = uuid.uuid4().hex
        snapshot = _snapshot_from_settings(settings, attempt_id)
        state = _CpuRuntimeState(
            attempt_id=attempt_id,
            key=key,
            active=True,
            phase="preparing",
            progress_note="Preparing CPU runtime installation",
            snapshot=snapshot,
        )
        _states[key] = state
        thread = threading.Thread(
            target=_worker,
            args=(settings, key, state, snapshot),
            name="cpu-runtime-install",
            daemon=True,
        )
        state.thread = thread
    try:
        thread.start()
    except Exception as exc:
        with _lock:
            state.error = f"Could not start CPU runtime installation: {exc}"
            state.phase = "error"
            state.thread = None
            state.active = False


def cancel_cpu_runtime_install(settings: Settings) -> None:
    key = _key(settings)
    with _lock:
        state = _states.get(key)
        if state is None:
            return
        if not state.active and (state.thread is None or not state.thread.is_alive()):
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


def cpu_runtime_status(settings: Settings) -> dict[str, Any]:
    key = _key(settings)
    with _lock:
        state = _states.get(key)
        busy = bool(
            state is not None
            and (state.active or (state.thread is not None and state.thread.is_alive()))
        )
        if busy and state is not None:
            return {
                "status": "installing",
                "ready": False,
                "message": state.progress_note or "Installing CPU runtime...",
                "phase": state.phase,
                "progress": round(state.progress, 1),
                "progressNote": state.progress_note,
                "downloadedBytes": state.downloaded_bytes,
                "totalBytes": state.total_bytes,
                "error": None,
                "cancellable": True,
                "runtime": {
                    "path": str(managed_runtime_dir(settings)),
                    "sitePackages": str(managed_site_packages(settings)),
                    "manifestSha256": _manifest_sha256(),
                },
            }
        if state is not None and state.cancelled:
            return {
                "status": "cancelled",
                "ready": False,
                "message": "CPU runtime installation was cancelled.",
                "phase": "cancelled",
                "progress": round(state.progress, 1),
                "progressNote": state.progress_note,
                "downloadedBytes": state.downloaded_bytes,
                "totalBytes": state.total_bytes,
                "error": None,
                "cancellable": False,
                "runtime": {
                    "path": str(managed_runtime_dir(settings)),
                    "sitePackages": str(managed_site_packages(settings)),
                    "manifestSha256": _manifest_sha256(),
                },
            }
        if state is not None and state.error:
            return {
                "status": "error",
                "ready": False,
                "message": state.error,
                "phase": "error",
                "progress": round(state.progress, 1),
                "progressNote": state.progress_note,
                "downloadedBytes": state.downloaded_bytes,
                "totalBytes": state.total_bytes,
                "error": state.error,
                "cancellable": False,
                "runtime": {
                    "path": str(managed_runtime_dir(settings)),
                    "sitePackages": str(managed_site_packages(settings)),
                    "manifestSha256": _manifest_sha256(),
                },
            }

    marker = _verified_marker(settings)
    runtime_info = {
        "path": str(managed_runtime_dir(settings)),
        "sitePackages": str(managed_site_packages(settings)),
        "manifestSha256": _manifest_sha256(),
    }
    if marker is not None:
        return {
            "status": "ready",
            "ready": True,
            "message": "CPU runtime is ready.",
            "phase": "ready",
            "progress": 100.0,
            "progressNote": "CPU runtime ready",
            "downloadedBytes": CPU_RUNTIME_DOWNLOAD_BYTES,
            "totalBytes": CPU_RUNTIME_DOWNLOAD_BYTES,
            "error": None,
            "cancellable": False,
            "runtime": runtime_info,
        }
    final = managed_runtime_dir(settings)
    if final.exists() or final.is_symlink():
        return {
            "status": "error",
            "ready": False,
            "message": "CPU runtime is present but failed verification. Reinstall to repair.",
            "phase": "error",
            "progress": 0.0,
            "progressNote": "",
            "downloadedBytes": 0,
            "totalBytes": CPU_RUNTIME_DOWNLOAD_BYTES,
            "error": "CPU runtime is present but failed verification. Reinstall to repair.",
            "cancellable": False,
            "runtime": runtime_info,
        }
    return {
        "status": "missing",
        "ready": False,
        "message": "CPU runtime is not installed.",
        "phase": "missing",
        "progress": 0.0,
        "progressNote": "",
        "downloadedBytes": 0,
        "totalBytes": CPU_RUNTIME_DOWNLOAD_BYTES,
        "error": None,
        "cancellable": False,
        "runtime": runtime_info,
    }
