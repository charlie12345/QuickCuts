"""Interchangeable speech-to-text backends."""

from .base import Segment, TranscriptionBackend, Word
from .manager import (
    BackendSelection,
    get_backend_status,
    resolve_backend,
    transcribe_with_backend,
)

__all__ = [
    "BackendSelection",
    "Segment",
    "TranscriptionBackend",
    "Word",
    "get_backend_status",
    "resolve_backend",
    "transcribe_with_backend",
]
