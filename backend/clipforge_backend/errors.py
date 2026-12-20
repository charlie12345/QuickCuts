"""Shared error types for the QuickCuts backend pipeline."""

from __future__ import annotations


class CancelledError(Exception):
    """Raised when a running pipeline job is cancelled."""


class ProbeError(Exception):
    """Raised when a media file cannot be probed or is not a valid video."""


class PipelineError(Exception):
    """Raised when a pipeline stage fails."""
