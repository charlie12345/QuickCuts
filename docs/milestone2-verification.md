# QuickCuts second milestone verification

All results below were measured on this host on 2026-12-17 unless a row is
explicitly marked unverified. Nothing in this document is estimated.

## Environment

- CPU: AMD Ryzen Threadripper 9980X
- GPUs: 2 × AMD Radeon AI PRO R9700 (gfx1201), `/dev/dri/renderD128` and `/dev/dri/renderD129`
- ROCm runtime used for direct tests: `<rocm-venv>` (`torch 2.10.0+rocm7.0`, HIP `7.0.51831`)
- Whisper model: `base.en` unless noted
- Packaged build: `<isolated-test-dir>/package/quickcuts` (810 MB)

## Priority 1 — production package portability

Verified with `scripts/package-quickcuts.sh` and the packaged `QuickCuts`
launcher:

| Check | Result |
| --- | --- |
| Complete standalone Python tree copied into `runtime/` | Passed; `sys.prefix` resolves inside the moved package |
| Backend installed non-editably | Passed; no `direct_url.json` files remain |
| No build-machine `<user-home>` text references in package | Passed (0 files); bytecode caches are stripped from backend and runtime |
| Escaping symlinks | Passed (0) |
| Package copied to path with spaces (`<isolated-test-dir>/QuickCuts Test App/quickcuts`) | Passed; final package started, served HTTP 200, and loaded the persisted Ready GPU state and project |
| Startup with no Node/npm/uv/system Python/curl and hidden `<user-home>` | Passed under `bwrap` uid 65534 with restricted PATH; `/api/health` returned `ok: true` and `/` returned 200 |
| User data outside install directory | Passed; projects/models created under `$HOME/.local/share/quickcuts/{projects,models}` |
| Package files modified during run | None |
| Upgrade preservation | Passed; a 30 s captioned job was created, the package was replaced, and the job plus its 30.0 s download remained available |

The different-user check used a user namespace (`bwrap --unshare-user --uid 65534`)
because `sudo` requires interactive authentication on this host. A real
separate login account was not created.

## Priority 2 — automatic AMD GPU setup

The packaged GUI installed AMD GPU support end-to-end from a clean profile:

- Detected both AMD Radeon AI PRO R9700 GPUs.
- Displayed real download and disk requirements (5.0 GB download, 15.0 GB disk,
  plus the 138.5 MB `base.en` model).
- Downloaded and installed an isolated ROCm runtime under
  `$HOME/.local/share/quickcuts/runtimes/rocm-whisper`.
- Downloaded `base.en.pt` with size and SHA-256 verification.
- Ran real GPU inference verification before reporting Ready.
- Reported `Ready · ROCm Whisper verified with real GPU inference · torch 2.10.0+rocm7.0 · model base.en`.
- The Ready state persisted across an application restart.

A real GUI job after setup reported:

```json
{
  "transcriptionBackend": "whisper-rocm",
  "transcriptionDevice": "gpu",
  "transcriptionFallback": null,
  "encoder": "h264_vaapi",
  "encoderDevice": "/dev/dri/renderD128",
  "encoderFallback": null
}
```

CPU transcription remains selectable and is used when GPU setup is skipped or
unavailable. Progress/cancel/retry/repair paths are covered by backend and UI
tests.

## Priority 3 — persistent GPU worker

Real GPU worker verification with `<rocm-venv>` and `base.en`:

| Operation | Result |
| --- | --- |
| First `base.en` transcription | Cold worker start; model loaded; 10 segments |
| Second `base.en` transcription | Warm reuse; model not reloaded; 8 segments |
| Switch to `tiny` | Model switched; `loadedModel` became `tiny` |
| Switch back to `base.en` | Model switched back; `loadedModel` became `base.en` |
| Cancel during transcription | Raised `CancelledError`; worker process stopped |
| Next transcription after cancel | Fresh worker started and completed |

Idle unloading is implemented with `QUICKCUTS_ROCM_IDLE_UNLOAD_SEC` (default
300 s) and covered by tests. Worker crash recovery retries once and is covered
by tests.

