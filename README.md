# QuickCuts

QuickCuts turns a long video into vertical 9:16 shorts with animated burned-in captions. Drop in a video, pick a caption style, a short length (30s, 60s, or 90s), and how many shorts you want. A local FastAPI backend transcribes the audio with Whisper, picks moments, tracks the active speaker for smart reframing, cuts and captions the clips with FFmpeg, and serves the rendered MP4s to the front end.

## Screenshots

**Import** — drop a video, pick a caption style, short length, and count, and preview captions live.

![QuickCuts Import screen](docs/screenshots/import.png)

**Results** — review the 9:16 theater player and short queue using the built-in synthetic demo clip.

![QuickCuts Results screen](docs/screenshots/results.png)

**Engines** — inspect optional local components, download sizes, and upstream licenses.

![QuickCuts Engines drawer](docs/screenshots/engines.png)

## Quick start

### One-command launcher

Requires Python 3.12 and [`uv`](https://docs.astral.sh/uv/) for a development checkout. FFmpeg can be installed by QuickCuts itself if it is missing.

```bash
./scripts/start-quickcuts.sh
```

The launcher binds to `127.0.0.1` by default, reuses an already-running instance instead of starting a duplicate, reports port conflicts, and opens the UI. When `dist/index.html` exists it serves the production UI from the backend on `http://127.0.0.1:8000`; otherwise it starts the Vite dev server on `http://127.0.0.1:5173`. Set `QUICKCUTS_DEV=1` to force the Vite workflow.

Remote access is opt-in and token-protected:

```bash
QUICKCUTS_REMOTE=1 ./scripts/start-quickcuts.sh
```

This binds to `0.0.0.0`, generates a token in `~/.local/state/quickcuts/auth-token` (or uses `QUICKCUTS_AUTH_TOKEN`), and opens a link containing `#token=...`; launcher notifications omit the token. Legacy `?token=...` URLs are still accepted, and media requests may still carry the token in the query string. The remote launcher runs the backend with access logging disabled. API requests require the token; `/api/health` stays public. Treat tokenized URLs as secrets.

### Import a YouTube video

Install [`yt-dlp[default]`](https://github.com/yt-dlp/yt-dlp#installation), Node.js 22+ and FFmpeg on the backend's `PATH`. These tools are not bundled. Local uploads do not require yt-dlp or Node.js.

Paste a public video link and choose **Preview video** to check its title and duration. **Find my shorts** downloads one recording on the server (up to four hours, up to 1080p). You can follow or cancel the download in Jobs. Playlists, live streams and sign-in are not supported. Only import videos you have permission to use.

### Development backend and front end

```bash
cd backend
uv sync
uv run uvicorn clipforge_backend.main:app --host 127.0.0.1 --port 8000
```

In another terminal:

```bash
npm install
npm run dev
```

The Vite dev server proxies `/api` to `http://127.0.0.1:8000`. To point the UI at a backend on another host/port, set `VITE_API_URL` (for example `VITE_API_URL=http://127.0.0.1:9000/api npm run dev`).

### Production bundle

```bash
./scripts/package-quickcuts.sh /path/to/output
```

This builds the frontend, bundles a Python runtime and the locked core backend dependencies, and writes a self-contained `quickcuts/` directory with a `QuickCuts` launcher, icon, and `scripts/install-desktop-entry.sh`. End users do not need Node, npm, or uv at runtime. The packaged UI links to `/licenses/index.html` and `/licenses/quickcuts-source.tar.gz`; the package also includes a generated SPDX SBOM and runs an automated scan for banned optional engine/model files and native links. The build works from an extracted source archive without `.git`.

### API overview

- `GET /api/health` — `{ ok, version, gpu }`.
- `GET /api/engines` — FFmpeg and Whisper status, progress, phase, and byte counts.
- `POST /api/engines/ffmpeg/install` and `/cancel` — install or cancel the pinned, SHA-256-verified managed FFmpeg build.
- `POST /api/engines/whisper/install` and `/cancel` — stream or cancel the Whisper model download.
- `GET /api/hardware` — discovered AMD GPUs, real VAAPI encode checks, and encoder choices.
- `GET /api/transcription/status` — CPU and ROCm Whisper backend availability.
- `GET /api/settings` and `PUT /api/settings` — persisted encoder, transcription backend, model, and fallback choices.
- `GET /api/storage` and `POST /api/storage/cleanup` — real disk usage and safe cache cleanup.
- `GET /api/jobs` — Jobs on the import screen shows progress and results across browsers. After upload, choose **Run in background** or close the tab. **Cancel** stops processing.
- `POST /api/jobs/{jobId}/retry` — retry a failed or cancelled job using the saved upload and settings. Jobs interrupted by a server restart can be retried from the beginning.
- `POST /api/youtube/preview` — JSON `{ "url": "…" }` returning `{ id, title, durationSec }`.
- `POST /api/jobs` — multipart `settings` JSON and either `file` or `youtubeUrl`, returning `{ jobId }`.
- `GET /api/jobs/{jobId}` — status, progress detail, and rendered shorts.
- `POST /api/jobs/{jobId}/cancel`, `DELETE /api/jobs/{jobId}`, `DELETE /api/jobs/{jobId}/shorts/{shortId}`, `POST /api/jobs/{jobId}/shorts/{shortId}/restore`.
- `GET /api/jobs/{jobId}/shorts/{shortId}/file` and `/download` — rendered MP4 and caption-baked download.

## Scripts

| Command | What it does |
| --- | --- |
| `npm run dev` | Start the Vite dev server (proxies `/api` to the local backend) |
| `npm run build` | Type-check and build the production bundle into `dist/` |
| `npm run preview` | Serve the production build locally |
| `npm test` | Run the Vitest suite once |
| `npm run test:watch` | Run tests in watch mode |
| `./scripts/start-quickcuts.sh` | Start QuickCuts (production UI if built, otherwise Vite dev) |
| `./scripts/package-quickcuts.sh [out]` | Build a self-contained production bundle |
| `uv run --project backend python scripts/benchmark.py --audio FILE` | Measure real CPU vs GPU render/transcription on the current host |

## Licensing

QuickCuts is licensed under the GNU Affero General Public License, version 3
only (`AGPL-3.0-only`). See [LICENSE](LICENSE).

- [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) — bundled component notices.
- [DEPENDENCIES.md](DEPENDENCIES.md) — locked core and frontend dependencies.
- [licenses/](licenses/) — full notices for bundled third-party components and
  the separate optional-engines disclosure.
- [SECURITY.md](SECURITY.md) and [CONTRIBUTING.md](CONTRIBUTING.md) — project
  policies, private vulnerability reporting, and remote token guidance.
- [docs/provenance.md](docs/provenance.md) — recorded hashes, origins, and
  uncertainties for bundled demo media, icon, and fonts.
- [docs/release-checklist.md](docs/release-checklist.md) — automated CI gates
  and manual release, history-review, optional-hardware, and reporting gates.

Production packages serve the notices at `/licenses/index.html`, include the
matching source archive at `/licenses/quickcuts-source.tar.gz`, and include a
generated SPDX SBOM at `/licenses/sbom.spdx.json`, a completed native-component
inventory at `/licenses/native-components.json`, machine-readable licensing
gaps at `/licenses/gaps.json`, and the bundled CPython runtime's `LICENSE.txt`
as `/licenses/Python.txt`. Source-only builds (`npm run build` plus `uvicorn`)
also serve a dynamically generated `/licenses/index.html` and the repository
notices/license files directly, and never fall back to the SPA HTML for
`/licenses/*`; optional `QUICKCUTS_SOURCE_ARCHIVE` and `QUICKCUTS_SOURCE_URL`
environment variables publish the Corresponding Source link or archive.
Optional engines and models are disclosed separately in
[licenses/OPTIONAL_ENGINES.md](licenses/OPTIONAL_ENGINES.md) and are not bundled
(FFmpeg/FFprobe, faster-whisper/CTranslate2/PyAV/onnxruntime/Silero, OpenCV/
YuNet/Haar, ROCm PyTorch/OpenAI Whisper and Whisper weights).

Font license boundary: the bundled font files
`backend/clipforge_backend/assets/InterVariable.ttf` (SIL Open Font License
1.1, `OFL-1.1`) and `DejaVuSansMono.ttf` (Bitstream Vera / DejaVu public-domain
terms) remain under their own separate licenses alongside QuickCuts'
`AGPL-3.0-only` code. See `licenses/Inter.txt`, `licenses/DejaVu.txt`, and
`docs/provenance.md`. These notices are informational and do not constitute
legal clearance.

## What is real vs demo

**Real (imported videos, via the local backend)**

- Managed FFmpeg install into the user data directory with SHA-256 verification, plus Whisper streaming install/cancel with real byte progress and resume after refresh.
- Real GPU discovery and VAAPI H.264 encode checks on each render device, with explicit CPU fallback and recorded encoder/device/fallback metadata.
- Interchangeable transcription backends: CPU faster-whisper and an isolated ROCm PyTorch + OpenAI Whisper GPU runtime.
- Upload of the imported video to the backend and job creation, polling, progress, and cancel.
- Transcription with faster-whisper, moment selection, smart reframing, ASS caption generation, and FFmpeg rendering into 1080×1920 30 fps MP4s with audio.
- Playback, download, and delete of the rendered short files served by the backend.

**Demo / preview**

- The bundled demo clip (`public/demo/demo-short.mp4`) still uses the front-end preview path: synthetic caption timing and the bundled silent gradient clip, not backend processing.
- If the backend is unreachable, the UI shows a backend-offline notice and does not simulate installs or jobs.

## Smart framing

When **Smart framing** is enabled (the default), the backend samples the source video at 5 fps, detects faces, links them into tracks, and estimates mouth activity from frame-to-frame motion in the lower half of each face. It extracts a mono 16 kHz audio RMS envelope and correlates each face's mouth motion with the audio to pick the active speaker, with hysteresis and easing between speakers. The 9:16 crop follows the active face (or frames all visible faces when no single speaker is active), smoothed and speed-limited so the camera does not jitter.

Fallbacks:

- **No faces detected** (or smart framing turned off): the backend uses a centered 9:16 crop.
- **Face detector**: OpenCV's bundled Haar cascade (`haarcascade_frontalface_default.xml`, shipped with the pinned headless OpenCV 4.14) is the offline default and works without any model download. YuNet (`face_detection_yunet_2023mar.onnx`) is an **optional, explicit opt-in** download from OpenCV Zoo (SHA-256 verified); it is never downloaded automatically on first use or during job execution. If YuNet is not installed or cannot load, the backend falls back offline to Haar.
- **No audio / inconclusive correlation**: the current speaker is kept, or the crop frames all visible faces.

## Caption styles and ASS approximation notes

Burned-in captions are generated as ASS subtitle files and rendered with FFmpeg's `ass` filter (libass). Styles use `DejaVu Sans` / `DejaVu Sans Mono`, which ship with most Linux distributions and are the libass-safe fallback when Inter or Arial Black is not installed on the render host.

The ten styles (`bold-pop`, `karaoke`, `word-reveal`, `neon-pulse`, `clean-lower`, `comic-bounce`, `typewriter`, `glitch-cut`, `gradient-wave`, `spotlight`) are approximations of the browser CSS previews, because libass supports a subset of CSS effects:

- Per-word timing uses ASS `\k` karaoke tags and `\t` transforms rather than CSS keyframes; bounce/pulse/glitch are short scale or colour animations, not full CSS easing curves.
- Blur/glow styles (`neon-pulse`, `spotlight`) use ASS `\blur` and `\fad`, which are softer and less layered than CSS `text-shadow`/`filter`.
- `gradient-wave` approximates a gradient with a lime-to-violet colour transition over the cue; libass cannot render a true multi-stop gradient across glyphs.
- `clean-lower` uses a translucent ASS box (`BorderStyle=3`) behind the text.
- Font metrics, line wrapping, and margins differ slightly from the browser preview.

## Whisper model cache and install

The default Whisper model is `base.en`. Models are cached under `backend/models/` (override with `CLIPFORGE_MODEL_CACHE`). The `/api/engines` endpoint reports whether the model is present; the UI's install action calls `POST /api/engines/whisper/install`, which downloads the model into the cache in the background with progress and supports cancel. You can also install it ahead of time from the UI or by calling the endpoint. The model name can be changed with `CLIPFORGE_WHISPER_MODEL`.

Other backend environment overrides (see `backend/clipforge_backend/config.py`): `CLIPFORGE_WORK_DIR` (default `backend/work`), `CLIPFORGE_FFMPEG`, and `CLIPFORGE_FFPROBE`.

## ROCm / CPU notes

`/api/hardware` discovers AMD DRM render devices by sysfs/PCI and exercises each one with a real VAAPI encode before offering it. Rendering supports `auto`, a specific GPU, and CPU `libx264`; automatic mode falls back to CPU only for device-related failures and never after cancellation. The actual encoder, device, and fallback reason are recorded on each short and shown during processing.

Transcription supports CPU faster-whisper and an isolated ROCm PyTorch + OpenAI Whisper backend (`QUICKCUTS_ROCM_PYTHON`, `QUICKCUTS_WHISPER_ROCM_CACHE`). The first-run wizard and Engines drawer let you choose the model and backend; settings persist in `~/.local/share/quickcuts/settings.json`. See `docs/benchmark.md` for measured CPU-vs-GPU numbers on the recorded benchmark host.

## Tests

```bash
cd backend && uv run pytest -q
npm test
npm run build
```

CI runs isolated CPU backend and frontend tests, packaging/licensing tests, a
source-tree privacy/credential scan, a production package build with a
standalone uv-managed Python, package and source-archive scans, SPDX 2.3 schema
validation, and a no-Git rebuild from the source archive. CI has read-only
permissions, uses no secrets, and does not publish artifacts.

The backend suite includes safety, hardware/VAAPI, transcription backend, engine install, restore/storage, startup-script, and end-to-end pipeline tests. It also includes an end-to-end pipeline test using a generated multi-face fixture. To generate the same fixture manually:

```bash
cd backend && uv run python scripts/make_demo_fixture.py /tmp/quickcuts-fixture.mp4
```

Then upload it with:

```bash
curl -F file=@/tmp/quickcuts-fixture.mp4 \
  -F settings='{"styleId":"bold-pop","lengthSec":30,"countMode":"auto","customCount":1,"smartFraming":true}' \
  http://127.0.0.1:8000/api/jobs
```

## Project structure

```text
src/
  App.tsx                 App shell, step state, import/processing/results wiring
  types.ts                Shared domain types
  components/             TopBar, EngineDrawer, ImportScreen, DropZone,
                          LengthPicker, CountControl, StylePicker, CaptionPreview,
                          ProcessingScreen, ResultsScreen, TheaterPlayer,
                          ShortQueue, Toast
  data/                   Caption style catalogue and demo shorts/tracks
  hooks/useEngines.ts     Engine state, summary, install/detect/cancel actions
  lib/                    Count rules, caption timing, storage, download, video duration
  services/               EngineService/ClipService interfaces, HTTP implementations,
                          and mock implementations for demo/offline preview
  styles/                 Pulse design tokens and per-area CSS
  test/                   Vitest + Testing Library tests
backend/
  clipforge_backend/      FastAPI app, config, engines, jobs, probe, transcribe,
                          moments, faces, speakers, captions, render, pipeline
  scripts/                make_demo_fixture.py (multi-face test video generator)
  tests/                  pytest suite (API, pipeline, captions, framing, render)
  models/                 Whisper/YuNet model cache (created on demand)
docs/superpowers/         Historical design spec and implementation plan
public/demo/              Bundled demo clip
```
