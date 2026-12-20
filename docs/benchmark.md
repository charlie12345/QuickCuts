# QuickCuts CPU vs GPU benchmark

Measured on the recorded benchmark host on 2026-12-17 with `scripts/benchmark.py`. Every row
comes from a timed run on this host; no numbers are estimated.

## Environment

- CPU: AMD Ryzen Threadripper 9980X
- GPUs: 2 × AMD Radeon AI PRO R9700 (gfx1201), `/dev/dri/renderD128` and `/dev/dri/renderD129`
- System FFmpeg: `n9.1-12-g79619c55e3-20261207`
- ROCm PyTorch runtime: `torch 2.10.0+rocm7.0`, HIP `7.0.51831`
- Whisper model: `base.en` for both CPU and GPU rows
- Audio fixture: OpenAI Whisper `tests/jfk.flac` (11 s speech), converted to 16 kHz mono WAV
- Render fixture: generated 5 s 1080×1920 30 fps video with audio and burned-in captions

Command:

```bash
QUICKCUTS_ROCM_PYTHON=<rocm-venv>/bin/python \
QUICKCUTS_WHISPER_ROCM_CACHE=<whisper-cache> \
uv run --project backend python scripts/benchmark.py --audio <speech-fixture.flac>
```

The harness runs one untimed warm-up per backend, then three timed runs and
reports the median.

## Results

| Task | Backend | Encoder/Model | Median seconds | Samples (s) |
| --- | --- | --- | --- | --- |
| render 5s 1080x1920 | CPU libx264 | libx264 | 1.025 | 1.043, 1.025, 1.020 |
| render 5s 1080x1920 | VAAPI AMD Radeon AI PRO R9700 (`/dev/dri/renderD128`) | h264_vaapi | 1.058 | 1.073, 1.013, 1.058 |
| render 5s 1080x1920 | VAAPI AMD Radeon AI PRO R9700 (`/dev/dri/renderD129`) | h264_vaapi | 1.037 | 1.037, 1.070, 1.036 |
| transcribe jfk.wav | CPU faster-whisper | base.en | 0.489 | 0.489, 0.514, 0.475 |
| transcribe jfk.wav | GPU ROCm Whisper | base.en | 3.431 | 3.475, 3.431, 3.287 |

## Interpretation

- Both GPUs passed the real VAAPI H.264 encode path and produced valid output.
  On this short 5 s fixture the end-to-end render is dominated by Python frame
  generation and piping, so the GPU encode does not beat CPU libx264 yet.
- The ROCm Whisper backend runs real GPU inference in an isolated runtime, but
  each call launches a worker process and loads the model. On an 11 s clip that
  startup cost makes it slower than the in-process CPU backend. Longer audio is
  the case where GPU inference is expected to pay off; measure it with the same
  script before relying on a speedup.

## Render pipeline profiling (second milestone)

Measured with `scripts/profile_render.py` on a 5 s 1080×1920 30 fps fixture
with captions. Each row is the median of three timed runs after a warm-up.

Baseline before caption-layer caching/cropping:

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

Face detection on the same fixture at 5 fps (25 frames) took 3.208 s in the
isolated baseline run and 3.096 s in the final re-run. Caption output was
verified pixel-identical against the previous renderer for `bold-pop` and
`karaoke` at multiple timestamps and at 540×960 and 1080×1920. The render pipe
now writes contiguous frames through a `memoryview` instead of copying through
`tobytes()`.


## Persistent GPU worker workload benchmark (second milestone)

Measured with `scripts/benchmark_workloads.py` on 2026-12-17 using the same
`base.en` model for CPU faster-whisper and ROCm Whisper. Workloads were built
by repeating the 11 s JFK speech sample to 1, 5, 15, 30 and 60 minutes. The GPU
cold row forces an idle unload before timing; the warm row reuses the loaded
model in the persistent worker.

| Audio | CPU (s) | GPU cold (s) | GPU warm (s) | GPU cold model load (s) | GPU warm model load (s) | CPU RTF | GPU warm RTF |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 min | 7.514 | 5.706 | 1.876 | 0.5706 | 0.0 | 7.99× | 31.99× |
| 5 min | 44.831 | 10.516 | 10.997 | 0.4534 | 0.0 | 6.69× | 27.28× |
| 15 min | 104.306 | 37.303 | 33.252 | 0.4197 | 0.0 | 8.63× | 27.07× |
| 30 min | 204.462 | 70.834 | 69.738 | 0.4217 | 0.0 | 8.80× | 25.81× |
| 60 min | 438.541 | 135.410 | 146.682 | 0.6108 | 0.0 | 8.21× | 24.54× |

