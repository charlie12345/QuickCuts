# QuickCuts third milestone verification

Measured on this host on 2026-12-19. Hardware checks are marked as real;
unit tests that mock external tools are marked as mocked.

## Environment

- CPU: AMD Ryzen Threadripper 9980X
- GPUs: 2 × AMD Radeon AI PRO R9700 (gfx1201), `/dev/dri/renderD128` and `/dev/dri/renderD129`
- ROCm runtime: `<rocm-venv>` (`torch 2.10.0+rocm7.0`)
- Whisper cache: `<whisper-cache>` (`base.en.pt`, `tiny.pt`)
- Final package: `<isolated-test-dir>/package/quickcuts` (815 MB)

## Automated tests

| Suite | Result |
| --- | --- |
| Backend `uv run --frozen pytest -q` (isolated HOME/XDG/data/work/model dirs) | 215 passed, 8 skipped |
| Frontend `npm test -- --run` | 115 passed across 23 files |
| Frontend `npm run build` | Passed |
| Real hardware/ROCm tests (`test_hardware.py`) | 7 passed (real VAAPI D128/D129) |
| Real ROCm transcription tests (`test_transcription_backends.py -k "real_rocm_word_timestamps_on_each_gpu_without_fallback or real_rocm_one_shot_and_verify_on_device_1 or real_rocm_repeated_runs_are_deterministic_on_each_gpu or worker_env_limits"`) | 6 passed (real GPU inference on device 0 and 1 with `base.en` word timestamps and fallback disabled; repeated deterministic runs on both GPUs; one-shot and `--verify` on device 1; crash-dump env) |

Focused regression tests added or updated in this milestone cover:

- Production pip command ordering: `install`/`download` immediately after
  `python -m pip`, no `--break-system-packages`, hash-pinned manifest, and
  execution of the actual command argument parser with the packaged Python.
- External GPU runtime sentinel/read-only behavior, unmarked/symlink rejection,
  managed ownership marker, staged install, failed inference rollback, managed
  upgrade backup cleanup, stale-attempt rejection, cancellation, same-size
  corrupt model repair, stale verification on GPU/model change, space-query
  failure/insufficient space/mid-install ENOSPC, and pinned manifest hashes.
- Shared runtime resolver: broken external runtime with valid managed runtime
  succeeds for status, worker creation, and real GPU transcription; hardware
  diagnostics and setup use the same resolver.
- Immutable per-attempt install snapshot (managed root, final runtime, staging,
  backup, model cache, GPU, model, attempt ID); storage-location changes during
  installation rejected before filesystem writes; cancellation and rollback
  after settings mutation; ownership checks before removal.
- Lifecycle serialization: concurrent start rejected, rapid cancel/retry waits
  for the previous worker to fully terminate and clean up.
- Persistent legacy migration state (`never`/`pending`/`failed`/`completed`),
  copy-only merge preserving existing destination data and legacy source,
  failed migration followed by successful startup, retry endpoint and UI button.
- Alternate storage location validation, persistence across restart, existing
  project discoverability, invalid/unwritable/unavailable rejection, and no
  double-counting of nested ROCm model paths.
- Desktop-entry `Exec` escaping, path with spaces, `desktop-file-validate`,
  `gtk-launch`, shared packaged installer, and visible/retryable legacy
  migration failure.
- Storage-location UI, launcher install button, estimated-total/indeterminate
  progress labels, verifying-model phase, migration error visibility, and
  settings round-trip with empty `storageLocation`.
- YuNet downscale/box-mapping behavior.

## Follow-up review fixes (2026-12-19)

- ROCm device-index crash: the worker now validates the requested GPU index,
  calls `torch.cuda.set_device(index)` before model loading and inference in
  `verify`, one-shot `transcribe`, and the persistent `--serve` worker, and
  limits crash dumps (`RLIMIT_CORE=0`, `HSA_DISABLE_COREDUMP_ON_EXCEPTION=1`,
  `HSA_ENABLE_LIGHTWEIGHT_COREDUMP=0`). Reproduced the original device-1 GPU
  memory access fault on real JFK speech, then verified the fixed worker on
  both GPU indices with `base.en` word timestamps and fallback disabled.
- Legacy migration atomicity: `_merge_no_clobber` stages each file in the
  destination directory, fsyncs, and publishes with a no-clobber hard link.
  Existing destination files are preserved; partial or differing conflicts
  fail explicitly. Added an injected ENOSPC test after writing 2 of 8 bytes, a
  restart retry test, and a preexisting truncated-file conflict test.
- Storage-location reset: saving `storageLocation=""` restores the initial
  constructor/environment-derived storage, model, ROCm cache, and ROCm Python
  defaults immediately and after restart. Unavailable mounts fall back to safe
  defaults without creating directories and surface a warning. Added the GUI
  `Reset to default` action, engine-status refresh, and settings-save filtering
  so stale UI snapshots cannot revert storage changes. Projects remain in place.

## Second follow-up regression fixes (2026-12-19)

### Legacy migration sync errors and no-clobber publication

