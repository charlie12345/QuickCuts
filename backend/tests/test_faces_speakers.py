from __future__ import annotations

import math
import subprocess
import threading
from pathlib import Path

import cv2
import numpy as np
import pytest

from clipforge_backend import faces, proc, speakers
from clipforge_backend.config import Settings
from clipforge_backend.errors import CancelledError
from clipforge_backend.faces import FaceDetection, FaceTrack
from clipforge_backend.probe import VideoInfo


def _det(t: float, x: float, y: float, w: float = 100.0, h: float = 120.0, mouth: float = 0.0) -> FaceDetection:
    return FaceDetection(t=t, x=x, y=y, w=w, h=h, mouth_open=mouth)


def test_link_tracks_bridges_short_gap_and_drops_noise():
    detections: list[FaceDetection] = []
    for i in range(10):
        t = i * 0.2
        if i != 4:  # one-frame gap for face A (0.4 s <= 0.6 s)
            detections.append(_det(t, 100 + 2 * i, 100))
        detections.append(_det(t, 500 - 2 * i, 120))
    # Single-frame spurious face.
    detections.append(_det(6 * 0.2, 900, 800, 80, 80))

    tracks = faces.link_tracks(detections, max_gap_sec=0.6, min_samples=2)

    assert len(tracks) == 2
    assert sorted(len(track.samples) for track in tracks) == [9, 10]
    assert len({track.track_id for track in tracks}) == 2
    assert all(len(track.samples) >= 2 for track in tracks)


def _burst_audio(duration: float, hop: float, switch_at: float) -> list[tuple[float, float]]:
    env: list[tuple[float, float]] = []
    n = int(round(duration / hop))
    for i in range(n):
        t = i * hop
        on = int(t / 0.2) % 2 == 0
        env.append((t, 0.6 if on else 0.01))
    return env


def _mouth_track(track_id: int, x: float, duration: float, fps: float, first_half: bool) -> FaceTrack:
    samples: list[FaceDetection] = []
    n = int(round(duration * fps))
    for i in range(n + 1):
        t = i / fps
        on = int(t / 0.2) % 2 == 0
        in_half = (t < duration / 2) if first_half else (t >= duration / 2)
        mouth = 1.0 if (on and in_half) else 0.0
        samples.append(_det(t, x, 200, 200, 240, mouth))
    return FaceTrack(track_id=track_id, samples=samples)


def test_active_speaker_follows_mouth_audio_correlation():
    duration = 8.0
    fps = 5.0
    tracks = [
        _mouth_track(1, 200, duration, fps, first_half=True),
        _mouth_track(2, 1000, duration, fps, first_half=False),
    ]
    env = _burst_audio(duration, 0.05, switch_at=4.0)

    series = speakers.active_speaker_series(tracks, env, duration, sample_fps=fps)

    assert len(series) == int(round(duration * fps)) + 1
    non_none = [(i, v) for i, v in enumerate(series) if v is not None]
    assert non_none, "expected an active speaker"
    assert non_none[0][1] == 1
    assert non_none[-1][1] == 2
    # First half should be track 1, second half track 2.
    assert series[int(1.0 * fps)] == 1
    assert series[int(6.0 * fps)] == 2
    # No switch between distinct speakers faster than 0.6 s.
    last_change: tuple[int, int] | None = None
    for i, value in enumerate(series):
        if value is None:
            continue
        if last_change is None:
            last_change = (i, value)
            continue
        if value != last_change[1]:
            assert (i - last_change[0]) / fps >= 0.6 - 1e-9
            last_change = (i, value)


def test_single_face_is_active_when_speech_present():
    duration = 4.0
    fps = 5.0
    track = _mouth_track(1, 300, duration, fps, first_half=True)
    env = [(i * 0.05, 0.3) for i in range(int(round(duration / 0.05)))]

    series = speakers.active_speaker_series([track], env, duration, sample_fps=fps)

    assert series
    assert all(value == 1 for value in series)


def test_silent_audio_keeps_previous_or_none():
    duration = 4.0
    fps = 5.0
    track = _mouth_track(1, 300, duration, fps, first_half=True)
    env = [(i * 0.05, 0.0) for i in range(int(round(duration / 0.05)))]

    series = speakers.active_speaker_series([track], env, duration, sample_fps=fps)

    assert series
    assert all(value is None for value in series)


def _static_track(track_id: int, x: float, y: float, w: float, h: float, duration: float, fps: float) -> FaceTrack:
    n = int(round(duration * fps))
    return FaceTrack(
        track_id=track_id,
        samples=[_det(i / fps, x, y, w, h) for i in range(n + 1)],
    )


