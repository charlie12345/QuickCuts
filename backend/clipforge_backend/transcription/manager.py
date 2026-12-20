"""Backend selection and dispatch for transcription."""

from __future__ import annotations

import threading
from dataclasses import asdict, dataclass
from pathlib import Path

from ..config import Settings
from ..errors import CancelledError, PipelineError
from .base import Segment, TranscriptionBackend
from .faster_whisper_cpu import FasterWhisperCpuBackend
from .whisper_rocm import WhisperRocmBackend


@dataclass
class BackendSelection:
    backend: TranscriptionBackend
    requested: str
    fallback_reason: str | None = None

    def describe(self) -> dict:
        return {
            "backend": self.backend.name,
            "device": self.backend.device_kind,
            "requested": self.requested,
            "fallbackReason": self.fallback_reason,
        }


def _cpu(settings: Settings) -> FasterWhisperCpuBackend:
    return FasterWhisperCpuBackend(settings)


def _rocm(settings: Settings) -> WhisperRocmBackend:
    return WhisperRocmBackend(settings)


def resolve_backend(
    settings: Settings, preference: str | None = None
) -> BackendSelection:
    requested = (preference or settings.transcription_backend or "auto").strip().lower()
    if requested in ("cpu", "faster-whisper", "faster_whisper"):
        return BackendSelection(_cpu(settings), requested)
    rocm = _rocm(settings)
    if requested in ("rocm", "gpu", "whisper-rocm"):
        if not rocm.is_available():
            status = rocm.status()
            raise PipelineError(
                "GPU transcription was selected but is not available: "
                f"{status.get('error') or 'no ROCm GPU detected'}"
            )
        return BackendSelection(rocm, requested)
    # auto: prefer ROCm when genuinely available, otherwise CPU.
    if rocm.is_available():
        return BackendSelection(rocm, requested)
    status = rocm.status()
    reason = status.get("error") or "ROCm transcription runtime not installed"
    return BackendSelection(_cpu(settings), requested, fallback_reason=str(reason))


def transcribe_with_backend(
    audio: Path,
    settings: Settings,
    *,
    cancel: threading.Event | None = None,
    preference: str | None = None,
) -> tuple[list[Segment], BackendSelection]:
    selection = resolve_backend(settings, preference)
    try:
        segments = selection.backend.transcribe(
            audio, model=settings.whisper_model, cancel=cancel
        )
        return segments, selection
    except CancelledError:
        raise
    except Exception as exc:
        if (
            selection.backend.device_kind == "gpu"
            and (preference or settings.transcription_backend or "auto").strip().lower()
            == "auto"
            and settings.allow_transcription_fallback
            and not (cancel is not None and cancel.is_set())
        ):
            cpu = _cpu(settings)
            segments = cpu.transcribe(
                audio, model=settings.whisper_model, cancel=cancel
            )
            fallback = BackendSelection(
                cpu,
                selection.requested,
                fallback_reason=f"GPU transcription failed: {exc}",
            )
            return segments, fallback
        raise


def get_backend_status(settings: Settings) -> dict:
    cpu = _cpu(settings)
    rocm = _rocm(settings)
    try:
        selected = resolve_backend(settings).describe()
    except PipelineError as exc:
        selected = {"backend": None, "error": str(exc)}
    return {
        "selected": selected,
        "backends": [cpu.status(), rocm.status()],
    }
