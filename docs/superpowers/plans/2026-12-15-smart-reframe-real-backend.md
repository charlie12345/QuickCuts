# Clipforge Smart Reframe + Real Backend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace Clipforge's simulated clipping with a real local Python backend that transcribes, picks moments, cuts vertical shorts, burns captions, and follows the active speaker with a smart 9:16 reframe.

**Architecture:** A FastAPI service in `backend/` runs a staged pipeline (probe → transcribe → find moments → analyze speakers → cut & caption → render) as background jobs, storing per-job files under `backend/work/<jobId>/`. The React front-end talks to it through new `HttpEngineService` and `HttpClipService` implementations behind the existing `EngineService` / `ClipService` interfaces, keeping the mock/demo path for the bundled demo clip.

**Tech Stack:** Python 3.12 via `uv`, FastAPI, Uvicorn, faster-whisper, OpenCV (YuNet face detector + mouth-region motion fallback; MediaPipe if it installs cleanly), NumPy, FFmpeg/ffprobe, pytest. Front-end: existing Vite + React 19 + TypeScript + Vitest.

**Spec:** `docs/superpowers/specs/2026-12-15-smart-reframe-real-backend-design.md`

## Global Constraints

- Backend lives in `backend/`, Python 3.12 managed with `uv`; must run on CPU without a GPU, using ROCm where available.
- Target output: 1080×1920, 30 fps (source fps capped at 30), H.264 yuv420p, AAC audio, `+faststart`.
- Count rules match the front-end: `cap = clamp(floor(D / (L * 1.5)), 1, 12)`, `auto = clamp(round(D / (L * 7)), 1, min(10, cap))`; if `D < L` then 0.
- Smart framing: active speaker centered horizontally, face ~38–42% from top, crop height `clamp(faceHeight * 2.6, minCropHeight, sourceHeight)`, crop width `height * 9/16`, clamped to source bounds; speaker switches ease over ~0.4 s; hysteresis ≥0.6 s.
- Fallbacks: no face → center cover crop; multiple faces with no clear speaker → frame all faces if they fit in 9:16, else center crop; smart framing off → center crop.
- FFmpeg is detect-only (never installed by the app); Whisper model download is real and cancellable.
- Per-short delete hides the short but keeps its file until the job is deleted so Undo restores a playable short.
- Demo clip (`podcast-ep-142.mp4` / `DEMO_SOURCE`) keeps the existing synthetic preview path; real imported files use the backend end to end.
- Keep existing Vitest suite (48 tests) green; `npm run build` must stay clean.
- Git commits use `-c user.name="Clipforge Builder" -c user.email="builder@clipforge.local"`.

## Review Focus

- **Vertical source narrower than 9:16** (e.g. 540×960): crop must stay inside source bounds, never upscale or produce negative/out-of-range crop rects.
- **Video with no audio stream or no speech**: pipeline must not crash; transcript empty → evenly spaced windows; framing falls back to center crop.
- **Very short source or source shorter than selected length**: job returns a clear error (or zero shorts) instead of crashing or producing negative-length segments.
- **Face track flicker / missed detections**: brief detection gaps and noisy one-frame faces must not cause crop jumps; hysteresis and smoothing hold the frame steady.
- **Cancel mid-job and delete/undo**: cancel aborts work, cleans temp files, and returns to Import; delete then Undo restores a short whose file still plays and downloads.

---

### Task 1: Backend scaffold, health, and real engine status

**Files:**
- Create: `backend/pyproject.toml`
- Create: `backend/clipforge_backend/__init__.py`
- Create: `backend/clipforge_backend/config.py`
- Create: `backend/clipforge_backend/engines.py`
- Create: `backend/clipforge_backend/main.py`
- Create: `backend/tests/conftest.py`
- Create: `backend/tests/test_engines.py`
- Create: `backend/tests/test_api_health.py`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `config.Settings` dataclass: `work_dir: Path`, `model_cache_dir: Path`, `whisper_model: str = "base.en"`, `ffmpeg_bin: str = "ffmpeg"`, `ffprobe_bin: str = "ffprobe"`.
  - `engines.detect_ffmpeg(settings) -> EngineInfoDict` (`{id, status, version?, path?, error?}`).
  - `engines.whisper_status(settings) -> EngineInfoDict` (`{id, status, modelPath, progress?, error?}`).
  - `engines.start_whisper_install(settings) -> None`, `engines.cancel_whisper_install(settings) -> None`.
  - `main.create_app(settings: Settings | None = None) -> FastAPI` with `GET /api/health`, `GET /api/engines`, `POST /api/engines/whisper/install`, `POST /api/engines/whisper/install/cancel`.

- [ ] **Step 1: Create `backend/pyproject.toml`** with project `clipforge-backend`, `requires-python = ">=3.12,<3.13"`, dependencies `fastapi`, `uvicorn[standard]`, `python-multipart`, `faster-whisper`, `numpy`, `opencv-python-headless`, `scipy`, and dev dependency group `pytest`, `httpx`. Add `[tool.pytest.ini_options] testpaths = ["tests"]`. Run `cd backend && uv sync` and confirm it resolves on Python 3.12.