def test_crop_centers_active_face_and_clamps():
    info = VideoInfo(duration_sec=10.0, width=1920, height=1080, fps=30.0, has_audio=True)
    track = _static_track(1, 1400, 200, 200, 240, 2.0, 5.0)
    active = [1] * 11

    traj = speakers.build_crop_trajectory([track], active, info, start=0.0, end=2.0, sample_fps=5.0)

    assert traj
    face_cx = 1400 + 100
    face_cy = 200 + 120
    for t, rect in traj:
        assert math.isclose(rect.w / rect.h, 9 / 16, rel_tol=1e-6)
        assert abs(rect.h - 624.0) < 2.0
        assert abs((rect.x + rect.w / 2) - face_cx) < 2.0
        assert abs((face_cy - rect.y) - speakers.FACE_TOP_FRACTION * rect.h) < 2.0
        assert rect.x >= -1e-6
        assert rect.y >= -1e-6
        assert rect.x + rect.w <= info.width + 1e-6
        assert rect.y + rect.h <= info.height + 1e-6


def test_crop_vertical_source_no_upscale():
    info = VideoInfo(duration_sec=5.0, width=540, height=960, fps=30.0, has_audio=True)
    track = _static_track(1, 0, 0, 540, 960, 2.0, 5.0)
    active = [1] * 11

    traj = speakers.build_crop_trajectory([track], active, info, start=0.0, end=2.0, sample_fps=5.0)

    assert traj
    for _, rect in traj:
        assert rect.h <= 960 + 1e-6
        assert rect.w <= 540 + 1e-6
        assert rect.x >= -1e-6
        assert rect.y >= -1e-6
        assert rect.x + rect.w <= 540 + 1e-6
        assert rect.y + rect.h <= 960 + 1e-6
        assert math.isclose(rect.w / rect.h, 9 / 16, rel_tol=1e-6)


def test_no_face_center_crop():
    info = VideoInfo(duration_sec=5.0, width=1920, height=1080, fps=30.0, has_audio=True)

    traj = speakers.build_crop_trajectory([], [], info, start=0.0, end=2.0, sample_fps=5.0)

    assert traj
    for _, rect in traj:
        assert abs(rect.h - 1080.0) < 1e-6
        assert abs(rect.w - 1080.0 * 9 / 16) < 1e-6
        assert abs((rect.x + rect.w / 2) - 960.0) < 1e-6
        assert abs(rect.y) < 1e-6


def test_multiple_faces_no_speaker_frame_all_if_they_fit():
    info = VideoInfo(duration_sec=5.0, width=1920, height=1080, fps=30.0, has_audio=True)
    close = [
        _static_track(1, 700, 200, 200, 240, 2.0, 5.0),
        _static_track(2, 1000, 200, 200, 240, 2.0, 5.0),
    ]
    active = [None] * 11

    traj = speakers.build_crop_trajectory(close, active, info, start=0.0, end=2.0, sample_fps=5.0)

    assert traj
    for _, rect in traj:
        assert math.isclose(rect.w / rect.h, 9 / 16, rel_tol=1e-6)
        assert rect.x <= 700 + 1e-6
        assert rect.x + rect.w >= 1200 - 1e-6
        assert rect.y <= 200 + 1e-6
        assert rect.y + rect.h >= 440 - 1e-6
        assert rect.x >= -1e-6 and rect.y >= -1e-6
        assert rect.x + rect.w <= info.width + 1e-6
        assert rect.y + rect.h <= info.height + 1e-6

    far = [
        _static_track(1, 100, 200, 200, 240, 2.0, 5.0),
        _static_track(2, 1600, 200, 200, 240, 2.0, 5.0),
    ]
    traj_far = speakers.build_crop_trajectory(far, active, info, start=0.0, end=2.0, sample_fps=5.0)
    assert traj_far
    # Faces are too far apart to fit; frame one of them fully instead of a
    # center crop that cuts both in half.
    for _, rect in traj_far:
        assert math.isclose(rect.w / rect.h, 9 / 16, rel_tol=1e-6)
        assert rect.x <= 100 + 1e-6 or rect.x <= 1600 + 1e-6
        assert (rect.x <= 100 + 1e-6 and rect.x + rect.w >= 300 - 1e-6) or (
            rect.x <= 1600 + 1e-6 and rect.x + rect.w >= 1800 - 1e-6
        )


def test_smart_off_center_crop():
    info = VideoInfo(duration_sec=5.0, width=1920, height=1080, fps=30.0, has_audio=True)
    track = _static_track(1, 1400, 200, 200, 240, 2.0, 5.0)
    active = [1] * 11

    traj = speakers.build_crop_trajectory(
        [track], active, info, start=0.0, end=2.0, sample_fps=5.0, smart=False
    )

    assert traj
    expected = traj[0][1]
    for _, rect in traj:
        assert rect == expected
        assert abs(rect.h - 1080.0) < 1e-6
        assert abs(rect.w - 1080.0 * 9 / 16) < 1e-6
        assert abs((rect.x + rect.w / 2) - 960.0) < 1e-6
        assert abs(rect.y) < 1e-6


