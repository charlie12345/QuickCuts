# Clipforge Smart Reframe + Real Backend — Design

Date: 2026-12-15
Status: Draft for approval
Builds on: `docs/superpowers/specs/2026-12-14-clipforge-frontend-design.md`

## 1. Intent

Clipforge currently simulates clipping and engine installs in the browser. This project makes the clipping pipeline real and adds smart reframing: the 9:16 crop follows whoever is speaking, zooms in on them, and cuts to another person when they start talking.

Success: a creator imports a real multi-person video, Clipforge transcribes it, picks moments, cuts real vertical shorts, keeps the active speaker framed and centered, burns the chosen caption style, and lets the creator play and download the real files.

## 2. Goals

- Real local backend that processes uploaded videos end to end: probe, transcribe, select moments, analyze speakers, reframe, caption, render, serve.
- Smart reframing that detects faces, tracks them over time, identifies the active speaker, zooms in, aligns them in the 9:16 frame, and switches speakers with smooth transitions.
- Standard shorts-creator fallback when there is no clear speaker: center crop / widest sensible framing.
- Real engine status in the UI: backend reachable, FFmpeg detected, Whisper model installed or installable.
- Real progress, cancel, playback, download, delete/undo, and empty state using rendered files.
- Keep the bundled demo video as a fast preview path so the app works before a backend is started.

## 3. Non-goals

- Cloud hosting, accounts, or multi-user job queues.
- Real-time/live streaming analysis.
- Editing the crop path by hand in the UI (future).
- Installing system FFmpeg binaries from the browser. FFmpeg is detected on the host; if missing, the UI shows what to install.
- Perfect lip-sync in every language or noisy environment; the pipeline degrades gracefully to center crop.

## 4. Decisions already made

- Real analysis and rendering run in a local Python backend; the front-end calls it over HTTP.
- The backend targets the machine's two AMD Radeon AI PRO R9700 GPUs via ROCm where libraries support it, with CPU fallback. It must not require a GPU to run.
- Smart framing follows the active speaker and switches when another person speaks.
- When there is no clear speaker, behave like a standard shorts creator: center crop or keep all visible faces in frame if they fit.

## 5. Backend architecture

Location: `backend/`, Python 3.12 virtualenv managed with `uv` (system Python is 3.14; 3.12 has reliable wheels for ML/vision packages).

Stack: FastAPI + Uvicorn, `faster-whisper` for transcription, OpenCV + MediaPipe (or OpenCV YuNet as fallback) for face detection/landmarks, NumPy/SciPy for signal processing, FFmpeg for probe/audio extraction/muxing/encoding.

### 5.1 API

- `GET /api/health` → `{ ok, version, gpu: { available, devices[] } }`
- `GET /api/engines` → real status for `ffmpeg` (path, version) and `whisper` (model name, installed, path/cache), plus backend info.
- `POST /api/engines/whisper/install` → downloads the Whisper model into the backend cache; progress reported via polling `GET /api/engines` or a small job status. (FFmpeg is detect-only.)
- `POST /api/engines/whisper/install/cancel` → cancels an in-progress model download, removes partial files, and returns the engine to the missing state. The existing drawer Cancel action maps to this.
- `POST /api/jobs` (multipart: video file + JSON settings `{ styleId, lengthSec, countMode, customCount, smartFraming }`) → `{ jobId }`. Upload is streamed to a per-job temp directory.
- `GET /api/jobs/{jobId}` → `{ status: 'queued'|'running'|'done'|'error'|'cancelled', progress: { percent, stageIndex, foundCount, etaSec }, shorts: Short[], error? }`
- `POST /api/jobs/{jobId}/cancel` → aborts the job and cleans temp files.
- `GET /api/jobs/{jobId}/shorts/{shortId}/file` → serves the rendered MP4 with range support.
- `DELETE /api/jobs/{jobId}/shorts/{shortId}` → marks that short deleted in job metadata but keeps its rendered file on disk until the job is deleted, so the front-end's Undo can restore a still-playable/downloadable short. If the last short is deleted, the whole job is cleaned up.
- `DELETE /api/jobs/{jobId}` → removes all job files.

