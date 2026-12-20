# Bundled native components and source availability

This file records the native components discovered in the staged QuickCuts
production package and where their authentic notices and corresponding source
can be obtained. It is informational and is not legal clearance.

## How notices are packaged

`scripts/package_licenses.py` copies QuickCuts' own notices and the source
notice files directly under `licenses/` into `dist/licenses/`. It also
automatically aggregates the actual license/copyright files shipped by every
installed Python distribution (including nested package notices and upstream
SBOMs) and the license files inside the ensurepip wheel into
`dist/licenses/distributions/`. `scripts/package_native.py` inventories native
components and writes machine-readable gaps; `scripts/package_sbom.py` emits
them in SPDX 2.3 JSON with PURLs, relationships, and SHA-256 hashes where a
file exists.

## Source availability instructions

- QuickCuts itself: matching source is included in every production package at
  `dist/licenses/quickcuts-source.tar.gz` and is licensed `AGPL-3.0-only`.
- Python packages (NumPy, Pillow, pydantic-core, pip, etc.): exact versions
  and wheel hashes are pinned in `backend/uv.lock`; corresponding source
  distributions are published on PyPI under the upstream project names.
  NumPy's `LICENSE.txt` lists OpenBLAS, LAPACK, and GCC runtime libgfortran
  source locations (`https://github.com/OpenMathLib/OpenBLAS/`,
  `https://gcc.gnu.org/git/?p=gcc.git`).
- CPython: the standalone runtime is extracted from the SHA-256-verified
  pinned `python-build-standalone` `20260901` archive. The install_only_stripped archive omits a
  `BUILD` file, so `scripts/package-quickcuts.sh` writes `runtime/BUILD` with
  the verified pinned build ID `20260901` and `runtime/PYTHON_PROVENANCE.txt`
  with the verified asset name, SHA-256, and source URL after hash
  verification. The staged inventory dynamically records that build ID plus
  the SHA-256 of `bin/python3.12` and the bundled `libpython` for comparison. The published `astral-sh/python-build-standalone`
  release `20260901` assets were verified:
  - `cpython-3.12.14+20260901-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz`
    SHA-256 `72748da13197c1fb161e3afeef20a6a385ff24f2165e6e2758e47008e7faba4c`
  - `cpython-3.12.14+20260901-x86_64-unknown-linux-gnu-pgo+lto-full.tar.zst`
    SHA-256 `f2e7bf187eaa66f88432b13cc560528c328b51d452de2fd0875561c82f7168e7`

  The 14 verbatim upstream license files for components retained in the
  minimized runtime are included as `licenses/PBS-*.txt` (exactly 14 files
  matching `licenses/PBS-*.txt`). Notices for removed components (Tcl/Tk, Tix,
  Berkeley DB, OpenSSL 1.1) were removed. For build `20260901`, the verified
  static component versions are OpenSSL 3.5.8, SQLite 3.53.1, zlib 1.3.2,
  expat 2.8.4, ncurses 6.5.20240427, mpdecimal 4.0.0, libffi 3.4.8, bzip2
  1.0.8, libedit 20240808-3.1, liblzma 5.8.3, and libuuid 1.0.3, with upstream
  component archive SHA-256 values recorded in `scripts/package_native.py`.
  The staged runtime is minimized by `scripts/package_runtime.py`: `_dbm`
  (statically linked Berkeley DB), `_tkinter`, Tcl/Tk/Itcl/Thread libraries
  and scripts, `idlelib`/`tkinter`/`turtle`/`dbm`, launchers, and pkgconfig
  files are removed, and retained `RECORD` metadata is updated to match the
  remaining files. After pip install and deletion of local-path
  `direct_url.json` files, `scripts/package_runtime.py --sync-records` removes
  stale `RECORD` rows so every installed `.dist-info/RECORD` has no missing
  entries. CPython source is available from `https://www.python.org/`.