- [ ] **Step 2: Write failing tests** in `backend/tests/test_engines.py`:
  - `test_detect_ffmpeg_finds_binary`: with a temp executable script named `ffmpeg` printing `ffmpeg version 9.1`, `detect_ffmpeg` returns `status == "installed"` and `path` ending in that script.
  - `test_detect_ffmpeg_missing`: with `ffmpeg_bin="definitely-not-ffmpeg"`, returns `status == "missing"`.
  - `test_whisper_status_missing_when_cache_empty`: empty `model_cache_dir` → `status == "missing"`, `modelPath` set.
  - `test_whisper_install_cancel_returns_to_missing`: monkeypatch the download function to block on an event; start install, assert status `downloading`, call cancel, assert status returns to `missing` and no partial model dir remains.
  And in `test_api_health.py`: `test_health_ok` (`GET /api/health` → 200, `ok is True`, `gpu` dict with `available` bool and `devices` list), `test_engines_lists_ffmpeg_and_whisper` (two entries with ids `ffmpeg`, `whisper`).

- [ ] **Step 3: Run tests to verify they fail** — `cd backend && uv run pytest -q`; expect import errors / 404.

- [ ] **Step 4: Implement**
  - `config.py`: `Settings` with env overrides (`CLIPFORGE_WORK_DIR`, `CLIPFORGE_MODEL_CACHE`, `CLIPFORGE_WHISPER_MODEL`, `CLIPFORGE_FFMPEG`, `CLIPFORGE_FFPROBE`), defaults `backend/work`, `backend/models`, `base.en`, `ffmpeg`, `ffprobe`; `ensure_dirs()` creates work/model dirs.
  - `engines.py`: `detect_ffmpeg` resolves binary via `shutil.which` (or path) and runs `-version` for first line; `whisper_status` checks for a non-empty model directory under `model_cache_dir` matching `models--Systran--faster-whisper-{model}` (or `model.bin` marker); install runs a background thread that calls `faster_whisper.download_model(model, cache_dir=...)` (or `WhisperModel` load) with progress tracked in module state, writing to a `.partial` dir then renaming; cancel sets a cancel event, joins briefly, removes `.partial`. Guard with a lock; only one install at a time.
  - `main.py`: `create_app` mounts routers, includes CORS for `http://localhost:5173` and `http://127.0.0.1:5173`, and `GET /api/health` reports version `"0.1.0"` and GPU info from `rocm-smi`/`/dev/kfd` presence (best-effort, never fails).

- [ ] **Step 5: Run tests to verify they pass** — `cd backend && uv run pytest -q`; expect all pass.

- [ ] **Step 6: Commit** — `git add backend && git commit -m "feat(backend): scaffold FastAPI service with health and engine status"`.

---

### Task 2: Probe and transcription

**Files:**
- Create: `backend/clipforge_backend/probe.py`
- Create: `backend/clipforge_backend/transcribe.py`
- Create: `backend/tests/test_probe_transcribe.py`

**Interfaces:**
- Consumes: `config.Settings`.
- Produces:
  - `probe.VideoInfo` dataclass: `duration_sec: float`, `width: int`, `height: int`, `fps: float`, `has_audio: bool`.
  - `probe.probe_video(path: Path, settings) -> VideoInfo` (raises `ProbeError` on unreadable file).
  - `transcribe.Word` dataclass: `text: str`, `start: float`, `end: float`.
  - `transcribe.Segment` dataclass: `text: str`, `start: float`, `end: float`, `words: list[Word]`.
  - `transcribe.extract_audio(video: Path, wav_out: Path, settings) -> None` (16 kHz mono PCM via FFmpeg).
  - `transcribe.transcribe(video: Path, settings, work_dir: Path, cancel: threading.Event | None = None) -> list[Segment]` — returns `[]` when `has_audio` is false or no speech; uses `faster_whisper.WhisperModel(settings.whisper_model, device="auto", compute_type="int8", download_root=str(settings.model_cache_dir))` with `word_timestamps=True`, `vad_filter=True`.

- [ ] **Step 1: Write failing tests** in `backend/tests/test_probe_transcribe.py`:
  - `test_probe_generated_video`: generate a 2 s 320×240 testsrc video with sine audio via FFmpeg fixture; assert duration ≈ 2.0 (±0.2), width 320, height 240, `has_audio is True`.
  - `test_probe_silent_video_has_no_audio`: testsrc only → `has_audio is False`.
  - `test_probe_invalid_file_raises`: text file → `ProbeError`.
  - `test_transcribe_silent_video_returns_empty`: monkeypatch `WhisperModel` to raise if called; silent video → `[]`.
  - `test_transcribe_maps_whisper_segments`: monkeypatch `WhisperModel` to return one segment with two words; assert returned `Segment`/`Word` fields match.

- [ ] **Step 2: Run tests to verify they fail** — `cd backend && uv run pytest tests/test_probe_transcribe.py -q`.

- [ ] **Step 3: Implement** `probe.py` using `ffprobe -v error -print_format json -show_format -show_streams`; pick first video stream for width/height/fps (`avg_frame_rate` parsed, fallback 30), any audio stream for `has_audio`. `transcribe.py` as specified; `extract_audio` runs `ffmpeg -y -i video -vn -ac 1 -ar 16000 -c:a pcm_s16le wav_out`; check `cancel` between segments and raise `CancelledError` (define in `errors.py`).

- [ ] **Step 4: Run tests to verify they pass** — `cd backend && uv run pytest tests/test_probe_transcribe.py -q`.

- [ ] **Step 5: Commit** — `git add backend && git commit -m "feat(backend): add video probe and whisper transcription"`.

---

### Task 3: Moment selection and count rules

**Files:**
- Create: `backend/clipforge_backend/moments.py`
- Create: `backend/tests/test_moments.py`

**Interfaces:**
- Consumes: `transcribe.Segment`.
- Produces:
  - `moments.short_count_bounds(duration_sec: float, length_sec: int) -> tuple[int, int]` returning `(cap, auto)`.
  - `moments.resolve_count(duration_sec, length_sec, count_mode: str, custom_count: int) -> int`.
  - `moments.Moment` dataclass: `start: float`, `end: float`, `title: str`, `hook_score: int`, `segments: list[Segment]`.
  - `moments.select_moments(segments: list[Segment], duration_sec: float, length_sec: int, count: int) -> list[Moment]`.