def test_switch_eases_without_jump():
    info = VideoInfo(duration_sec=10.0, width=1920, height=1080, fps=30.0, has_audio=True)
    duration = 4.0
    fps = 5.0
    tracks = [
        _static_track(1, 400, 200, 200, 240, duration, fps),
        _static_track(2, 1200, 200, 200, 240, duration, fps),
    ]
    n = int(round(duration * fps)) + 1
    active = [1 if (i / fps) < 2.0 else 2 for i in range(n)]

    traj = speakers.build_crop_trajectory(tracks, active, info, start=0.0, end=duration, sample_fps=fps)

    assert len(traj) == n
    centers = [rect.x + rect.w / 2 for _, rect in traj]
    # Starts centered on face 1.
    assert abs(centers[0] - 500.0) < 5.0
    # Switch happens at t=2.0; at t=2.2 the crop must be partway between faces
    # (no single-sample jump), and by t=2.4 (~0.4 s) it must reach face 2.
    switch_idx = int(round(2.0 * fps))
    intermediate = centers[switch_idx + 1]
    assert 650.0 < intermediate < 1150.0
    final_idx = int(round(2.4 * fps))
    assert abs(centers[final_idx] - 1300.0) < 5.0
    # Completion time is ~0.4 s (within 0.4-0.6 s).
    completion_t = next(
        t for t, rect in traj
        if t >= 2.0 and abs((rect.x + rect.w / 2) - 1300.0) < 5.0
    )
    assert 0.4 - 1e-6 <= completion_t - 2.0 <= 0.6 + 1e-6
    assert abs(centers[-1] - 1300.0) < 5.0


def test_switch_ease_is_time_based_across_sample_rates():
    info = VideoInfo(duration_sec=10.0, width=1920, height=1080, fps=30.0, has_audio=True)
    duration = 4.0
    results = {}
    for fps in (5.0, 10.0):
        tracks = [
            _static_track(1, 400, 200, 200, 240, duration, fps),
            _static_track(2, 1200, 200, 200, 240, duration, fps),
        ]
        n = int(round(duration * fps)) + 1
        active = [1 if (i / fps) < 2.0 else 2 for i in range(n)]
        traj = speakers.build_crop_trajectory(
            tracks, active, info, start=0.0, end=duration, sample_fps=fps
        )
        centers = [rect.x + rect.w / 2 for _, rect in traj]
        completion_t = next(
            t for t, rect in traj
            if t >= 2.0 and abs((rect.x + rect.w / 2) - 1300.0) < 5.0
        )
        results[fps] = (traj, centers, completion_t)
    # Same wall-clock completion time at both sample rates.
    assert abs(results[5.0][2] - results[10.0][2]) < 0.11
    assert 0.4 - 1e-6 <= results[10.0][2] - 2.0 <= 0.6 + 1e-6
    # Per-sample motion halves when sampling twice as fast.
    max_delta_5 = max(
        abs(b - a) for a, b in zip(results[5.0][1], results[5.0][1][1:])
    )
    max_delta_10 = max(
        abs(b - a) for a, b in zip(results[10.0][1], results[10.0][1][1:])
    )
    assert max_delta_10 < max_delta_5 * 0.8


def test_velocity_limit_scales_with_sample_rate():
    info = VideoInfo(duration_sec=10.0, width=1920, height=1080, fps=30.0, has_audio=True)
    duration = 3.0
    max_deltas = {}
    for fps in (5.0, 10.0):
        n = int(round(duration * fps)) + 1
        samples = []
        for i in range(n):
            t = i / fps
            x = 400.0 if t < 1.0 else 1200.0
            samples.append(_det(t, x, 200, 200, 240))
        track = FaceTrack(track_id=1, samples=samples)
        active = [1] * n
        traj = speakers.build_crop_trajectory(
            [track], active, info, start=0.0, end=duration, sample_fps=fps
        )
        xs = [rect.x for _, rect in traj]
        max_deltas[fps] = max(abs(b - a) for a, b in zip(xs, xs[1:]))
    # 600 px/s center limit => 120 px per 0.2 s at 5 fps, 60 px per 0.1 s at 10 fps.
    assert max_deltas[5.0] <= 120.0 + 1e-6
    assert max_deltas[10.0] <= 60.0 + 1e-6
    assert abs(max_deltas[5.0] / max_deltas[10.0] - 2.0) < 0.2