- Rust crates in `pydantic-core` 2.50.5: the wheel ships an upstream CycloneDX
  SBOM (`pydantic-core.cyclonedx.json`) with 101 components: 70 compiled Linux
  runtime crates and 31 build-only/non-Linux/proc-macro crates. QuickCuts'
  `licenses/Rust.txt` reproduces the component list and authentic upstream
  copyright notices and license texts extracted verbatim from the exact
  crates.io tarballs (MIT, Apache-2.0, BSD-2-Clause,
  Unicode-3.0 with the ICU4X 1.5.0 Unicode notice, Unlicense, Zlib including
  foldhash 0.2.0). Non-Linux crates (`js-sys`, `r-efi`, `wasi`,
  `wasm-bindgen*`, `wit-bindgen-rt`), `scope=excluded` crates, and compile-time
  proc-macro/build crates (`proc-macro2`, `syn`, `quote`, `unicode-ident`,
  `pyo3-macros`, `pyo3-macros-backend`, `serde_derive`, `strum_macros`,
  `icu_provider_macros`, `yoke-derive`, `zerocopy-derive`, `zerofrom-derive`,
  `zerovec-derive`, `synstructure`, `displaydoc`, `enum_dispatch`, `heck`) are
  classified build-only and not linked into the Linux extension. Crate source
  is available from crates.io and the pydantic-core source distribution
  (`pydantic_core-2.50.5.tar.gz`, SHA-256
  `1e740886083ff95530d694e6a3f09ed914bcf92a496d16acd307c6c3484fc36d`).
- Pillow bundled libraries: Pillow's upstream `sboms/pillow-13.0.0.cdx.json`
  and `sboms/auditwheel.cdx.json` are aggregated under
  `dist/licenses/distributions/pillow-13.0.0/`; each component's upstream
  project provides source. Pillow's SBOM is reconciled against the staged
  wheel: FriBiDi is host system-provided and loaded via
  `dlopen` by the MIT-CMU `fribidi-shim` (not bundled); `libimagequant`
  (`GPL-3.0-or-later`) is an optional build-only component that is disabled
  and not linked; `zlib` refers to host system `libz.so.1` dynamically linked
  by `PIL/_imaging*.so`; `libzstd` is bundled under the elected BSD-3-Clause
  option from Pillow's `LICENSE` (`Copyright (c) Meta Platforms, Inc. and
  affiliates.`); and `libavif` statically includes `aom` (BSD-2-Clause),
  `dav1d` (BSD-2-Clause), and `libyuv` (BSD-3-Clause), recorded as bundled
  static components with the libavif SHA-256 and notices in Pillow's `LICENSE`.
  These are resolved entries, not unresolved corresponding-source gaps.
- libgfortran (`GPL-3.0-or-later WITH GCC-exception-3.1`): statically linked
  into NumPy's `numpy.libs/libscipy_openblas*.so` per NumPy's `LICENSE.txt`;
  source is available from the GCC project. Embedded GCC toolchain strings
  record GCC 14.2.1 and 8.5.0, indicating an Eligible Compilation Process under
  GCC Runtime Library Exception 3.1 section 1; coverage is recorded as
  resolved. No standalone `libgfortran*.so` or `libquadmath*.so` files are
  bundled, and `licenses/GCC-Runtime.txt` contains no libquadmath/LGPL section.
- Optional engines (FFmpeg/FFprobe, faster-whisper, CTranslate2, PyAV,
  onnxruntime, OpenCV, YuNet, Whisper weights, PyTorch ROCm): not bundled. See
  `OPTIONAL_ENGINES.md` for the exact FFmpeg-Builds pin and acquisition terms.

## Remaining manual release gaps

The generated `gaps.json` and SBOM annotations list machine-readable gaps and
resolved evidence. Remaining gaps are limited to genuinely unresolved items
such as unknown licenses or nested upstream-SBOM components without
per-component file hashes. Resolved entries record evidence for CPython
runtime provenance, all verified PBS static component versions (including
bzip2 1.0.8, libffi 3.4.8, libedit 20240808-3.1, liblzma 5.8.3, and libuuid
1.0.3), libedit identification (not GNU Readline), lib-dynload scanning,
Pillow system-provided/build-only classifications (FriBiDi, libimagequant,
zlib), the libzstd BSD-3-Clause election, libavif static codecs (aom, dav1d,
libyuv), GCC Runtime Library Exception 3.1 coverage for libgfortran, and
classification of Rust/Pillow components. These gaps are not cleared by the
automated inventory.