- [ ] **Step 1: Write failing tests** in `backend/tests/test_moments.py`:
  - `test_count_bounds_match_frontend`: `(600, 30) -> (12, 3)`, `(60, 30) -> (1, 1)`, `(20, 30) -> (0, 0)`, `(2520, 60) -> (12, 6)`.
  - `test_resolve_count_custom_capped`: custom 20 with cap 3 → 3; auto with `(2520, 60)` → 6.
  - `test_selects_requested_count_non_overlapping`: synthetic 120 s transcript with 4 sentence groups, `length_sec=30`, `count=3` → 3 moments, each `end - start == 30`, starts non-overlapping and within `[0, 90]`.
  - `test_hook_phrase_scores_higher`: two equal-length windows, one containing "the secret" / "mistake" / a question → chosen first with higher `hook_score`.
  - `test_empty_transcript_evenly_spaced`: no segments, duration 120, length 30, count 3 → starts `[0, 45, 90]` (evenly spaced within `0..90`), titles like `"Short 1"`.
  - `test_title_from_opening_line_truncated`: opening line longer than 48 chars → title ≤ 48 chars ending cleanly, no trailing punctuation.

- [ ] **Step 2: Run tests to verify they fail** — `cd backend && uv run pytest tests/test_moments.py -q`.

- [ ] **Step 3: Implement** `moments.py`:
  - Count rules exactly as Global Constraints (use `math.floor`/`round` matching JS `Math.round` for positive values).
  - Candidate windows: for each segment boundary start `s` in `[0, duration - L]`, window `[s, s + L]`; score = hook phrase matches (questions ending `?`, numbers, list markers, hook words `secret`, `mistake`, `why`, `how to`, `nobody tells you`, `never`, `stop`, `biggest`, `changed`), speech density (words per second), sentence-boundary start bonus, plus small penalty for overlap with already-picked windows. Pick greedily highest score among windows overlapping picked windows by <25%; cap at `count`. If fewer than `count` candidates, fill remaining with evenly spaced non-overlapping windows. Empty transcript → evenly spaced windows across `0..duration-L`.
  - `hook_score` normalized to 0–100 int from window score; title from first segment text in window, trimmed to ≤48 chars at word boundary.

- [ ] **Step 4: Run tests to verify they pass** — `cd backend && uv run pytest tests/test_moments.py -q`.

- [ ] **Step 5: Commit** — `git add backend && git commit -m "feat(backend): add moment scoring and count rules"`.

---

### Task 4: Face tracking, active speaker detection, and crop trajectory

**Files:**
- Create: `backend/clipforge_backend/faces.py`
- Create: `backend/clipforge_backend/speakers.py`
- Create: `backend/tests/test_faces_speakers.py`

**Interfaces:**
- Consumes: `probe.VideoInfo`, `config.Settings`.
- Produces:
  - `faces.FaceDetection` dataclass: `t: float`, `x: float`, `y: float`, `w: float`, `h: float`, `mouth_open: float` (0–1, or 0 when unavailable).
  - `faces.FaceTrack` dataclass: `track_id: int`, `samples: list[FaceDetection]`.
  - `faces.detect_faces(video: Path, start: float, end: float, sample_fps: float = 5.0, cancel=None) -> list[FaceDetection]` — uses OpenCV YuNet (`cv2.FaceDetectorYN`, model file `face_detection_yunet_2023mar.onnx` downloaded/cached under `settings.model_cache_dir`; if unavailable, fall back to OpenCV Haar cascade shipped with `cv2.data.haarcascades`). Mouth activity from lower-face region frame difference normalized 0–1.
  - `faces.link_tracks(detections: list[FaceDetection], max_gap_sec: float = 0.6, min_samples: int = 2) -> list[FaceTrack]` — IoU/centroid matching, bridges gaps ≤ `max_gap_sec`, drops tracks with `< min_samples`.
  - `speakers.CropRect` dataclass: `x: float`, `y: float`, `w: float`, `h: float`.
  - `speakers.active_speaker_series(tracks: list[FaceTrack], audio_env: list[tuple[float, float]], duration: float, sample_fps: float = 5.0) -> list[int | None]` — per sample time, active track id or `None`; sliding 0.8 s window correlation of mouth-open with audio envelope, threshold 0.25, hysteresis 0.6 s.
  - `speakers.build_crop_trajectory(tracks, active_series, video_info: VideoInfo, start: float, end: float, sample_fps: float = 5.0, smart: bool = True) -> list[tuple[float, CropRect]]` — `(t, rect)` keyframes at `sample_fps` covering `[start, end]`, smoothed (exponential smoothing factor ~0.25, switch ease 0.4 s), clamped to source bounds; fallbacks per Global Constraints.
  - `speakers.audio_envelope(video: Path, start: float, end: float, settings, hop_sec: float = 0.05) -> list[tuple[float, float]]` — RMS per hop from FFmpeg-extracted mono 16 kHz audio.

