"""Active speaker detection and 9:16 crop trajectory generation."""

from __future__ import annotations

import math
import random
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .config import Settings
from .faces import FaceDetection, FaceTrack
from .probe import VideoInfo
from .proc import run_command

AUDIO_SAMPLE_RATE = 16000
SPEAKER_WINDOW_SEC = 0.8
SPEAKER_THRESHOLD = 0.25
HYSTERESIS_SEC = 0.6
SPEAKER_CONFIRM_SEC = 0.6
SWITCH_EASE_SEC = 0.4
# Smoothing time constant for crop motion.  Slower than the old 0.7 s value so
# face-detector jitter does not make the framing drift left and right.
SMOOTH_TAU_SEC = 0.9
# Velocity limits expressed per second.  Lower than before so a single noisy
# detection cannot swing the crop across the frame.
MAX_CENTER_SPEED_PX_PER_SEC = 240.0
MAX_HEIGHT_SPEED_PX_PER_SEC = 120.0
CENTER_DEADBAND_FRAC = 0.015
HEIGHT_DEADBAND_FRAC = 0.015
FACE_HEIGHT_FACTOR = 2.6
FACE_TOP_FRACTION = 0.44


@dataclass
class CropRect:
    x: float
    y: float
    w: float
    h: float


@dataclass
class FrameLayout:
    """One output frame layout: a full-frame crop or a stacked split screen."""

    mode: str
    primary: CropRect
    secondary: CropRect | None = None


def _clamp(value: float, low: float, high: float) -> float:
    return min(max(value, low), high)


