"""End-to-end short generation pipeline orchestration."""

from __future__ import annotations

import re
import threading
from pathlib import Path

from . import captions, faces, moments, probe, render, speakers, transcribe
from .config import Settings
from .errors import CancelledError, PipelineError

GRADIENTS: tuple[str, ...] = (
    "linear-gradient(160deg, #2a1b5e 0%, #7c5cff 45%, #ff7a59 100%)",
    "linear-gradient(160deg, #0f3d3e 0%, #1fb6a6 50%, #c8ff3d 100%)",
    "linear-gradient(160deg, #4a1d2e 0%, #ff5a7a 55%, #ffc36b 100%)",
    "linear-gradient(160deg, #14213d 0%, #3a6ea5 55%, #fca311 100%)",
    "linear-gradient(160deg, #2b2b2b 0%, #6b6b6b 50%, #c8ff3d 100%)",
    "linear-gradient(160deg, #3d1f5c 0%, #b14aed 50%, #ffd166 100%)",
    "linear-gradient(160deg, #0b2a4a 0%, #1f7ae0 50%, #7af0ff 100%)",
    "linear-gradient(160deg, #2a2a12 0%, #8a8a1f 50%, #f5e663 100%)",
    "linear-gradient(160deg, #3a1230 0%, #d9468f 50%, #ffb3d9 100%)",
    "linear-gradient(160deg, #0f2e2a 0%, #2f8f7a 50%, #b6ffcf 100%)",
    "linear-gradient(160deg, #3a1a1a 0%, #c0392b 50%, #ffb36b 100%)",
    "linear-gradient(160deg, #1a1a3a 0%, #4a4ae0 50%, #c8ff3d 100%)",
)

# Stage index boundaries matching the front-end progress display.
STAGE_PROBE = 0
STAGE_TRANSCRIBE = 1
STAGE_MOMENTS = 2
STAGE_SPEAKERS = 3
STAGE_CAPTION = 4
STAGE_RENDER = 5