- [ ] **Step 1: Write failing tests** in `backend/tests/test_faces_speakers.py` (pure synthetic data, no video needed except one optional detection smoke test):
  - `test_link_tracks_bridges_short_gap_and_drops_noise`: two faces moving slightly across 10 frames with a 1-frame gap → 2 tracks; a single-frame spurious face → dropped.
  - `test_active_speaker_follows_mouth_audio_correlation`: two tracks, track 1 mouth signal matches audio bursts in first half, track 2 in second half → active series switches from 1 to 2 with no switch faster than 0.6 s.
  - `test_single_face_is_active_when_speech_present`: one track + non-silent audio → active id 1.
  - `test_silent_audio_keeps_previous_or_none`: silent audio → `None` when no previous.
  - `test_crop_centers_active_face_and_clamps`: 1920×1080 source, face at x=1400,y=200,w=200,h=240 → crop w/h ratio 9/16, height ≈ 624, face center x ≈ crop center x, face center y ≈ 40% of crop height, rect inside source.
  - `test_crop_vertical_source_no_upscale`: 540×960 source, face fills frame → crop height ≤ 960, width ≤ 540, x ≥ 0, y ≥ 0.
  - `test_no_face_center_crop`: no tracks → centered full-height 9:16 crop.
  - `test_multiple_faces_no_speaker_frame_all_if_they_fit`: two close faces, active all `None` → crop contains both faces when a 9:16 rect at reasonable zoom can hold them; far-apart faces → center crop.
  - `test_smart_off_center_crop`: `smart=False` → constant center crop.
  - `test_switch_eases_without_jump`: active switches between two faces 800 px apart → consecutive crop x deltas during 0.4 s transition are bounded (< 150 px per 0.2 s sample) and final crop centers the new face.

- [ ] **Step 2: Run tests to verify they fail** — `cd backend && uv run pytest tests/test_faces_speakers.py -q`.

- [ ] **Step 3: Implement** `faces.py` and `speakers.py` per interfaces. Crop math: `crop_h = clamp(face_h * 2.6, min_crop_h, src_h)` where `min_crop_h = min(src_h, max(src_w * 16 / 9, src_h * 0.5))`; `crop_w = min(src_w, crop_h * 9 / 16)`; if `crop_w < crop_h * 9/16`, reduce `crop_h = crop_w * 16 / 9`; clamp `x` to `[0, src_w - crop_w]`, `y` to `[0, src_h - crop_h]`; target face center at `(crop_x + crop_w/2, crop_y + 0.40*crop_h)`. Smoothing: per-sample exponential blend toward target; on speaker switch, blend over `0.4 * sample_fps` samples. Audio envelope via `ffmpeg -ss start -t dur -i video -vn -ac 1 -ar 16000 -f s16le -` parsed with `np.frombuffer`.

- [ ] **Step 4: Run tests to verify they pass** — `cd backend && uv run pytest tests/test_faces_speakers.py -q`.

- [ ] **Step 5: Commit** — `git add backend && git commit -m "feat(backend): add face tracking, active speaker detection, and crop trajectory"`.

---

### Task 5: Caption cues and ASS generation for all 10 styles

**Files:**
- Create: `backend/clipforge_backend/captions.py`
- Create: `backend/tests/test_captions.py`

**Interfaces:**
- Consumes: `transcribe.Segment`, `types.CaptionStyleId` string ids.
- Produces:
  - `captions.Cue` dataclass: `text: str`, `start: float`, `end: float`, `words: list[Word]` (times relative to short start).
  - `captions.build_cues(segments: list[Segment], start: float, end: float) -> list[Cue]` — clips segments/words to `[start, end]`, groups into lines of ≤5 words or ≤2.0 s, breaks at sentence punctuation, times relative to `start`.
  - `captions.STYLE_IDS: tuple[str, ...]` — the 10 ids: `bold-pop, karaoke, word-reveal, neon-pulse, clean-lower, comic-bounce, typewriter, glitch-cut, gradient-wave, spotlight`.
  - `captions.build_ass(cues: list[Cue], style_id: str, width: int = 1080, height: int = 1920) -> str` — valid ASS document with `[Script Info]` (`PlayResX 1080`, `PlayResY 1920`), one `[V4+ Styles]` entry per style, `[Events]` Dialogue lines with `\k` karaoke timings where applicable, positioned in lower third (MarginV ~260) so faces at 40% stay clear.

- [ ] **Step 1: Write failing tests** in `backend/tests/test_captions.py`:
  - `test_build_cues_clips_and_groups`: segments spanning 10–50 s, short `[20, 50]` → all cues within `[0, 30]`, each ≤5 words and ≤2.0 s, text preserved in order, sentence breaks respected.
  - `test_build_cues_empty`: no segments → `[]`.
  - `test_build_ass_all_styles_valid`: for every id in `STYLE_IDS`, output contains `[Script Info]`, `PlayResX: 1080`, `PlayResY: 1920`, `[V4+ Styles]`, `[Events]`, and one `Dialogue:` per cue with `0:00:` timestamps.
  - `test_build_ass_escapes_braces_and_newlines`: cue text containing `{`, `}`, `\n` is sanitized so no override tags leak.
  - `test_karaoke_style_has_k_timings`: `karaoke` and `word-reveal` dialogues include `\k` tags; `clean-lower` does not.
  - `test_unknown_style_falls_back_to_bold_pop`: unknown id produces same style line as `bold-pop` without raising.

- [ ] **Step 2: Run tests to verify they fail** — `cd backend && uv run pytest tests/test_captions.py -q`.

- [ ] **Step 3: Implement** `captions.py`. Style mapping (ASS approximations): Bold Pop = Inter/Arial Black 92 bold white with black outline 8 + lime `\c&H3DFFC8&` accent on first word; Karaoke = 84 bold white with `\k` fill lime; Word Reveal = 84 bold white, each word appears via `\k` with `\alpha&HFF&`→`\alpha&H00&`; Neon Pulse = 84 bold white, violet outline `&HFF5C7C&` + `\blur4`; Clean Lower = 64 semi-bold white on translucent black box (`BorderStyle=3`); Comic Bounce = 88 bold amber with `\t` scale bounce; Typewriter = 72 monospace white, per-word `\k` with no fill; Glitch Cut = 84 bold white with red/cyan offset via `\t`/`\fscx` jitter approximation; Gradient Wave = 84 bold lime→violet via `\t` color transition; Spotlight = 84 bold white with amber glow `\blur6`. Sanitize `{`/`}` to full-width or strip, replace newlines with spaces. Use `libass`-safe fonts (`DejaVu Sans` fallback if Inter absent; document in README).