Transcript comparison on the same runs:

| Audio | CPU words | GPU words | Matched words | Word similarity | Matched-word start MAE (s) |
| --- | --- | --- | --- | --- | --- |
| 1 min | 117 | 117 | 95 | 0.8120 | 10.9888 |
| 5 min | 579 | 519 | 382 | 0.6958 | 19.4347 |
| 15 min | 1801 | 1480 | 688 | 0.4194 | 262.6361 |
| 30 min | 3582 | 3377 | 1265 | 0.3636 | 300.4469 |
| 60 min | 7174 | 6424 | 3552 | 0.5224 | 821.9847 |

Interpretation and caveat:

- Warm GPU transcription is about 3.0× to 4.0× faster than CPU faster-whisper
  on these workloads, and the persistent worker avoids reloading the model
  (`gpuWarmLoadSeconds` is 0.0 on every row).
- The 60-minute warm run was slower than the cold run in this measurement;
  the numbers are reported as measured, including any host-load variance.
- The repeated 11 s fixture makes word alignment ambiguous: identical phrases
  recur every 11 s, so a global word matcher can pair a word with the wrong
  repetition. The large timestamp MAE values above are therefore an artifact
  of the fixture, not a reliable timestamp-accuracy measure. The text samples
  agree on the spoken content, but a distinct real-recording benchmark is
  still needed to establish timestamp accuracy and transcription quality.

## Third milestone measurements (2026-12-19)

All rows below were measured on the same host and environment described above.
The third-milestone changes were measured with the same `base.en` model and
fixtures so they can be compared with the second-milestone rows. The external
ROCm environment (`<rocm-venv>`) and Whisper cache
(`<whisper-cache>`) were used read-only.

### Transcription settings compared

| Setting | CPU faster-whisper | GPU ROCm openai-whisper |
| --- | --- | --- |
| Model | `base.en` | `base.en` |
| Precision | `compute_type="int8"` | `fp16=True` |
| Device | `device="auto"` (CPU in these runs) | `cuda:<selected GPU>` |
| Language | auto-detect (library default) | auto-detect (library default) |
| VAD | `vad_filter=True` (Silero VAD defaults) | none |
| Beam size | library default (5) | library default (greedy/beam fallback) |
| Temperature | library default fallback schedule | library default fallback schedule |
| Word timestamps | `word_timestamps=True` | `word_timestamps=True` |
| Silence threshold | faster-whisper/Silero defaults | openai-whisper `no_speech_threshold` default |

### Face detection and render profiling

`scripts/profile_render.py` on the 5 s 1080×1920 30 fps fixture with captions,
median of three timed runs after warm-up. The face-detection task samples 25
frames at 5 fps.

| Run | Face detection 25 frames (s) | CPU wall (s) | VAAPI D128 wall (s) | VAAPI D129 wall (s) |
| --- | --- | --- | --- | --- |
| Before downscale optimization | 4.585 | 1.880 | 1.873 | 1.941 |
| After downscale optimization | 0.833 | 1.913 | 2.014 | 1.984 |

The optimization downscales YuNet input to a longest side of 960 px and maps
detected boxes back to source pixels. On this fixture it reduced face detection
from 4.585 s to 0.833 s (about 5.5× faster). The synthetic-face test verifies
that boxes are mapped back correctly; the `testsrc2` fixture has no real faces,
so detection count is 0 there.

Render stage timings after the optimization (median):

| Backend | Decode (ms/frame) | Reframe (ms/frame) | Caption (ms/frame) | Pipe (ms/frame) | Encode wait (ms) |
| --- | --- | --- | --- | --- | --- |
| CPU libx264 | 1.310 | 0.544 | 7.228 | 3.192 | 50.619 |
| VAAPI D128 | 1.365 | 0.542 | 7.220 | 3.017 | 19.475 |
| VAAPI D129 | 1.312 | 0.538 | 7.107 | 3.039 | 18.133 |