Jobs run in a background worker thread/process pool; one job at a time per job id, bounded concurrency. Temp data lives under `backend/work/<jobId>/` and is cleaned on delete or on backend start for stale jobs.

### 5.2 Pipeline

Stages and progress mapping:

1. **Probe** (0–3%): `ffprobe` for duration, dimensions, fps, audio stream.
2. **Transcribe** (3–25%): extract 16 kHz mono WAV with FFmpeg; run `faster-whisper` with word timestamps (model `base.en` default, cached `medium.en` optional). If no audio/speech, transcript is empty.
3. **Find moments** (25–40%): score candidate windows of the selected length `L` from transcript segments.
   - Signals: questions, numbers/lists, hook phrases ("the secret", "mistake", "why", "how to", "nobody tells you"), emotional/emphasis words, speech density, and a boost for starting at a sentence boundary.
   - Non-overlapping windows, start offsets within `0..(duration - L)`, pick up to requested count (same count rules as the front-end: auto/custom capped by source length).
   - If transcript is empty (music/no speech), fall back to evenly spaced windows across the video.
   - Each short gets a title from its opening line (shortened) and a hook score derived from the score.
4. **Analyze speakers** (40–65%): see §6. Produces a per-short crop trajectory. Skipped (center crop) when `smartFraming` is false.
5. **Cut & caption** (65–85%): build word-level caption cues from Whisper timestamps for each short and generate ASS subtitle files for the selected style.
6. **Render** (85–100%): for each short, decode the source segment, apply the crop trajectory and resize to 1080×1920, encode video, burn ASS captions, and mux the original audio segment into an H.264/AAC MP4. Progress updates per short.

Output metadata per short: `id, title, hookScore, durationSec, startAtSec: 0, captionLines, gradient, fileName, videoUrl, thumbnailUrl?`. `captionLines` are kept for UI overlays/queue snippets; the burned captions are in the video.

### 5.3 Rendering details

- Target 1080×1920, 30 fps (or source fps capped at 30), H.264 yuv420p, AAC audio, `+faststart`.
- Crop trajectory is applied per frame in Python (OpenCV decode → crop/resize → pipe to FFmpeg encoder) for exact smooth zoom/pan; audio is taken from the source segment.
- Captions are burned with FFmpeg `ass` filter using generated ASS files. Each of the 10 styles maps to an ASS style (font, weight, colors, outline, karaoke/word reveal via `\k`/`\t`/`\fad`, positioning). Styles that rely on CSS-only effects (gradient text, glitch RGB split) get the closest ASS approximation; document the mapping.
- Caption timing comes from real Whisper word timestamps, grouped into short lines (max ~4–6 words or ~2s) per short.

## 6. Smart reframing

### 6.1 Face detection and tracking

- Sample frames at ~5 fps (configurable) for analysis, independent of output fps.
- Detect faces with MediaPipe Face Detection (BlazeFace) and landmarks with FaceMesh; if MediaPipe cannot be installed on the backend Python, use OpenCV YuNet for detection and mouth-region motion for lip activity.
- Link detections across frames into tracks by IoU/centroid proximity, allowing short gaps (occlusion, missed detection) and dropping one-frame noise.
- Each track has a smoothed bounding box over time.

### 6.2 Active speaker detection

- Extract audio RMS envelope at ~50 ms resolution.
- For each face track, compute a mouth-activity signal from lip landmarks (mouth opening / lip distance) or mouth-region frame difference.
- In a sliding window (~0.8 s), correlate each face's mouth-activity signal with the audio envelope. The face with the strongest correlation above a threshold is the active speaker.
- Hysteresis: keep the current speaker for at least ~0.6 s before switching, and require the challenger to win clearly, to avoid flicker.
- If only one face is present, it is the active speaker whenever speech is present.
- If audio is silent or correlation is inconclusive: keep the previous active speaker; if none, use the fallback in §6.4.

### 6.3 Crop path

