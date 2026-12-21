# Dependencies

QuickCuts production packages install only the locked core Python dependencies
from `backend/uv.lock` (exported with `uv export --frozen --no-dev
--no-emit-project` and installed with hash verification and `--no-deps` for
the backend itself). Optional engines and models are not bundled.

This inventory is informational and does not constitute legal clearance.
Always verify the generated SPDX SBOM and upstream license texts for the exact
package you distribute. The generated SBOM is a package-level inventory of
installed Python distributions, npm runtime packages, bundled fonts, the
minimized pinned CPython runtime, and nested native components discovered from
the staged runtime and wheels. Machine-readable gaps and resolved evidence are
recorded in `dist/licenses/gaps.json` and SBOM annotations; nested native
components still require manual review where marked.

## Locked core Python dependencies

| Package | Version | License |
| --- | --- | --- |
| annotated-doc | 0.0.7 | MIT |
| annotated-types | 0.8.0 | MIT |
| anyio | 4.16.0 | MIT |
| click | 8.5.1 | BSD-3-Clause |
| fastapi | 0.168.1 | MIT |
| h11 | 0.16.0 | MIT |
| idna | 3.22 | BSD-3-Clause |
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| opentelemetry-api | 1.46.1 | Apache-2.0 |
| pillow | 13.0.0 | MIT-CMU |
| pydantic | 2.14.4 | MIT |
| pydantic-core | 2.50.5 | MIT |
| python-multipart | 0.0.34 | Apache-2.0 |
| starlette | 1.10.0 | BSD-3-Clause |
| typing-extensions | 4.16.0 | PSF-2.0 |
| typing-inspection | 0.4.5 | MIT |
| uvicorn | 0.57.0 | BSD-3-Clause |

`uvicorn` is installed without the `[standard]` extra. The frontend uses plain
HTTP `fetch` (no WebSocket/EventSource), so `httptools`, `uvloop`, `watchfiles`,
`websockets`, `python-dotenv`, and `pyyaml` are not production dependencies.
`fonttools` is a development/build-only dependency used to regenerate the
bundled Inter TTF; `faster-whisper` and `opencv-python-headless` are
development/test-only dependencies. None of these are installed into the
production bundle, and the package scanner rejects them if present.

## Bundled Python runtime and native components