def _draw_synthetic_face(mouth_open: float = 0.0) -> np.ndarray:
    rng = np.random.default_rng(0)
    img = np.full((320, 320, 3), 200, np.uint8)
    for y in range(320):
        img[y, :, :] = np.clip(200 - y * 0.15, 0, 255)
    mask = np.zeros((320, 320), np.uint8)
    cv2.ellipse(mask, (160, 160), (85, 110), 0, 0, 360, 255, -1)
    skin = np.zeros_like(img)
    skin[:] = (170, 185, 210)
    noise = rng.normal(0, 6, (320, 320, 3))
    skin = np.clip(skin.astype(np.float32) + noise, 0, 255).astype(np.uint8)
    img = np.where(mask[..., None] > 0, skin, img)
    cv2.ellipse(img, (160, 95), (92, 60), 0, 180, 360, (35, 30, 25), -1)
    cv2.ellipse(img, (160, 120), (80, 30), 0, 0, 360, (150, 165, 190), -1)
    cv2.ellipse(img, (125, 145), (25, 15), 0, 0, 360, (120, 135, 160), -1)
    cv2.ellipse(img, (195, 145), (25, 15), 0, 0, 360, (120, 135, 160), -1)
    cv2.ellipse(img, (125, 145), (18, 9), 0, 0, 360, (245, 245, 245), -1)
    cv2.ellipse(img, (195, 145), (18, 9), 0, 0, 360, (245, 245, 245), -1)
    cv2.circle(img, (125, 145), 8, (60, 40, 30), -1)
    cv2.circle(img, (195, 145), 8, (60, 40, 30), -1)
    cv2.circle(img, (125, 145), 4, (10, 10, 10), -1)
    cv2.circle(img, (195, 145), 4, (10, 10, 10), -1)
    cv2.ellipse(img, (125, 125), (28, 6), 0, 180, 360, (30, 25, 20), -1)
    cv2.ellipse(img, (195, 125), (28, 6), 0, 180, 360, (30, 25, 20), -1)
    cv2.line(img, (160, 145), (155, 185), (110, 125, 150), 4)
    cv2.ellipse(img, (160, 188), (15, 7), 0, 0, 360, (120, 135, 160), -1)
    mouth_h = int(10 + 14 * mouth_open)
    cv2.ellipse(img, (160, 220), (35, mouth_h), 0, 0, 180, (70, 45, 50), -1)
    cv2.ellipse(img, (160, 220), (35, 6), 0, 180, 360, (90, 60, 65), -1)
    cv2.ellipse(img, (160, 260), (50, 15), 0, 0, 360, (150, 165, 190), -1)
    return cv2.GaussianBlur(img, (5, 5), 1.2)


def test_detect_faces_offline_haar_fallback_detects_synthetic_face(
    tmp_path: Path, settings: Settings, monkeypatch
):
    video = tmp_path / "smoke.avi"
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"MJPG"), 10.0, (320, 320))
    assert writer.isOpened()
    for i in range(10):
        writer.write(_draw_synthetic_face(mouth_open=(i % 3) / 2.0))
    writer.release()

    # Force the offline fallback path: no YuNet model available.
    monkeypatch.setattr(faces, "_ensure_yunet_model", lambda _settings: None)
    detections = faces.detect_faces(video, 0.0, 1.0, sample_fps=5.0, settings=settings)

    assert detections, "offline Haar fallback should detect the synthetic face"
    for det in detections:
        assert 0.0 <= det.t <= 1.0
        assert 0.0 <= det.mouth_open <= 1.0
        assert det.w > 20 and det.h > 20
    # Detected box should overlap the drawn face region (roughly centered).
    assert any(
        det.x < 240 and det.x + det.w > 80 and det.y < 270 and det.y + det.h > 50
        for det in detections
    )

    cancel = threading.Event()
    cancel.set()
    with pytest.raises(CancelledError):
        faces.detect_faces(video, 0.0, 1.0, sample_fps=5.0, cancel=cancel, settings=settings)


def test_audio_envelope_parses_pcm(monkeypatch):
    pcm = (np.sin(np.linspace(0, 2 * np.pi * 440, 16000)) * 16000).astype(np.int16)

    class Proc:
        returncode = 0
        stdout = pcm.tobytes()
        stderr = b""

    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        return Proc()

    monkeypatch.setattr(speakers.subprocess, "run", fake_run)
    settings = Settings()
    env = speakers.audio_envelope(Path("video.mp4"), 1.0, 2.0, settings, hop_sec=0.05)

    assert len(env) == 20
    assert env[0][0] == pytest.approx(0.0)
    assert env[1][0] == pytest.approx(0.05)
    assert all(value > 0.1 for _, value in env)
    assert "-ss" in captured["cmd"]
    assert "16000" in captured["cmd"]


def test_yunet_ensure_model_never_downloads_during_jobs(tmp_path: Path, monkeypatch) -> None:
    import urllib.request

    settings = Settings(model_cache_dir=tmp_path / "models")

    def forbidden(*args, **kwargs):
        raise AssertionError("YuNet must never download automatically during jobs")

    monkeypatch.setattr(urllib.request, "urlopen", forbidden)
    assert faces._ensure_yunet_model(settings) is None
    assert not (settings.model_cache_dir / faces.YUNET_MODEL_NAME).exists()


def test_yunet_corrupt_cache_is_rejected_offline_and_falls_back(
    tmp_path: Path, monkeypatch
) -> None:
    import urllib.request

    settings = Settings(model_cache_dir=tmp_path / "models")
    settings.model_cache_dir.mkdir(parents=True)
    cached = settings.model_cache_dir / faces.YUNET_MODEL_NAME
    cached.write_bytes(b"corrupt-model")

    def offline(*args, **kwargs):
        raise OSError("offline")

    monkeypatch.setattr(urllib.request, "urlopen", offline)
    assert faces._ensure_yunet_model(settings) is None
    # The corrupt file is not trusted or silently deleted.
    assert cached.read_bytes() == b"corrupt-model"