## Priority 4 — render profiling and optimization

Profiled with `scripts/profile_render.py` on a 5 s 1080×1920 30 fps fixture
with captions. Baseline before caption-layer caching/cropping:

| Backend | Wall (s) | Decode (ms/frame) | Reframe (ms/frame) | Caption (ms/frame) | Pipe (ms/frame) | Encode wait (ms) |
| --- | --- | --- | --- | --- | --- | --- |
| CPU libx264 | 5.116 | 1.408 | 0.500 | 28.542 | 3.217 | 47.938 |
| VAAPI renderD128 | 5.279 | — | — | 29.006 | — | 19.398 |
| VAAPI renderD129 | 5.230 | — | — | 28.725 | — | 18.081 |

After caching static caption layers per cue/active word and compositing only
the caption bounding box:

| Backend | Wall (s) | Decode (ms/frame) | Reframe (ms/frame) | Caption (ms/frame) | Pipe (ms/frame) | Encode wait (ms) |
| --- | --- | --- | --- | --- | --- | --- |
| CPU libx264 | 1.605 | 1.150 | 0.465 | 5.957 | 2.666 | 46.029 |
| VAAPI renderD128 | 1.688 | — | — | 5.770 | — | 17.398 |
| VAAPI renderD129 | 1.750 | — | — | 5.932 | — | 17.962 |

Face detection on the same 5 s fixture sampled at 5 fps (25 frames) took
3.208 s in the isolated baseline run and 3.096 s in the final re-run.

Caption output was checked pixel-identical against the previous renderer for
`bold-pop` and `karaoke` at multiple timestamps and at 540×960 and 1080×1920.
The render pipe now writes contiguous frames via a `memoryview` instead of
copying through `tobytes()`. Audio sync and caption appearance were preserved.

## Priority 5 — clean-profile GUI walkthrough

Performed with a fresh `HOME`, fresh Chrome profile, packaged application, and
`xvfb-run`/Chrome CDP. No terminal interaction was required inside the
walkthrough.

| Step | Result |
| --- | --- |
| First launch | First-run setup wizard shown with hardware/model choices |
| Dependency installation | FFmpeg and Whisper installed from the Engines drawer with progress |
| AMD GPU setup | Installed from the GPU panel, verified real GPU inference, reached Ready |
| Model selection | `base.en` selected and saved; GPU model downloaded |
| Video import | 40 s MP4 imported through the file picker |
| Processing | Job completed with GPU Whisper and VAAPI H.264 |
| Caption editing | Opened caption editor, changed size to 115%, applied successfully |
| Export/download | Download triggered and produced a playable 30 s MP4 |
| Delete / Undo | Short deleted, toast offered Undo, short restored |
| Restart / project recovery | Restarted packaged app; Recent clips showed the job and it reopened with its short |

One environment note: the browser download used the browser Downloads fallback
because the automated Chrome session had no interactive directory picker. The
downloaded file was verified on disk. The GPU panel briefly showed its empty
state when the page was reloaded during a backend restart race; a subsequent
load showed Ready, and the panel now shows a checking state until status loads.


## Automated test results

- Frontend: 23 test files, 108 tests passed.
- Backend (default environment): 175 passed, 2 skipped.
- Real ROCm/VAAPI hardware tests: 13 passed with `<rocm-venv>` and `<whisper-cache>`.
- New tests cover package portability, GPU setup status/install/cancel/SHA verification/progress clamping, persistent worker reuse/model switch/idle unload/cancel/crash recovery, managed FFmpeg activation, and GPU setup UI.

## Unverified / limitations

- A real separate Linux user account was not created (no non-interactive
  `sudo`); the different-user check used a user namespace instead.
- The GPU setup download was exercised on this host's network only.
- The 1/5/15/30/60-minute transcription benchmark uses repeated 11 s speech
  audio, not five distinct real recordings. See `docs/benchmark.md` for the
  measured timings and transcript/timestamp comparison.
- No Windows or macOS packaging was attempted.
