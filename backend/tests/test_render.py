from __future__ import annotations

import json
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from clipforge_backend import render
from clipforge_backend.captions import Cue, build_ass
from clipforge_backend.config import Settings
from clipforge_backend.errors import CancelledError, PipelineError
from clipforge_backend.probe import VideoInfo, probe_video
from clipforge_backend.speakers import CropRect


def _ffmpeg() -> str:
    binary = shutil.which("ffmpeg")
    if not binary:
        pytest.skip("ffmpeg not available")
    return binary


def _ffprobe() -> str:
    binary = shutil.which("ffprobe")
    if not binary:
        pytest.skip("ffprobe not available")
    return binary


@pytest.fixture
def real_settings(tmp_path: Path) -> Settings:
    s = Settings(
        work_dir=tmp_path / "work",
        model_cache_dir=tmp_path / "models",
        ffmpeg_bin=_ffmpeg(),
        ffprobe_bin=_ffprobe(),
    )
    s.ensure_dirs()
    return s


def _make_video(path: Path, settings: Settings, *, audio: bool) -> Path:
    cmd = [
        settings.ffmpeg_bin,
        "-y",
        "-f",
        "lavfi",
        "-i",
        "testsrc=duration=3:size=640x360:rate=30",
    ]
    if audio:
        cmd += [
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=3",
            "-shortest",
            "-c:a",
            "aac",
        ]
    cmd += [
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(path),
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    return path


def _write_ass(tmp_path: Path) -> Path:
    ass_path = tmp_path / "captions.ass"
    ass_path.write_text(
        build_ass([Cue(text="Hello world", start=0.1, end=1.5)], "bold-pop"),
        encoding="utf-8",
    )
    return ass_path


def _center_trajectory(duration: float) -> list[tuple[float, CropRect]]:
    # 640x360 source, 9:16 center crop.
    rect = CropRect(x=(640 - 360 * 9 / 16) / 2, y=0.0, w=360 * 9 / 16, h=360.0)
    return [(0.0, rect), (duration, CropRect(rect.x, rect.y, rect.w, rect.h))]


def _ffprobe_json(path: Path, settings: Settings) -> dict:
    proc = subprocess.run(
        [
            settings.ffprobe_bin,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(proc.stdout)


def test_render_generates_1080x1920_mp4_with_audio(
    tmp_path: Path, real_settings: Settings
) -> None:
    video = _make_video(tmp_path / "src.mp4", real_settings, audio=True)
    info = probe_video(video, real_settings)
    ass_path = _write_ass(tmp_path)
    out = tmp_path / "out.mp4"

    render.render_short(
        video=video,
        out_path=out,
        start=0.0,
        end=2.0,
        video_info=info,
        trajectory=_center_trajectory(2.0),
        ass_path=ass_path,
        settings=real_settings,
    )

    assert out.is_file() and out.stat().st_size > 0
    data = _ffprobe_json(out, real_settings)
    streams = data["streams"]
    vstream = next(s for s in streams if s["codec_type"] == "video")
    astream = next((s for s in streams if s["codec_type"] == "audio"), None)
    assert vstream["width"] == 1080
    assert vstream["height"] == 1920
    assert vstream["codec_name"] == "h264"
    assert vstream["pix_fmt"] == "yuv420p"
    assert astream is not None
    assert astream["codec_name"] == "aac"
    duration = float(data["format"]["duration"])
    assert abs(duration - 2.0) <= 0.2


def test_render_no_audio_source(tmp_path: Path, real_settings: Settings) -> None:
    video = _make_video(tmp_path / "silent.mp4", real_settings, audio=False)
    info = probe_video(video, real_settings)
    assert info.has_audio is False
    ass_path = _write_ass(tmp_path)
    out = tmp_path / "out.mp4"

    render.render_short(
        video=video,
        out_path=out,
        start=0.0,
        end=2.0,
        video_info=info,
        trajectory=_center_trajectory(2.0),
        ass_path=ass_path,
        settings=real_settings,
    )

    assert out.is_file() and out.stat().st_size > 0
    data = _ffprobe_json(out, real_settings)
    assert not any(s["codec_type"] == "audio" for s in data["streams"])
    vstream = next(s for s in data["streams"] if s["codec_type"] == "video")
    assert vstream["width"] == 1080
    assert vstream["height"] == 1920


def test_render_cancel_removes_partial(tmp_path: Path, real_settings: Settings) -> None:
    video = _make_video(tmp_path / "src.mp4", real_settings, audio=True)
    info = probe_video(video, real_settings)
    ass_path = _write_ass(tmp_path)
    out = tmp_path / "out.mp4"
    cancel = threading.Event()
    cancel.set()

    with pytest.raises(CancelledError):
        render.render_short(
            video=video,
            out_path=out,
            start=0.0,
            end=2.0,
            video_info=info,
            trajectory=_center_trajectory(2.0),
            ass_path=ass_path,
            settings=real_settings,
            cancel=cancel,
        )

    assert not out.exists()


def test_render_drains_large_stderr_without_deadlock(
    tmp_path: Path, real_settings: Settings
) -> None:
    video = _make_video(tmp_path / "src.mp4", real_settings, audio=False)
    info = probe_video(video, real_settings)
    ass_path = _write_ass(tmp_path)
    out = tmp_path / "out.mp4"

    fake_ffmpeg = tmp_path / "fake-ffmpeg"
    fake_ffmpeg.write_text(
        "#!/bin/sh\n"
        "cat >/dev/null\n"
        "head -c 200000 /dev/zero | tr '\\0' 'x' >&2\n"
        "exit 1\n"
    )
    fake_ffmpeg.chmod(fake_ffmpeg.stat().st_mode | 0o111)
    settings = Settings(
        work_dir=real_settings.work_dir,
        model_cache_dir=real_settings.model_cache_dir,
        ffmpeg_bin=str(fake_ffmpeg),
        ffprobe_bin=real_settings.ffprobe_bin,
    )

    with pytest.raises(PipelineError) as excinfo:
        render.render_short(
            video=video,
            out_path=out,
            start=0.0,
            end=0.5,
            video_info=info,
            trajectory=_center_trajectory(0.5),
            ass_path=ass_path,
            settings=settings,
        )
    assert "ffmpeg failed with exit code 1" in str(excinfo.value)
    assert "xxxx" in str(excinfo.value)
    assert not out.exists()


def test_render_progress_reaches_one(tmp_path: Path, real_settings: Settings) -> None:
    video = _make_video(tmp_path / "src.mp4", real_settings, audio=True)
    info = probe_video(video, real_settings)
    ass_path = _write_ass(tmp_path)
    out = tmp_path / "out.mp4"
    values: list[float] = []

    render.render_short(
        video=video,
        out_path=out,
        start=0.0,
        end=2.0,
        video_info=info,
        trajectory=_center_trajectory(2.0),
        ass_path=ass_path,
        settings=real_settings,
        progress_cb=values.append,
    )

    assert values
    assert all(0.0 <= v <= 1.0 for v in values)
    assert all(b >= a for a, b in zip(values, values[1:]))
    assert values[-1] >= 0.99


def test_render_keeps_full_duration_when_audio_is_shorter(
    tmp_path: Path, real_settings: Settings
) -> None:
    video = tmp_path / "short_audio.mp4"
    subprocess.run(
        [
            real_settings.ffmpeg_bin,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=4:size=640x360:rate=30",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(video),
        ],
        check=True,
        capture_output=True,
    )
    info = probe_video(video, real_settings)
    assert info.has_audio is True
    ass_path = _write_ass(tmp_path)
    out = tmp_path / "out.mp4"

    render.render_short(
        video=video,
        out_path=out,
        start=0.0,
        end=3.0,
        video_info=info,
        trajectory=_center_trajectory(3.0),
        ass_path=ass_path,
        settings=real_settings,
    )

    data = _ffprobe_json(out, real_settings)
    duration = float(data["format"]["duration"])
    assert abs(duration - 3.0) <= 0.25


def test_render_split_layout_stacks_two_crops_top_and_bottom(
    tmp_path: Path, real_settings: Settings
) -> None:
    video = tmp_path / "red_blue.mp4"
    subprocess.run(
        [
            real_settings.ffmpeg_bin,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=320x360:r=30:d=1",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=320x360:r=30:d=1",
            "-filter_complex",
            "hstack=inputs=2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(video),
        ],
        check=True,
        capture_output=True,
    )
    info = probe_video(video, real_settings)
    ass_path = _write_ass(tmp_path)
    out = tmp_path / "split.mp4"
    left = CropRect(x=0.0, y=0.0, w=320.0, h=360.0)
    right = CropRect(x=320.0, y=0.0, w=320.0, h=360.0)
    layout = [
        (0.0, render.FrameLayout(mode="split", primary=left, secondary=right)),
        (1.0, render.FrameLayout(mode="split", primary=left, secondary=right)),
    ]

    render.render_short(
        video=video,
        out_path=out,
        start=0.0,
        end=1.0,
        video_info=info,
        trajectory=_center_trajectory(1.0),
        ass_path=ass_path,
        settings=real_settings,
        layout_trajectory=layout,
    )

    import cv2

    cap = cv2.VideoCapture(str(out))
    assert cap.isOpened()
    cap.set(cv2.CAP_PROP_POS_MSEC, 500.0)
    ok, frame = cap.read()
    cap.release()
    assert ok and frame is not None
    assert frame.shape[:2] == (1920, 1080)
    top = frame[0:200, 0:200].mean(axis=(0, 1))  # BGR
    bottom = frame[1720:1920, 0:200].mean(axis=(0, 1))
    assert top[2] > 150 and top[0] < 100  # red top
    assert bottom[0] > 150 and bottom[2] < 100  # blue bottom


def test_render_draws_caption_renderer_styles_onto_frames(
    tmp_path: Path, real_settings: Settings
) -> None:
    import cv2
    import numpy as np

    from clipforge_backend.caption_render import CaptionRenderer
    from clipforge_backend.transcribe import Word

    video = tmp_path / "black.mp4"
    subprocess.run(
        [
            real_settings.ffmpeg_bin,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x360:r=30:d=1.5",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(video),
        ],
        check=True,
        capture_output=True,
    )
    info = probe_video(video, real_settings)
    ass_path = _write_ass(tmp_path)
    out = tmp_path / "captioned.mp4"
    cue = Cue(
        text="hello world",
        start=0.0,
        end=1.5,
        words=[Word("hello", 0.0, 0.75), Word("world", 0.75, 1.5)],
    )
    renderer = CaptionRenderer([cue], "bold-pop", width=1080, height=1920)

    render.render_short(
        video=video,
        out_path=out,
        start=0.0,
        end=1.5,
        video_info=info,
        trajectory=_center_trajectory(1.5),
        ass_path=ass_path,
        settings=real_settings,
        caption_renderer=renderer,
    )

    cap = cv2.VideoCapture(str(out))
    assert cap.isOpened()
    cap.set(cv2.CAP_PROP_POS_MSEC, 400.0)
    ok, frame = cap.read()
    cap.release()
    assert ok and frame is not None
    # Active word sticker is lime (BGR ~= 61, 255, 200).
    b, g, r = frame[..., 0].astype(int), frame[..., 1].astype(int), frame[..., 2].astype(int)
    assert np.any((g > 180) & (r > 140) & (b < 120))


def test_render_burn_captions_false_leaves_clean_base_video(
    tmp_path: Path, real_settings: Settings
) -> None:
    import cv2
    import numpy as np

    video = tmp_path / "black.mp4"
    subprocess.run(
        [
            real_settings.ffmpeg_bin,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x360:r=30:d=1.5",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(video),
        ],
        check=True,
        capture_output=True,
    )
    info = probe_video(video, real_settings)
    ass_path = _write_ass(tmp_path)
    out = tmp_path / "base.mp4"

    render.render_short(
        video=video,
        out_path=out,
        start=0.0,
        end=1.5,
        video_info=info,
        trajectory=_center_trajectory(1.5),
        ass_path=ass_path,
        settings=real_settings,
        burn_captions=False,
    )

    cap = cv2.VideoCapture(str(out))
    assert cap.isOpened()
    cap.set(cv2.CAP_PROP_POS_MSEC, 400.0)
    ok, frame = cap.read()
    cap.release()
    assert ok and frame is not None
    # No bright caption pixels were drawn onto the black base video.
    assert int(np.max(frame)) < 24