- `_copy_file_atomic` no longer swallows `OSError` from `fsync`. Genuine sync
  failures (`EIO`, `ENOSPC`, etc.) propagate, the staged temp file is removed,
  and the destination file is never published.
- Publication uses a same-directory hard link for atomic no-clobber behavior.
  If hard links are unsupported (`EPERM`, `EOPNOTSUPP`, `ENOSYS`, `EXDEV`), the
  migration fails safely instead of falling back to a racy `replace`.
- First-time migration now fsyncs every staged regular file before the atomic
  directory rename; a sync error leaves the destination absent and the
  migration failed/retryable. If another writer creates the destination while
  staging, migration falls back to the no-clobber merge rather than replacing
  it.
- Focused tests: merge fsync failure does not publish and retries after
  restart; first-time fsync failure does not publish and retries; unsupported
  hard links fail safely without clobbering existing content. The existing
  ENOSPC partial-write, preexisting partial-conflict, and restart-retry tests
  remain passing (`7 passed` for `tests/test_packaging_portability.py -k
  legacy_migration`).

### Deterministic ROCm decoding

- The ROCm worker now passes deterministic greedy decoding options to Whisper
  in `--verify`, one-shot `--audio`, and persistent `--serve` transcription:
  `temperature=0.0`, `condition_on_previous_text=True`, `fp16=True` (plus
  `word_timestamps=True` for transcription). OpenAI Whisper's default
  temperature tuple escalates to sampling on repeated speech, which produced
  the intermittent unrelated text in the read-only validation logs.
- Previous-text conditioning was evaluated on both GPUs with `temperature=0.0`
  using the authorized JFK fixtures: 11 s speech, 40 s repeated speech,
  11 s speech plus 20 s silence, 30 s silence, and 120 s repeated speech. Both
  `condition_on_previous_text=True` and `False` were deterministic and sane on
  these fixtures; `True` was retained to preserve context. No degenerate loops
  beyond the actual repeated audio were observed. On 30 s silence both settings
  emitted the same single word (`you`), which is a model limitation rather than
  a decoding loop.
- Independent repeated real-speech verification on `source-40s.wav` with
  `base.en`, word timestamps, and fallback disabled: 5 one-shot runs and 5
  persistent-worker runs on each GPU (20 total) all returned identical text
  (4 segments, 80 words, first word `And` at 0.0–0.5 s, last word `you,` at
  39.98 s). Logs: `.../logs/worker-repeat-verification.log` and
  `.../logs/worker-repeat-verification.jsonl`.
- Focused tests: `tests/test_rocm_worker.py` (6 passed, including a unit test
  that all three worker modes pass the deterministic options) and the real
  ROCm test selection above (6 passed on GPU indices 0 and 1).
- Limitation: no authorized long, distinct, multi-speaker recording was
  available, so loop resistance beyond the repeated JFK fixtures and silence
  remains unverified. `condition_on_previous_text=True` is retained based on
  the available evidence; if a future long recording loops, disabling previous
  context is the first fallback to evaluate.

### New production package

- Built at
  `<isolated-test-dir>/package/quickcuts`
  (815 MB), with build log
  `.../logs/package-build.log`.
- The packaged worker was run directly with the external ROCm interpreter on
  GPU indices 0 and 1 against `source-40s.wav`; both returned identical sane
  80-word output with word timestamps (`.../logs/packaged-worker-device0.json`,
  `.../logs/packaged-worker-device1.json`).

## Packaged runtime verification (real, packaged interpreter)

The rebuilt production package was staged into a temporary runtime directory
and driven with the packaged Python interpreter itself:

- `pip download --require-hashes --no-deps` (24 pinned artifacts, 5,228,070,760
  bytes; only `openai_whisper-20250625.tar.gz` is a source distribution): rc 0
  in 58.6 s.
- Offline `pip install --no-index --find-links ... --require-hashes --no-deps`
  built `openai-whisper` with pinned `setuptools==84.2.1`: rc 0 in 29.8 s.
- `--probe`: rc 0, torch 2.10.0+rocm7.0, HIP 7.0.51831, 2 × gfx1201 GPUs.
- `--verify --model tiny`: rc 0.
- Real transcription of `<speech-fixture.wav>`: rc 0 with expected JFK
  text. Log: `<verify-log>`.

## Fresh-profile production GUI walkthrough (real)

Package copied to `<isolated-test-dir>/QuickCuts M3 GUI/quickcuts` (path with
spaces), completely fresh isolated HOME/XDG/data/work/model directories, port
18931, Chrome headless via CDP. System FFmpeg/ffprobe were hidden with `bwrap`
so the GUI had to install its own.

- First-run setup wizard saved successfully (screenshots `01-setup.png`,
  `02-import-fresh.png`).
- Installed FFmpeg through the GUI: `Installed · n9.1-54-gc04ebf51dc`
  (`04-ffmpeg-installed.png`).
- Installed Whisper through the GUI: `Installed`, `base.en` model
  (`05-whisper-installed.png`).
