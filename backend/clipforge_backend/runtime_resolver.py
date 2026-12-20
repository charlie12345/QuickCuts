"""Shared ROCm runtime path and selection logic.

Every part of QuickCuts that needs to know which Python runtime provides ROCm
PyTorch + Whisper (GPU setup, readiness checks, transcription backend
selection, persistent worker creation, hardware diagnostics and runtime
recovery) must go through :func:`resolve_runtime`.  This keeps the runtime
that setup verified and the runtime used for actual transcription identical,
including the case where an externally configured runtime is broken but a
valid QuickCuts-managed runtime exists.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .config import Settings

_HELPER = Path(__file__).resolve().parent / "transcription" / "_whisper_rocm_worker.py"
_PROBE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_PROBE_LOCK = threading.Lock()
PROBE_TTL_SECONDS = 10.0


def storage_base(settings: Settings) -> Path:
    root = getattr(settings, "storage_root", None)
    if root:
        return Path(root).expanduser()
    return Path(settings.data_dir).expanduser()


def managed_root(settings: Settings) -> Path:
    return storage_base(settings) / "runtimes"


def managed_runtime_dir(settings: Settings) -> Path:
    return managed_root(settings) / "rocm-whisper"


def managed_runtime_python(settings: Settings) -> Path:
    return managed_runtime_dir(settings) / "bin" / "python3.12"


def runtime_python(settings: Settings) -> Path:
    return Path(settings.rocm_python).expanduser()


def runtime_dir(settings: Settings) -> Path:
    python = runtime_python(settings)
    if python.parent.name == "bin":
        return python.parent.parent
    return managed_runtime_dir(settings)


def model_path(settings: Settings, model: str | None = None) -> Path:
    name = model or settings.whisper_model
    return Path(settings.whisper_rocm_cache_dir).expanduser() / f"{name}.pt"


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def has_symlink_component(path: Path, stop: Path) -> bool:
    """Return True if any component from stop (exclusive) to path is a symlink."""
    try:
        stop_resolved = stop.resolve()
        current = path
        chain: list[Path] = []
        while True:
            chain.append(current)
            if current == stop or current.parent == current:
                break
            current = current.parent
        for item in reversed(chain):
            if item == stop:
                continue
            if item.is_symlink():
                return True
        if not _is_within(path, stop_resolved):
            return True
    except OSError:
        return True
    return False


def runtime_kind(
    settings: Settings,
    python: Path | None = None,
    *,
    managed_python: Path | None = None,
    managed_root_path: Path | None = None,
) -> str:
    candidate = Path(python or runtime_python(settings)).expanduser()
    expected = Path(managed_python or managed_runtime_python(settings))
    try:
        same = os.path.abspath(str(candidate)) == os.path.abspath(str(expected))
    except OSError:
        same = False
    if not same:
        return "external"
    root = Path(managed_root_path or managed_root(settings))
    if root.is_symlink() or has_symlink_component(candidate, root):
        return "unsafe-managed"
    return "managed"


def worker_env(settings: Settings) -> dict[str, str]:
    env = dict(os.environ)
    # Do not rewrite HIP_VISIBLE_DEVICES: workers select the requested device
    # explicitly with cuda:<index>, so remapping visible devices would make a
    # valid multi-GPU index point at a nonexistent device.
    env.setdefault("PYTHONNOUSERSITE", "1")
    # Limit crash dumps from GPU/runtime faults during worker execution.
    env["HSA_DISABLE_COREDUMP_ON_EXCEPTION"] = "1"
    env["HSA_ENABLE_LIGHTWEIGHT_COREDUMP"] = "0"
    # OpenAI Whisper shells out to a bare "ffmpeg" binary when decoding audio.
    # In a production install FFmpeg may only exist in QuickCuts' managed
    # engines folder (not on PATH), so expose the configured binary's folder.
    ffmpeg = settings.ffmpeg_bin
    resolved = shutil.which(ffmpeg) or ffmpeg
    try:
        ffmpeg_path = Path(resolved).expanduser()
        if ffmpeg_path.is_absolute() and ffmpeg_path.parent.is_dir():
            current = env.get("PATH", "")
            parent = str(ffmpeg_path.parent)
            parts = current.split(os.pathsep) if current else []
            if parent not in parts:
                env["PATH"] = parent + (os.pathsep + current if current else "")
    except OSError:
        pass
    return env


def clear_probe_cache() -> None:
    with _PROBE_LOCK:
        _PROBE_CACHE.clear()


def probe_python(
    python: Path,
    settings: Settings,
    *,
    use_cache: bool = True,
    helper: Path | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    if not python.is_file() or not os.access(python, os.X_OK):
        return {"ok": False, "error": f"ROCm runtime Python not found: {python}"}
    helper_path = Path(helper or _HELPER)
    key = f"{python}:{settings.rocm_device}:{helper_path}"
    now = time.monotonic()
    if use_cache:
        with _PROBE_LOCK:
            cached = _PROBE_CACHE.get(key)
        if cached is not None and now - cached[0] < PROBE_TTL_SECONDS:
            return dict(cached[1])
    try:
        proc = subprocess.run(
            [str(python), str(helper_path), "--probe"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
            stdin=subprocess.DEVNULL,
            env=env or worker_env(settings),
        )
        if proc.returncode != 0:
            result = {
                "ok": False,
                "error": (proc.stderr or proc.stdout or "").strip() or "probe failed",
            }
        else:
            lines = proc.stdout.strip().splitlines()
            result = json.loads(lines[-1]) if lines else {"ok": False, "error": "empty probe output"}
    except Exception as exc:
        result = {"ok": False, "error": str(exc)}
    with _PROBE_LOCK:
        _PROBE_CACHE[key] = (now, dict(result))
    return result


def _usable(probe: dict[str, Any]) -> bool:
    return bool(probe.get("ok") and int(probe.get("gpuCount") or 0) > 0)


@dataclass(frozen=True)
class RuntimeResolution:
    python: Path
    kind: str
    configured_python: Path
    configured_kind: str
    managed_python: Path
    managed_kind: str
    probe: dict[str, Any]
    ok: bool
    error: str | None

    @property
    def external(self) -> bool:
        return self.kind == "external"

    @property
    def runtime_dir(self) -> Path:
        if self.python.parent.name == "bin":
            return self.python.parent.parent
        return self.python.parent

    def describe(self) -> dict[str, Any]:
        return {
            "python": str(self.python),
            "path": str(self.runtime_dir),
            "kind": self.kind,
            "external": self.external,
            "configuredPython": str(self.configured_python),
            "configuredKind": self.configured_kind,
            "managedPython": str(self.managed_python),
            "ok": self.ok,
            "error": self.error,
            "torch": self.probe.get("torch"),
            "hip": self.probe.get("hip"),
            "gpuCount": int(self.probe.get("gpuCount") or 0),
            "devices": self.probe.get("devices") or [],
        }


def resolve_runtime(
    settings: Settings,
    *,
    use_cache: bool = True,
    probe: Callable[..., dict[str, Any]] | None = None,
    helper: Path | None = None,
    env: dict[str, str] | None = None,
    configured_python: Path | None = None,
    managed_python: Path | None = None,
    configured_kind: str | None = None,
    managed_kind: str | None = None,
    managed_root_path: Path | None = None,
    device_index: str | None = None,
) -> RuntimeResolution:
    """Resolve the runtime that should actually be used for ROCm Whisper.

    Preference order:
    1. The configured runtime when it is safe and passes a real GPU probe.
    2. A valid QuickCuts-managed runtime when the configured runtime is
       external and unusable (or missing).
    3. Otherwise the configured runtime with its error, so callers can report
       an actionable failure without ever modifying an external runtime.
    """
    configured = Path(configured_python or runtime_python(settings)).expanduser()
    managed = Path(managed_python or managed_runtime_python(settings)).expanduser()
    root = Path(managed_root_path or managed_root(settings))
    ckind = configured_kind or runtime_kind(
        settings, configured, managed_python=managed, managed_root_path=root
    )
    mkind = managed_kind or runtime_kind(
        settings, managed, managed_python=managed, managed_root_path=root
    )
    if device_index is not None:
        # Probe output does not depend on the selected index, but cache keys
        # should still reflect the settings used for the probe.
        pass

    def _probe(py: Path, kind: str) -> dict[str, Any]:
        if kind == "unsafe-managed":
            return {"ok": False, "error": f"Refusing unsafe managed runtime path: {py}"}
        if not py.is_file() or not os.access(py, os.X_OK):
            return {"ok": False, "error": f"ROCm runtime Python not found: {py}"}
        if probe is not None:
            return probe(py, settings, use_cache=use_cache)
        return probe_python(
            py, settings, use_cache=use_cache, helper=helper, env=env
        )

    cprobe = _probe(configured, ckind)
    if _usable(cprobe):
        return RuntimeResolution(
            python=configured,
            kind=ckind,
            configured_python=configured,
            configured_kind=ckind,
            managed_python=managed,
            managed_kind=mkind,
            probe=cprobe,
            ok=True,
            error=None,
        )

    if ckind == "external" and os.path.abspath(str(managed)) != os.path.abspath(str(configured)):
        mprobe = _probe(managed, mkind)
        if _usable(mprobe):
            return RuntimeResolution(
                python=managed,
                kind="managed",
                configured_python=configured,
                configured_kind=ckind,
                managed_python=managed,
                managed_kind=mkind,
                probe=mprobe,
                ok=True,
                error=None,
            )
        # If the configured external runtime is missing entirely, report the
        # managed runtime's state because that is the runtime QuickCuts owns
        # and can repair.
        if not configured.exists() and managed.exists():
            return RuntimeResolution(
                python=managed,
                kind="managed",
                configured_python=configured,
                configured_kind=ckind,
                managed_python=managed,
                managed_kind=mkind,
                probe=mprobe,
                ok=False,
                error=str(mprobe.get("error") or "ROCm runtime is not usable"),
            )

    error = str(cprobe.get("error") or "ROCm runtime is not usable")
    if ckind == "unsafe-managed":
        error = f"Refusing unsafe managed runtime path: {configured}"
    return RuntimeResolution(
        python=configured,
        kind=ckind,
        configured_python=configured,
        configured_kind=ckind,
        managed_python=managed,
        managed_kind=mkind,
        probe=cprobe,
        ok=False,
        error=error,
    )