def test_group_framing_keeps_faces_when_margin_exceeds_frame():
    info = VideoInfo(duration_sec=5.0, width=1920, height=1080, fps=30.0, has_audio=True)
    # Faces span nearly the full height and sit off-center; the 20% vertical
    # margin cannot fit, but the faces themselves fit inside a 9:16 crop.
    tracks = [
        _static_track(1, 100, 40, 200, 1000, 2.0, 5.0),
        _static_track(2, 400, 40, 200, 1000, 2.0, 5.0),
    ]
    active = [None] * 11
    traj = speakers.build_crop_trajectory(tracks, active, info, start=0.0, end=2.0, sample_fps=5.0)
    assert traj
    for _, rect in traj:
        assert rect.x <= 100 + 1e-6
        assert rect.x + rect.w >= 600 - 1e-6
        assert rect.y <= 40 + 1e-6
        assert rect.y + rect.h >= 1040 - 1e-6


def test_audio_envelope_cancel_terminates_subprocess(monkeypatch):
    cancel = threading.Event()
    captured = {}

    class FakeProc:
        returncode = None
        stdout = None
        stderr = None

        def __init__(self, cmd, **kwargs):
            captured["proc"] = self
            self.terminated = False

        def communicate(self, timeout=None):
            cancel.set()
            raise subprocess.TimeoutExpired(cmd="fake", timeout=timeout)

        def poll(self):
            return self.returncode

        def terminate(self):
            self.terminated = True
            self.returncode = -15

        def kill(self):
            self.returncode = -9

        def wait(self, timeout=None):
            return self.returncode if self.returncode is not None else -15

    monkeypatch.setattr(proc.subprocess, "Popen", FakeProc)
    with pytest.raises(CancelledError):
        speakers.audio_envelope(
            Path("video.mp4"), 1.0, 2.0, Settings(), cancel=cancel
        )
    assert captured["proc"].terminated is True


def test_detect_faces_ignores_tiny_false_positive_boxes(monkeypatch):
    frame = np.zeros((1460, 2654, 3), dtype=np.uint8)
    reads = {"n": 0}

    class FakeCapture:
        def __init__(self, path):
            pass

        def isOpened(self):
            return True

        def get(self, prop):
            return 0.0

        def set(self, prop, value):
            return True

        def read(self):
            reads["n"] += 1
            if reads["n"] == 1:
                return True, frame
            return False, None

        def release(self):
            pass

    class FakeDetector:
        def __init__(self, settings, w, h):
            pass

        def detect(self, frame):
            return [
                (879.2, 398.4, 230.0, 329.8),
                (1285.6, 549.0, 12.8, 16.0),
                (220.1, 811.5, 16.0, 20.4),
            ]

    monkeypatch.setattr(faces.cv2, "VideoCapture", FakeCapture)
    monkeypatch.setattr(faces, "_Detector", FakeDetector)

    detections = faces.detect_faces(
        Path("fake.mp4"), 0.0, 0.2, sample_fps=5.0, settings=Settings()
    )

    assert len(detections) == 1
    assert detections[0].w == pytest.approx(230.0)
    assert detections[0].h == pytest.approx(329.8)


def test_group_fallback_frames_largest_face_instead_of_center_crop():
    info = VideoInfo(duration_sec=5.0, width=2654, height=1460, fps=60.0, has_audio=True)
    # A real face on the left and a smaller distant face far to the right.
    # They cannot both fit in a 9:16 crop; the crop should center the main face.
    tracks = [
        _static_track(1, 879, 398, 230, 330, 2.0, 5.0),
        _static_track(2, 2300, 500, 90, 120, 2.0, 5.0),
    ]
    active = [None] * 11

    traj = speakers.build_crop_trajectory(tracks, active, info, start=0.0, end=2.0, sample_fps=5.0)

    assert traj
    face_cx = 879 + 230 / 2.0
    for _, rect in traj:
        assert abs((rect.x + rect.w / 2.0) - face_cx) < 2.0
        assert rect.x <= 879 + 1e-6
        assert rect.x + rect.w >= 879 + 230 - 1e-6


