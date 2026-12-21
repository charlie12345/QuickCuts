# Optional engines and models disclosure

This is a separate disclosure for optional components that QuickCuts may
discover, download, or use at runtime. **None of these optional engines,
native libraries, or model weights are bundled in the QuickCuts production
package or its matching source archive.** They are obtained separately by the
user or runtime environment, and their own upstream licenses and terms apply.

This disclosure is informational and is not legal clearance. Review the exact
upstream version and license before redistributing any optional component.

## YouTube URL import

The backend invokes a separately installed [yt-dlp](https://github.com/yt-dlp/yt-dlp)
executable, using [yt-dlp-ejs](https://github.com/yt-dlp/ejs) and
[Node.js](https://nodejs.org/) for JavaScript challenges and FFmpeg for merging
streams. Check the license and third-party notices for the distribution you
install. These tools are not included in QuickCuts. Preview and download send
the video ID to YouTube from the backend; no browser cookies are supplied.

## FFmpeg and FFprobe

QuickCuts can use a system FFmpeg/FFprobe or download a pinned archive from
the third-party FFmpeg-Builds provider into the user data directory after
SHA-256 verification. The GUI labels this as a third-party FFmpeg-Builds
download, not a QuickCuts-provided binary.
That archive is not included in the package. It contains FFmpeg/FFprobe and
native libraries/codecs such as libav*, libswscale, libswresample, x264, and
x265.

The managed engine pin in `backend/clipforge_backend/engines.py` is:

- Release: `FFmpeg-Builds` `autobuild-2026-12-17-12-44`
- Version: `n9.1-54-gc04ebf51dc`
- Asset: `ffmpeg-n9.1-54-gc04ebf51dc-linux64-gpl-9.1.tar.xz`
- URL: `https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/autobuild-2026-12-17-12-44/ffmpeg-n9.1-54-gc04ebf51dc-linux64-gpl-9.1.tar.xz`
- SHA-256: `a1ca783619386ba677bc751b77d3835588e7f8a501004ca20d3fb241f8c9d3e6`
- Size: `64495584` bytes

The pinned build is published by FFmpeg-Builds as a GPL build (FFmpeg
`n9.1-54-gc04ebf51dc`, `linux64-gpl-9.1`). Acquisition is optional and
happens only when the user chooses to install the managed engine or otherwise
provides a system FFmpeg. Users and distributors must review the upstream
FFmpeg-Builds build scripts, FFmpeg license texts, and the licenses of the
included codecs/libraries (including GPL terms for x264/x265 and other
components) for the exact obligations. QuickCuts does not redistribute this
archive in its production package or source archive.

## CPU speech + vision runtime

QuickCuts can install a separate, pinned, hash-verified optional CPU runtime
outside the production bundle from upstream PyPI using the GUI one-click
setup or API. The manifest is `backend/clipforge_backend/cpu_runtime_manifest.txt`
(generated with `uv pip compile --generate-hashes` for Python 3.12) and
includes faster-whisper, CTranslate2, PyAV, onnxruntime, Silero VAD assets,
tokenizers, Hugging Face tooling, and `opencv-python-headless`. Whisper model
weights are downloaded from pinned Hugging Face revisions with SHA-256
verification into the user model cache. These components are not installed by
the production package's locked core dependency set. Consult each upstream
project and model card for its license.

## CPU vision stack

QuickCuts can use OpenCV (including its bundled Haar cascade XML files) from
the separate CPU runtime. Haar is the offline default. The YuNet
face-detection ONNX model (`face_detection_yunet_2023mar.onnx`) is an
**optional, explicit opt-in** download from the OpenCV Zoo repository at pinned
revision `f12e12798e8314f7c074a6656816c048dcc95b7a` with SHA-256
`8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`,
installed only through the Engines UI/API with SHA-256 verification and never
downloaded automatically on first use or during job execution. Cached files are
re-verified before use. OpenCV and the YuNet model are not bundled in the
production package. Consult the upstream OpenCV and OpenCV Zoo model licenses.

## ROCm transcription runtime

QuickCuts can create an isolated ROCm runtime under the user data directory
with PyTorch ROCm wheels, OpenAI Whisper, and Whisper model weights. These are
not bundled in the production package. Consult the upstream PyTorch, OpenAI
Whisper, and model licenses.

## Not included in the production package

The production package automated scan rejects banned engine/model files and
native links, including FFmpeg/FFprobe, libav*/libswscale/libswresample, x264,
x265, OpenCV/cv2/Haar/YuNet, PyAV, faster-whisper, Silero, onnxruntime,
CTranslate2, Whisper weights, torch, SciPy, FontTools, Watchfiles, and the
removed `_dbm`/Tcl/Tk runtime components. QuickCuts' own Python integration
modules and manifest files are allowed because they contain only integration
code and pinned metadata, not the optional engines themselves.