The short-fixture wall time is slightly higher than the second-milestone
re-run (1.605/1.688/1.750 s) and slightly higher than the same-session
before-optimization run; this is reported as measured and is within host/run
variance. The face-detection improvement is the clear measured change.

### Persistent GPU worker workload benchmark

Command:

```bash
HOME=<test-home> XDG_DATA_HOME=<test-xdg> \
QUICKCUTS_DATA_DIR=<bench-data> \
CLIPFORGE_WORK_DIR=<bench-work> \
CLIPFORGE_MODEL_CACHE=<cpu-models> \
QUICKCUTS_WHISPER_ROCM_CACHE=<whisper-cache> \
QUICKCUTS_ROCM_PYTHON=<rocm-venv>/bin/python \
uv run --project backend python scripts/benchmark_workloads.py \
  --source <speech-fixture.wav> --minutes 1,5,15,30,60 \
  --work-dir <bench-workloads> \
  --json-out <test-dir>/benchmark-workloads-m3.json
```

| Audio | CPU (s) | GPU cold (s) | GPU warm (s) | GPU cold load (s) | GPU warm load (s) | CPU RTF | GPU warm RTF |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 min | 6.543 | 6.586 | 3.198 | 0.6879 | 0.0 | 9.17× | 18.76× |
| 5 min | 35.379 | 11.127 | 12.165 | 0.5271 | 0.0 | 8.48× | 24.66× |
| 15 min | 109.139 | 36.068 | 37.726 | 0.4897 | 0.0 | 8.25× | 23.86× |
| 30 min | 219.684 | 75.441 | 74.462 | 0.5049 | 0.0 | 8.19× | 24.17× |
| 60 min | 437.170 | 143.813 | 161.845 | 0.4950 | 0.0 | 8.23× | 22.24× |

A separate 1-minute warm GPU run sampled `/sys/class/drm/card*/device` every
0.1 s: active card `card1` reached 98% busy (mean 92.4%) and 1,431,822,336
bytes peak VRAM; `card2` stayed at 0% busy with a 2,654,576,640-byte baseline
from other host activity. Warm transcription took 2.916 s in that sampled run.

Transcript agreement on the repeated fixture (not a quality score):

| Audio | CPU words | GPU words | Matched words | Word similarity | Matched-word start MAE (s) |
| --- | --- | --- | --- | --- | --- |
| 1 min | 104 | 120 | 64 | 0.5714 | 7.2619 |
| 5 min | 601 | 562 | 413 | 0.7102 | 20.0774 |
| 15 min | 1790 | 1576 | 665 | 0.3951 | 346.5996 |
| 30 min | 3563 | 3254 | 1544 | 0.4530 | 116.5155 |
| 60 min | 7175 | 6005 | 2678 | 0.4064 | 540.8412 |

Beginning/middle/end inspection on the 1-minute repeated fixture:

- CPU: 9 segments, 117 words. Beginning `0.00–7.32 s`: “And so my fellow
  Americans asked not what your country can do for you,”; middle
  `21.78–29.32 s`: the same repeated phrase; end `54.12–59.20 s`: “country,
  and so my fellow Americans, ask not.”
- GPU: 10 segments, 108 words. Beginning `0.00–7.32 s`: “And so, my fellow
  Americans ask not what your could do for you”; middle `21.38–26.22 s`:
  “And so my fellow Americans ask not”; end `56.20–59.20 s`: “fellow
  Americans. Ask not.”

Quality limitations:

- No authorized distinct 30–60 minute multi-speaker recording with natural
  pauses was available on this host. The only speech fixture is the 11 s
  OpenAI Whisper JFK sample, repeated to fill the workload durations.
- No reference transcript was available, so the table is engine agreement, not
  word error rate. Repeated speech also makes global word alignment ambiguous:
  identical phrases recur every 11 s, so the large timestamp MAE values are an
  artifact of the fixture and must not be read as caption timing accuracy.
- The CPU backend enables Silero VAD and uses CTranslate2 `int8`; the GPU
  backend uses openai-whisper `fp16` without VAD. Word-count divergence (for
  example 117 vs 108 words on 1 minute, and 7175 vs 6005 on 60 minutes) is
  consistent with those decoding/VAD differences and repeated-audio
  suppression; it is not evidence of which engine is more accurate.