def _alternating_active(duration: float, fps: float, period: float = 2.0) -> list[int]:
    n = int(round(duration * fps)) + 1
    return [1 if int((i / fps) // period) % 2 == 0 else 2 for i in range(n)]


def test_two_person_conversation_uses_stable_split_layout():
    info = VideoInfo(duration_sec=10.0, width=1920, height=1080, fps=30.0, has_audio=True)
    tracks = [
        _static_track(1, 200, 200, 200, 240, 10.0, 5.0),
        _static_track(2, 1400, 200, 200, 240, 10.0, 5.0),
    ]
    active = _alternating_active(10.0, 5.0)

    layout = speakers.build_layout_trajectory(
        tracks, active, info, start=0.0, end=10.0, sample_fps=5.0, seed=1
    )

    assert layout
    assert all(frame.mode == "split" for _t, frame in layout)
    for _t, frame in layout:
        assert frame.secondary is not None
        assert math.isclose(frame.primary.w / frame.primary.h, 9 / 8, rel_tol=1e-6)
        assert math.isclose(frame.secondary.w / frame.secondary.h, 9 / 8, rel_tol=1e-6)
        # Left person stays on top, right person stays on bottom, and both
        # faces remain fully inside their pane.
        assert frame.primary.x <= 200.0 + 1e-6
        assert frame.primary.x + frame.primary.w >= 400.0 - 1e-6
        assert frame.secondary.x <= 1400.0 + 1e-6
        assert frame.secondary.x + frame.secondary.w >= 1600.0 - 1e-6
        assert frame.primary.x + frame.primary.w / 2.0 < frame.secondary.x + frame.secondary.w / 2.0


def test_two_people_with_one_speaker_stay_single_crop():
    info = VideoInfo(duration_sec=10.0, width=1920, height=1080, fps=30.0, has_audio=True)
    tracks = [
        _static_track(1, 200, 200, 200, 240, 10.0, 5.0),
        _static_track(2, 1400, 200, 200, 240, 10.0, 5.0),
    ]
    active = [1] * 51

    layout = speakers.build_layout_trajectory(
        tracks, active, info, start=0.0, end=10.0, sample_fps=5.0, seed=1
    )

    assert layout
    assert all(frame.mode == "single" for _t, frame in layout)


def test_long_split_conversation_inserts_solo_cutaways_and_returns():
    duration = 60.0
    info = VideoInfo(duration_sec=duration, width=1920, height=1080, fps=30.0, has_audio=True)
    tracks = [
        _static_track(1, 200, 200, 200, 240, duration, 5.0),
        _static_track(2, 1400, 200, 200, 240, duration, 5.0),
    ]
    active = _alternating_active(duration, 5.0)

    layout = speakers.build_layout_trajectory(
        tracks, active, info, start=0.0, end=duration, sample_fps=5.0, seed=7
    )
    layout_again = speakers.build_layout_trajectory(
        tracks, active, info, start=0.0, end=duration, sample_fps=5.0, seed=7
    )
    assert [(t, f.mode) for t, f in layout] == [(t, f.mode) for t, f in layout_again]

    modes = [frame.mode for _t, frame in layout]
    times = [t for t, _frame in layout]
    # Find single-mode runs that are bracketed by split mode on both sides.
    solo_runs: list[tuple[float, float]] = []
    i = 0
    while i < len(modes):
        if modes[i] != "single":
            i += 1
            continue
        j = i
        while j < len(modes) and modes[j] == "single":
            j += 1
        if i > 0 and j < len(modes) and modes[i - 1] == "split" and modes[j] == "split":
            solo_runs.append((times[i], times[j - 1]))
        i = j

    assert solo_runs, "expected at least one brief solo cutaway"
    for start, end in solo_runs:
        assert 5.0 - 0.21 <= end - start <= 8.0 + 0.21
    for _t, frame in layout:
        if frame.mode == "single":
            cx = frame.primary.x + frame.primary.w / 2.0
            assert abs(cx - 300.0) < 2.0 or abs(cx - 1500.0) < 2.0


def test_split_layout_only_covers_the_conversation_stretch():
    duration = 20.0
    info = VideoInfo(duration_sec=duration, width=1920, height=1080, fps=30.0, has_audio=True)
    tracks = [
        _static_track(1, 200, 200, 200, 240, duration, 5.0),
        _static_track(2, 1400, 200, 200, 240, duration, 5.0),
    ]
    # Both people are visible for 20 s, but they only converse during 0-6 s.
    active: list[int | None] = []
    for i in range(int(round(duration * 5.0)) + 1):
        t = i / 5.0
        if t < 3.0:
            active.append(1)
        elif t < 6.0:
            active.append(2)
        else:
            active.append(None)

    layout = speakers.build_layout_trajectory(
        tracks, active, info, start=0.0, end=duration, sample_fps=5.0, seed=1
    )

    split_times = [t for t, frame in layout if frame.mode == "split"]
    assert split_times
    assert max(split_times) <= 6.0 + 1e-6
    assert all(frame.mode == "single" for t, frame in layout if t > 6.0 + 1e-6)


def test_detect_faces_seeks_once_and_decodes_sequentially(monkeypatch):
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    state = {"pos": 0, "sets": 0, "grabs": 0}

    class FakeCapture:
        def __init__(self, path):
            pass

        def isOpened(self):
            return True

        def get(self, prop):
            if prop == cv2.CAP_PROP_FPS:
                return 30.0
            return 0.0

        def set(self, prop, value):
            if prop == cv2.CAP_PROP_POS_FRAMES:
                state["sets"] += 1
                state["pos"] = int(value)
                return True
            return False

        def grab(self):
            if state["pos"] >= 30:
                return False
            state["grabs"] += 1
            state["pos"] += 1
            return True

        def retrieve(self):
            return True, frame

        def read(self):
            if not self.grab():
                return False, None
            return self.retrieve()

        def release(self):
            pass

    class FakeDetector:
        def __init__(self, settings, w, h):
            pass

        def detect(self, frame):
            return [(100.0, 80.0, 100.0, 120.0)]

    monkeypatch.setattr(faces.cv2, "VideoCapture", FakeCapture)
    monkeypatch.setattr(faces, "_Detector", FakeDetector)

    detections = faces.detect_faces(
        Path("fake.mp4"), 0.0, 1.0, sample_fps=5.0, settings=Settings()
    )

    assert state["sets"] == 1
    assert [round(d.t, 2) for d in detections] == [0.0, 0.2, 0.4, 0.6, 0.8]


def test_split_pane_for_small_pip_face_does_not_include_neighbouring_face():
    info = VideoInfo(duration_sec=8.0, width=1920, height=1080, fps=30.0, has_audio=True)
    # Small picture-in-picture face near the top-left, large main face below it.
    pip = _static_track(1, 300, 140, 100, 120, 8.0, 5.0)
    main = _static_track(2, 700, 420, 300, 360, 8.0, 5.0)
    active = _alternating_active(8.0, 5.0)

    layout = speakers.build_layout_trajectory(
        [pip, main], active, info, start=0.0, end=8.0, sample_fps=5.0, seed=1
    )

    assert layout
    assert all(frame.mode == "split" for _t, frame in layout)
    for _t, frame in layout:
        top = frame.primary
        bottom = frame.secondary
        assert bottom is not None
        # Top pane contains the small face...
        assert top.x <= 300.0 + 1e-6
        assert top.x + top.w >= 400.0 - 1e-6
        assert top.y <= 140.0 + 1e-6
        assert top.y + top.h >= 260.0 - 1e-6
        # ...and does not reach into the large face below it.
        ix = max(0.0, min(top.x + top.w, 1000.0) - max(top.x, 700.0))
        iy = max(0.0, min(top.y + top.h, 780.0) - max(top.y, 420.0))
        assert ix * iy <= 0.01 * (300.0 * 360.0)
        # Bottom pane contains the large face.
        assert bottom.x <= 700.0 + 1e-6
        assert bottom.x + bottom.w >= 1000.0 - 1e-6
        assert bottom.y <= 420.0 + 1e-6
        assert bottom.y + bottom.h >= 780.0 - 1e-6


def test_single_crop_for_small_pip_face_avoids_neighbouring_head():
    info = VideoInfo(duration_sec=8.0, width=1920, height=1080, fps=30.0, has_audio=True)
    # Small picture-in-picture face near the top-left, larger main face close
    # enough that a half-frame crop around the PiP face reaches its forehead.
    pip = _static_track(1, 300, 140, 100, 120, 8.0, 5.0)
    main = _static_track(2, 420, 420, 300, 360, 8.0, 5.0)
    active = [1] * 41

    traj = speakers.build_crop_trajectory(
        [pip, main], active, info, start=0.0, end=8.0, sample_fps=5.0
    )

    assert traj
    for _t, rect in traj:
        # The PiP face stays inside the crop.
        assert rect.x <= 300.0 + 1e-6
        assert rect.x + rect.w >= 400.0 - 1e-6
        assert rect.y <= 140.0 + 1e-6
        assert rect.y + rect.h >= 260.0 - 1e-6
        # The crop does not include the main face or the hair above it.
        main_top = 420.0 - 0.25 * 360.0
        ix = max(0.0, min(rect.x + rect.w, 720.0) - max(rect.x, 420.0))
        iy = max(0.0, min(rect.y + rect.h, 780.0) - max(rect.y, main_top))
        assert ix * iy <= 1e-6


def test_crop_ignores_single_frame_face_outlier_and_keeps_zoom_stable():
    info = VideoInfo(duration_sec=4.0, width=1920, height=1080, fps=30.0, has_audio=True)
    samples = []
    for i in range(21):
        t = i / 5.0
        if i == 5:
            # One bad detection: shifted right and much larger.
            samples.append(_det(t, 500, 150, 300, 400))
        else:
            samples.append(_det(t, 300, 200, 200, 240))
    track = FaceTrack(track_id=1, samples=samples)
    active = [1] * 21

    traj = speakers.build_crop_trajectory(
        [track], active, info, start=0.0, end=4.0, sample_fps=5.0
    )

    assert traj
    centers = [rect.x + rect.w / 2.0 for _t, rect in traj]
    heights = [rect.h for _t, rect in traj]
    assert max(abs(c - 400.0) for c in centers) < 20.0
    assert max(abs(h - 624.0) for h in heights) < 20.0


def test_crop_center_stays_stable_under_face_jitter():
    info = VideoInfo(duration_sec=4.0, width=1920, height=1080, fps=30.0, has_audio=True)
    samples = []
    for i in range(21):
        t = i / 5.0
        jitter_x = 25.0 if i % 2 == 0 else -25.0
        jitter_h = 30.0 if i % 2 == 0 else -30.0
        samples.append(_det(t, 300 + jitter_x, 200, 200, 240 + jitter_h))
    track = FaceTrack(track_id=1, samples=samples)
    active = [1] * 21

    traj = speakers.build_crop_trajectory(
        [track], active, info, start=0.0, end=4.0, sample_fps=5.0
    )

    assert traj
    centers = [rect.x + rect.w / 2.0 for _t, rect in traj]
    heights = [rect.h for _t, rect in traj]
    assert max(abs(c - 400.0) for c in centers) < 8.0
    assert max(abs(h - 624.0) for h in heights) < 25.0


def test_yunet_detector_downscales_large_frames_and_maps_boxes_back():
    class FakeYuNet:
        def __init__(self):
            self.size = None

        def setInputSize(self, size):
            self.size = size

        def detect(self, frame):
            assert max(frame.shape[:2]) <= 960
            return 1, np.array([[50.0, 25.0, 100.0, 120.0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]], dtype=np.float32)

    detector = object.__new__(faces._Detector)
    detector._yunet = FakeYuNet()
    detector._haar = None
    frame = np.zeros((1920, 1080, 3), dtype=np.uint8)
    boxes = detector.detect(frame)
    assert detector._yunet.size == (540, 960)
    assert len(boxes) == 1
    x, y, w, h = boxes[0]
    assert x == pytest.approx(100.0)
    assert y == pytest.approx(50.0)
    assert w == pytest.approx(200.0)
    assert h == pytest.approx(240.0)


def test_haar_detector_downscales_4k_frames_and_maps_boxes_back():
    captured: dict[str, object] = {}

    class FakeHaar:
        def detectMultiScale(self, gray, *, scaleFactor, minNeighbors, minSize):
            captured["shape"] = gray.shape
            captured["minNeighbors"] = minNeighbors
            captured["minSize"] = minSize
            assert max(gray.shape[:2]) <= 960
            return [(100, 50, 80, 90)]

    detector = object.__new__(faces._Detector)
    detector._yunet = None
    detector._haar = FakeHaar()
    frame = np.zeros((2160, 3840, 3), dtype=np.uint8)
    boxes = detector.detect(frame)
    assert captured["shape"] == (540, 960)
    assert captured["minNeighbors"] == 7
    assert len(boxes) == 1
    x, y, w, h = boxes[0]
    assert x == pytest.approx(400.0)
    assert y == pytest.approx(200.0)
    assert w == pytest.approx(320.0)
    assert h == pytest.approx(360.0)


def test_spurious_brief_lower_frame_noise_does_not_shrink_crop_or_split():
    info = VideoInfo(duration_sec=10.0, width=3840, height=2160, fps=60.0, has_audio=True)
    main = _static_track(1, 1600, 300, 420, 480, 10.0, 5.0)
    # Brief tiny collar/lower-frame false positive (3 frames out of 51).
    noise = FaceTrack(
        track_id=2,
        samples=[
            _det(2.0, 1720, 1100, 90, 90, mouth=0.9),
            _det(2.2, 1725, 1110, 90, 90, mouth=0.9),
            _det(2.4, 1720, 1105, 90, 90, mouth=0.9),
        ],
    )
    active = [2 if 10 <= i <= 12 else 1 for i in range(51)]

    traj = speakers.build_crop_trajectory([main, noise], active, info, start=0.0, end=10.0, sample_fps=5.0)
    layouts = speakers.build_layout_trajectory(
        [main, noise], active, info, start=0.0, end=10.0, sample_fps=5.0, single_trajectory=traj
    )

    assert all(layout.mode == "single" for _t, layout in layouts)
    face_cx = 1600 + 210.0
    face_cy = 300 + 240.0
    for _t, rect in traj:
        assert rect.h >= 1200.0
        assert abs((rect.x + rect.w / 2.0) - face_cx) < 10.0
        assert abs((face_cy - rect.y) - speakers.FACE_TOP_FRACTION * rect.h) < 10.0


def test_vertical_framing_centers_face_not_neck():
    assert speakers.FACE_TOP_FRACTION == pytest.approx(0.44)
    info = VideoInfo(duration_sec=4.0, width=3840, height=2160, fps=30.0, has_audio=True)
    track = _static_track(1, 1600, 500, 420, 480, 2.0, 5.0)
    active = [1] * 11

    traj = speakers.build_crop_trajectory(
        [track], active, info, start=0.0, end=2.0, sample_fps=5.0
    )

    assert traj
    face_cy = 500 + 240.0
    for _t, rect in traj:
        assert abs((face_cy - rect.y) - 0.44 * rect.h) < 2.0
        # Face center sits above the crop midpoint, leaving headroom and
        # keeping the neck/shoulders in the lower part of the frame.
        assert face_cy < rect.y + rect.h / 2.0