- [ ] **Step 4: Run tests to verify they pass** — `cd backend && uv run pytest tests/test_captions.py -q`.

- [ ] **Step 5: Commit** — `git add backend && git commit -m "feat(backend): add caption cues and ASS generation for all styles"`.

---

### Task 6: Render pipeline (crop, encode, burn captions, mux audio)

**Files:**
- Create: `backend/clipforge_backend/render.py`
- Create: `backend/tests/test_render.py`

**Interfaces:**
- Consumes: `probe.VideoInfo`, `speakers.CropRect`, `captions.Cue`, `captions.build_ass`, `config.Settings`.
- Produces:
  - `render.render_short(video: Path, out_path: Path, start: float, end: float, video_info: VideoInfo, trajectory: list[tuple[float, CropRect]], ass_path: Path, settings, progress_cb: Callable[[float], None] | None = None, cancel: threading.Event | None = None) -> None`.
  - Behavior: decode source segment with OpenCV (`cv2.VideoCapture`, seek to `start`), for each frame interpolate crop rect from trajectory at frame time, crop and resize to 1080×1920, write raw BGR frames to an FFmpeg subprocess (`-f rawvideo -pix_fmt bgr24 -s 1080x1920 -r 30 -i -`), with second input `-ss start -t dur -i video` for audio, filter `ass=ass_path`, encode `-c:v libx264 -pix_fmt yuv420p -preset veryfast -crf 21 -c:a aac -b:a 160k -movflags +faststart -shortest out_path`. If no audio stream, omit audio input/map. Frame rate: output 30 fps; sample source frames at source fps and resample by timestamp (duplicate/drop frames as needed) so output duration matches `end - start` within 0.1 s. `progress_cb` receives 0–1 per frame. Check `cancel` each frame and terminate FFmpeg, raise `CancelledError`, remove partial output.

- [ ] **Step 1: Write failing tests** in `backend/tests/test_render.py`:
  - `test_render_generates_1080x1920_mp4_with_audio`: generate 3 s 640×360 testsrc + sine video; render `[0, 2]` with center crop and a simple ASS file; assert output exists, ffprobe width 1080, height 1920, duration ≈ 2.0 (±0.2), has audio stream, codec h264.
  - `test_render_no_audio_source`: silent testsrc → output has no audio stream and still renders.
  - `test_render_cancel_removes_partial`: cancel event set before render → raises `CancelledError`, `out_path` does not exist.
  - `test_render_progress_reaches_one`: `progress_cb` values monotonic and final ≥ 0.99.

- [ ] **Step 2: Run tests to verify they fail** — `cd backend && uv run pytest tests/test_render.py -q`.

- [ ] **Step 3: Implement** `render.py` per interface. Ensure `ass_path` is passed with escaped path (`ass=filename='...'` or run FFmpeg with `cwd=ass_path.parent` and relative filename). Kill subprocess on cancel and on exception.

- [ ] **Step 4: Run tests to verify they pass** — `cd backend && uv run pytest tests/test_render.py -q`.

- [ ] **Step 5: Commit** — `git add backend && git commit -m "feat(backend): render cropped captioned vertical shorts"`.

---

### Task 7: Job API, pipeline orchestration, lifecycle, and file serving

**Files:**
- Create: `backend/clipforge_backend/errors.py`
- Create: `backend/clipforge_backend/jobs.py`
- Create: `backend/clipforge_backend/pipeline.py`
- Modify: `backend/clipforge_backend/main.py`
- Create: `backend/tests/test_jobs_api.py`

**Interfaces:**
- Consumes: all prior backend modules.
- Produces:
  - `errors.CancelledError(Exception)`, `errors.ProbeError(Exception)`, `errors.PipelineError(Exception)`.
  - `jobs.JobStore(settings)` with:
    - `create_job(upload: BinaryIO, filename: str, settings_payload: dict) -> str` (saves upload to `work/<jobId>/source<ext>`, starts worker thread).
    - `get_job(job_id) -> dict | None` → `{id, status, progress: {percent, stageIndex, foundCount, etaSec}, shorts: [...], error?}`; each short `{id, title, hookScore, durationSec, startAtSec, captionLines, gradient, fileName, videoUrl, deleted?}` (deleted shorts omitted from `shorts`).
    - `cancel_job(job_id) -> bool`.
    - `delete_short(job_id, short_id) -> bool` (marks deleted, keeps file).
    - `delete_job(job_id) -> bool` (removes directory; cancels if running).
    - `short_file(job_id, short_id) -> Path | None` (only if not deleted).
    - `cleanup_stale()` on startup removes `work/*` dirs.
  - `pipeline.run_pipeline(job_id, source_path, payload, work_dir, settings, store, cancel)` — stages with progress mapping: probe 0–3%, transcribe 3–25%, find moments 25–40%, analyze speakers 40–65% (per short; skipped when `smartFraming` false), cut & caption 65–85%, render 85–100%. Payload keys: `styleId`, `lengthSec`, `countMode`, `customCount`, `smartFraming` (bool, default true). Count resolved via `moments.resolve_count`; if 0 or source shorter than `lengthSec`, job errors with `"This video is too short for a {lengthSec}s short."`.
  - API routes in `main.py`:
    - `POST /api/jobs` multipart fields `file` and `settings` (JSON string) → `{jobId}` (202).
    - `GET /api/jobs/{jobId}` → job dict or 404.
    - `POST /api/jobs/{jobId}/cancel` → `{ok: true}` or 404.
    - `GET /api/jobs/{jobId}/shorts/{shortId}/file` → FileResponse with range support (Starlette `FileResponse` handles Range in recent versions; verify) and `video/mp4`.
    - `DELETE /api/jobs/{jobId}/shorts/{shortId}` → `{ok: true}` or 404.
    - `DELETE /api/jobs/{jobId}` → `{ok: true}` or 404.