| Component | Version | License |
| --- | --- | --- |
| CPython (pinned python-build-standalone `20260901` install_only_stripped) | 3.12.14 | PSF-2.0 |
| pip (installed in runtime site-packages) | 26.2.1 | MIT |
| pip (wheel bundled by ensurepip) | 25.0.1 | MIT |
| OpenSSL (statically linked in libpython) | 3.5.8 | Apache-2.0 |
| SQLite (statically linked in libpython) | 3.53.1 | blessing |
| zlib (statically linked in libpython) | 1.3.2 | Zlib |
| expat (statically linked in libpython) | 2.8.4 | MIT |
| ncurses (statically linked in libpython) | 6.5.20240427 | MIT |
| mpdecimal (statically linked in libpython) | 4.0.0 | BSD-2-Clause |
| libffi (statically linked in libpython) | 3.4.8 | MIT |
| libedit (statically linked in libpython; not GNU Readline) | 20240808-3.1 | BSD-3-Clause |
| bzip2 (statically linked in libpython) | 1.0.8 | bzip2-1.0.6 |
| liblzma (statically linked in libpython) | 5.8.3 | 0BSD |
| libuuid (statically linked in libpython) | 1.0.3 | BSD-3-Clause |
| OpenBLAS (bundled in NumPy wheel) | recorded by hash in SBOM | BSD-3-Clause |
| LAPACK (bundled inside OpenBLAS) | recorded by hash in SBOM | BSD-3-Clause-Open-MPI |
| libgfortran (statically linked into NumPy's OpenBLAS library) | embedded GCC toolchain strings 14.2.1 / 8.5.0 | GPL-3.0-or-later WITH GCC-exception-3.1 |
| Pillow bundled libraries and codecs | recorded by hash in SBOM | Per-component licenses from Pillow's upstream SBOM |
| pydantic-core Rust crates | recorded by hash in SBOM | Per-crate licenses from pydantic-core's upstream SBOM (MIT, Apache-2.0, Unicode-3.0, BSD-2-Clause, Unlicense, Zlib); 70 compiled Linux runtime crates, 31 build-only/non-Linux/proc-macro crates not linked |

The bundled runtime's own `LICENSE.txt` is included as `licenses/Python.txt`.
The standalone CPython runtime is copied from the SHA-256-verified
`cpython-3.12.14+20260901-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz`
archive. Its staged copy is minimized by `scripts/package_runtime.py`: the
unused Berkeley DB `_dbm` module and the Tcl/Tk/Itcl/Thread stack (including
`_tkinter`, Tcl/Tk libraries, scripts, `idle3`, `tkinter`, `turtle`, and
related launchers) are removed, and retained `RECORD` metadata is updated. After pip install and deletion of local-path `direct_url.json` files, `scripts/package_runtime.py --sync-records` removes stale `RECORD` rows so every installed `.dist-info/RECORD` matches the staged files.
See `licenses/NATIVE_COMPONENTS.md` for the exact asset digests and runtime
modification record. The pip 25.0.1 wheel is bundled only for offline
`ensurepip` bootstrap and is not installed into site-packages.

NumPy's `LICENSE.txt` declares that GCC runtime `libgfortran` is statically
linked into `numpy.libs/libscipy_openblas*.so`; no standalone
`libgfortran*.so` or `libquadmath*.so` files are bundled. Embedded GCC
toolchain strings in that library record GCC 14.2.1 and 8.5.0, indicating an
Eligible Compilation Process under GCC Runtime Library Exception 3.1 section 1.
The exception text is included in `licenses/GCC-Runtime.txt`, and the exception
coverage is recorded as resolved rather than a standalone GPLv3
corresponding-source gap.

Pillow's upstream SBOM is reconciled against the staged wheel: FriBiDi is host system-provided and loaded via `dlopen` by the
MIT-CMU `fribidi-shim` (not bundled); `libimagequant` (`GPL-3.0-or-later`) is
an optional build-only component that is disabled and not linked; `zlib` is
the host system `libz.so.1` dynamically linked by `PIL/_imaging*.so`; `libzstd`
is bundled under the elected BSD-3-Clause option from Pillow's `LICENSE`; and
`libavif` statically includes `aom` (BSD-2-Clause), `dav1d` (BSD-2-Clause), and
`libyuv` (BSD-3-Clause), whose notices are in Pillow's `LICENSE`. These are
recorded as resolved entries, not unresolved corresponding-source gaps.

## Bundled frontend dependencies

| Package | Version | License |
| --- | --- | --- |
| @fontsource-variable/inter | 5.3.2 | OFL-1.1 |
| lucide-react | 1.91.0 | ISC (with MIT-licensed Feather-derived icons) |
| react | 19.3.1 | MIT |
| react-dom | 19.3.1 | MIT |
| scheduler | 0.28.0 | MIT |

## Bundled fonts

| Font | License |
| --- | --- |
| Inter | OFL-1.1 |
| DejaVu Sans Mono | Bitstream Vera license; DejaVu changes public domain |

## Optional engines and models (not bundled)

These are downloaded, discovered, or installed separately at runtime and are
not part of the production package. See
[`licenses/OPTIONAL_ENGINES.md`](licenses/OPTIONAL_ENGINES.md).

- YouTube URL import: `yt-dlp[default]` (including yt-dlp-ejs), Node.js 22+
  and FFmpeg on the backend's `PATH`.
- FFmpeg and FFprobe (third-party FFmpeg-Builds managed upstream build,
  including its native libraries and codecs such as libav*, libswscale,
  libswresample, x264, and x265).
- CPU speech + vision runtime installed from upstream PyPI with a hash-pinned
  manifest outside the bundle: faster-whisper, CTranslate2, PyAV, onnxruntime,
  Silero VAD assets, tokenizers, Hugging Face tooling, OpenCV
  (`opencv-python-headless`), and Whisper model weights.
- CPU vision model: YuNet face-detection ONNX model pinned to an OpenCV Zoo
  revision and SHA-256.
- ROCm transcription runtime: PyTorch ROCm wheels, OpenAI Whisper, and
  Whisper model weights.
