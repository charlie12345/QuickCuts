# Third-party notices

QuickCuts is licensed under the GNU Affero General Public License, version 3
only (`AGPL-3.0-only`). See [LICENSE](LICENSE).

This file summarizes third-party components that are bundled in a QuickCuts
production package. It is a notice inventory, not a legal opinion or a claim
that any particular use or distribution has been legally cleared. Review the
full upstream notices in [`licenses/`](licenses/) and the generated SPDX SBOM
in a production package at `/licenses/sbom.spdx.json` before distributing.

## Bundled frontend and font components

| Component | Version | License | Full notice |
| --- | --- | --- | --- |
| Inter (via `@fontsource-variable/inter` and bundled TTF) | 5.3.2 | `OFL-1.1` | [`licenses/Inter.txt`](licenses/Inter.txt) |
| React | 19.3.1 | `MIT` | [`licenses/React.txt`](licenses/React.txt) |
| React DOM | 19.3.1 | `MIT` | [`licenses/React.txt`](licenses/React.txt) |
| Scheduler (React DOM dependency) | 0.28.0 | `MIT` | [`licenses/Scheduler.txt`](licenses/Scheduler.txt) |
| Lucide React (including Feather-derived icons) | 1.91.0 | `ISC` and `MIT` | [`licenses/Lucide.txt`](licenses/Lucide.txt) |
| DejaVu Sans Mono (bundled TTF) | system/upstream | Bitstream Vera license; DejaVu changes public domain | [`licenses/DejaVu.txt`](licenses/DejaVu.txt) |

## Bundled backend components

The production package installs the locked core Python dependencies listed in
[`DEPENDENCIES.md`](DEPENDENCIES.md) and bundles a minimized standalone CPython
3.12.14 runtime under the Python Software Foundation License Version 2
(`PSF-2.0`). The bundled runtime's own `LICENSE.txt` is included in production
packages as `licenses/Python.txt`. The locked core dependency set is
intentionally limited to the local backend and does not include the optional
media, vision, or transcription engines.

## Bundled native components

Production packages also contain native components inside the runtime and
wheels. The packaging scripts inventory them from the staged files and
aggregate their actual license/copyright files and upstream SBOMs into
`dist/licenses/`:

| Component | License | Notice / source |
| --- | --- | --- |
| CPython 3.12.14 standalone runtime (minimized; `_dbm` and Tcl/Tk/Itcl/Thread removed) | `PSF-2.0` | `licenses/Python.txt`, `licenses/PBS-LICENSE.cpython.txt` |
| Statically linked runtime libraries: OpenSSL 3.5.8, SQLite 3.53.1, zlib 1.3.2, expat 2.8.4, ncurses 6.5.20240427, mpdecimal 4.0.0, libffi 3.4.8, libedit 20240808-3.1 (not GNU Readline), bzip2 1.0.8, liblzma 5.8.3, libuuid 1.0.3 | Per-component licenses in `licenses/PBS-*.txt` | `licenses/NATIVE_COMPONENTS.md` |
| pip 26.2.1 (installed) and pip 25.0.1 wheel bundled by ensurepip | `MIT` | `licenses/pip.txt`, `licenses/pip-25.0.1.txt` |
| NumPy 2.5.5 bundled OpenBLAS / LAPACK | `BSD-3-Clause` / `BSD-3-Clause-Open-MPI` | `licenses/OpenBLAS.txt` and NumPy `LICENSE.txt` |
| libgfortran statically linked into NumPy's OpenBLAS library (embedded GCC toolchain strings 14.2.1 / 8.5.0; GCC Runtime Library Exception 3.1 coverage resolved) | `GPL-3.0-or-later WITH GCC-exception-3.1` | `licenses/GCC-Runtime.txt` and NumPy `LICENSE.txt` |
| Pillow 13.0.0 codecs and bundled libraries (FreeType, HarfBuzz, libavif with static aom/dav1d/libyuv, libjpeg-turbo, libtiff, libwebp, OpenJPEG, Little CMS 2, libxcb, libXau, Brotli, zstd under elected BSD-3-Clause, raqm/fribidi-shim; FriBiDi is host system-provided via `dlopen` and libimagequant is disabled/not linked) | Per-component licenses recorded in the SPDX SBOM from Pillow's upstream SBOM | Pillow `licenses/LICENSE` and `sboms/*.json` aggregated under `dist/licenses/distributions/` |
| pydantic-core 2.50.5 Rust crates (70 compiled Linux runtime crates including ICU4X 1.5.0/1.5.1 Unicode-3.0, ahash, aho-corasick, pyo3, serde; 31 build-only/non-Linux/proc-macro crates not linked) | Per-crate licenses (MIT, Apache-2.0, Unicode-3.0, BSD-2-Clause, Unlicense, Zlib) | `licenses/Rust.txt` and the upstream CycloneDX SBOM aggregated under `dist/licenses/distributions/pydantic-core-2.50.5/` |

The standalone CPython runtime records its actual `BUILD` ID and the SHA-256
of its interpreter and `libpython` in the staged inventory. For build
`20260901`, the 14 retained verbatim upstream license files from the verified
`astral-sh/python-build-standalone` full asset are included as
`licenses/PBS-*.txt`; notices for excluded Tcl/Tk, Tix, Berkeley DB, and
OpenSSL 1.1 components were removed. See `licenses/NATIVE_COMPONENTS.md` for
the exact asset digests and the runtime modification record.

The generated SPDX SBOM includes these nested native components with PURLs,
relationships, and SHA-256 hashes where a file exists. It records
machine-readable gaps and resolved evidence (in SBOM annotations and
`dist/licenses/gaps.json`) for statically linked components without per-file
hashes and any remaining unresolved provenance. Resolved entries record
verified PBS component versions and hashes, Pillow system-provided/build-only
classifications, the libzstd BSD-3-Clause election, libavif static codecs, and
GCC Runtime Library Exception 3.1 coverage for libgfortran. Nested native
component provenance still requires manual review before distribution; this
inventory is not legal clearance.

## SBOM scope

The generated SPDX SBOM is a package-level inventory of the installed Python
distributions, npm runtime packages, bundled fonts, the minimized CPython
runtime, and nested native components discovered from the staged runtime and
wheels. Components are classified as bundled, system-provided, build-only,
separately-downloaded, or unresolved. Machine-readable gaps are disclosed in
annotations and `gaps.json`. The SBOM is informational and is not legal
clearance.

## Optional engines and models (not bundled)

QuickCuts can discover, download, or use optional engines and model files at
runtime. They are **not** included in the QuickCuts production package or its
source archive. Their own upstream licenses and terms apply, and users or
distributors are responsible for reviewing them. See
[`licenses/OPTIONAL_ENGINES.md`](licenses/OPTIONAL_ENGINES.md) for the separate
disclosure.
YouTube import uses separately installed yt-dlp, yt-dlp-ejs, Node.js and FFmpeg.

## Source archive

Production packages include the matching QuickCuts source at
`/licenses/quickcuts-source.tar.gz`. The archive is generated from a strict
allowlist of project source files and excludes user media, caches, local
configuration, credentials, virtual environments, `node_modules`, build output,
and `.git`.