- [ ] **Step 1: Write failing tests** in `backend/tests/test_jobs_api.py` using `TestClient` and a tiny generated 4 s 320×240 testsrc+tone video (monkeypatch `transcribe.transcribe` to return fixed segments so no Whisper model is needed, and monkeypatch `faces.detect_faces` to return a fixed face track):
  - `test_job_lifecycle_renders_short`: POST job with `lengthSec=2`? — note `ShortLength` is 30/60/90; generate a 32 s tiny video instead (or monkeypatch `probe`/render? Keep real render of 30 s at 1080×1920 is slow; instead generate 32 s 160×90 video and monkeypatch `render.render_short` to write a tiny copy? Better: test pipeline with `lengthSec=30`, monkeypatch `render.render_short` to create a small valid MP4 via FFmpeg testsrc 1 s, and assert job reaches `done`, shorts have `videoUrl`, `fileName`, `captionLines`, file endpoint returns 200 `video/mp4`.)
  - `test_job_too_short_errors`: 5 s video with `lengthSec=30` → status `error`, message mentions too short.
  - `test_cancel_job_cleans_and_marks_cancelled`: monkeypatch a stage to block; cancel → status `cancelled`, work dir removed.
  - `test_delete_short_hides_but_keeps_file_then_delete_job_removes`: after done, DELETE short → omitted from job `shorts`, file endpoint 404 (deleted) but file still on disk; DELETE job → work dir gone.
  - `test_get_unknown_job_404`.
  - `test_smart_framing_false_uses_center_crop`: spy on `build_crop_trajectory` receives `smart=False`.

- [ ] **Step 2: Run tests to verify they fail** — `cd backend && uv run pytest tests/test_jobs_api.py -q`.

- [ ] **Step 3: Implement** `errors.py`, `jobs.py`, `pipeline.py`, and wire routes in `main.py`. Job state guarded by a lock; worker thread runs pipeline and catches `CancelledError` → `cancelled`, other exceptions → `error` with message. On cancel, set event, join worker briefly, then remove work dir. `cleanup_stale()` called in `create_app`. Short ids `short-1..N`; `videoUrl` = `/api/jobs/{jobId}/shorts/{shortId}/file`; `gradient` chosen deterministically from a small palette by index; `captionLines` = cues mapped to `{text, startSec, endSec}`. Progress `foundCount` = number of moments selected once stage ≥ 25%, `etaSec` estimated from elapsed/percent. Use `FileResponse` (check range support; if not, implement simple Range handler).

- [ ] **Step 4: Run tests to verify they pass** — `cd backend && uv run pytest tests/test_jobs_api.py -q`.

- [ ] **Step 5: Run full backend suite** — `cd backend && uv run pytest -q`; all pass.

- [ ] **Step 6: Commit** — `git add backend && git commit -m "feat(backend): add job API, pipeline orchestration, and file serving"`.

---

### Task 8: End-to-end backend check on a generated multi-face video

**Files:**
- Create: `backend/scripts/make_demo_fixture.py`
- Create: `backend/tests/test_e2e_pipeline.py`

**Interfaces:**
- Consumes: full backend pipeline.
- Produces: `make_demo_fixture.py` CLI generating a 35 s 1280×720 MP4 with two simple drawn faces (circles/rectangles with animated mouths) on left and right, alternating tone bursts matching each face's mouth animation, and a short spoken-like audio? (tone is enough; transcription monkeypatched in test). Used for manual verification.

- [ ] **Step 1: Write failing test** `test_e2e_smart_reframe_switches_speaker`: generate 32 s 640×360 fixture with two faces (left/right) and alternating tone bursts; monkeypatch `transcribe.transcribe` to return segments covering the video; run the real pipeline with `smartFraming=True`, `lengthSec=30`; assert job `done`, one short rendered 1080×1920 with audio, and the crop trajectory passed to render (spy) shifts from left-face-centered to right-face-centered at least once. Keep runtime under ~60 s by using a 640×360 source and `preset veryfast` (test may monkeypatch render resolution? No — keep 1080×1920; 30 s at veryfast on 128 CPU is fine).

- [ ] **Step 2: Run test to verify it fails** — `cd backend && uv run pytest tests/test_e2e_pipeline.py -q`.

