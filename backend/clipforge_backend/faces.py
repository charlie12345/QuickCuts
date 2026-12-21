"""Face detection, mouth activity, and track linking."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ._lazy import LazyModule
from .config import Settings
from .errors import CancelledError
from .trusted_checksums import YUNET_MODEL

cv2 = LazyModule(
    "cv2",
    "The CPU vision runtime (OpenCV) is not installed. "
    "Open Engines in QuickCuts and install CPU vision support.",
)

YUNET_MODEL_NAME = str(YUNET_MODEL["name"])
YUNET_MODEL_URL = str(YUNET_MODEL["url"])
YUNET_MODEL_SHA256 = str(YUNET_MODEL["sha256"])


@dataclass
class FaceDetection:
    t: float
    x: float
    y: float
    w: float
    h: float
    mouth_open: float = 0.0


@dataclass
class FaceTrack:
    track_id: int
    samples: list[FaceDetection]


def _is_cancelled(cancel: object | None) -> bool:
    if cancel is None:
        return False
    if callable(cancel):
        return bool(cancel())
    is_set = getattr(cancel, "is_set", None)
    if callable(is_set):
        return bool(is_set())
    return bool(cancel)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _yunet_file_valid(path: Path) -> bool:
    try:
        if not path.is_file() or path.stat().st_size <= 0:
            return False
        return _sha256_file(path).lower() == YUNET_MODEL_SHA256.lower()
    except OSError:
        return False


def _ensure_yunet_model(settings: Settings) -> Path | None:
    """Return an already-installed, SHA-256-verified YuNet model, if present.

    This function never performs network I/O during job execution.  YuNet is
    an explicit opt-in download managed through the Engines API; when it is
    not installed, face detection falls back offline to OpenCV's bundled Haar
    cascade.
    """
    cache_dir = Path(settings.model_cache_dir)
    model_path = cache_dir / YUNET_MODEL_NAME
    if _yunet_file_valid(model_path):
        return model_path
    return None


class _Detector:
    def __init__(self, settings: Settings, frame_w: int, frame_h: int) -> None:
        self._yunet = None
        self._haar = None
        model_path = _ensure_yunet_model(settings)
        if model_path is not None:
            try:
                self._yunet = cv2.FaceDetectorYN.create(
                    str(model_path), "", (frame_w, frame_h), 0.6, 0.3, 5000
                )
            except Exception:
                self._yunet = None
        if self._yunet is None and hasattr(cv2, "CascadeClassifier"):
            cascade_path = (
                Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
            )
            if cascade_path.is_file():
                try:
                    cascade = cv2.CascadeClassifier(str(cascade_path))
                    if not cascade.empty():
                        self._haar = cascade
                except Exception:
                    self._haar = None

    def detect(self, frame: np.ndarray) -> list[tuple[float, float, float, float]]:
        h, w = frame.shape[:2]
        if self._yunet is not None:
            try:
                # YuNet's cost grows with input area.  Downscale large frames
                # to a bounded detection resolution and map boxes back, which
                # keeps framing coordinates in source pixels.
                scale = 1.0
                detect_frame = frame
                longest = max(w, h)
                if longest > 960:
                    scale = 960.0 / float(longest)
                    detect_frame = cv2.resize(
                        frame,
                        (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                        interpolation=cv2.INTER_AREA,
                    )
                dh, dw = detect_frame.shape[:2]
                self._yunet.setInputSize((dw, dh))
                _, faces = self._yunet.detect(detect_frame)
                if faces is None:
                    return []
                out: list[tuple[float, float, float, float]] = []
                for row in faces:
                    x, y, fw, fh = (float(v) / scale for v in row[:4])
                    if fw > 0 and fh > 0:
                        out.append((x, y, fw, fh))
                return out
            except Exception:
                pass
        if self._haar is not None:
            scale = 1.0
            detect_frame = frame
            longest = max(w, h)
            if longest > 960:
                scale = 960.0 / float(longest)
                detect_frame = cv2.resize(
                    frame,
                    (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                    interpolation=cv2.INTER_AREA,
                )
            gray = cv2.cvtColor(detect_frame, cv2.COLOR_BGR2GRAY)
            dh, dw = gray.shape[:2]
            min_side = max(24, int(round(0.04 * min(dw, dh))))
            rects = self._haar.detectMultiScale(
                gray,
                scaleFactor=1.1,
                minNeighbors=7,
                minSize=(min_side, min_side),
            )
            return [
                (
                    float(x) / scale,
                    float(y) / scale,
                    float(fw) / scale,
                    float(fh) / scale,
                )
                for x, y, fw, fh in rects
            ]
        return []


def _mouth_activity(
    prev_gray: np.ndarray | None,
    gray: np.ndarray,
    bbox: tuple[float, float, float, float],
) -> float:
    if prev_gray is None or prev_gray.shape != gray.shape:
        return 0.0
    h, w = gray.shape[:2]
    x, y, fw, fh = bbox
    x0 = max(0, int(round(x)))
    x1 = min(w, int(round(x + fw)))
    y0 = max(0, int(round(y + 0.55 * fh)))
    y1 = min(h, int(round(y + fh)))
    if x1 - x0 < 2 or y1 - y0 < 2:
        return 0.0
    cur = gray[y0:y1, x0:x1].astype(np.float32)
    prev = prev_gray[y0:y1, x0:x1].astype(np.float32)
    diff = float(np.mean(np.abs(cur - prev)))
    return float(min(1.0, max(0.0, diff / 32.0)))


def detect_faces(
    video: Path,
    start: float,
    end: float,
    sample_fps: float = 5.0,
    cancel: object | None = None,
    settings: Settings | None = None,
) -> list[FaceDetection]:
    """Detect faces in ``video`` between ``start`` and ``end``.

    Returned timestamps are relative to ``start`` (0 .. end - start).
    """
    if _is_cancelled(cancel):
        raise CancelledError("Face detection cancelled")
    if sample_fps <= 0 or end <= start:
        return []
    if settings is None:
        settings = Settings()

    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        return []

    detections: list[FaceDetection] = []
    detector: _Detector | None = None
    prev_gray: np.ndarray | None = None
    duration = end - start

    def process_frame(frame: np.ndarray, rel_t: float) -> None:
        nonlocal detector, prev_gray
        h, w = frame.shape[:2]
        if detector is None:
            detector = _Detector(settings, w, h)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        min_face_side = max(24.0, 0.03 * min(w, h))
        for bbox in detector.detect(frame):
            x, y, fw, fh = bbox
            x = max(0.0, min(float(w), x))
            y = max(0.0, min(float(h), y))
            fw = max(0.0, min(float(w) - x, fw))
            fh = max(0.0, min(float(h) - y, fh))
            if fw < min_face_side or fh < min_face_side:
                continue
            aspect_ratio = fw / fh
            if aspect_ratio < 0.45 or aspect_ratio > 2.0:
                continue
            mouth = _mouth_activity(prev_gray, gray, (x, y, fw, fh))
            detections.append(
                FaceDetection(
                    t=rel_t,
                    x=x,
                    y=y,
                    w=fw,
                    h=fh,
                    mouth_open=mouth,
                )
            )
        prev_gray = gray

    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        if math.isfinite(fps) and fps > 0:
            # Seek once, then decode sequentially. Repeated CAP_PROP_POS_MSEC
            # seeks are extremely slow on long 4K/HEVC sources.
            start_frame = max(0, int(round(start * fps)))
            cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame)
            frame_idx = start_frame
            next_sample_t = 0.0
            sample_step = 1.0 / sample_fps
            while True:
                if _is_cancelled(cancel):
                    raise CancelledError("Face detection cancelled")
                if not cap.grab():
                    break
                rel_t = frame_idx / fps - start
                if rel_t > duration + 1e-9:
                    break
                if rel_t + 1e-9 >= next_sample_t:
                    ok, frame = cap.retrieve()
                    if ok and frame is not None:
                        process_frame(frame, next_sample_t)
                    next_sample_t += sample_step
                    while next_sample_t <= rel_t + 1e-9:
                        next_sample_t += sample_step
                frame_idx += 1
        else:
            n_samples = max(1, int(math.floor(duration * sample_fps + 1e-9)) + 1)
            for i in range(n_samples):
                if _is_cancelled(cancel):
                    raise CancelledError("Face detection cancelled")
                rel_t = i / sample_fps
                if rel_t > duration + 1e-9:
                    break
                cap.set(cv2.CAP_PROP_POS_MSEC, (start + rel_t) * 1000.0)
                ok, frame = cap.read()
                if not ok or frame is None:
                    continue
                process_frame(frame, rel_t)
    finally:
        cap.release()
    return detections


def _iou(a: FaceDetection, b: FaceDetection) -> float:
    ax0, ay0, ax1, ay1 = a.x, a.y, a.x + a.w, a.y + a.h
    bx0, by0, bx1, by1 = b.x, b.y, b.x + b.w, b.y + b.h
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax1, bx1), min(ay1, by1)
    iw, ih = max(0.0, ix1 - ix0), max(0.0, iy1 - iy0)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    union = a.w * a.h + b.w * b.h - inter
    return inter / union if union > 0 else 0.0


def _match_score(a: FaceDetection, b: FaceDetection) -> float | None:
    """Return a similarity score if two detections likely belong together."""
    iou = _iou(a, b)
    acx, acy = a.x + a.w / 2, a.y + a.h / 2
    bcx, bcy = b.x + b.w / 2, b.y + b.h / 2
    dist = math.hypot(acx - bcx, acy - bcy)
    scale = max(a.w, a.h, b.w, b.h, 1.0)
    norm_dist = dist / scale
    size_ratio = max(a.w, b.w) / max(1.0, min(a.w, b.w))
    if size_ratio > 2.5:
        return None
    if iou >= 0.2:
        return iou + max(0.0, 1.0 - norm_dist)
    if norm_dist <= 0.75:
        return 1.0 - norm_dist
    return None


def link_tracks(
    detections: list[FaceDetection],
    max_gap_sec: float = 0.6,
    min_samples: int = 2,
) -> list[FaceTrack]:
    """Link per-frame detections into tracks using IoU/centroid matching."""
    if not detections:
        return []
    ordered = sorted(detections, key=lambda d: d.t)
    # Group detections by timestamp so each frame is matched as a batch.
    frames: list[tuple[float, list[FaceDetection]]] = []
    for det in ordered:
        if frames and abs(frames[-1][0] - det.t) < 1e-6:
            frames[-1][1].append(det)
        else:
            frames.append((det.t, [det]))

    tracks: list[FaceTrack] = []
    next_id = 1
    for t, dets in frames:
        # Candidate tracks whose last sample is within the allowed gap.
        candidates = [
            track
            for track in tracks
            if 0.0 <= t - track.samples[-1].t <= max_gap_sec + 1e-9
        ]
        used_tracks: set[int] = set()
        used_dets: set[int] = set()
        # Greedily assign best pairs first.
        pairs: list[tuple[float, int, int]] = []
        for di, det in enumerate(dets):
            for ti, track in enumerate(candidates):
                score = _match_score(track.samples[-1], det)
                if score is not None:
                    pairs.append((score, di, ti))
        pairs.sort(key=lambda p: p[0], reverse=True)
        for _score, di, ti in pairs:
            if di in used_dets or ti in used_tracks:
                continue
            candidates[ti].samples.append(dets[di])
            used_tracks.add(ti)
            used_dets.add(di)
        for di, det in enumerate(dets):
            if di in used_dets:
                continue
            tracks.append(FaceTrack(track_id=next_id, samples=[det]))
            next_id += 1

    result: list[FaceTrack] = []
    for track in tracks:
        if len(track.samples) < min_samples:
            continue
        track.samples.sort(key=lambda d: d.t)
        result.append(track)
    result.sort(key=lambda tr: tr.track_id)
    return result
