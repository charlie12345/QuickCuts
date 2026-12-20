"""Render cropped, captioned vertical shorts with FFmpeg."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np

from . import hardware
from ._lazy import LazyModule
from .captions import Cue
from .config import Settings
from .errors import CancelledError, PipelineError
from .probe import VideoInfo
from .speakers import CropRect, FrameLayout
from .transcribe import Word

cv2 = LazyModule(
    "cv2",
    "The CPU vision runtime (OpenCV) is not installed. "
    "Open Engines in QuickCuts and install CPU vision support.",
)

OUTPUT_WIDTH = 1080
OUTPUT_HEIGHT = 1920
OUTPUT_FPS = 30.0


def _interp_rect(
    trajectory: list[tuple[float, CropRect]], t: float
) -> CropRect:
    if not trajectory:
        raise PipelineError("Crop trajectory is empty")
    ordered = sorted(trajectory, key=lambda item: item[0])
    if t <= ordered[0][0]:
        return ordered[0][1]
    if t >= ordered[-1][0]:
        return ordered[-1][1]
    for (t0, r0), (t1, r1) in zip(ordered, ordered[1:]):
        if t0 <= t <= t1:
            span = t1 - t0
            if span <= 1e-9:
                return r1
            frac = (t - t0) / span
            return CropRect(
                x=r0.x + (r1.x - r0.x) * frac,
                y=r0.y + (r1.y - r0.y) * frac,
                w=r0.w + (r1.w - r0.w) * frac,
                h=r0.h + (r1.h - r0.h) * frac,
            )
    return ordered[-1][1]


def _crop_and_resize(
    frame: np.ndarray,
    rect: CropRect,
    out_w: int = OUTPUT_WIDTH,
    out_h: int = OUTPUT_HEIGHT,
) -> np.ndarray:
    src_h, src_w = frame.shape[:2]
    x0 = int(round(rect.x))
    y0 = int(round(rect.y))
    x1 = int(round(rect.x + rect.w))
    y1 = int(round(rect.y + rect.h))
    x0 = max(0, min(src_w - 1, x0))
    y0 = max(0, min(src_h - 1, y0))
    x1 = max(x0 + 1, min(src_w, x1))
    y1 = max(y0 + 1, min(src_h, y1))
    crop = frame[y0:y1, x0:x1]
    if crop.size == 0:
        crop = frame
    return cv2.resize(
        crop, (out_w, out_h), interpolation=cv2.INTER_LINEAR
    )


def _lerp_rect(a: CropRect, b: CropRect, frac: float) -> CropRect:
    return CropRect(
        x=a.x + (b.x - a.x) * frac,
        y=a.y + (b.y - a.y) * frac,
        w=a.w + (b.w - a.w) * frac,
        h=a.h + (b.h - a.h) * frac,
    )


def _interp_layout(
    layout_trajectory: list[tuple[float, FrameLayout]], t: float
) -> FrameLayout:
    if not layout_trajectory:
        raise PipelineError("Layout trajectory is empty")
    ordered = sorted(layout_trajectory, key=lambda item: item[0])
    if t <= ordered[0][0]:
        return ordered[0][1]
    if t >= ordered[-1][0]:
        return ordered[-1][1]
    for (t0, l0), (t1, l1) in zip(ordered, ordered[1:]):
        if t0 <= t <= t1:
            if l0.mode != l1.mode:
                return l0
            span = t1 - t0
            frac = 0.0 if span <= 1e-9 else (t - t0) / span
            primary = _lerp_rect(l0.primary, l1.primary, frac)
            if l0.mode == "split":
                if l0.secondary is None or l1.secondary is None:
                    return FrameLayout(mode="split", primary=primary, secondary=l0.secondary)
                secondary = _lerp_rect(l0.secondary, l1.secondary, frac)
                return FrameLayout(mode="split", primary=primary, secondary=secondary)
            return FrameLayout(mode="single", primary=primary)
    return ordered[-1][1]


def _render_layout_frame(frame: np.ndarray, layout: FrameLayout) -> np.ndarray:
    if layout.mode == "split" and layout.secondary is not None:
        pane_h = OUTPUT_HEIGHT // 2
        top = _crop_and_resize(frame, layout.primary, OUTPUT_WIDTH, pane_h)
        bottom = _crop_and_resize(frame, layout.secondary, OUTPUT_WIDTH, pane_h)
        return np.vstack((top, bottom))
    return _crop_and_resize(frame, layout.primary)


def _escape_filter_path(path: str) -> str:
    return (
        path.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
    )


def _terminate(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    try:
        if proc.stdin is not None:
            proc.stdin.close()
    except OSError:
        pass
    try:
        proc.terminate()
        proc.wait(timeout=3)
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=3)
        except Exception:
            pass


def _remove_partial(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        pass


def _build_ffmpeg_cmd(
    *,
    video: Path,
    out_path: Path,
    start: float,
    duration: float,
    video_info: VideoInfo,
    ass_name: str,
    choice: hardware.EncoderChoice,
    caption_renderer: object | None,
    burn_captions: bool,
    settings: Settings,
) -> list[str]:
    cmd: list[str] = [settings.ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error"]
    if choice.kind == "vaapi" and choice.device:
        cmd += ["-vaapi_device", choice.device]
    cmd += [
        "-f", "rawvideo", "-pix_fmt", "bgr24",
        "-s", f"{OUTPUT_WIDTH}x{OUTPUT_HEIGHT}",
        "-r", str(int(OUTPUT_FPS)), "-i", "-",
    ]
    if video_info.has_audio:
        cmd += [
            "-ss", f"{start:.6f}", "-t", f"{duration:.6f}", "-i", str(video),
        ]
    if choice.kind == "vaapi":
        if caption_renderer is None and burn_captions:
            vf = f"[0:v]ass=filename='{ass_name}',format=nv12,hwupload[v]"
        else:
            vf = "[0:v]format=nv12,hwupload[v]"
        cmd += ["-filter_complex", vf, "-map", "[v]"]
    elif caption_renderer is None and burn_captions:
        cmd += [
            "-filter_complex", f"[0:v]ass=filename='{ass_name}'[v]", "-map", "[v]",
        ]
    else:
        cmd += ["-map", "0:v:0"]
    if video_info.has_audio:
        cmd += ["-map", "1:a:0"]
    if choice.kind == "vaapi":
        cmd += [
            "-c:v", "h264_vaapi",
            "-b:v", "8M", "-maxrate", "12M", "-bufsize", "16M",
        ]
    else:
        cmd += [
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-preset", "veryfast", "-crf", "21",
        ]
    if video_info.has_audio:
        cmd += ["-c:a", "aac", "-b:a", "160k"]
    cmd += ["-movflags", "+faststart", "-t", f"{duration:.6f}", str(out_path)]
    return cmd


def _run_render_attempt(
    *,
    video: Path,
    out_path: Path,
    start: float,
    duration: float,
    video_info: VideoInfo,
    traj: list[tuple[float, CropRect]],
    layout_traj: list[tuple[float, FrameLayout]],
    ass_path: Path,
    settings: Settings,
    choice: hardware.EncoderChoice,
    progress_cb: Callable[[float], None] | None,
    cancel: threading.Event | None,
    caption_renderer: object | None,
    burn_captions: bool,
    profile: dict[str, float] | None = None,
) -> None:
    ass_name = _escape_filter_path(ass_path.name)
    cmd = _build_ffmpeg_cmd(
        video=video, out_path=out_path, start=start, duration=duration,
        video_info=video_info, ass_name=ass_name, choice=choice,
        caption_renderer=caption_renderer, burn_captions=burn_captions,
        settings=settings,
    )
    src_fps = video_info.fps if video_info.fps and video_info.fps > 0 else OUTPUT_FPS
    total_frames = max(1, int(round(duration * OUTPUT_FPS)))
    _remove_partial(out_path)

    timings = profile if profile is not None else {}
    for key in ("decode", "reframe", "caption", "pipe", "encodeWait"):
        timings.setdefault(key, 0.0)
    timings.setdefault("frames", 0.0)

    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise PipelineError(f"Could not open video: {video}")

    proc: subprocess.Popen[bytes] | None = None
    stderr_chunks: list[bytes] = []
    stderr_thread: threading.Thread | None = None
    try:
        start_frame = int(round(start * src_fps))
        cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame)
        ok, current = cap.read()
        if not ok or current is None:
            raise PipelineError(f"Could not decode video at {start:.3f}s: {video}")

        next_ok, next_frame = cap.read()
        next_t = start + 1.0 / src_fps
        current_t = start

        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                cwd=str(ass_path.parent),
            )
        except OSError as exc:
            raise PipelineError(f"Failed to start ffmpeg: {exc}") from exc

        assert proc.stdin is not None

        def drain_stderr() -> None:
            stream = proc.stderr if proc is not None else None
            if stream is None:
                return
            try:
                while True:
                    chunk = stream.read(4096)
                    if not chunk:
                        break
                    stderr_chunks.append(chunk)
            except (OSError, ValueError):
                pass

        stderr_thread = threading.Thread(target=drain_stderr, daemon=True)
        stderr_thread.start()

        def stderr_text() -> str:
            if stderr_thread is not None:
                stderr_thread.join(timeout=2.0)
            return b"".join(stderr_chunks).decode("utf-8", errors="replace").strip()

        for i in range(total_frames):
            if cancel is not None and cancel.is_set():
                raise CancelledError("Render cancelled")
            t_out = i / OUTPUT_FPS
            target_t = start + t_out
            t0 = time.perf_counter()
            while next_ok and next_frame is not None and next_t <= target_t + 1e-6:
                current = next_frame
                current_t = next_t
                next_ok, next_frame = cap.read()
                next_t += 1.0 / src_fps
            t1 = time.perf_counter()
            layout = _interp_layout(layout_traj, target_t)
            out_frame = _render_layout_frame(current, layout)
            t2 = time.perf_counter()
            if caption_renderer is not None:
                out_frame = caption_renderer.draw(out_frame, t_out)
            t3 = time.perf_counter()
            try:
                if out_frame.flags.c_contiguous:
                    proc.stdin.write(memoryview(out_frame).cast("B"))
                else:
                    proc.stdin.write(np.ascontiguousarray(out_frame).tobytes())
            except (BrokenPipeError, OSError) as exc:
                if cancel is not None and cancel.is_set():
                    raise CancelledError("Render cancelled") from exc
                _terminate(proc)
                detail = stderr_text()
                raise PipelineError(f"ffmpeg pipe failed: {detail or exc}") from exc
            t4 = time.perf_counter()
            timings["decode"] += t1 - t0
            timings["reframe"] += t2 - t1
            timings["caption"] += t3 - t2
            timings["pipe"] += t4 - t3
            timings["frames"] += 1.0
            if progress_cb is not None:
                progress_cb(min(1.0, (i + 1) / total_frames))

        t_wait = time.perf_counter()
        try:
            proc.stdin.close()
        except OSError:
            pass
        returncode = proc.wait()
        timings["encodeWait"] += time.perf_counter() - t_wait
        detail = stderr_text()
        if returncode != 0:
            raise PipelineError(
                f"ffmpeg failed with exit code {returncode}: {detail}"
            )
        if not out_path.is_file():
            raise PipelineError("ffmpeg did not produce an output file")
    except CancelledError:
        if proc is not None:
            _terminate(proc)
        _remove_partial(out_path)
        raise
    except Exception:
        if proc is not None:
            _terminate(proc)
        _remove_partial(out_path)
        raise
    finally:
        if stderr_thread is not None:
            stderr_thread.join(timeout=2.0)
        cap.release()


def render_short(
    video: Path,
    out_path: Path,
    start: float,
    end: float,
    video_info: VideoInfo,
    trajectory: list[tuple[float, CropRect]],
    ass_path: Path,
    settings: Settings,
    progress_cb: Callable[[float], None] | None = None,
    cancel: threading.Event | None = None,
    layout_trajectory: list[tuple[float, FrameLayout]] | None = None,
    caption_renderer: object | None = None,
    burn_captions: bool = True,
    profile: dict[str, float] | None = None,
) -> hardware.RenderOutcome:
    """Render ``[start, end]`` into a 1080x1920 30 fps MP4.

    Encoder selection follows ``settings.video_encoder`` (auto, a GPU PCI or
    render-device id, or libx264).  In automatic mode a failed VAAPI attempt is
    cleaned up and retried once with libx264; explicit GPU failures are
    reported instead of silently falling back.
    """
    video = Path(video).resolve()
    out_path = Path(out_path).resolve()
    ass_path = Path(ass_path).resolve()
    duration = end - start
    if duration <= 0:
        raise PipelineError("Render range must be positive")
    if not trajectory:
        raise PipelineError("Crop trajectory is empty")

    if cancel is not None and cancel.is_set():
        _remove_partial(out_path)
        raise CancelledError("Render cancelled")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    _remove_partial(out_path)

    # Trajectory timestamps from build_crop_trajectory are absolute source
    # times (start..end). Accept relative times (0..duration) as well.
    traj = trajectory
    if start > 1e-6 and min(t for t, _ in traj) < start - 1e-6:
        traj = [(t + start, rect) for t, rect in traj]
    traj = sorted(traj, key=lambda item: item[0])

    if layout_trajectory is None:
        layout_traj = [
            (t, FrameLayout(mode="single", primary=rect)) for t, rect in traj
        ]
    else:
        layout_traj = list(layout_trajectory)
        if start > 1e-6 and min(t for t, _ in layout_traj) < start - 1e-6:
            layout_traj = [(t + start, layout) for t, layout in layout_traj]
        layout_traj = sorted(layout_traj, key=lambda item: item[0])

    preference = (settings.video_encoder or "auto").strip()
    choice = hardware.select_video_encoder(preference, settings)
    try:
        _run_render_attempt(
            video=video, out_path=out_path, start=start, duration=duration,
            video_info=video_info, traj=traj, layout_traj=layout_traj,
            ass_path=ass_path, settings=settings, choice=choice,
            progress_cb=progress_cb, cancel=cancel,
            caption_renderer=caption_renderer, burn_captions=burn_captions,
            profile=profile,
        )
        return hardware.RenderOutcome(
            encoder=choice.encoder, device=choice.device, gpu_id=choice.gpu_id
        )
    except CancelledError:
        raise
    except Exception as exc:
        if cancel is not None and cancel.is_set():
            raise CancelledError("Render cancelled") from exc
        if choice.kind != "vaapi":
            raise
        if preference.lower() in ("", "auto") and settings.allow_cpu_fallback:
            _remove_partial(out_path)
            cpu = hardware.EncoderChoice(
                kind="libx264", encoder="libx264", device=None, gpu_id=None,
                label="CPU (libx264)",
            )
            _run_render_attempt(
                video=video, out_path=out_path, start=start, duration=duration,
                video_info=video_info, traj=traj, layout_traj=layout_traj,
                ass_path=ass_path, settings=settings, choice=cpu,
                progress_cb=progress_cb, cancel=cancel,
                caption_renderer=caption_renderer, burn_captions=burn_captions,
                profile=profile,
            )
            return hardware.RenderOutcome(
                encoder="libx264", fallback_reason=str(exc) or exc.__class__.__name__
            )
        raise hardware.HardwareSelectionError(
            f"Hardware encoding failed on {choice.label}: {exc}. "
            "Retry with CPU encoding.",
            can_retry_cpu=True,
        ) from exc


# --------------------------------------------------------------- render plans
def _rect_to_list(rect: CropRect) -> list[float]:
    return [rect.x, rect.y, rect.w, rect.h]


def _rect_from_list(raw: object) -> CropRect:
    if not isinstance(raw, list) or len(raw) != 4:
        raise PipelineError("Invalid crop rect in render plan")
    return CropRect(*(float(v) for v in raw))


def _layout_to_dict(layout: FrameLayout) -> dict:
    return {
        "mode": layout.mode,
        "primary": _rect_to_list(layout.primary),
        "secondary": None
        if layout.secondary is None
        else _rect_to_list(layout.secondary),
    }


def _layout_from_dict(raw: object) -> FrameLayout:
    if not isinstance(raw, dict):
        raise PipelineError("Invalid layout in render plan")
    mode = raw.get("mode")
    if mode not in ("single", "split"):
        raise PipelineError("Invalid layout mode in render plan")
    secondary_raw = raw.get("secondary")
    return FrameLayout(
        mode=mode,
        primary=_rect_from_list(raw.get("primary")),
        secondary=None if secondary_raw is None else _rect_from_list(secondary_raw),
    )


def build_render_plan(
    *,
    start: float,
    end: float,
    style_id: str,
    video_info: VideoInfo,
    trajectory: list[tuple[float, CropRect]],
    layout_trajectory: list[tuple[float, FrameLayout]],
    cues: list[Cue],
    offset_x: float = 0.0,
    offset_y: float = 0.0,
    scale: float = 1.0,
) -> dict:
    return {
        "start": float(start),
        "end": float(end),
        "styleId": style_id,
        "videoInfo": {
            "durationSec": float(video_info.duration_sec),
            "width": int(video_info.width),
            "height": int(video_info.height),
            "fps": float(video_info.fps),
            "hasAudio": bool(video_info.has_audio),
        },
        "trajectory": [[float(t), _rect_to_list(rect)] for t, rect in trajectory],
        "layoutTrajectory": [
            [float(t), _layout_to_dict(layout)] for t, layout in layout_trajectory
        ],
        "cues": [
            {
                "text": cue.text,
                "start": float(cue.start),
                "end": float(cue.end),
                "words": [
                    {
                        "text": word.text,
                        "start": float(word.start),
                        "end": float(word.end),
                    }
                    for word in cue.words
                ],
            }
            for cue in cues
        ],
        "captionOffsetX": float(offset_x),
        "captionOffsetY": float(offset_y),
        "captionScale": float(scale),
    }


def save_render_plan(path: Path, plan: dict) -> None:
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(plan), encoding="utf-8")
    tmp.replace(path)


def load_render_plan(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PipelineError("Render plan is missing or unreadable") from exc
    if not isinstance(data, dict):
        raise PipelineError("Render plan is invalid")
    return data


def plan_video_info(plan: dict) -> VideoInfo:
    raw = plan.get("videoInfo")
    if not isinstance(raw, dict):
        raise PipelineError("Render plan is missing video info")
    return VideoInfo(
        duration_sec=float(raw.get("durationSec", 0.0)),
        width=int(raw.get("width", 0)),
        height=int(raw.get("height", 0)),
        fps=float(raw.get("fps", OUTPUT_FPS)),
        has_audio=bool(raw.get("hasAudio", False)),
    )


def plan_trajectory(plan: dict) -> list[tuple[float, CropRect]]:
    raw = plan.get("trajectory")
    if not isinstance(raw, list):
        raise PipelineError("Render plan is missing trajectory")
    return [
        (float(item[0]), _rect_from_list(item[1]))
        for item in raw
        if isinstance(item, list) and len(item) == 2
    ]


def plan_layout_trajectory(plan: dict) -> list[tuple[float, FrameLayout]]:
    raw = plan.get("layoutTrajectory")
    if not isinstance(raw, list):
        raise PipelineError("Render plan is missing layout trajectory")
    return [
        (float(item[0]), _layout_from_dict(item[1]))
        for item in raw
        if isinstance(item, list) and len(item) == 2
    ]


def plan_cues(plan: dict) -> list[Cue]:
    raw = plan.get("cues")
    if not isinstance(raw, list):
        raise PipelineError("Render plan is missing caption cues")
    cues: list[Cue] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        words = [
            Word(
                text=str(word.get("text", "")),
                start=float(word.get("start", 0.0)),
                end=float(word.get("end", 0.0)),
            )
            for word in (item.get("words") or [])
            if isinstance(word, dict)
        ]
        cues.append(
            Cue(
                text=str(item.get("text", "")),
                start=float(item.get("start", 0.0)),
                end=float(item.get("end", 0.0)),
                words=words,
            )
        )
    return cues
