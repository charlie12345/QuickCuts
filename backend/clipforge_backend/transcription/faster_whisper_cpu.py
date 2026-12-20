"""CPU transcription backend using faster-whisper (CTranslate2)."""

from __future__ import annotations

import threading
from pathlib import Path

from ..config import Settings
from ..errors import CancelledError, PipelineError
from .base import Segment, TranscriptionBackend, Word


class FasterWhisperCpuBackend(TranscriptionBackend):
    name = "faster-whisper-cpu"
    device_kind = "cpu"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _model_dir(self) -> Path:
        return self.settings.model_cache_dir / (
            f"models--Systran--faster-whisper-{self.settings.whisper_model}"
        )

    def is_available(self) -> bool:
        try:
            import faster_whisper  # noqa: F401
        except Exception:
            return False
        return True

    def status(self) -> dict:
        from .. import engines

        snapshot = engines.verified_model_snapshot(self.settings)
        return {
            "name": self.name,
            "device": "cpu",
            "available": self.is_available(),
            "model": self.settings.whisper_model,
            "modelPath": str(self._model_dir()),
            "modelPresent": snapshot is not None,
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
        from .. import engines
        from .. import transcribe as _transcribe

        load_wav_float32 = _transcribe.load_wav_float32
        samples = load_wav_float32(Path(audio))
        if samples.size == 0:
            return []
        snapshot = engines.verified_model_snapshot(self.settings, model)
        if snapshot is None:
            raise PipelineError(
                f"Whisper model '{model}' is missing or failed integrity "
                "verification. Open Engines in QuickCuts and reinstall the "
                "CPU speech model."
            )
        whisper_model_cls = getattr(_transcribe, "WhisperModel", None)
        if whisper_model_cls is None:
            try:
                from faster_whisper import WhisperModel as whisper_model_cls
            except Exception as exc:
                raise PipelineError(f"faster-whisper is not installed: {exc}") from exc
        whisper_model = whisper_model_cls(
            str(snapshot),
            device="auto",
            compute_type="int8",
            download_root=str(self.settings.model_cache_dir),
            local_files_only=True,
        )
        raw_segments, _info = whisper_model.transcribe(
            samples,
            word_timestamps=True,
            vad_filter=True,
        )
        result: list[Segment] = []
        for seg in raw_segments:
            if cancel is not None and cancel.is_set():
                raise CancelledError("Transcription cancelled")
            words = [
                Word(
                    text=(getattr(w, "word", "") or "").strip(),
                    start=float(w.start),
                    end=float(w.end),
                )
                for w in (getattr(seg, "words", None) or [])
            ]
            result.append(
                Segment(
                    text=(getattr(seg, "text", "") or "").strip(),
                    start=float(seg.start),
                    end=float(seg.end),
                    words=words,
                )
            )
        return result
