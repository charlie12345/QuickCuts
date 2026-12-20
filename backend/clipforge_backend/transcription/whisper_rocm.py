"""ROCm GPU transcription backend using PyTorch + OpenAI Whisper.

Inference runs in an isolated Python runtime so the main backend environment
never needs to import ROCm PyTorch.  A persistent worker process keeps the
selected Whisper model loaded in GPU memory between jobs, unloads it after a
configurable idle period, switches models on demand, and is restarted
automatically after cancellation or a crash.
"""

from __future__ import annotations

import atexit
import collections
import hashlib
import json
import os
import queue
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from .. import runtime_resolver
from ..config import Settings
from ..errors import CancelledError, PipelineError
from .base import Segment, TranscriptionBackend, Word

_HELPER = Path(__file__).with_name("_whisper_rocm_worker.py")
_PROBE_CACHE: dict[str, tuple[float, dict]] = {}
_PROBE_LOCK = threading.Lock()
_MODEL_DIGEST_CACHE: dict[tuple[str, int, int], str] = {}
_MODEL_DIGEST_LOCK = threading.Lock()


class _WorkerCrashed(PipelineError):
    """The persistent GPU worker exited unexpectedly."""


class _RocmWorker:
    def __init__(
        self,
        *,
        python: str,
        cache_dir: str,
        device_index: str,
        env: dict[str, str],
        idle_unload_sec: int,
    ) -> None:
        self.python = python
        self.cache_dir = cache_dir
        self.device_index = device_index
        self.env = env
        self.idle_unload_sec = idle_unload_sec
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[str] | None = None
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._stderr: collections.deque[str] = collections.deque(maxlen=60)
        self._reader: threading.Thread | None = None
        self._stderr_reader: threading.Thread | None = None
        self._request_id = 0
        self._loaded_model: str | None = None
        self._last_used = time.monotonic()
        self._cold_starts = 0
        self._warm_starts = 0
        self._last_load_seconds = 0.0
        self._last_transcribe_seconds = 0.0
        self._last_error: str | None = None

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _stderr_text(self) -> str:
        return "\n".join(self._stderr).strip()

    def _start_locked(self) -> None:
        if self.alive:
            return
        self._stop_locked()
        self._lines = queue.Queue()
        self._stderr.clear()
        cmd = [
            self.python,
            str(_HELPER),
            "--serve",
            "--cache-dir", self.cache_dir,
            "--device-index", self.device_index,
        ]
        try:
            self._proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                env=self.env,
            )
        except OSError as exc:
            self._proc = None
            raise PipelineError(f"Failed to start ROCm transcription worker: {exc}") from exc
        proc = self._proc

        def read_stdout() -> None:
            try:
                assert proc.stdout is not None
                for line in proc.stdout:
                    self._lines.put(line)
            except Exception:
                pass
            finally:
                self._lines.put(None)

        def read_stderr() -> None:
            try:
                assert proc.stderr is not None
                for line in proc.stderr:
                    self._stderr.append(line.rstrip())
            except Exception:
                pass

        self._reader = threading.Thread(target=read_stdout, name="rocm-worker-stdout", daemon=True)
        self._stderr_reader = threading.Thread(target=read_stderr, name="rocm-worker-stderr", daemon=True)
        self._reader.start()
        self._stderr_reader.start()
        self._loaded_model = None
        self._last_used = time.monotonic()

    def _stop_locked(self) -> None:
        proc = self._proc
        self._proc = None
        self._loaded_model = None
        if proc is None:
            return
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except OSError:
            pass
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=3)
                except Exception:
                    pass
        for thread in (self._reader, self._stderr_reader):
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=1.0)
        self._reader = None
        self._stderr_reader = None

    def _request_locked(
        self,
        payload: dict[str, Any],
        *,
        cancel: threading.Event | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        self._start_locked()
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise _WorkerCrashed("ROCm worker is not running")
        self._request_id += 1
        request_id = self._request_id
        request = dict(payload)
        request["id"] = request_id
        try:
            proc.stdin.write(json.dumps(request) + "\n")
            proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            detail = self._stderr_text()
            self._stop_locked()
            raise _WorkerCrashed(
                f"ROCm worker pipe failed: {detail or exc}"
            ) from exc
        started = time.monotonic()
        while True:
            if cancel is not None and cancel.is_set():
                self._stop_locked()
                raise CancelledError("Transcription cancelled")
            if timeout is not None and time.monotonic() - started > timeout:
                self._stop_locked()
                raise PipelineError("ROCm worker did not respond in time")
            try:
                line = self._lines.get(timeout=0.1)
            except queue.Empty:
                continue
            if line is None:
                detail = self._stderr_text()
                self._stop_locked()
                raise _WorkerCrashed(
                    f"ROCm transcription worker exited unexpectedly: {detail or 'no output'}"
                )
            line = line.strip()
            if not line:
                continue
            try:
                response = json.loads(line)
            except ValueError:
                continue
            if response.get("id") != request_id:
                continue
            if not response.get("ok"):
                error = str(response.get("error") or "ROCm transcription failed")
                self._last_error = error
                if "out of memory" in error.lower():
                    raise PipelineError(
                        "GPU ran out of memory during transcription. "
                        "Try a smaller model or switch transcription to CPU."
                    )
                raise PipelineError(f"ROCm transcription failed: {error}")
            self._last_error = None
            return response

    def transcribe(
        self,
        audio: Path,
        model: str,
        cancel: threading.Event | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if cancel is not None and cancel.is_set():
                raise CancelledError("Transcription cancelled")
            started = time.perf_counter()
            response = self._request_locked(
                {"cmd": "transcribe", "audio": str(audio), "model": model},
                cancel=cancel,
            )
            elapsed = time.perf_counter() - started
            cold = bool(response.get("coldStart"))
            if cold:
                self._cold_starts += 1
            else:
                self._warm_starts += 1
            self._loaded_model = str(response.get("model") or model)
            self._last_load_seconds = float(response.get("loadSeconds") or 0.0)
            self._last_transcribe_seconds = float(
                response.get("transcribeSeconds") or max(0.0, elapsed - self._last_load_seconds)
            )
            self._last_used = time.monotonic()
            return response

    def unload_if_idle(self, now: float) -> None:
        if self.idle_unload_sec <= 0:
            return
        if not self._lock.acquire(blocking=False):
            return
        try:
            if (
                self.alive
                and self._loaded_model is not None
                and now - self._last_used >= self.idle_unload_sec
            ):
                try:
                    self._request_locked({"cmd": "unload"}, timeout=10.0)
                except Exception:
                    self._stop_locked()
                self._loaded_model = None
        finally:
            self._lock.release()

    def status(self) -> dict[str, Any]:
        acquired = self._lock.acquire(timeout=0.05)
        try:
            return {
                "alive": self.alive,
                "busy": not acquired,
                "loaded": self._loaded_model is not None,
                "loadedModel": self._loaded_model,
                "idleUnloadSec": self.idle_unload_sec,
                "coldStarts": self._cold_starts,
                "warmStarts": self._warm_starts,
                "lastLoadSeconds": round(self._last_load_seconds, 4),
                "lastTranscribeSeconds": round(self._last_transcribe_seconds, 4),
                "lastError": self._last_error,
            }
        finally:
            if acquired:
                self._lock.release()

    def shutdown(self) -> None:
        with self._lock:
            if self.alive:
                try:
                    self._request_locked({"cmd": "shutdown"}, timeout=3.0)
                except Exception:
                    pass
            self._stop_locked()


_WORKERS: dict[tuple[str, str, str], _RocmWorker] = {}
_WORKERS_LOCK = threading.Lock()
_MONITOR_STARTED = False


def _worker_key(settings: Settings, python: str | Path | None = None) -> tuple[str, str, str]:
    resolved_python = (
        Path(python).expanduser() if python is not None else _resolve(settings).python
    )
    return (
        str(resolved_python),
        str(Path(settings.whisper_rocm_cache_dir).expanduser()),
        str(settings.rocm_device),
    )


def _worker_env(settings: Settings) -> dict[str, str]:
    return runtime_resolver.worker_env(settings)


def _resolve(settings: Settings):
    return runtime_resolver.resolve_runtime(
        settings,
        use_cache=True,
        helper=_HELPER,
        env=_worker_env(settings),
    )


def _monitor_workers() -> None:
    while True:
        time.sleep(1.0)
        with _WORKERS_LOCK:
            workers = list(_WORKERS.values())
        now = time.monotonic()
        for worker in workers:
            try:
                worker.unload_if_idle(now)
            except Exception:
                pass


def _get_worker(settings: Settings) -> _RocmWorker:
    global _MONITOR_STARTED
    resolution = _resolve(settings)
    key = _worker_key(settings, resolution.python)
    with _WORKERS_LOCK:
        worker = _WORKERS.get(key)
        if worker is None:
            worker = _RocmWorker(
                python=str(Path(resolution.python).expanduser()),
                cache_dir=str(Path(settings.whisper_rocm_cache_dir).expanduser()),
                device_index=str(settings.rocm_device),
                env=_worker_env(settings),
                idle_unload_sec=int(settings.rocm_idle_unload_sec),
            )
            _WORKERS[key] = worker
        else:
            worker.idle_unload_sec = int(settings.rocm_idle_unload_sec)
        if not _MONITOR_STARTED:
            _MONITOR_STARTED = True
            threading.Thread(target=_monitor_workers, name="rocm-idle-monitor", daemon=True).start()
    return worker


def _peek_worker(settings: Settings) -> _RocmWorker | None:
    with _WORKERS_LOCK:
        return _WORKERS.get(_worker_key(settings))


def shutdown_all_workers() -> None:
    with _WORKERS_LOCK:
        workers = list(_WORKERS.values())
        _WORKERS.clear()
    for worker in workers:
        try:
            worker.shutdown()
        except Exception:
            pass


atexit.register(shutdown_all_workers)


class WhisperRocmBackend(TranscriptionBackend):
    name = "whisper-rocm"
    device_kind = "gpu"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @property
    def python(self) -> str:
        return str(_resolve(self.settings).python)

    def _model_path(self, model: str | None = None) -> Path:
        name = model or self.settings.whisper_model
        return Path(self.settings.whisper_rocm_cache_dir) / f"{name}.pt"

    def _model_present(self, model: str | None = None) -> bool:
        path = self._model_path(model)
        try:
            if not path.is_file():
                return False
            stat = path.stat()
            if stat.st_size <= 0:
                return False
            from .. import gpu_setup

            selected = model or self.settings.whisper_model
            info = gpu_setup.WHISPER_MODELS.get(selected)
            if info and stat.st_size != int(info["size"]):
                return False
            expected_sha = gpu_setup._model_expected_sha(selected)
            if expected_sha:
                cache_key = (str(path), int(stat.st_size), int(stat.st_mtime_ns))
                with _MODEL_DIGEST_LOCK:
                    digest = _MODEL_DIGEST_CACHE.get(cache_key)
                if digest is None:
                    hasher = hashlib.sha256()
                    with path.open("rb") as handle:
                        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                            hasher.update(chunk)
                    digest = hasher.hexdigest()
                    with _MODEL_DIGEST_LOCK:
                        _MODEL_DIGEST_CACHE[cache_key] = digest
                if digest.lower() != expected_sha.lower():
                    return False
            return True
        except OSError:
            return False

    def _resolve(self):
        return _resolve(self.settings)

    def _run_probe(self) -> dict:
        return dict(self._resolve().probe)

    def _env(self) -> dict[str, str]:
        return _worker_env(self.settings)

    def is_available(self) -> bool:
        resolution = self._resolve()
        return bool(resolution.ok and self._model_present())

    def status(self) -> dict:
        resolution = self._resolve()
        probe = resolution.probe
        model_path = self._model_path()
        model_present = self._model_present()
        gpu_ok = bool(resolution.ok)
        error = resolution.error
        if gpu_ok and not model_present:
            error = (
                f"Whisper model '{self.settings.whisper_model}' is not downloaded "
                "for GPU transcription"
            )
        worker = _peek_worker(self.settings)
        worker_status = worker.status() if worker is not None else {
            "alive": False,
            "busy": False,
            "loaded": False,
            "loadedModel": None,
            "idleUnloadSec": int(self.settings.rocm_idle_unload_sec),
            "coldStarts": 0,
            "warmStarts": 0,
            "lastLoadSeconds": 0.0,
            "lastTranscribeSeconds": 0.0,
            "lastError": None,
        }
        return {
            "name": self.name,
            "device": "rocm",
            "available": bool(gpu_ok and model_present),
            "python": str(resolution.python),
            "runtimeKind": resolution.kind,
            "external": resolution.external,
            "configuredPython": str(resolution.configured_python),
            "managedPython": str(resolution.managed_python),
            "gpuCount": probe.get("gpuCount", 0),
            "devices": probe.get("devices", []),
            "error": error,
            "model": self.settings.whisper_model,
            "modelPath": str(model_path),
            "modelPresent": model_present,
            "deviceIndex": self.settings.rocm_device,
            "idleUnloadSec": int(self.settings.rocm_idle_unload_sec),
            "worker": worker_status,
        }

    def transcribe(
        self,
        audio: Path,
        *,
        model: str,
        cancel: threading.Event | None = None,
    ) -> list[Segment]:
        if cancel is not None and cancel.is_set():
            raise CancelledError("Transcription cancelled")
        resolution = self._resolve()
        runtime_python = Path(resolution.python)
        if not runtime_python.exists():
            raise PipelineError(
                f"ROCm transcription runtime is not installed: {runtime_python}"
            )
        if not resolution.ok:
            raise PipelineError(
                "ROCm transcription runtime is not usable: "
                f"{resolution.error or 'no ROCm GPU detected'}"
            )
        if not self._model_present(model):
            raise PipelineError(
                f"Whisper model '{model}' is not downloaded for GPU transcription. "
                "Install AMD GPU support in QuickCuts or switch to CPU."
            )
        cache_dir = Path(self.settings.whisper_rocm_cache_dir)
        cache_dir.mkdir(parents=True, exist_ok=True)
        worker = _get_worker(self.settings)
        try:
            payload = worker.transcribe(Path(audio), model, cancel)
        except _WorkerCrashed as exc:
            if cancel is not None and cancel.is_set():
                raise CancelledError("Transcription cancelled") from exc
            # Recover once from an unexpected worker crash by starting a fresh
            # worker process; the model is reloaded on demand.
            try:
                payload = worker.transcribe(Path(audio), model, cancel)
            except _WorkerCrashed as retry_exc:
                raise PipelineError(str(retry_exc)) from retry_exc
            except Exception:
                raise
        segments: list[Segment] = []
        for raw in payload.get("segments", []):
            words = [
                Word(
                    text=str(w.get("word", "")).strip(),
                    start=float(w.get("start", 0.0)),
                    end=float(w.get("end", 0.0)),
                )
                for w in raw.get("words", [])
            ]
            segments.append(
                Segment(
                    text=str(raw.get("text", "")).strip(),
                    start=float(raw.get("start", 0.0)),
                    end=float(raw.get("end", 0.0)),
                    words=words,
                )
            )
        return segments
