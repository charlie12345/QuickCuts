"""Cancellable subprocess execution helpers."""

from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass
from typing import Any, Sequence

from .errors import CancelledError

_POLL_SEC = 0.05
_TERMINATE_GRACE_SEC = 2.0


@dataclass
class CommandResult:
    returncode: int
    stdout: Any
    stderr: Any


def _is_cancelled(cancel: object | None) -> bool:
    if cancel is None:
        return False
    if callable(cancel):
        return bool(cancel())
    is_set = getattr(cancel, "is_set", None)
    if callable(is_set):
        return bool(is_set())
    return bool(cancel)


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
    except OSError:
        pass
    try:
        proc.wait(timeout=_TERMINATE_GRACE_SEC)
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=_TERMINATE_GRACE_SEC)
        except Exception:
            pass
    for stream in (getattr(proc, "stdout", None), getattr(proc, "stderr", None)):
        try:
            if stream is not None:
                stream.close()
        except Exception:
            pass


def run_command(
    cmd: Sequence[str],
    *,
    timeout: float,
    cancel: object | None = None,
    text: bool = False,
) -> CommandResult:
    """Run ``cmd`` with a timeout and optional cancellation event.

    When ``cancel`` is omitted this delegates to ``subprocess.run``. With a
    cancellation token the child is polled and terminated promptly when the
    token is set.
    """
    if cancel is None:
        completed = subprocess.run(
            list(cmd),
            capture_output=True,
            text=text,
            check=False,
            timeout=timeout,
        )
        return CommandResult(completed.returncode, completed.stdout, completed.stderr)

    if _is_cancelled(cancel):
        raise CancelledError("Cancelled")

    proc = subprocess.Popen(
        list(cmd),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=text,
    )
    deadline = time.monotonic() + timeout
    try:
        while True:
            if _is_cancelled(cancel):
                _stop(proc)
                raise CancelledError("Cancelled")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _stop(proc)
                raise subprocess.TimeoutExpired(cmd=list(cmd), timeout=timeout)
            try:
                stdout, stderr = proc.communicate(timeout=min(_POLL_SEC, remaining))
                return CommandResult(proc.returncode, stdout, stderr)
            except subprocess.TimeoutExpired:
                continue
    except BaseException:
        if proc.poll() is None:
            _stop(proc)
        raise