- Speaker changes, hallucinations and missing speech were not systematically
  evaluated because the fixture is single-speaker repeated speech. A distinct
  authorized recording and reference transcript are still required before
  making quality or WER claims.

### Complete import → captioned download benchmark

Command:

```bash
HOME=<test-home> XDG_DATA_HOME=<test-xdg> \
QUICKCUTS_DATA_DIR=<e2e-data> \
CLIPFORGE_WORK_DIR=<e2e-work> \
CLIPFORGE_MODEL_CACHE=<cpu-models> \
QUICKCUTS_WHISPER_ROCM_CACHE=<whisper-cache> \
QUICKCUTS_ROCM_PYTHON=<rocm-venv>/bin/python \
QUICKCUTS_BENCH_TMP=<bench-tmp> \
uv run --project backend python scripts/benchmark_end_to_end.py \
  --audio <speech-fixture.wav> --seconds 40 --length 15 \
  --iterations 3 --json-out <test-dir>/benchmark-e2e-m3.json
```

Input: generated 40 s 640×360 30 fps H.264/AAC video with the JFK speech audio;
output: one 15 s 1080×1920 30 fps captioned short. Values are medians of three
runs. `job wall` is import through preview completion; `download` is the
on-demand captioned export render and file download; `total wall` is import
through final captioned download.

| Configuration | Transcribe (s) | Face detect (s) | Job wall (s) | Download/export (s) | Total wall (s) | Active GPU max/mean busy | Peak VRAM active card (bytes) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| CPU transcription + CPU libx264 | 3.975 | 0.708 | 6.728 | 5.212 | 11.940 | 0% / 0% | 277,585,920 (baseline) |
| GPU ROCm + CPU libx264 | 2.598 | 0.712 | 5.316 | 5.623 | 10.943 | 98% / 11.7% | 1,429,688,320 |
| GPU ROCm + VAAPI D128 | 2.588 | 0.725 | 5.265 | 5.718 | 10.982 | 98% / 16.7% | 1,495,273,472 |
| GPU ROCm + VAAPI D129 | 2.498 | 0.729 | 5.165 | 5.839 | 10.904 | 98% / 12.4% | 1,429,757,952 |

Render-stage breakdown for the same runs (450 frames each for the raw preview
and the captioned export):

| Configuration | Preview decode (s) | Preview reframe (s) | Preview transfer (s) | Preview encode wait (s) | Export decode (s) | Export reframe (s) | Export caption (s) | Export transfer (s) | Export encode wait (s) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| CPU transcription + CPU libx264 | 0.173 | 0.174 | 1.539 | 0.044 | 0.175 | 0.180 | 3.362 | 1.561 | 0.044 |
| GPU ROCm + CPU libx264 | 0.177 | 0.174 | 1.524 | 0.041 | 0.184 | 0.166 | 3.369 | 1.559 | 0.044 |
| GPU ROCm + VAAPI D128 | 0.185 | 0.159 | 1.407 | 0.020 | 0.201 | 0.167 | 3.614 | 1.537 | 0.021 |
| GPU ROCm + VAAPI D129 | 0.181 | 0.157 | 1.370 | 0.020 | 0.221 | 0.162 | 3.851 | 1.484 | 0.021 |

Observations and remaining bottlenecks:

- Warm GPU transcription saved about 1.4 s on the 40 s input (2.5–2.6 s vs
  4.0 s CPU). The first GPU run in the sequence included a cold model load
  (5.897 s) and was excluded by the median of three runs; the workload table
  above reports cold and warm separately.
- The complete path still renders twice: the pipeline renders a raw preview
  during the job, then `download_short` renders the captioned export on demand.
  This is the main remaining redundant decode/framing work. Caption
  composition (3.36–3.85 s per 450 frames) and frame transfer (1.37–1.56 s)
  dominate the export render; decode and reframe are small by comparison.
- VAAPI reduces encoder wait from about 44 ms to about 20 ms per render, but on
  this short 15 s export the total wall time is essentially the same as CPU
  libx264 because Python-side caption composition and piping dominate. Both
  GPUs passed real VAAPI H.264 encode and produced valid output.
- GPU utilization is bursty because transcription occupies only part of the
  job; the active card peaks at 98% during transcription and averages 11–17%
  over the whole run. The second card's 2.65 GB baseline is from other host
  activity, not QuickCuts.