def audio_envelope(
    video: Path,
    start: float,
    end: float,
    settings: Settings,
    hop_sec: float = 0.05,
    cancel: object | None = None,
) -> list[tuple[float, float]]:
    """Extract RMS envelope from mono 16 kHz PCM via FFmpeg.

    Returned timestamps are relative to ``start``.
    """
    if end <= start or hop_sec <= 0:
        return []
    duration = end - start
    cmd = [
        settings.ffmpeg_bin,
        "-ss",
        f"{start:.6f}",
        "-t",
        f"{duration:.6f}",
        "-i",
        str(video),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(AUDIO_SAMPLE_RATE),
        "-f",
        "s16le",
        "-",
    ]
    try:
        result = run_command(cmd, timeout=120, cancel=cancel)
    except (OSError, subprocess.TimeoutExpired):
        return []
    if result.returncode != 0 or not result.stdout:
        return []
    samples = np.frombuffer(result.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    hop_samples = max(1, int(round(AUDIO_SAMPLE_RATE * hop_sec)))
    env: list[tuple[float, float]] = []
    for i in range(0, len(samples), hop_samples):
        chunk = samples[i : i + hop_samples]
        if chunk.size == 0:
            break
        rms = float(np.sqrt(np.mean(chunk * chunk)))
        env.append((i / AUDIO_SAMPLE_RATE, rms))
    return env


def _sample_times(duration: float, sample_fps: float) -> list[float]:
    if duration <= 0 or sample_fps <= 0:
        return [0.0]
    n = int(round(duration * sample_fps)) + 1
    return [i / sample_fps for i in range(n)]


def _track_mouth_series(
    track: FaceTrack, times: list[float]
) -> np.ndarray:
    if not track.samples:
        return np.zeros(len(times), dtype=np.float32)
    ordered = sorted(track.samples, key=lambda d: d.t)
    ts = np.array([d.t for d in ordered], dtype=np.float64)
    vals = np.array([d.mouth_open for d in ordered], dtype=np.float64)
    if len(ts) == 1:
        out = np.zeros(len(times), dtype=np.float64)
        for i, t in enumerate(times):
            if abs(t - ts[0]) <= 0.6:
                out[i] = vals[0]
        return out.astype(np.float32)
    return np.interp(
        np.array(times, dtype=np.float64), ts, vals, left=0.0, right=0.0
    ).astype(np.float32)


def _correlation(a: np.ndarray, b: np.ndarray) -> float:
    if a.size < 2 or b.size < 2:
        return 0.0
    a_std = float(np.std(a))
    b_std = float(np.std(b))
    if a_std < 1e-6 or b_std < 1e-6:
        return 0.0
    corr = float(np.mean((a - np.mean(a)) * (b - np.mean(b))) / (a_std * b_std))
    return _clamp(corr, -1.0, 1.0)


def active_speaker_series(
    tracks: list[FaceTrack],
    audio_env: list[tuple[float, float]],
    duration: float,
    sample_fps: float = 5.0,
) -> list[int | None]:
    """Return the active track id (or None) for each sample time."""
    times = _sample_times(duration, sample_fps)
    n = len(times)
    if n == 0:
        return []
    if audio_env:
        env_sorted = sorted(audio_env, key=lambda p: p[0])
        env_t = np.array([p[0] for p in env_sorted], dtype=np.float64)
        env_v = np.array([p[1] for p in env_sorted], dtype=np.float64)
        audio = np.interp(
            np.array(times, dtype=np.float64), env_t, env_v, left=0.0, right=0.0
        )
    else:
        audio = np.zeros(n, dtype=np.float64)

    tracks = _filter_spurious_tracks(tracks, duration, sample_fps)
    mouth_series = {track.track_id: _track_mouth_series(track, times) for track in tracks}
    window = max(2, int(round(SPEAKER_WINDOW_SEC * sample_fps)))
    speech_threshold = 0.02

    series: list[int | None] = []
    current: int | None = None
    last_change_t = -math.inf
    pending_candidate: int | None = None
    pending_since = 0.0
    track_ids = [track.track_id for track in tracks]

    for i, t in enumerate(times):
        lo = max(0, i - window + 1)
        a_win = audio[lo : i + 1]
        speech_present = bool(a_win.size > 0 and float(np.max(a_win)) > speech_threshold)

        if not speech_present:
            # Silent audio: keep previous speaker (or None).
            series.append(current)
            continue

        if len(track_ids) == 1:
            candidate: int | None = track_ids[0]
            best_corr = 1.0
        elif len(track_ids) > 1:
            corrs: dict[int, float] = {}
            for tid in track_ids:
                m_win = mouth_series[tid][lo : i + 1]
                corrs[tid] = _correlation(m_win, a_win)
            best_id = max(track_ids, key=lambda tid: corrs[tid])
            best_corr = corrs[best_id]
            if best_corr >= SPEAKER_THRESHOLD:
                candidate = best_id
            else:
                candidate = None
        else:
            candidate = None
            best_corr = 0.0

        if candidate is None:
            # Inconclusive: keep previous speaker.
            series.append(current)
            continue

        if current is None:
            current = candidate
            last_change_t = t
            pending_candidate = None
        elif candidate != current:
            current_corr = 0.0
            if len(track_ids) > 1:
                lo2 = max(0, i - window + 1)
                current_corr = _correlation(
                    mouth_series[current][lo2 : i + 1], audio[lo2 : i + 1]
                )
            clearly_wins = best_corr >= current_corr + 0.05
            if not clearly_wins:
                pending_candidate = None
            else:
                if pending_candidate != candidate:
                    pending_candidate = candidate
                    pending_since = t
                sustained = (t - pending_since) >= SPEAKER_CONFIRM_SEC - 1e-9
                if sustained and (t - last_change_t) >= HYSTERESIS_SEC - 1e-9:
                    current = candidate
                    last_change_t = t
                    pending_candidate = None
        else:
            pending_candidate = None
        series.append(current)
    return series


def _min_crop_height(src_w: float, src_h: float) -> float:
    # Avoid over-zooming on tiny faces while still allowing a small
    # picture-in-picture face to be framed without pulling in a neighbour.
    return min(src_h, max(96.0, min(src_w, src_h) * 0.15))


def _median_face_area(track: FaceTrack) -> float:
    if not track.samples:
        return 0.0
    return float(np.median([s.w * s.h for s in track.samples]))


def _filter_spurious_tracks(
    tracks: list[FaceTrack], duration: float, sample_fps: float
) -> list[FaceTrack]:
    """Drop brief, tiny outlier tracks when a dominant persistent face exists.

    A single speaker can pick up transient false positives on a collar, neck
    shadow, or background clutter.  Those tracks must not shrink the crop,
    steal active-speaker focus, or trigger a split screen.  Real secondary or
    picture-in-picture speakers persist for most of the clip and are kept.
    """
    if len(tracks) < 2:
        return tracks
    expected_samples = max(1.0, duration * max(0.0, sample_fps) + 1.0)
    persistent = [
        track
        for track in tracks
        if len(track.samples) >= 10 or len(track.samples) >= 0.4 * expected_samples
    ]
    if not persistent:
        return tracks
    dominant = max(
        persistent,
        key=lambda track: (_median_face_area(track), len(track.samples)),
    )
    dominant_count = len(dominant.samples)
    dominant_area = _median_face_area(dominant)
    if dominant_count <= 0 or dominant_area <= 0:
        return tracks
    kept: list[FaceTrack] = []
    for track in tracks:
        if track.track_id == dominant.track_id:
            kept.append(track)
            continue
        brief = len(track.samples) < 0.15 * dominant_count
        tiny = _median_face_area(track) < 0.20 * dominant_area
        if brief and tiny:
            continue
        kept.append(track)
    return kept


def _fit_ratio_aspect(
    src_w: float, src_h: float, crop_h: float, aspect: float
) -> tuple[float, float]:
    crop_h = _clamp(crop_h, 1.0, src_h)
    crop_w = min(src_w, crop_h * aspect)
    if crop_w < crop_h * aspect - 1e-9:
        crop_h = crop_w / aspect
    return crop_w, crop_h


def _fit_ratio(src_w: float, src_h: float, crop_h: float) -> tuple[float, float]:
    return _fit_ratio_aspect(src_w, src_h, crop_h, 9.0 / 16.0)


def _center_crop(src_w: float, src_h: float) -> CropRect:
    crop_w, crop_h = _fit_ratio(src_w, src_h, src_h)
    x = (src_w - crop_w) / 2.0
    y = (src_h - crop_h) / 2.0
    return CropRect(x=x, y=y, w=crop_w, h=crop_h)


def _face_target_for_height(
    face: FaceDetection,
    src_w: float,
    src_h: float,
    aspect: float,
    crop_h: float,
) -> tuple[float, float, float]:
    """Return target (center_x, center_y, crop_h) for a fixed crop height."""
    crop_h = _clamp(crop_h, 1.0, src_h)
    crop_w, crop_h = _fit_ratio_aspect(src_w, src_h, crop_h, aspect)
    face_cx = face.x + face.w / 2.0
    face_cy = face.y + face.h / 2.0
    # Face center sits at FACE_TOP_FRACTION of crop height.
    crop_cy = face_cy + (0.5 - FACE_TOP_FRACTION) * crop_h
    crop_cx = face_cx
    # Clamp the center so the rect stays inside the source.
    crop_cx = _clamp(crop_cx, crop_w / 2.0, src_w - crop_w / 2.0)
    crop_cy = _clamp(crop_cy, crop_h / 2.0, src_h - crop_h / 2.0)
    return crop_cx, crop_cy, crop_h


def _face_target(
    face: FaceDetection,
    src_w: float,
    src_h: float,
    *,
    aspect: float = 9.0 / 16.0,
    min_crop_h: float | None = None,
) -> tuple[float, float, float]:
    """Return target (center_x, center_y, crop_h) for a single face."""
    min_h = _min_crop_height(src_w, src_h) if min_crop_h is None else min_crop_h
    crop_h = _clamp(face.h * FACE_HEIGHT_FACTOR, min_h, src_h)
    return _face_target_for_height(face, src_w, src_h, aspect, crop_h)


def _face_target_avoiding_others(
    face: FaceDetection,
    others: list[FaceDetection],
    src_w: float,
    src_h: float,
    aspect: float,
    min_crop_h: float,
) -> tuple[float, float, float]:
    """Frame one face without pulling in another person's face or hair.

    Picture-in-picture faces can be much smaller than the main video face. A
    large crop around a small face reaches into the neighbouring video and
    shows the other person's forehead as if they were a third person. Shrink
    the crop until it clears every other visible face, including a margin above
    the detected face box where hair/forehead usually sits.
    """
    desired_h = _clamp(face.h * FACE_HEIGHT_FACTOR, min_crop_h, src_h)
    # Keep the target face comfortably inside the crop, but allow zooming in
    # enough to exclude nearby faces without collapsing onto a tiny patch.
    min_h = max(
        48.0,
        min(desired_h, _min_crop_height(src_w, src_h)),
        min(desired_h, face.h * 1.6),
        min(desired_h, face.w * 1.15 / aspect),
    )
    h = desired_h
    while True:
        cx, cy, ch = _face_target_for_height(face, src_w, src_h, aspect, h)
        crop_w, crop_h = _fit_ratio_aspect(src_w, src_h, ch, aspect)
        x0, x1 = cx - crop_w / 2.0, cx + crop_w / 2.0
        y0, y1 = cy - crop_h / 2.0, cy + crop_h / 2.0
        conflict = False
        for other in others:
            pad_x = 0.08 * other.w
            pad_top = 0.25 * other.h
            pad_bottom = 0.08 * other.h
            ox0 = other.x - pad_x
            ox1 = other.x + other.w + pad_x
            oy0 = other.y - pad_top
            oy1 = other.y + other.h + pad_bottom
            ix = max(0.0, min(x1, ox1) - max(x0, ox0))
            iy = max(0.0, min(y1, oy1) - max(y0, oy0))
            if ix > 0.5 and iy > 0.5:
                conflict = True
                break
        if not conflict or h <= min_h + 1e-6:
            return cx, cy, ch
        h = max(min_h, h * 0.85)


def _frame_all_target(
    faces: list[FaceDetection], src_w: float, src_h: float
) -> tuple[float, float, float] | None:
    if not faces:
        return None
    x0 = min(f.x for f in faces)
    y0 = min(f.y for f in faces)
    x1 = max(f.x + f.w for f in faces)
    y1 = max(f.y + f.h for f in faces)
    union_w = max(1.0, x1 - x0)
    union_h = max(1.0, y1 - y0)
    min_h = _min_crop_height(src_w, src_h)
    # Leave a small margin around the group of faces when it fits; if the
    # margin would exceed the frame, still frame the faces themselves rather
    # than falling back to a center crop that clips them.
    need_h = min(
        src_h,
        max(
            min_h,
            union_h * 1.2,
            union_w * 1.1 * 16.0 / 9.0,
        ),
    )
    crop_w, crop_h = _fit_ratio(src_w, src_h, need_h)
    if crop_w + 1e-6 < union_w or crop_h + 1e-6 < union_h:
        return None
    union_cx = (x0 + x1) / 2.0
    union_cy = (y0 + y1) / 2.0
    crop_cx = _clamp(union_cx, crop_w / 2.0, src_w - crop_w / 2.0)
    crop_cy = union_cy + (0.5 - FACE_TOP_FRACTION) * crop_h
    crop_cy = _clamp(crop_cy, crop_h / 2.0, src_h - crop_h / 2.0)
    return crop_cx, crop_cy, crop_h


def _sample_at(
    track: FaceTrack, rel_t: float, max_dist: float = 0.6
) -> FaceDetection | None:
    best: FaceDetection | None = None
    best_d = max_dist + 1e-9
    for sample in track.samples:
        d = abs(sample.t - rel_t)
        if d <= best_d:
            best_d = d
            best = sample
    return best


def _stabilize_track(track: FaceTrack, window: int = 7) -> FaceTrack:
    """Robustly smooth a track's box geometry.

    A trimmed mean (drop the min and max in a sliding window) rejects a single
    bad detection while averaging out alternating detector jitter.  This keeps
    the crop centered and the zoom steady without freezing real movement.
    """
    samples = sorted(track.samples, key=lambda d: d.t)
    if len(samples) < 3 or window < 3:
        return FaceTrack(track_id=track.track_id, samples=list(samples))
    half = window // 2
    smoothed: list[FaceDetection] = []

    def robust(values: list[float]) -> float:
        ordered = sorted(values)
        if len(ordered) >= 3:
            ordered = ordered[1:-1]
        return sum(ordered) / len(ordered)

    for i, sample in enumerate(samples):
        lo = max(0, i - half)
        hi = min(len(samples), i + half + 1)
        # Keep the window full at the edges by extending toward the interior.
        if hi - lo < window:
            if lo == 0:
                hi = min(len(samples), window)
            elif hi == len(samples):
                lo = max(0, len(samples) - window)
        chunk = samples[lo:hi]
        smoothed.append(
            FaceDetection(
                t=sample.t,
                x=robust([d.x for d in chunk]),
                y=robust([d.y for d in chunk]),
                w=robust([d.w for d in chunk]),
                h=robust([d.h for d in chunk]),
                mouth_open=sample.mouth_open,
            )
        )
    return FaceTrack(track_id=track.track_id, samples=smoothed)


def _stabilize_tracks(tracks: list[FaceTrack]) -> list[FaceTrack]:
    return [_stabilize_track(track) for track in tracks]


def _smooth_step(
    state: tuple[float, float, float],
    target: tuple[float, float, float],
    dt: float,
) -> tuple[float, float, float]:
    cx, cy, ch = state
    alpha = 1.0 - math.exp(-dt / SMOOTH_TAU_SEC)
    max_c = MAX_CENTER_SPEED_PX_PER_SEC * dt
    max_h = MAX_HEIGHT_SPEED_PX_PER_SEC * dt
    dx_target = target[0] - cx
    dy_target = target[1] - cy
    dh_target = target[2] - ch
    # Ignore tiny detector wobbles; real movement still moves the crop.
    dead_x = CENTER_DEADBAND_FRAC * max(1.0, state[2] * 9.0 / 16.0)
    dead_y = CENTER_DEADBAND_FRAC * max(1.0, state[2])
    dead_h = HEIGHT_DEADBAND_FRAC * max(1.0, state[2])
    if abs(dx_target) < dead_x:
        dx_target = 0.0
    if abs(dy_target) < dead_y:
        dy_target = 0.0
    if abs(dh_target) < dead_h:
        dh_target = 0.0
    dx = _clamp(alpha * dx_target, -max_c, max_c)
    dy = _clamp(alpha * dy_target, -max_c, max_c)
    dh = _clamp(alpha * dh_target, -max_h, max_h)
    return (cx + dx, cy + dy, ch + dh)


def build_crop_trajectory(
    tracks: list[FaceTrack],
    active_series: list[int | None],
    video_info: VideoInfo,
    start: float,
    end: float,
    sample_fps: float = 5.0,
    smart: bool = True,
) -> list[tuple[float, CropRect]]:
    """Build smoothed 9:16 crop keyframes covering ``[start, end]``."""
    if end < start:
        end = start
    duration = end - start
    times = [start + t for t in _sample_times(duration, sample_fps)]
    if times and times[-1] < end - 1e-9:
        times.append(end)
    src_w = float(video_info.width)
    src_h = float(video_info.height)
    center = _center_crop(src_w, src_h)

    if not smart:
        return [(t, CropRect(center.x, center.y, center.w, center.h)) for t in times]

    tracks = _filter_spurious_tracks(tracks, duration, sample_fps)
    tracks = _stabilize_tracks(tracks)
    by_id = {track.track_id: track for track in tracks}
    state: tuple[float, float, float] | None = None
    prev_target: tuple[float, float, float] | None = None
    prev_active: int | None = None
    prev_t: float | None = None
    ease_start_t: float | None = None
    ease_from: tuple[float, float, float] | None = None
    ease_to: tuple[float, float, float] | None = None

    out: list[tuple[float, CropRect]] = []
    for t in times:
        rel_t = t - start
        dt = (t - prev_t) if prev_t is not None else (1.0 / sample_fps if sample_fps > 0 else 0.2)
        if dt <= 0:
            dt = 1.0 / sample_fps if sample_fps > 0 else 0.2
        active_id: int | None = None
        if active_series:
            idx = int(round(rel_t * sample_fps))
            idx = max(0, min(len(active_series) - 1, idx))
            active_id = active_series[idx]

        visible_with_ids: list[tuple[int, FaceDetection]] = []
        for track in tracks:
            sample = _sample_at(track, rel_t)
            if sample is not None:
                visible_with_ids.append((track.track_id, sample))
        visible = [sample for _tid, sample in visible_with_ids]

        target: tuple[float, float, float]
        active_track = by_id.get(active_id) if active_id is not None else None
        active_face = _sample_at(active_track, rel_t) if active_track is not None else None
        if active_face is not None:
            others = [
                sample
                for tid, sample in visible_with_ids
                if tid != active_id
            ]
            target = _face_target_avoiding_others(
                active_face,
                others,
                src_w,
                src_h,
                9.0 / 16.0,
                _min_crop_height(src_w, src_h),
            )
        elif len(visible) == 1:
            target = _face_target(visible[0], src_w, src_h)
        elif len(visible) > 1:
            group = _frame_all_target(visible, src_w, src_h)
            if group is not None:
                target = group
            else:
                # The group cannot fit in a 9:16 crop. Frame the largest
                # visible face rather than a center crop that may cut every
                # person in half.
                main_id, main_face = max(
                    visible_with_ids, key=lambda item: item[1].w * item[1].h
                )
                others = [
                    sample
                    for tid, sample in visible_with_ids
                    if tid != main_id
                ]
                target = _face_target_avoiding_others(
                    main_face,
                    others,
                    src_w,
                    src_h,
                    9.0 / 16.0,
                    _min_crop_height(src_w, src_h),
                )
        else:
            target = (src_w / 2.0, src_h / 2.0, center.h)

        if state is None:
            state = target
            prev_target = target
            prev_active = active_id
        else:
            if active_id != prev_active:
                # Time-based ease from the current crop to the new target.
                ease_start_t = t
                ease_from = state
                ease_to = target
                prev_active = active_id

            if ease_start_t is not None and ease_from is not None and ease_to is not None:
                elapsed = max(0.0, t - ease_start_t)
                frac = _clamp(elapsed / SWITCH_EASE_SEC, 0.0, 1.0)
                # Smoothstep for gentle start/stop within the 0.4 s window.
                eased = frac * frac * (3.0 - 2.0 * frac)
                state = (
                    ease_from[0] + (ease_to[0] - ease_from[0]) * eased,
                    ease_from[1] + (ease_to[1] - ease_from[1]) * eased,
                    ease_from[2] + (ease_to[2] - ease_from[2]) * eased,
                )
                if frac >= 1.0:
                    ease_start_t = None
                    ease_from = None
                    ease_to = None
            else:
                state = _smooth_step(state, target, dt)
            prev_target = target
        prev_t = t

        cx, cy, ch = state
        crop_w, crop_h = _fit_ratio(src_w, src_h, ch)
        x = _clamp(cx - crop_w / 2.0, 0.0, max(0.0, src_w - crop_w))
        y = _clamp(cy - crop_h / 2.0, 0.0, max(0.0, src_h - crop_h))
        out.append((t, CropRect(x=x, y=y, w=crop_w, h=crop_h)))
    return out


def _nearest_sample(track: FaceTrack, rel_t: float) -> FaceDetection | None:
    if not track.samples:
        return None
    return min(track.samples, key=lambda sample: abs(sample.t - rel_t))


def _smooth_targets(
    targets: list[tuple[float, float, float] | None],
    times: list[float],
    sample_fps: float,
) -> list[tuple[float, float, float]]:
    state: tuple[float, float, float] | None = None
    prev_t: float | None = None
    out: list[tuple[float, float, float]] = []
    for t, target in zip(times, targets):
        if target is None:
            if state is None:
                target = (0.0, 0.0, 1.0)
            else:
                out.append(state)
                prev_t = t
                continue
        if state is None:
            state = target
        else:
            dt = (t - prev_t) if prev_t is not None else (1.0 / sample_fps if sample_fps > 0 else 0.2)
            if dt <= 0:
                dt = 1.0 / sample_fps if sample_fps > 0 else 0.2
            state = _smooth_step(state, target, dt)
        out.append(state)
        prev_t = t
    return out


def _rect_from_target(
    target: tuple[float, float, float],
    src_w: float,
    src_h: float,
    aspect: float,
) -> CropRect:
    cx, cy, ch = target
    crop_w, crop_h = _fit_ratio_aspect(src_w, src_h, ch, aspect)
    x = _clamp(cx - crop_w / 2.0, 0.0, max(0.0, src_w - crop_w))
    y = _clamp(cy - crop_h / 2.0, 0.0, max(0.0, src_h - crop_h))
    return CropRect(x=x, y=y, w=crop_w, h=crop_h)


def build_layout_trajectory(
    tracks: list[FaceTrack],
    active_series: list[int | None],
    video_info: VideoInfo,
    start: float,
    end: float,
    sample_fps: float = 5.0,
    smart: bool = True,
    seed: int = 0,
    single_trajectory: list[tuple[float, CropRect]] | None = None,
) -> list[tuple[float, FrameLayout]]:
    """Build a timeline of single-crop and stacked two-person layouts.

    Two people who are both speaking in the same stretch get a stable stacked
    split screen (left person on top, right person on bottom). Longer split
    stretches occasionally cut to a 5-8 second full-frame solo view of the
    active speaker, then return to the split layout.
    """
    if end < start:
        end = start
    duration = end - start
    times = [start + t for t in _sample_times(duration, sample_fps)]
    if times and times[-1] < end - 1e-9:
        times.append(end)
    tracks = _filter_spurious_tracks(tracks, duration, sample_fps)
    if single_trajectory is None:
        single_trajectory = build_crop_trajectory(
            tracks,
            active_series,
            video_info,
            start,
            end,
            sample_fps=sample_fps,
            smart=smart,
        )
    tracks = _stabilize_tracks(tracks)
    single_rects = [rect for _t, rect in single_trajectory]
    if len(single_rects) != len(times):
        # Align by nearest timestamp if a caller supplied a custom trajectory.
        single_rects = []
        for t in times:
            nearest = min(single_trajectory, key=lambda item: abs(item[0] - t))
            single_rects.append(nearest[1])

    if not smart or not tracks or not active_series:
        return [
            (t, FrameLayout(mode="single", primary=rect))
            for t, rect in zip(times, single_rects)
        ]

    src_w = float(video_info.width)
    src_h = float(video_info.height)
    n = len(times)

    def active_at(i: int) -> int | None:
        if not active_series:
            return None
        idx = max(0, min(len(active_series) - 1, i))
        return active_series[idx]

    visible_ids: list[list[int]] = []
    for t in times:
        rel_t = t - start
        visible_ids.append(
            [track.track_id for track in tracks if _sample_at(track, rel_t) is not None]
        )

    # Find stretches where at least two people are visible. A stretch becomes
    # a split-screen conversation when the active speaker alternates between
    # at least two of those visible people.
    split_runs: list[tuple[int, int]] = []
    i = 0
    while i < n:
        if len(visible_ids[i]) < 2:
            i += 1
            continue
        j = i
        while j < n and len(visible_ids[j]) >= 2:
            j += 1
        active_indices: list[int] = []
        active_counts: dict[int, int] = {}
        for idx in range(i, j):
            active = active_at(idx)
            if active in visible_ids[idx]:
                active_indices.append(idx)
                active_counts[active] = active_counts.get(active, 0) + 1
        if (
            active_indices
            and sum(1 for count in active_counts.values() if count >= 2) >= 2
        ):
            run_start = active_indices[0]
            run_end = active_indices[-1] + 1
            if times[run_end - 1] - times[run_start] >= 2.0 - 1e-9:
                split_runs.append((run_start, run_end))
        i = j

    if not split_runs:
        return [
            (t, FrameLayout(mode="single", primary=rect))
            for t, rect in zip(times, single_rects)
        ]

    layouts = [
        FrameLayout(mode="single", primary=rect)
        for rect in single_rects
    ]
    rng = random.Random(seed)
    pane_aspect = 9.0 / 8.0
    # Split panes are 9:8 and often contain a small picture-in-picture face.
    # A half-frame floor would include the main video's face in the same pane.
    pane_min_h = max(64.0, min(src_w, src_h) * 0.08)

    for i0, i1 in split_runs:
        run_times = times[i0:i1]
        if len(run_times) < 2:
            continue
        presence: dict[int, int] = {}
        active_counts: dict[int, int] = {}
        for track in tracks:
            presence[track.track_id] = sum(
                1
                for t in run_times
                if _sample_at(track, t - start) is not None
            )
            active_counts[track.track_id] = sum(
                1 for idx in range(i0, i1) if active_at(idx) == track.track_id
            )
        chosen = sorted(
            tracks,
            key=lambda tr: (
                active_counts.get(tr.track_id, 0),
                presence.get(tr.track_id, 0),
            ),
            reverse=True,
        )[:2]
        if len(chosen) < 2:
            continue

        def avg_cx(track: FaceTrack) -> float:
            rel_lo = times[i0] - start
            rel_hi = times[i1 - 1] - start
            samples = [
                s for s in track.samples if rel_lo - 1e-6 <= s.t <= rel_hi + 1e-6
            ]
            if not samples:
                samples = track.samples
            return sum(s.x + s.w / 2.0 for s in samples) / max(1, len(samples))

        chosen.sort(key=avg_cx)
        top_track, bottom_track = chosen[0], chosen[1]

        def track_targets(track: FaceTrack, run_times: list[float]) -> list[tuple[float, float, float]]:
            targets: list[tuple[float, float, float] | None] = []
            for t in run_times:
                rel_t = t - start
                face = _nearest_sample(track, rel_t)
                if face is None:
                    targets.append(None)
                else:
                    others: list[FaceDetection] = []
                    for other in tracks:
                        if other.track_id == track.track_id:
                            continue
                        sample = _sample_at(other, rel_t)
                        if sample is not None:
                            others.append(sample)
                    targets.append(
                        _face_target_avoiding_others(
                            face,
                            others,
                            src_w,
                            src_h,
                            pane_aspect,
                            pane_min_h,
                        )
                    )
            return _smooth_targets(targets, run_times, sample_fps)

        top_targets = track_targets(top_track, run_times)
        bottom_targets = track_targets(bottom_track, run_times)
        for offset, idx in enumerate(range(i0, i1)):
            layouts[idx] = FrameLayout(
                mode="split",
                primary=_rect_from_target(top_targets[offset], src_w, src_h, pane_aspect),
                secondary=_rect_from_target(bottom_targets[offset], src_w, src_h, pane_aspect),
            )

        # Insert occasional 5-8 second solo cutaways during long split runs.
        cursor = run_times[0]
        first_cutaway = True
        while True:
            gap = rng.uniform(6.0, 10.0) if first_cutaway else rng.uniform(10.0, 15.0)
            solo_dur = rng.uniform(5.0, 8.0)
            solo_start = cursor + gap
            solo_end = solo_start + solo_dur
            if solo_end > run_times[-1] - 4.0:
                break
            idxs = [
                idx
                for idx in range(i0, i1)
                if solo_start <= times[idx] < solo_end
            ]
            if len(idxs) < 2:
                break
            counts = {
                track.track_id: sum(
                    1 for idx in idxs if active_at(idx) == track.track_id
                )
                for track in (top_track, bottom_track)
            }
            speaker_id = max(counts, key=lambda tid: counts[tid])
            if counts[speaker_id] == 0:
                speaker_id = top_track.track_id
            speaker = top_track if speaker_id == top_track.track_id else bottom_track
            solo_times = [times[idx] for idx in idxs]
            solo_targets: list[tuple[float, float, float] | None] = []
            for t in solo_times:
                rel_t = t - start
                face = _nearest_sample(speaker, rel_t)
                if face is None:
                    solo_targets.append(None)
                    continue
                other = bottom_track if speaker.track_id == top_track.track_id else top_track
                other_face = _sample_at(other, rel_t)
                solo_targets.append(
                    _face_target_avoiding_others(
                        face,
                        [] if other_face is None else [other_face],
                        src_w,
                        src_h,
                        9.0 / 16.0,
                        _min_crop_height(src_w, src_h),
                    )
                )
            smoothed = _smooth_targets(solo_targets, solo_times, sample_fps)
            for offset, idx in enumerate(idxs):
                layouts[idx] = FrameLayout(
                    mode="single",
                    primary=_rect_from_target(
                        smoothed[offset], src_w, src_h, 9.0 / 16.0
                    ),
                )
            cursor = solo_end
            first_cutaway = False

    return [
        (t, layout) for t, layout in zip(times, layouts)
    ]