def _check_cancel(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise CancelledError("Job cancelled")


def _parse_bool(value: object, *, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("false", "0", "no", "off", ""):
            return False
        if lowered in ("true", "1", "yes", "on"):
            return True
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    if value is None:
        return default
    return bool(value)


def _slugify(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return slug or "short"


def _short_file_name(title: str, length_sec: int, index: int) -> str:
    return f"quickcuts-{_slugify(title)}-{length_sec}s-{index + 1}.mp4"


def run_pipeline(
    job_id: str,
    source_path: Path,
    payload: dict,
    work_dir: Path,
    settings: Settings,
    store,
    cancel: threading.Event | None,
) -> None:
    source_path = Path(source_path)
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    style_id = payload.get("styleId", "bold-pop")
    if style_id not in captions.STYLE_IDS:
        style_id = "bold-pop"
    try:
        length_sec = int(payload.get("lengthSec", 30))
    except (TypeError, ValueError):
        length_sec = 30
    if length_sec <= 0:
        raise PipelineError("lengthSec must be a positive integer.")
    count_mode = payload.get("countMode", "auto")
    if count_mode not in ("auto", "custom"):
        count_mode = "auto"
    try:
        custom_count = int(payload.get("customCount", 1))
    except (TypeError, ValueError):
        custom_count = 1
    smart_framing = _parse_bool(payload.get("smartFraming", True), default=True)

    def progress(
        percent: float,
        stage_index: int,
        found_count: int | None = None,
        detail: dict | None = None,
    ) -> None:
        store.update_progress(
            job_id,
            percent=percent,
            stage_index=stage_index,
            found_count=found_count,
            detail=detail,
        )

    # ---------------------------------------------------------------- probe
    _check_cancel(cancel)
    progress(0, STAGE_PROBE, 0)
    info = probe.probe_video(source_path, settings, cancel=cancel)
    progress(3, STAGE_PROBE, 0)

    count = moments.resolve_count(
        info.duration_sec, length_sec, count_mode, custom_count
    )
    if info.duration_sec < length_sec or count <= 0:
        raise PipelineError(f"This video is too short for a {length_sec}s short.")

    # ----------------------------------------------------------- transcribe
    _check_cancel(cancel)
    progress(3, STAGE_TRANSCRIBE, 0)
    segments = transcribe.transcribe(
        source_path, settings, work_dir, cancel=cancel
    )
    _check_cancel(cancel)
    selection = getattr(transcribe.transcribe, "last_selection", None) or {}
    progress(
        25,
        STAGE_TRANSCRIBE,
        0,
        detail={
            "transcriptionBackend": selection.get("backend"),
            "transcriptionDevice": selection.get("device"),
            "transcriptionFallback": selection.get("fallbackReason"),
        },
    )

    # -------------------------------------------------------- find moments
    progress(25, STAGE_MOMENTS, 0)
    selected = moments.select_moments(
        segments, info.duration_sec, length_sec, count
    )
    if not selected:
        raise PipelineError(f"This video is too short for a {length_sec}s short.")
    total = len(selected)
    progress(25, STAGE_MOMENTS, total)
    progress(40, STAGE_MOMENTS, total)

    # ------------------------------------------------- analyze all speakers
    # Progress must stay monotonic across multiple shorts, so each pipeline
    # stage runs for every short before moving to the next stage.
    prepared: list[tuple[int, object, list, list]] = []
    for index, moment in enumerate(selected):
        _check_cancel(cancel)
        progress(40 + 25 * index / total, STAGE_SPEAKERS, total)
        if smart_framing:
            detections = faces.detect_faces(
                source_path,
                moment.start,
                moment.end,
                sample_fps=5.0,
                cancel=cancel,
                settings=settings,
            )
            _check_cancel(cancel)
            tracks = faces.link_tracks(detections)
            tracks = speakers._filter_spurious_tracks(
                tracks, moment.end - moment.start, 5.0
            )
            audio_env = speakers.audio_envelope(
                source_path, moment.start, moment.end, settings, cancel=cancel
            )
            _check_cancel(cancel)
            active_series = speakers.active_speaker_series(
                tracks, audio_env, moment.end - moment.start, sample_fps=5.0
            )
            trajectory = speakers.build_crop_trajectory(
                tracks,
                active_series,
                info,
                moment.start,
                moment.end,
                sample_fps=5.0,
                smart=True,
            )
            layout_trajectory = speakers.build_layout_trajectory(
                tracks,
                active_series,
                info,
                moment.start,
                moment.end,
                sample_fps=5.0,
                smart=True,
                seed=index,
                single_trajectory=trajectory,
            )
        else:
            trajectory = speakers.build_crop_trajectory(
                [],
                [],
                info,
                moment.start,
                moment.end,
                sample_fps=5.0,
                smart=False,
            )
            layout_trajectory = speakers.build_layout_trajectory(
                [],
                [],
                info,
                moment.start,
                moment.end,
                sample_fps=5.0,
                smart=False,
                single_trajectory=trajectory,
            )
        prepared.append((index, moment, trajectory, layout_trajectory))
        progress(40 + 25 * (index + 1) / total, STAGE_SPEAKERS, total)

    # ---------------------------------------------------- cut & caption all
    caption_jobs: list[dict] = []
    for index, moment, trajectory, layout_trajectory in prepared:
        _check_cancel(cancel)
        short_id = f"short-{index + 1}"
        progress(65 + 15 * index / total, STAGE_CAPTION, total)
        cues = captions.build_cues(segments, moment.start, moment.end)
        ass_text = captions.build_ass(cues, style_id)
        ass_path = work_dir / f"{short_id}.ass"
        ass_path.write_text(ass_text, encoding="utf-8")
        caption_offset_x = 0.0
        caption_offset_y = 0.0
        caption_scale = 1.0
        caption_lines = [
            {"text": cue.text, "startSec": cue.start, "endSec": cue.end}
            for cue in cues
        ]
        render_plan = render.build_render_plan(
            start=moment.start,
            end=moment.end,
            style_id=style_id,
            video_info=info,
            trajectory=trajectory,
            layout_trajectory=layout_trajectory,
            cues=cues,
            offset_x=caption_offset_x,
            offset_y=caption_offset_y,
            scale=caption_scale,
        )
        render.save_render_plan(work_dir / f"{short_id}.render.json", render_plan)
        caption_jobs.append(
            {
                "index": index,
                "moment": moment,
                "short_id": short_id,
                "trajectory": trajectory,
                "layout_trajectory": layout_trajectory,
                "ass_path": ass_path,
                "caption_lines": caption_lines,
                "caption_offset_x": caption_offset_x,
                "caption_offset_y": caption_offset_y,
                "caption_scale": caption_scale,
            }
        )
        progress(65 + 15 * (index + 1) / total, STAGE_CAPTION, total)

    # -------------------------------------------------------- render all
    shorts: list[dict] = []
    for item in caption_jobs:
        _check_cancel(cancel)
        index = item["index"]
        moment = item["moment"]
        short_id = item["short_id"]
        out_path = work_dir / f"{short_id}.mp4"
        base = 80 + 20 * index / total
        span = 20 / total

        def on_render_progress(
            frac: float, _base: float = base, _span: float = span
        ) -> None:
            progress(
                _base + _span * max(0.0, min(1.0, frac)), STAGE_RENDER, total
            )

        progress(base, STAGE_RENDER, total)
        outcome = render.render_short(
            source_path,
            out_path,
            moment.start,
            moment.end,
            info,
            item["trajectory"],
            item["ass_path"],
            settings,
            progress_cb=on_render_progress,
            cancel=cancel,
            layout_trajectory=item["layout_trajectory"],
            burn_captions=False,
        )
        _check_cancel(cancel)
        encoder = getattr(outcome, "encoder", None) or "libx264"
        encoder_device = getattr(outcome, "device", None)
        encoder_fallback = getattr(outcome, "fallback_reason", None)
        progress(
            base + span,
            STAGE_RENDER,
            total,
            detail={
                "encoder": encoder,
                "encoderDevice": encoder_device,
                "encoderFallback": encoder_fallback,
            },
        )
        progress(base + span, STAGE_RENDER, total)

        shorts.append(
            {
                "id": short_id,
                "title": moment.title,
                "hookScore": int(moment.hook_score),
                "durationSec": length_sec,
                "startAtSec": 0,
                "captionLines": item["caption_lines"],
                "gradient": GRADIENTS[index % len(GRADIENTS)],
                "fileName": _short_file_name(moment.title, length_sec, index),
                "path": out_path,
                "deleted": False,
                "captionsBaked": False,
                "captionOffsetX": item["caption_offset_x"],
                "captionOffsetY": item["caption_offset_y"],
                "captionScale": item["caption_scale"],
                "encoder": encoder,
                "encoderDevice": encoder_device,
                "encoderFallback": encoder_fallback,
            }
        )

    store.set_shorts(job_id, shorts)
    progress(100, STAGE_RENDER, total)