- [ ] **Step 3: Implement** `make_demo_fixture.py` (OpenCV `VideoWriter` or FFmpeg rawvideo pipe; draw two faces with `cv2.circle`, mouth height oscillating with sine during that face's tone window; audio via FFmpeg `sine` concat or NumPy-generated WAV muxed with FFmpeg) and make the e2e test pass. If YuNet model download is unavailable offline, ensure Haar fallback detects the drawn faces (or use simple high-contrast faces that Haar detects); adjust fixture drawing until detection works.

- [ ] **Step 4: Run test to verify it passes** — `cd backend && uv run pytest tests/test_e2e_pipeline.py -q`.

- [ ] **Step 5: Commit** — `git add backend && git commit -m "test(backend): add generated multi-face end-to-end pipeline test"`.

---

### Task 9: Front-end API client and HTTP services

**Files:**
- Modify: `src/types.ts`
- Create: `src/services/api.ts`
- Create: `src/services/httpEngineService.ts`
- Create: `src/services/httpClipService.ts`
- Create: `src/test/httpServices.test.ts`
- Modify: `vite.config.ts`

**Interfaces:**
- Consumes: existing `EngineService`, `ClipService`, `EngineInfo`, `ProcessRequest`, `ProcessProgress`, `Short`.
- Produces:
  - `types.ts` additions: `Short.videoUrl?: string`, `Short.source?: 'demo' | 'real'`, `EditorSettings.smartFraming: boolean`, `ProcessRequest.file?: File`, `ProcessRequest.sourceKind?: 'demo' | 'real'`, `BackendStatus = { reachable: boolean; version?: string; gpu?: { available: boolean; devices: string[] } }`.
  - `api.ts`: `API_BASE = (import.meta.env.VITE_API_URL as string | undefined) ?? '/api'`; `apiUrl(path)`, `apiFetch(path, init?)`, `fetchBackendStatus(): Promise<BackendStatus>`.
  - `HttpEngineService implements EngineService`: `detect(id)` maps `GET /api/engines` entry to `EngineInfo` (`ffmpeg` installed/missing with version/path; `whisper` installed/missing with modelPath); `install(id)` for `whisper` POSTs install, polls `GET /api/engines` every 500 ms reporting `progress` via `onProgress`, resolves when installed, rejects `AbortError` when signal aborts or `cancel(id)` called (also POSTs cancel); for `ffmpeg` returns detect result (no install). `cancel(id)` aborts local polling and POSTs cancel for whisper.
  - `HttpClipService implements ClipService`: `process(request, onProgress, signal)` creates `FormData` with `file = request.file` and `settings = JSON.stringify({styleId, lengthSec, countMode, customCount, smartFraming})`, POSTs `/api/jobs`, polls `GET /api/jobs/{id}` every 500 ms calling `onProgress` with mapped progress, resolves `Short[]` with `source: 'real'`, `jobId`, and `videoUrl` (use server-relative `/api/...` as-is; only prefix `API_BASE` if the server returns a path not already starting with `/api` or `http`), rejects `AbortError` on signal abort (POSTs cancel), rejects `Error(job.error)` on error status. Throws if `request.file` missing.
  - `vite.config.ts`: add `server.proxy['/api'] = 'http://127.0.0.1:8000'`.

- [ ] **Step 1: Write failing tests** in `src/test/httpServices.test.ts` with mocked `fetch`:
  - `HttpEngineService.detect` maps installed ffmpeg + missing whisper.
  - `HttpEngineService.install('whisper')` polls progress 0→100 and resolves installed; abort signal rejects `AbortError` and POSTs cancel.
  - `HttpClipService.process` uploads file + settings JSON, polls running→done, calls `onProgress` with stage/percent, resolves shorts with `videoUrl` `/api/jobs/...` and `jobId`.
  - `HttpClipService.process` rejects with backend error message when job status `error`.
  - `HttpClipService.process` abort rejects `AbortError` and POSTs cancel.
  - `fetchBackendStatus` returns `{reachable: false}` on network error.

- [ ] **Step 2: Run tests to verify they fail** — `npm test -- src/test/httpServices.test.ts`; expect module-not-found.

- [ ] **Step 3: Implement** the types, `api.ts`, `httpEngineService.ts`, `httpClipService.ts`, and Vite proxy. Update `loadSettings`/default settings in `src/lib/storage.ts` to include `smartFraming: true` (merge with stored settings so old stored objects get the default).

- [ ] **Step 4: Run tests to verify they pass** — `npm test -- src/test/httpServices.test.ts`; also run `npm test` to ensure existing tests still pass (update fixtures constructing `EditorSettings` to include `smartFraming: true` if TypeScript requires).

- [ ] **Step 5: Commit** — `git add src vite.config.ts && git commit -m "feat(frontend): add HTTP engine and clip services"`.

---

### Task 10: Engine UI backend status and smart framing toggle

**Files:**
- Modify: `src/hooks/useEngines.ts`
- Modify: `src/components/EngineDrawer.tsx`
- Modify: `src/components/ImportScreen.tsx`
- Modify: `src/App.tsx` (engine service selection + backend banner + toggle wiring)
- Create: `src/test/backendUi.test.tsx`

**Interfaces:**
- Consumes: `HttpEngineService`, `fetchBackendStatus`, `EditorSettings.smartFraming`.
- Produces:
  - `useEngines(service?: EngineService, backendStatus?: BackendStatus | null)` — unchanged return shape plus `backendStatus`; when `service` omitted, default to `HttpEngineService` in the browser? Keep `MockEngineService` as default for tests; `App` constructs `HttpEngineService` and passes it, and fetches backend status on mount. If backend unreachable, `App` shows a banner on Import with the start command `cd backend && uv run uvicorn clipforge_backend.main:app --port 8000`; demo mode still works.
  - `ImportScreen` new props `smartFraming: boolean`, `onSmartFramingChange: (value: boolean) => void`, `backendReachable?: boolean`; renders a toggle row labeled "Smart framing" with helper text "Follow the active speaker and switch when someone else talks." and a checkbox/switch input (`aria-label="Smart framing"`).
  - `EngineDrawer` shows backend status line (reachable/version or unreachable message with start command) and existing engine cards; Whisper Cancel calls real cancel.

- [ ] **Step 1: Write failing tests** in `src/test/backendUi.test.tsx`:
  - `ImportScreen` renders Smart framing toggle checked by default and calls `onSmartFramingChange(false)` on toggle.
  - `App` with injected/unreachable backend shows the start-command banner and still allows demo flow (existing demo test pattern).
  - `EngineDrawer` shows backend reachable status and unreachable start command.
  - `useEngines` install/cancel with a fake `EngineService` still works (existing behavior).

- [ ] **Step 2: Run tests to verify they fail** — `npm test -- src/test/backendUi.test.tsx`.

- [ ] **Step 3: Implement** the hook/UI changes. In `App`, create `HttpEngineService` and `HttpClipService` via refs (allow injection via optional props for tests: `App({ engineService, clipService, backendStatus? })` or a module-level factory; choose optional props `engineService?: EngineService`, `clipService?: ClipService`). Fetch backend status on mount and when drawer opens; if unreachable, mark engines as unavailable for real processing but keep demo path. `startProcessing`: if source is `DEMO_SOURCE` (id `'demo'`), use `MockClipService` (existing demo path); otherwise require backend reachable + engines ready and use `HttpClipService` with the selected `File` stored in App state (`sourceFile`). Show toast "Start the Clipforge backend to clip your video." when backend unreachable on real file.

- [ ] **Step 4: Run tests to verify they pass** — `npm test -- src/test/backendUi.test.tsx`; `npm test` all green.

- [ ] **Step 5: Commit** — `git add src && git commit -m "feat(frontend): show backend status and smart framing toggle"`.

---

### Task 11: Real playback, download, delete/undo, and footer

**Files:**
- Modify: `src/App.tsx`
- Modify: `src/components/TheaterPlayer.tsx`
- Modify: `src/components/ResultsScreen.tsx` (if needed for videoUrl)
- Modify: `src/lib/download.ts` (error message wording)
- Create: `src/test/realResults.test.tsx`

**Interfaces:**
- Consumes: `Short.videoUrl`, `Short.source`, `HttpClipService`.
- Produces:
  - `TheaterPlayer` uses `short.videoUrl ?? DEMO_CLIP_URL` as video `src`; when `short.source === 'real'`, does not render the CSS caption overlay (captions are burned in) and starts at 0 (no `startAtSec` seek); demo path unchanged.
  - `App.handleDownloadShort`: uses `short.videoUrl ?? DEMO_CLIP_URL`; error toast "Download failed. Try again.".
  - `App.handleDeleteShort`: if short is real, fire-and-forget `DELETE /api/jobs/{jobId}/shorts/{shortId}` (store `jobId` from service; expose `lastJobId` via `HttpClipService` or return it on `Short` as `jobId?: string` — add `Short.jobId?: string` in types and set it in `HttpClipService`); Undo restores UI short (file still on disk). Deleting last short still cleans job when `handleNewClip` or job delete is called; call `DELETE /api/jobs/{jobId}` when all shorts are deleted and not undone? Spec says if last short deleted, whole job cleaned up — but Undo must still work, so defer job cleanup until Undo window ends or New Clip; implement: on last-short delete keep job until `handleNewClip` or next job, and call `DELETE /api/jobs/{jobId}` in `handleNewClip` for real jobs.
  - Footer text: "Imported videos are processed locally by the Clipforge backend. The demo uses preview shorts."

- [ ] **Step 1: Write failing tests** in `src/test/realResults.test.tsx`:
  - Real short plays `videoUrl` and hides caption overlay; demo short still uses demo URL and overlay.
  - Download uses `short.videoUrl` when present (spy on `saveShortToFolder` or fetch).
  - Delete of real short calls `DELETE /api/jobs/{jobId}/shorts/{shortId}` and Undo restores it in the queue.
  - Footer contains the new disclosure text.

- [ ] **Step 2: Run tests to verify they fail** — `npm test -- src/test/realResults.test.tsx`.

- [ ] **Step 3: Implement** the changes; add `jobId?: string` to `Short` and set in `HttpClipService` from the created job id.

- [ ] **Step 4: Run tests to verify they pass** — `npm test -- src/test/realResults.test.tsx`; `npm test` all green; `npm run build` clean.

- [ ] **Step 5: Commit** — `git add src && git commit -m "feat(frontend): play, download, and delete real rendered shorts"`.

---

### Task 12: README, verification, and manual end-to-end check

**Files:**
- Modify: `README.md`

**Interfaces:**
- Consumes: everything.
- Produces: updated run instructions.

- [ ] **Step 1: Update `README.md`**: add backend quick start (`cd backend && uv sync && uv run uvicorn clipforge_backend.main:app --port 8000`), front-end dev with proxy, what is real vs demo, smart framing explanation and fallbacks, ASS style approximation notes, Whisper model cache/install, ROCm/CPU notes, test commands (`cd backend && uv run pytest`, `npm test`).

- [ ] **Step 2: Run full verification**:
  - `cd backend && uv run pytest -q` → all pass.
  - `npm test` → all pass.
  - `npm run build` → clean.
  - Start backend (`uv run uvicorn clipforge_backend.main:app --port 8000`) and Vite dev server; `curl http://127.0.0.1:8000/api/health` and `/api/engines` return expected JSON; upload `backend/scripts/make_demo_fixture.py` output via `curl -F file=@... -F settings='{"styleId":"bold-pop","lengthSec":30,"countMode":"auto","customCount":1,"smartFraming":true}' http://127.0.0.1:8000/api/jobs`, poll until done, download the short file, verify with ffprobe 1080×1920 + audio; stop servers.

- [ ] **Step 3: Commit** — `git add README.md && git commit -m "docs: document real backend and smart reframing"`.
