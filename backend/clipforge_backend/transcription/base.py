"""Shared transcription backend interface and result types."""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path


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


class TranscriptionBackend(ABC):
    """A concrete transcription implementation (CPU or GPU)."""

    name: str = "base"
    device_kind: str = "cpu"

    @abstractmethod
    def is_available(self) -> bool:
        """Return True when this backend can actually run inference."""

    @abstractmethod
    def status(self) -> dict:
        """Return a JSON-serialisable status/health description."""

    @abstractmethod
    def transcribe(
        self,
        audio: Path,
        *,
        model: str,
        cancel: threading.Event | None = None,
    ) -> list[Segment]:
        """Transcribe a mono 16 kHz WAV file."""