- Output crop is 9:16. Crop height is chosen to frame the active face with headroom and some shoulders: roughly `clamp(faceHeight * 2.6, minCropHeight, sourceHeight)` where `minCropHeight` avoids over-zooming on tiny faces; crop width = height × 9/16, clamped to source bounds.
- When the source is already narrow/vertical and one person fills the frame, the crop stays close to full height (minimal zoom).
- The active face is centered horizontally and placed around the upper-middle (about 38–42% from the top) so captions at the bottom don't cover the face.
- Camera motion is smoothed (exponential smoothing / critically damped spring) and speaker switches ease over ~0.4 s; no hard jumps.
- Crop rectangles are clamped to the source frame at all times.

### 6.4 Fallbacks (standard shorts-creator behavior)

- No face detected in a window: center crop at full available height (cover crop for 9:16).
- Multiple faces with no clear speaker: if all faces fit in a 9:16 crop at a reasonable zoom, frame them together; otherwise center crop.
- Source narrower than 9:16: crop height = source height, crop width = height × 9/16 centered (or pad if needed); never upscale beyond source bounds.
- Smart framing off: center crop for the whole short.

## 7. Front-end changes

- **Services**: add `HttpEngineService` and `HttpClipService` implementing the existing `EngineService` and `ClipService` interfaces; keep mocks for tests and demo. Backend base URL defaults to `/api` with Vite dev proxy to `http://127.0.0.1:8000`; overridable via `VITE_API_URL`.
- **Engine state**: on load, detect backend health and real engines. Drawer shows backend status, FFmpeg (detected path/version), Whisper model (installed/missing + real download progress via backend). If backend is unreachable, show a clear banner with the start command; demo mode still works.
- **Import screen**: add a "Smart framing" toggle (default on) with helper text "Follow the active speaker and switch when someone else talks." Passed to the job.
- **Processing**: upload the selected file to the backend, poll job progress, map stages to the existing ProcessingScreen, support cancel (aborts upload/polling and calls cancel endpoint). Errors show a toast and return to Import.
- **Results**: shorts carry real `videoUrl`s; TheaterPlayer plays the short's own file (no start offset needed for real shorts), captions are already burned in (keep the overlay only for the demo path). Download fetches the short's file and saves via the existing folder picker/fallback. Delete/Undo/empty state unchanged.
- **Demo path**: the bundled demo clip keeps using the existing synthetic preview shorts and is labeled as a demo; real imported files use the backend end to end.
- **Footer disclosure**: update to state that imported videos are processed locally by the Clipforge backend, while the demo uses preview shorts.

## 8. Testing and verification

- Backend (pytest): moment selection, count rules, active-speaker scoring with synthetic tracks/signals, crop trajectory smoothing/clamping/fallbacks, ASS generation, API job lifecycle with a tiny generated test video (FFmpeg testsrc + tone), cancel cleanup.
- Frontend (Vitest): HTTP services with mocked fetch, smart framing toggle, backend-unreachable banner, real short playback URL, download of real short URL, existing suite stays green.
- End-to-end manual check on a generated multi-face test video (two synthetic faces with alternating tone bursts) plus a real multi-person clip if available: verify crop switches to the talker, zooms, stays centered, captions burn, files download and play.

## 9. Builder calls (defaults I chose)

- Python 3.12 via `uv` for the backend even though system Python is 3.14, for wheel compatibility.
- FastAPI + polling (not WebSockets/SSE) for job progress; simpler and sufficient.
- Lip-motion/audio correlation as the primary active-speaker cue rather than a gated diarization model, so it works offline without Hugging Face tokens.
- Per-frame crop rendering in Python + FFmpeg encode for exact smooth framing, rather than fragile FFmpeg crop expressions.
- Demo clip stays a preview path; real uploads go through the backend.
- FFmpeg is detected, not installed by the app; Whisper model download is real.

## 10. Open questions

None blocking. Implementation will verify which vision packages install cleanly on Python 3.12 and whether ROCm acceleration is usable for Whisper/vision; CPU fallback is required either way.
