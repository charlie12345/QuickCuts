"""Job store, worker lifecycle, persistence, and per-job file management."""

from __future__ import annotations

import json
import logging
import math
import re
import shutil
import stat
import threading
import time
import uuid
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO

from .config import Settings
from .errors import CancelledError

_logger = logging.getLogger(__name__)


@dataclass
class _JobState:
    id: str
    work_dir: Path
    source_path: Path
    payload: dict
    source_name: str = "upload.mp4"
    youtube_id: str | None = None
    created_at: float = field(default_factory=time.time)
    status: str = "queued"
    percent: int = 0
    stage_index: int = 0
    found_count: int = 0
    eta_sec: int = 0
    detail: dict = field(default_factory=dict)
    hidden_when_empty: bool = False
    error: str | None = None
    shorts: list[dict] = field(default_factory=list)
    cancel_event: threading.Event = field(default_factory=threading.Event)
    render_lock: threading.Lock = field(default_factory=threading.Lock)
    thread: threading.Thread | None = None
    started_at: float = field(default_factory=time.monotonic)


MAX_CONCURRENT_JOBS = 2
_SLOT_POLL_SEC = 0.05
_CANCEL_JOIN_TIMEOUT = 5.0
_JOB_META_FILE = "job.json"
_OWNER_MARKER_FILE = ".quickcuts-owner.json"
_OWNER_SCHEMA_VERSION = 1

_EXT_RE = re.compile(r"^\.[A-Za-z0-9]{1,8}$")