- Installed AMD GPU support through the GUI: reached `Ready · ROCm Whisper
  verified with real GPU inference · torch 2.10.0+rocm7.0 · model base.en` in
  106.1 s (`06-gpu-install-progress.png`, `07-gpu-ready.png`).
- Imported `<bench-tmp>/source-40s.mp4` (`08-video-imported.png`),
  generated a 30 s short (`09-processing.png`, `10-results.png`).
- A first job run before the managed-FFmpeg PATH fix fell back to CPU
  transcription because OpenAI Whisper shelled out to a bare `ffmpeg`; the
  fix adds the configured FFmpeg directory to worker `PATH`. After rebuilding
  the package and restarting, a fresh job completed with
  `transcriptionBackend=whisper-rocm`, `transcriptionDevice=gpu`,
  `transcriptionFallback=null`, `encoder=h264_vaapi`,
  `encoderDevice=/dev/dri/renderD128` (`13-processing-gpu.png`,
  `14-results-gpu.png`).
- Edited captions in the GUI (size 125%, applied) and confirmed persistence in
  `job.json` (`captionScale=1.25`) (`15-caption-edit-gpu.png`,
  `16-caption-applied-gpu.png`).
- Downloaded the finished short through the GUI to the browser Downloads
  folder: 25,618,483 bytes, H.264 1080×1920 + AAC, 30.0 s
  (`17-downloaded.png`); played it in Chrome to `currentTime=12.69 s`,
  `readyState=4`, no error (`18-exported-playback.png`).
- Deleted the clip (toast with Undo, `19-deleted-toast.png`) and clicked Undo;
  clip restored (`20-undo-restored.png`).
- Clicked `Add QuickCuts to applications menu`; generated
  `$XDG_DATA_HOME/applications/quickcuts.desktop` with
  `Exec="<isolated-test-dir>/QuickCuts M3 GUI/quickcuts/QuickCuts"`,
  `Terminal=false`; `desktop-file-validate` passed (`21-launcher-added.png`).
- Restarted the packaged backend; reloaded the GUI and confirmed both recent
  projects recovered, the edited caption scale persisted, and settings
  persisted (`22-restart-recent.png`, `23-restart-recovered.png`).

## CPU-only fresh-profile walkthrough (real)

Separate fresh isolated profile `<isolated-profile>`, port 18932, no GPU
runtime installed. Setup wizard set transcription to CPU; Whisper `base.en`
installed through the GUI; video imported and processed with
`transcriptionBackend=faster-whisper-cpu`, `transcriptionDevice=cpu`,
`transcriptionFallback=null`. After switching Video encoding to `CPU
(libx264)` in the GUI, a second job completed with `encoder=libx264`,
`encoderDevice=null`, `encoderFallback=null` (`01-setup-cpu.png`,
`02-cpu-results.png`, `03-cpu-encode-results.png`).

## Packaged follow-up verification (real, isolated durable paths)

Package built at
`<isolated-test-dir>/package/quickcuts`
(815 MB). Profile and logs live under the same persistent work directory;
no user installation or existing projects were modified.

- Packaged backend started with `QUICKCUTS_ROCM_DEVICE=1`, transcription
  backend `rocm`, and transcription fallback disabled. `/api/gpu-setup`
  reported `ready` with the managed runtime and verified `base.en` model.
- Imported `fixtures/source-40s.mp4` through the production GUI and generated
  a 30 s short. `job.json` recorded `transcriptionBackend=whisper-rocm`,
  `transcriptionDevice=gpu`, `transcriptionFallback=null`,
  `encoder=h264_vaapi`, `encoderDevice=/dev/dri/renderD128`,
  `encoderFallback=null`.
- Edited captions in the GUI to 125% and applied; `job.json` persisted
  `captionScale=1.25`. Downloaded through the GUI: 25,592,328 bytes, H.264
  1080×1920 + AAC, 30.0 s. Frame comparison against the pre-edit short showed
  the edited caption render was baked into the exported file.
- Deleted the clip (Undo toast shown) and clicked Undo; clip restored and
  `deleted=false` persisted.
- Restarted the packaged backend with the same isolated profile; the recent
  project recovered, the edited caption scale remained 1.25, and settings
  persisted.
- In the Storage panel, changed to an alternate persistent location and then
  clicked `Reset to default`; settings returned to the default location,
  engine/GPU status refreshed, and saving hardware settings afterward did not
  revert `storageLocation` to the stale value.
- Logs and screenshots: `<isolated-test-dir>/logs`
  and `.../profiles/gui-followup/shots`.

## Not verified / limitations

- No authorized distinct 30–60 minute multi-speaker recording with reference
  transcript was available; transcription quality results are engine agreement
  on repeated JFK speech only. See `docs/benchmark.md`.
- Creating a separate Linux user account required `sudo` authentication and was
  not performed; isolated HOME/XDG directories and `bwrap` hiding system
  FFmpeg were used instead.
- The GUI walkthrough used Chrome headless over CDP rather than a physical
  display; all actions were performed through the rendered production UI.
