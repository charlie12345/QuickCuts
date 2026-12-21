"""Audio extraction and Whisper transcription."""

from __future__ import annotations

import subprocess
import threading
import wave
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from ._lazy import LazyCallable
from .config import Settings
from .errors import CancelledError, PipelineError
from .probe import probe_video
from .proc import run_command

WhisperModel = LazyCallable(
    "faster_whisper",
    "WhisperModel",
    "The CPU speech runtime (faster-whisper) is not installed. "
    "Open Engines in QuickCuts and install CPU speech support.",
)


@dataclass
class Word:
    text: str
    start: float
    end: float


@dataclass
class Segment:
    text: str
    start: float
    end: float
    words: list[Word] = field(default_factory=list)


def extract_audio(
    video: Path,
    wav_out: Path,
    settings: Settings,
    cancel: object | None = None,
) -> None:
    wav_out = Path(wav_out)
    wav_out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        settings.ffmpeg_bin,
        "-y",
        "-i",
        str(video),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        str(wav_out),
    ]
    try:
        result = run_command(cmd, timeout=120, cancel=cancel, text=True)
    except subprocess.TimeoutExpired as exc:
        raise PipelineError("ffmpeg audio extraction timed out") from exc
    except OSError as exc:
        raise PipelineError(f"Failed to run ffmpeg: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or "").strip() or f"exit code {result.returncode}"
        raise PipelineError(f"ffmpeg audio extraction failed: {detail}")


def load_wav_float32(wav_path: Path) -> np.ndarray:
    """Decode a 16-bit PCM WAV into a mono float32 array normalized to [-1, 1]."""
    with wave.open(str(wav_path), "rb") as wav:
        channels = wav.getnchannels()
        sample_width = wav.getsampwidth()
        frames = wav.readframes(wav.getnframes())
    if not frames:
        return np.zeros(0, dtype=np.float32)
    if sample_width != 2:
        raise PipelineError(f"Unsupported WAV sample width: {sample_width} bytes")
    samples = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    return samples


def transcribe(
    video: Path,
    settings: Settings,
    work_dir: Path,
    cancel: threading.Event | None = None,
) -> list[Segment]:
    if cancel is not None and cancel.is_set():
        raise CancelledError("Transcription cancelled")

    info = probe_video(video, settings, cancel=cancel)
    if not info.has_audio:
        return []

    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    # Keep extracted audio distinct from the original, even for WAV uploads.
    wav_path = work_dir / f"{Path(video).name}.wav"
    extract_audio(Path(video), wav_path, settings, cancel=cancel)

    if cancel is not None and cancel.is_set():
        raise CancelledError("Transcription cancelled")

    if load_wav_float32(wav_path).size == 0:
        return []

    from .transcription import transcribe_with_backend

    segments, selection = transcribe_with_backend(
        wav_path, settings, cancel=cancel
    )
    # Expose the backend actually used for diagnostics/UI.
    transcribe.last_selection = selection.describe()  # type: ignore[attr-defined]
    return segments