def _valid_youtube_id(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{11}", value) is not None


def _source_path(work_dir: Path, filename: str, youtube_id: str | None) -> Path:
    if youtube_id is not None:
        return work_dir / "source.mkv"
    ext = Path(filename or "").suffix
    return work_dir / ("source" + (ext.lower() if _EXT_RE.fullmatch(ext) else ".mp4"))


def _iso_time(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, RuntimeError, ValueError):
        return False


def _safe_child(root: Path, name: str) -> Path | None:
    """Return a direct child of root, rejecting traversal and symlinks."""
    if not name or "\x00" in name or Path(name).name != name or name in (".", ".."):
        return None
    candidate = root / name
    try:
        if candidate.is_symlink() or not _is_within(candidate, root):
            return None
    except OSError:
        return None
    return candidate


def _write_owner_marker(work_dir: Path, job_id: str) -> None:
    marker = work_dir / _OWNER_MARKER_FILE
    tmp = work_dir / f"{_OWNER_MARKER_FILE}.tmp"
    tmp.write_text(
        json.dumps({"schema": _OWNER_SCHEMA_VERSION, "jobId": job_id}),
        encoding="utf-8",
    )
    tmp.replace(marker)


def _read_owner_marker(work_dir: Path) -> dict | None:
    marker = work_dir / _OWNER_MARKER_FILE
    try:
        if marker.is_symlink() or not marker.is_file():
            return None
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get("schema") != _OWNER_SCHEMA_VERSION:
        return None
    if data.get("jobId") != work_dir.name:
        return None
    return data


def _remove_intermediate_audio(state: _JobState) -> None:
    # Older versions extracted audio to source.wav, which can itself be an upload.
    if state.work_dir.parent.is_symlink() or state.work_dir.is_symlink():
        return
    names = [f"{state.source_path.name}.wav"]
    if state.source_path.name != "source.wav" and state.source_path.is_file():
        names.append("source.wav")
    for name in names:
        path = state.work_dir / name
        if not path.is_symlink():
            with suppress(OSError):
                path.unlink(missing_ok=True)


class JobStore:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._lock = threading.RLock()
        self._jobs: dict[str, _JobState] = {}
        self._semaphore = threading.Semaphore(MAX_CONCURRENT_JOBS)

    # ------------------------------------------------------------- persistence
    def _meta_path(self, work_dir: Path) -> Path:
        return work_dir / _JOB_META_FILE

    def _persist(self, state: _JobState) -> bool:
        """Atomically checkpoint the current attempt without following stale links."""
        if state.work_dir.parent.is_symlink() or state.work_dir.is_symlink():
            return False
        meta = {
            "id": state.id,
            "sourceName": state.source_name,
            "createdAt": state.created_at,
            "status": state.status,
            "progress": {
                "percent": state.percent,
                "stageIndex": state.stage_index,
                "foundCount": state.found_count,
                "etaSec": state.eta_sec,
                "detail": state.detail,
            },
            "settings": state.payload,
            "shorts": [
                {
                    **{k: v for k, v in short.items() if k != "path"},
                    "file": Path(short["path"]).name,
                }
                for short in state.shorts
            ],
            "error": state.error,
        }
        if state.youtube_id is not None:
            meta["youtubeId"] = state.youtube_id
        path = self._meta_path(state.work_dir)
        tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with tmp.open("x", encoding="utf-8") as stream:
                stream.write(json.dumps(meta))
            tmp.replace(path)
            return True
        except OSError:
            _logger.exception("Could not save job %s", state.id)
            with suppress(OSError):
                tmp.unlink(missing_ok=True)
            return False

    def _load_job_dir(self, work_dir: Path) -> _JobState | None:
        root = Path(self.settings.work_dir)
        if work_dir.is_symlink() or not _is_within(work_dir, root):
            return None
        meta_path = self._meta_path(work_dir)
        if meta_path.is_symlink() or not meta_path.is_file():
            return None
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(meta, dict):
            return None
        status = meta.get("status")
        if status not in ("queued", "running", "done", "error", "cancelled"):
            return None
        job_id = meta.get("id")
        if not isinstance(job_id, str) or job_id != work_dir.name:
            return None
        source_name = meta.get("sourceName")
        youtube_id = meta.get("youtubeId")
        if youtube_id is not None and not _valid_youtube_id(youtube_id):
            return None
        payload = meta.get("settings")
        # Legacy completed projects can still be viewed without upload settings.
        # Never adopt an incomplete, unrelated directory for retry.
        if not isinstance(source_name, str) or not source_name:
            if status != "done":
                return None
            source_name = "upload.mp4"
        if not isinstance(payload, dict):
            if status != "done":
                return None
            payload = {}
        raw_shorts = meta.get("shorts", []) if status == "done" else []
        if not isinstance(raw_shorts, list):
            return None
        shorts: list[dict] = []
        for raw in raw_shorts:
            if not isinstance(raw, dict):
                continue
            file_name = raw.get("file")
            if not isinstance(file_name, str):
                continue
            short_path = _safe_child(work_dir, file_name)
            if short_path is None or not short_path.is_file():
                continue
            short = {k: v for k, v in raw.items() if k != "file"}
            short["path"] = short_path
            short["deleted"] = bool(short.get("deleted", False))
            shorts.append(short)
        progress = meta.get("progress") if isinstance(meta.get("progress"), dict) else {}
        created_at = meta.get("createdAt")
        if not isinstance(created_at, (int, float)):
            try:
                created_at = work_dir.stat().st_mtime
            except OSError:
                created_at = time.time()
        try:
            _iso_time(created_at)
        except (OSError, OverflowError, ValueError):
            return None
        if any(
            not isinstance(progress.get(key, 0), int)
            for key in ("percent", "stageIndex", "foundCount")
        ):
            return None
        detail = progress.get("detail")
        error = meta.get("error")
        # Never guess from source.*: e.g. source.wav may be extracted audio.
        source_path = _source_path(work_dir, source_name, youtube_id)
        return _JobState(
            id=job_id,
            work_dir=work_dir,
            source_path=source_path,
            payload=payload,
            source_name=source_name,
            youtube_id=youtube_id,
            created_at=float(created_at),
            status=status,
            percent=100 if status == "done" else progress.get("percent", 0),
            stage_index=5 if status == "done" else progress.get("stageIndex", 0),
            found_count=progress.get("foundCount", len(shorts)),
            detail=detail if isinstance(detail, dict) else {},
            error=error if status == "error" and isinstance(error, str) else None,
            eta_sec=0,
            shorts=shorts,
            hidden_when_empty=bool(shorts) and all(s.get("deleted") for s in shorts),
        )

    # ------------------------------------------------------------------ setup
    def _remove_owned_dir(self, path: Path) -> None:
        root = Path(self.settings.work_dir)
        if root.is_symlink() or path.is_symlink() or not _is_within(path, root):
            return
        shutil.rmtree(path, ignore_errors=True)

    def cleanup_stale(self) -> None:
        """Recover job history and remove only verified app-owned leftovers.

        Unrelated files, symlinks, malformed jobs, and legacy directories are
        always preserved so a misconfigured work directory cannot destroy user
        data.  Only directories carrying a valid QuickCuts ownership marker
        and no recoverable job metadata are removed.
        """
        work_dir = Path(self.settings.work_dir)
        if not work_dir.is_dir() or work_dir.is_symlink():
            return
        for child in list(work_dir.iterdir()):
            try:
                if child.is_symlink() or not child.is_dir():
                    # Never delete arbitrary files or follow symlinks.
                    continue
                if not _is_within(child, work_dir):
                    continue
                with self._lock:
                    active = child.name in self._jobs
                if active:
                    continue
                owned = _read_owner_marker(child) is not None
                state = self._load_job_dir(child)
                if state is not None:
                    if state.status in ("queued", "running"):
                        state.status = "error"
                        state.detail.pop("phase", None)
                        state.error = "Processing was interrupted. Retry to start again."
                        self._persist(state)
                    _remove_intermediate_audio(state)
                    with self._lock:
                        self._jobs[state.id] = state
                    continue
                if not owned:
                    # Legacy or unrelated directory: preserve for recovery.
                    continue
                meta_path = self._meta_path(child)
                if meta_path.exists() or meta_path.is_symlink():
                    # Malformed metadata: preserve for recovery.
                    continue
                # Marker-verified incomplete upload with no metadata at all.
                self._remove_owned_dir(child)
            except OSError:
                pass

    def create_job(
        self,
        upload: BinaryIO | None,
        filename: str,
        settings_payload: dict,
        *,
        youtube_id: str | None = None,
    ) -> str:
        if (upload is None) == (youtube_id is None):
            raise ValueError("Provide either an upload or a YouTube video.")
        if youtube_id is not None and not _valid_youtube_id(youtube_id):
            raise ValueError("Invalid YouTube video ID.")
        job_id = uuid.uuid4().hex[:12]
        root = Path(self.settings.work_dir)
        work_dir = root / job_id
        if root.is_symlink() or work_dir.is_symlink() or not _is_within(work_dir, root):
            raise OSError("Invalid job directory")
        work_dir.mkdir(parents=True, exist_ok=False)
        source_path = _source_path(work_dir, filename, youtube_id)
        try:
            _write_owner_marker(work_dir, job_id)
            if upload is not None:
                with source_path.open("xb") as out:
                    shutil.copyfileobj(upload, out)
        except Exception:
            self._remove_owned_dir(work_dir)
            raise

        state = _JobState(
            id=job_id,
            work_dir=work_dir,
            source_path=source_path,
            payload=dict(settings_payload or {}),
            source_name=filename or "upload.mp4",
            youtube_id=youtube_id,
        )
        with self._lock:
            self._enqueue(state)
        return job_id

    def _enqueue(self, state: _JobState) -> None:
        """Publish a fresh attempt and start it under the same store lock."""
        if not self._persist(state):
            raise OSError("Could not save the job. Check the project storage.")
        self._jobs[state.id] = state
        state.thread = threading.Thread(
            target=self._run_job,
            args=(state,),
            name=f"quickcuts-job-{state.id}",
            daemon=True,
        )
        try:
            state.thread.start()
        except RuntimeError as exc:
            state.thread = None
            state.status = "error"
            state.error = str(exc)
            self._persist(state)

    def _check_source(self, state: _JobState, *, allow_missing: bool = False) -> None:
        root = Path(self.settings.work_dir)
        if (
            root.is_symlink()
            or _safe_child(root, state.id) != state.work_dir
            or _safe_child(state.work_dir, state.source_path.name) != state.source_path
            or (not allow_missing and not state.source_path.is_file())
        ):
            raise FileNotFoundError("Source video is no longer available")

    def _check_attempt_files(self, state: _JobState, *, downloaded: bool = False) -> None:
        self._check_source(state, allow_missing=state.youtube_id is not None and not downloaded)
        # The pipeline overwrites deterministic output names. A prior attempt
        # must not redirect those writes to another project or the upload.
        for path in state.work_dir.iterdir():
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("The job folder contains an unsafe file.")

    def retry_job(self, job_id: str) -> None:
        with self._lock:
            previous = self._jobs[job_id]
            if previous.status not in ("error", "cancelled"):
                raise ValueError("Only failed or cancelled jobs can be retried.")
            if previous.thread is not None:
                raise ValueError("The previous attempt is still stopping. Try again shortly.")
            self._check_attempt_files(previous)
            attempt = _JobState(
                id=previous.id,
                work_dir=previous.work_dir,
                source_path=previous.source_path,
                source_name=previous.source_name,
                youtube_id=previous.youtube_id,
                payload=previous.payload,
                created_at=previous.created_at,
            )
            self._enqueue(attempt)

    def _run_job(self, state: _JobState) -> None:
        acquired = False
        error = None
        try:
            while not state.cancel_event.is_set():
                if self._semaphore.acquire(timeout=_SLOT_POLL_SEC):
                    acquired = True
                    break
            if not acquired:
                return
            # A queued job's files may have changed while waiting for a slot.
            self._check_attempt_files(state)
            # The downloader publishes source.mkv atomically, so retries can reuse it.
            download_id = state.youtube_id
            if download_id is not None and state.source_path.is_file():
                download_id = None
            with self._lock:
                if state.cancel_event.is_set():
                    return
                state.status = "running"
                state.started_at = time.monotonic()
                if download_id is not None:
                    state.detail["phase"] = "downloading"
                self._persist(state)

            if download_id is not None:
                from . import youtube

                youtube.download(download_id, state.source_path, state.cancel_event)
                # Recheck output paths too: a download may take a long time.
                self._check_attempt_files(state, downloaded=True)
                with self._lock:
                    if state.cancel_event.is_set():
                        return
                    state.detail.pop("phase", None)
                    state.started_at = time.monotonic()
                    self._persist(state)

            from . import pipeline

            pipeline.run_pipeline(
                state.id,
                state.source_path,
                state.payload,
                state.work_dir,
                self.settings,
                self,
                state.cancel_event,
            )
        except CancelledError:
            state.cancel_event.set()
        except Exception as exc:  # noqa: BLE001 - report any pipeline failure
            error = str(exc) or exc.__class__.__name__
        finally:
            if acquired:
                self._semaphore.release()
            with self._lock:
                deleted = self._jobs.get(state.id) is not state
                if not deleted:
                    _remove_intermediate_audio(state)
                    state.thread = None
                    state.eta_sec = 0
                    state.detail.pop("phase", None)
                    if state.cancel_event.is_set():
                        state.status = "cancelled"
                        state.shorts.clear()
                    elif error is not None:
                        state.status = "error"
                        state.error = error
                        state.shorts.clear()
                    else:
                        state.status = "done"
                        state.percent = 100
                        state.stage_index = 5
                    self._persist(state)
            if deleted:
                self._remove_owned_dir(state.work_dir)

    # ------------------------------------------------------- pipeline updates
    def update_progress(
        self,
        job_id: str,
        *,
        percent: float,
        stage_index: int,
        found_count: int | None = None,
        detail: dict | None = None,
    ) -> None:
        with self._lock:
            state = self._jobs.get(job_id)
            if state is None or state.status != "running":
                return
            pct = int(max(0, min(100, round(percent))))
            checkpoint = (
                pct != state.percent
                or stage_index != state.stage_index
                or (found_count is not None and found_count != state.found_count)
                or detail is not None
            )
            state.percent = pct
            state.stage_index = int(stage_index)
            if found_count is not None:
                state.found_count = int(found_count)
            if detail is not None:
                state.detail.update(detail)
            if pct >= 100:
                state.eta_sec = 0
            elif pct > 0:
                elapsed = max(0.0, time.monotonic() - state.started_at)
                remaining = elapsed * (100.0 - pct) / pct
                state.eta_sec = max(0, int(math.ceil(remaining)))
            else:
                state.eta_sec = 0
            if checkpoint:
                self._persist(state)

    def set_shorts(self, job_id: str, shorts: list[dict]) -> None:
        with self._lock:
            state = self._jobs.get(job_id)
            if state is None or state.status != "running":
                return
            state.shorts = [dict(short) for short in shorts]

    # ------------------------------------------------------------- public API
    def _public_short(self, job_id: str, short: dict) -> dict:
        return {
            "id": short["id"],
            "title": short["title"],
            "hookScore": short["hookScore"],
            "durationSec": short["durationSec"],
            "startAtSec": short["startAtSec"],
            "captionLines": [dict(line) for line in short["captionLines"]],
            "gradient": short["gradient"],
            "fileName": short["fileName"],
            "videoUrl": f"/api/jobs/{job_id}/shorts/{short['id']}/file",
            "downloadUrl": f"/api/jobs/{job_id}/shorts/{short['id']}/download",
            "captionsBaked": bool(short.get("captionsBaked", True)),
            "captionOffsetX": float(short.get("captionOffsetX", 0.0)),
            "captionOffsetY": float(short.get("captionOffsetY", 0.0)),
            "captionScale": float(short.get("captionScale", 1.0)),
            "encoder": short.get("encoder"),
            "encoderDevice": short.get("encoderDevice"),
            "encoderFallback": short.get("encoderFallback"),
        }

    def _public_job(self, state: _JobState) -> dict:
        result: dict = {
            "id": state.id,
            "sourceName": state.source_name,
            "createdAt": _iso_time(state.created_at),
            "settings": dict(state.payload),
            "status": state.status,
            "progress": {
                "percent": state.percent,
                "stageIndex": state.stage_index,
                "foundCount": state.found_count,
                "etaSec": state.eta_sec,
                "detail": dict(state.detail),
            },
            "shorts": [
                self._public_short(state.id, short)
                for short in state.shorts
                if not short.get("deleted")
            ],
        }
        if state.error is not None:
            result["error"] = state.error
        return result

    def get_job(self, job_id: str) -> dict | None:
        with self._lock:
            state = self._jobs.get(job_id)
            if state is None:
                return None
            if (
                state.hidden_when_empty
                and state.status == "done"
                and not any(not short.get("deleted") for short in state.shorts)
            ):
                return None
            return self._public_job(state)

    def list_jobs(self) -> list[dict]:
        with self._lock:
            jobs = [
                state for state in self._jobs.values()
                if not state.shorts or any(not short.get("deleted") for short in state.shorts)
            ]
            jobs.sort(key=lambda state: state.created_at, reverse=True)
            return [self._public_job(state) for state in jobs]

    def cancel_job(self, job_id: str) -> bool:
        with self._lock:
            state = self._jobs.get(job_id)
            if state is None:
                return False
            thread = state.thread
            running = state.status in ("queued", "running")
            if running:
                state.cancel_event.set()
                state.status = "cancelled"
                state.error = None
                state.eta_sec = 0
                state.detail.pop("phase", None)
                state.shorts.clear()
                self._persist(state)
        if running and thread is not None and thread is not threading.current_thread():
            thread.join(timeout=_CANCEL_JOIN_TIMEOUT)
        return True

    def delete_short(self, job_id: str, short_id: str) -> bool:
        with self._lock:
            state = self._jobs.get(job_id)
            if state is None:
                return False
            for short in state.shorts:
                if short["id"] == short_id and not short.get("deleted"):
                    short["deleted"] = True
                    self._persist(state)
                    return True
            return False

    def restore_short(self, job_id: str, short_id: str) -> dict | None:
        with self._lock:
            state = self._jobs.get(job_id)
            if state is None:
                return None
            for short in state.shorts:
                if short["id"] == short_id:
                    if short.get("deleted"):
                        short["deleted"] = False
                        self._persist(state)
                    return self._public_short(job_id, short)
            return None

    def delete_job(self, job_id: str) -> bool:
        with self._lock:
            # Detach before releasing the lock so a retry cannot race deletion.
            state = self._jobs.pop(job_id, None)
            if state is None:
                return False
            thread = state.thread
            if thread is not None:
                state.cancel_event.set()
        if thread is None:
            self._remove_owned_dir(state.work_dir)
        elif thread is not threading.current_thread():
            # If cancellation takes longer, the worker owns deferred cleanup.
            thread.join(timeout=_CANCEL_JOIN_TIMEOUT)
        return True

    def update_caption_style(
        self,
        job_id: str,
        short_id: str,
        *,
        offset_x: float,
        offset_y: float,
        scale: float,
    ) -> dict:
        """Save a new caption position/size for one short.

        New jobs keep captions as a separate layer, so this only updates the
        render plan and metadata.  Legacy jobs with captions already baked into
        their MP4 keep the old re-render behaviour.
        """
        from . import caption_render, render

        with self._lock:
            state = self._jobs.get(job_id)
            if state is None:
                raise KeyError(job_id)
            short = next(
                (
                    item
                    for item in state.shorts
                    if item["id"] == short_id and not item.get("deleted")
                ),
                None,
            )
            if short is None:
                raise KeyError(short_id)
            self._check_source(state)
            source_path = state.source_path
            plan_path = state.work_dir / f"{short_id}.render.json"
            if not plan_path.is_file():
                raise FileNotFoundError("Render plan is not available")
            out_path = Path(short["path"])
            work_dir = state.work_dir
            render_lock = state.render_lock
            captions_baked = bool(short.get("captionsBaked", True))

        if not captions_baked:
            with render_lock:
                plan = render.load_render_plan(plan_path)
                plan["captionOffsetX"] = float(offset_x)
                plan["captionOffsetY"] = float(offset_y)
                plan["captionScale"] = float(scale)
                render.save_render_plan(plan_path, plan)
        else:
            with render_lock:
                plan = render.load_render_plan(plan_path)
                cues = render.plan_cues(plan)
                style_id = str(plan.get("styleId", "bold-pop"))
                renderer = caption_render.CaptionRenderer(
                    cues,
                    style_id,
                    width=render.OUTPUT_WIDTH,
                    height=render.OUTPUT_HEIGHT,
                    offset_x=offset_x,
                    offset_y=offset_y,
                    font_scale=scale,
                )
                temp_out = out_path.with_name(f"{out_path.stem}.rerender{out_path.suffix}")
                ass_path = work_dir / f"{short_id}.ass"
                render.render_short(
                    source_path,
                    temp_out,
                    float(plan.get("start", 0.0)),
                    float(plan.get("end", 0.0)),
                    render.plan_video_info(plan),
                    render.plan_trajectory(plan),
                    ass_path,
                    self.settings,
                    layout_trajectory=render.plan_layout_trajectory(plan),
                    caption_renderer=renderer,
                )
                temp_out.replace(out_path)
                plan["captionOffsetX"] = float(offset_x)
                plan["captionOffsetY"] = float(offset_y)
                plan["captionScale"] = float(scale)
                render.save_render_plan(plan_path, plan)

        with self._lock:
            state = self._jobs.get(job_id)
            if state is None:
                raise KeyError(job_id)
            short = next(
                (item for item in state.shorts if item["id"] == short_id), None
            )
            if short is None:
                raise KeyError(short_id)
            short["captionOffsetX"] = float(offset_x)
            short["captionOffsetY"] = float(offset_y)
            short["captionScale"] = float(scale)
            self._persist(state)
            return self._public_short(job_id, short)

    def download_short(self, job_id: str, short_id: str) -> tuple[Path, str]:
        """Return a downloadable MP4, baking captions on demand for new jobs."""
        import hashlib

        from . import caption_render, render

        with self._lock:
            state = self._jobs.get(job_id)
            if state is None:
                raise KeyError(job_id)
            short = next(
                (item for item in state.shorts if item["id"] == short_id), None
            )
            if short is None:
                raise KeyError(short_id)
            out_path = Path(short["path"])
            file_name = str(short["fileName"])
            if bool(short.get("captionsBaked", True)):
                if not out_path.is_file():
                    raise FileNotFoundError("Short file not found")
                return out_path, file_name
            self._check_source(state)
            source_path = state.source_path
            plan_path = state.work_dir / f"{short_id}.render.json"
            if not plan_path.is_file():
                raise FileNotFoundError("Render plan is not available")
            work_dir = state.work_dir
            render_lock = state.render_lock

        with render_lock:
            plan = render.load_render_plan(plan_path)
            style_id = str(plan.get("styleId", "bold-pop"))
            offset_x = float(plan.get("captionOffsetX", 0.0))
            offset_y = float(plan.get("captionOffsetY", 0.0))
            scale = float(plan.get("captionScale", 1.0))
            key = hashlib.sha1(
                json.dumps(
                    {
                        "styleId": style_id,
                        "offsetX": offset_x,
                        "offsetY": offset_y,
                        "scale": scale,
                        "start": plan.get("start"),
                        "end": plan.get("end"),
                    },
                    sort_keys=True,
                ).encode("utf-8")
            ).hexdigest()[:12]
            cache_path = work_dir / f"{short_id}.download-{key}.mp4"
            if not cache_path.is_file():
                cues = render.plan_cues(plan)
                renderer = caption_render.CaptionRenderer(
                    cues,
                    style_id,
                    width=render.OUTPUT_WIDTH,
                    height=render.OUTPUT_HEIGHT,
                    offset_x=offset_x,
                    offset_y=offset_y,
                    font_scale=scale,
                )
                temp_out = cache_path.with_name(
                    f"{cache_path.stem}.tmp{cache_path.suffix}"
                )
                ass_path = work_dir / f"{short_id}.ass"
                render.render_short(
                    source_path,
                    temp_out,
                    float(plan.get("start", 0.0)),
                    float(plan.get("end", 0.0)),
                    render.plan_video_info(plan),
                    render.plan_trajectory(plan),
                    ass_path,
                    self.settings,
                    layout_trajectory=render.plan_layout_trajectory(plan),
                    caption_renderer=renderer,
                )
                temp_out.replace(cache_path)
                for old in work_dir.glob(f"{short_id}.download-*.mp4"):
                    if old != cache_path:
                        try:
                            old.unlink(missing_ok=True)
                        except OSError:
                            pass
            return cache_path, file_name

    def short_file(self, job_id: str, short_id: str) -> Path | None:
        with self._lock:
            state = self._jobs.get(job_id)
            if state is None:
                return None
            for short in state.shorts:
                if short["id"] == short_id:
                    path = Path(short["path"])
                    return path if path.is_file() else None
            return None
