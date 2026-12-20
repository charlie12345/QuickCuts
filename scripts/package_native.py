#!/usr/bin/env python3
"""Inventory native components, nested notices, and licensing gaps.

This module inspects the *actual* staged QuickCuts package: installed Python
distributions, their license files and upstream SBOMs, bundled shared
libraries, the minimized standalone CPython runtime (including native
``lib-dynload`` modules and statically linked components detected in the
interpreter binary), and the pip wheel bundled by ensurepip.  It does not use
the network and does not invent provenance: when a version, hash, or license
cannot be established from the staged files, a machine-readable gap is
recorded instead.

Components carry a ``classification`` so consumers can distinguish confirmed
bundled files, system-provided shared libraries, build-only/unsupported
platform dependencies, and unresolved provenance.  Optional engines and models
are disclosed separately as ``separately-downloaded`` and are never counted as
bundled.
"""

from __future__ import annotations

import email.parser
import hashlib
import json
import re
import struct
import zipfile
from pathlib import Path
from typing import Any, Iterable

LICENSE_ALIASES = {
    "mit license": "MIT",
    "mit": "MIT",
    "apache 2.0": "Apache-2.0",
    "apache license 2.0": "Apache-2.0",
    "apache-2.0": "Apache-2.0",
    "bsd-3-clause": "BSD-3-Clause",
    "bsd 3-clause": "BSD-3-Clause",
    "isc license": "ISC",
    "isc": "ISC",
    "mpl-2.0": "MPL-2.0",
    "psf-2.0": "PSF-2.0",
    "mit-cmu": "MIT-CMU",
}

CLASSIFIER_LICENSES = {
    "License :: OSI Approved :: MIT License": "MIT",
    "License :: OSI Approved :: Apache Software License": "Apache-2.0",
    "License :: OSI Approved :: BSD License": "BSD-3-Clause",
    "License :: OSI Approved :: Mozilla Public License 2.0 (MPL 2.0)": "MPL-2.0",
    "License :: OSI Approved :: Python Software Foundation License": "PSF-2.0",
    "License :: OSI Approved :: ISC License (ISCL)": "ISC",
    "License :: OSI Approved :: GNU Affero General Public License v3": "AGPL-3.0-only",
    "License :: OSI Approved :: GNU General Public License v3 (GPLv3)": "GPL-3.0-only",
    "License :: OSI Approved :: GNU Lesser General Public License v3 (LGPLv3)": "LGPL-3.0-only",
    "License :: OSI Approved :: GNU General Public License v2 (GPLv2)": "GPL-2.0-only",
    "License :: OSI Approved :: GNU Lesser General Public License v2 (LGPLv2)": "LGPL-2.0-only",
    "License :: OSI Approved :: The Unlicense (Unlicense)": "Unlicense",
    "License :: OSI Approved :: zlib/libpng License": "Zlib",
}

# Known licenses for native libraries that ship without a per-library notice
# in the wheel.  These are standard upstream identifiers, not legal advice.
LIBRARY_LICENSES = {
    "openblas": "BSD-3-Clause",
    "libxau": "X11",
    "libavif": "BSD-2-Clause",
    "libbrotlicommon": "MIT",
    "libbrotlidec": "MIT",
    "libfreetype": "FTL",
    "libharfbuzz": "MIT",
    "libjpeg": "IJG AND BSD-3-Clause",
    "liblcms2": "MIT",
    "liblzma": "0BSD",
    "libopenjp2": "BSD-2-Clause",
    "libpng": "libpng-2.0",
    "libpng16": "libpng-2.0",
    "libsharpyuv": "BSD-3-Clause",
    "libtiff": "libtiff",
    "libwebp": "BSD-3-Clause",
    "libwebpdemux": "BSD-3-Clause",
    "libwebpmux": "BSD-3-Clause",
    "libxcb": "X11",
    "libzstd": "BSD-3-Clause OR GPL-2.0-only",
    # System-provided libraries (not bundled).
    "libc": "LGPL-2.1-or-later",
    "libm": "LGPL-2.1-or-later",
    "libpthread": "LGPL-2.1-or-later",
    "libdl": "LGPL-2.1-or-later",
    "librt": "LGPL-2.1-or-later",
    "libutil": "LGPL-2.1-or-later",
    "libcrypt": "LGPL-2.1-or-later",
    "libgcc_s": "GPL-3.0-or-later WITH GCC-exception-3.1",
    "libstdc++": "GPL-3.0-or-later WITH GCC-exception-3.1",
    "libz": "Zlib",
    "ld-linux": "LGPL-2.1-or-later",
}

# Verified python-build-standalone release facts for the pinned runtime build.
# Versions are only assigned when the staged runtime BUILD matches this table
# or when the exact version string is embedded in the binary itself.
VERIFIED_PBS_BUILD = "20260901"
VERIFIED_PBS_ASSET_SHA256 = (
    "72748da13197c1fb161e3afeef20a6a385ff24f2165e6e2758e47008e7faba4c"
)
VERIFIED_PBS_VERSIONS = {
    "OpenSSL": "3.5.8",
    "SQLite": "3.53.1",
    "zlib": "1.3.2",
    "expat": "2.8.4",
    "ncurses": "6.5.20240427",
    "mpdecimal": "4.0.0",
    "libffi": "3.4.8",
    "bzip2": "1.0.8",
    "libedit": "20240808-3.1",
    "liblzma": "5.8.3",
    "libuuid": "1.0.3",
}
# Upstream component archive SHA-256 values verified from the
# astral-sh/python-build-standalone 20260901 pythonbuild/downloads.py table.
VERIFIED_PBS_COMPONENT_SHA256 = {
    "bzip2": "ab5a03176ee106d3f0fa90e381da478ddae405918153cca248e682cd0c4a2269",
    "libffi": "bc9842a18898bfacb0ed1252c4febcc7e78fa139fd27fdc7a3e30d9d9356119b",
    "libedit": "5f0573349d77c4a48967191cdd6634dd7aa5f6398c6a57fe037cc02696d6099f",
    "liblzma": "3d3a1b973af218114f4f889bbaa2f4c037deaae0c8e815eec381c3d546b974a0",
    "libuuid": "46af3275291091009ad7f1b899de3d0cea0252737550e7919d17237997db5644",
}

# Statically linked components detected by embedded strings in libpython.
# Each entry lists marker bytes, license, and optional version evidence.
STATIC_MARKERS: list[dict[str, Any]] = [
    {
        "name": "OpenSSL",
        "markers": [b"OpenSSL 3.5.8", b"OpenSSL 3."],
        "license": "Apache-2.0",
        "version_markers": [(b"OpenSSL 3.5.8", "3.5.8")],
    },
    {
        "name": "zlib",
        "markers": [b"deflateResetKeep", b"deflate 1.3.2"],
        "license": "Zlib",
        "version_markers": [(b"deflate 1.3.2", "1.3.2")],
    },
    {
        "name": "expat",
        "markers": [b"expat_2.8.4", b"expat_2."],
        "license": "MIT",
        "version_markers": [(b"expat_2.8.4", "2.8.4")],
    },
    {
        "name": "SQLite",
        "markers": [b"sqlite_version", b"SQLite 3."],
        "license": "blessing",
        "version_markers": [(b"3.53.1", "3.53.1")],
    },
    {
        "name": "bzip2",
        "markers": [b"libbzip2", b"bzip2/libbzip2"],
        "license": "bzip2-1.0.6",
        "version_markers": [],
    },
    {
        "name": "mpdecimal",
        "markers": [b"mpdecimal.c", b"mpd_qsetclamp"],
        "license": "BSD-2-Clause",
        "version_markers": [(b"4.0.0", "4.0.0")],
    },
    {
        "name": "ncurses",
        "markers": [b"ncurses 6.5.20240427", b"ncurses 6."],
        "license": "MIT",
        "version_markers": [(b"ncurses 6.5.20240427", "6.5.20240427")],
    },
    {
        "name": "libedit",
        "markers": [b"EditLine wrapper", b"libedit"],
        "license": "BSD-3-Clause",
        "version_markers": [],
        "note": (
            "Identified as libedit (EditLine wrapper), not GNU Readline; "
            "the runtime was built with --with-readline=editline."
        ),
    },
    {
        "name": "libffi",
        "markers": [b"ffi_prep_cif", b"ffi_closure_alloc"],
        "license": "MIT",
        "version_markers": [],
    },
    {
        "name": "liblzma",
        "markers": [b"liblzma", b"Call to liblzma failed"],
        "license": "0BSD",
        "version_markers": [],
    },
    {
        "name": "libuuid",
        "markers": [b"libuuid", b"uuid_generate"],
        "license": "BSD-3-Clause",
        "version_markers": [],
    },
]

# Crates declared by pydantic-core's all-targets CycloneDX SBOM that target
# non-Linux platforms and are not linked into the Linux wheel.
NON_LINUX_RUST_CRATES = {
    "js-sys",
    "r-efi",
    "wasi",
    "wasm-bindgen",
    "wasm-bindgen-backend",
    "wasm-bindgen-macro",
    "wasm-bindgen-macro-support",
    "wasm-bindgen-shared",
    "wit-bindgen-rt",
}

# Compile-time proc-macro/build crates that run inside rustc at build time and
# are not linked into the pydantic-core extension.
PROC_MACRO_RUST_CRATES = {
    "proc-macro2",
    "syn",
    "quote",
    "unicode-ident",
    "pyo3-macros",
    "pyo3-macros-backend",
    "serde_derive",
    "strum_macros",
    "icu_provider_macros",
    "yoke-derive",
    "zerocopy-derive",
    "zerofrom-derive",
    "zerovec-derive",
    "synstructure",
    "displaydoc",
    "enum_dispatch",
    "heck",
}

SEPARATELY_DOWNLOADED = [
    "FFmpeg/FFprobe (third-party FFmpeg-Builds archive)",
    "faster-whisper / CTranslate2 / PyAV / onnxruntime / Silero VAD",
    "OpenCV (opencv-python-headless) and YuNet ONNX model",
    "Whisper model weights",
    "ROCm PyTorch and OpenAI Whisper runtime",
]

LICENSE_NAME_RE = re.compile(
    r"^(LICENSE|LICENCE|COPYING|NOTICE|AUTHORS|COPYRIGHT)([._-].*)?$",
    re.IGNORECASE,
)

SYSTEM_LIBRARY_RE = re.compile(
    r"^(libc|libm|libpthread|libdl|librt|libutil|libcrypt|libgcc_s|"
    r"libstdc\+\+|libz|ld-linux[^/]*|linux-vdso)\.so",
    re.IGNORECASE,
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalize_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip()).lower()


def _license_from_metadata(metadata: email.message.Message) -> str:
    expression = (metadata.get("License-Expression") or "").strip()
    if expression:
        return expression
    raw = (metadata.get("License") or "").strip()
    if raw and len(raw) <= 200 and "\n" not in raw:
        alias = LICENSE_ALIASES.get(raw.lower())
        if alias:
            return alias
        if re.fullmatch(r"[A-Za-z0-9.+\-() ]+", raw) and len(raw) <= 80:
            return raw
    mapped: list[str] = []
    for classifier in metadata.get_all("Classifier") or []:
        license_id = CLASSIFIER_LICENSES.get(classifier.strip())
        if license_id and license_id not in mapped:
            mapped.append(license_id)
    if len(mapped) == 1:
        return mapped[0]
    if mapped:
        return " OR ".join(mapped)
    return "NOASSERTION"


def _read_metadata(path: Path) -> email.message.Message:
    parser = email.parser.Parser()
    return parser.parsestr(path.read_text(encoding="utf-8", errors="replace"))


def _iter_distributions(stage: Path) -> Iterable[tuple[Path, Path, email.message.Message]]:
    for site in sorted((stage / "runtime" / "lib").glob("python*/site-packages")):
        if not site.is_dir():
            continue
        for dist_info in sorted(site.glob("*.dist-info")):
            metadata_path = dist_info / "METADATA"
            if metadata_path.is_file():
                yield site, dist_info, _read_metadata(metadata_path)


def _is_license_file(path: Path) -> bool:
    return path.is_file() and not path.is_symlink() and bool(
        LICENSE_NAME_RE.match(path.name)
    )


def _dist_license_files(site: Path, dist_info: Path) -> list[Path]:
    files: list[Path] = []
    licenses_dir = dist_info / "licenses"
    if licenses_dir.is_dir():
        files.extend(
            path
            for path in sorted(licenses_dir.rglob("*"))
            if path.is_file() and not path.is_symlink()
        )
    for path in sorted(dist_info.iterdir()):
        if _is_license_file(path):
            files.append(path)
    # Nested notices shipped inside package trees (for example pip's
    # vendored licenses).
    package_name = dist_info.name[: -len(".dist-info")].rsplit("-", 1)[0]
    for candidate in (site / package_name, site / package_name.replace("-", "_")):
        if not candidate.is_dir():
            continue
        for path in sorted(candidate.rglob("*")):
            if "__pycache__" in path.parts:
                continue
            if _is_license_file(path):
                files.append(path)
    seen: set[Path] = set()
    result: list[Path] = []
    for path in files:
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            result.append(path)
    return result


def _component_license(component: dict[str, Any]) -> str:
    licenses = component.get("licenses") or []
    parts: list[str] = []
    for entry in licenses:
        if not isinstance(entry, dict):
            continue
        expression = entry.get("expression")
        if expression:
            parts.append(str(expression))
            continue
        license_obj = entry.get("license")
        if isinstance(license_obj, dict):
            value = license_obj.get("id") or license_obj.get("name")
            if value:
                parts.append(str(value))
    if not parts:
        return "NOASSERTION"
    # Multiple license entries in CycloneDX are conjunctive unless an
    # expression already encodes OR/AND.
    return " AND ".join(parts)


def _parse_cyclonedx(path: Path) -> list[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if data.get("bomFormat") != "CycloneDX":
        return []
    components: list[dict[str, Any]] = []
    for component in data.get("components") or []:
        if not isinstance(component, dict):
            continue
        hashes = []
        for item in component.get("hashes") or []:
            if isinstance(item, dict) and item.get("content"):
                hashes.append(
                    {
                        "algorithm": str(item.get("alg") or "SHA-256").upper(),
                        "checksumValue": str(item["content"]),
                    }
                )
        components.append(
            {
                "name": str(component.get("name") or "NOASSERTION"),
                "version": str(component.get("version") or "NOASSERTION"),
                "license": _component_license(component),
                "purl": component.get("purl"),
                "hashes": hashes,
                "scope": str(component.get("scope") or "required"),
                "description": str(component.get("description") or ""),
                "source": f"upstream SBOM {path.name}",
            }
        )
    return components


def _library_key(filename: str) -> str:
    base = filename.split(".so")[0]
    base = re.sub(r"-[0-9a-f]{6,}(?:-[0-9a-f]+)?$", "", base)
    base = re.sub(r"[-_.]\d.*$", "", base)
    return base.lower()


def _library_component(
    path: Path, *, parent: str | None = None, source: str = "bundled shared library"
) -> dict[str, Any]:
    key = _library_key(path.name)
    license_id = LIBRARY_LICENSES.get(key, "NOASSERTION")
    if key.startswith("libscipy_openblas") or key.startswith("libopenblas"):
        name = "OpenBLAS"
        license_id = "BSD-3-Clause"
        purl = "pkg:github/OpenMathLib/OpenBLAS"
    else:
        name = path.name.split(".so")[0]
        purl = None
    version = "NOASSERTION"
    match = re.search(r"\.so\.(\d+(?:\.\d+)*)", path.name)
    if match:
        version = match.group(1)
    return {
        "name": name,
        "version": version,
        "license": license_id,
        "purl": purl,
        "kind": "native-library",
        "classification": "bundled",
        "path": str(path),
        "sha256": _sha256(path),
        "parent": parent,
        "source": source,
        "comment": f"Bundled library file {path.name}",
    }


def _elf_needed(path: Path) -> list[str]:
    """Return DT_NEEDED library names from an ELF file using only stdlib."""
    try:
        with path.open("rb") as handle:
            ident = handle.read(16)
            if len(ident) < 16 or ident[:4] != b"\x7fELF":
                return []
            elf_class = ident[4]
            data = ident[5]
            if data == 1:
                endian = "<"
            elif data == 2:
                endian = ">"
            else:
                return []
            if elf_class == 2:
                handle.seek(0x28)
                shoff = struct.unpack(endian + "Q", handle.read(8))[0]
                handle.seek(0x3A)
                shentsize, shnum = struct.unpack(endian + "HH", handle.read(4))
                sh_fmt = endian + "IIQQQQIIQQ"
                dyn_fmt = endian + "qQ"
            elif elf_class == 1:
                handle.seek(0x20)
                shoff = struct.unpack(endian + "I", handle.read(4))[0]
                handle.seek(0x2E)
                shentsize, shnum = struct.unpack(endian + "HH", handle.read(4))
                sh_fmt = endian + "IIIIIIIIII"
                dyn_fmt = endian + "iI"
            else:
                return []
            if not shoff or not shnum or shentsize < struct.calcsize(sh_fmt):
                return []
            sections = []
            for index in range(shnum):
                handle.seek(shoff + index * shentsize)
                raw = handle.read(struct.calcsize(sh_fmt))
                if len(raw) < struct.calcsize(sh_fmt):
                    return []
                sections.append(struct.unpack(sh_fmt, raw))
            needed: list[str] = []
            dyn_size = struct.calcsize(dyn_fmt)
            for section in sections:
                if section[1] != 6:  # SHT_DYNAMIC
                    continue
                sh_offset, sh_size, sh_link = section[4], section[5], section[6]
                if sh_link >= len(sections):
                    continue
                strtab = sections[sh_link]
                handle.seek(strtab[4])
                strings = handle.read(strtab[5])
                handle.seek(sh_offset)
                dynamic = handle.read(sh_size)
                for pos in range(0, len(dynamic) - dyn_size + 1, dyn_size):
                    tag, value = struct.unpack_from(dyn_fmt, dynamic, pos)
                    if tag == 0:
                        break
                    if tag != 1:
                        continue
                    end = strings.find(b"\x00", value)
                    if end == -1:
                        end = len(strings)
                    needed.append(strings[value:end].decode("utf-8", "replace"))
            return needed
    except (OSError, struct.error, ValueError):
        return []


def _detect_static_components(
    libpython: Path, build_id: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    components: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    resolved: list[dict[str, Any]] = []
    try:
        data = libpython.read_bytes()
    except OSError:
        return components, gaps, resolved
    digest = _sha256(libpython)
    has_libedit = b"EditLine wrapper" in data or b"libedit" in data
    for marker_info in STATIC_MARKERS:
        name = marker_info["name"]
        if name == "libedit" and not has_libedit:
            continue
        if name == "libuuid" and not (
            b"libuuid" in data or b"uuid_generate" in data
        ):
            continue
        if not any(marker in data for marker in marker_info["markers"]):
            continue
        version = "NOASSERTION"
        version_evidence = ""
        for marker, candidate in marker_info.get("version_markers", []):
            if marker in data:
                version = candidate
                version_evidence = f"embedded version string {marker.decode('ascii', 'replace')!r}"
                break
        if version == "NOASSERTION" and build_id == VERIFIED_PBS_BUILD:
            candidate = VERIFIED_PBS_VERSIONS.get(name)
            if candidate:
                version = candidate
                component_sha = VERIFIED_PBS_COMPONENT_SHA256.get(name)
                version_evidence = (
                    f"verified python-build-standalone build {build_id} "
                    f"(asset SHA-256 {VERIFIED_PBS_ASSET_SHA256}"
                    + (
                        f"; upstream component SHA-256 {component_sha}"
                        if component_sha
                        else ""
                    )
                    + ")"
                )
        evidence = marker_info.get("note") or (
            f"marker detected in {libpython.name}"
            + (f"; {version_evidence}" if version_evidence else "")
        )
        component = {
            "name": name,
            "version": version,
            "license": marker_info["license"],
            "purl": None,
            "kind": "static-component",
            "classification": "bundled",
            "path": str(libpython),
            "sha256": digest,
            "parent": "CPython",
            "source": evidence,
            "comment": (
                f"Statically linked into {libpython.name}; {evidence}."
            ),
        }
        components.append(component)
        if version == "NOASSERTION":
            gaps.append(
                {
                    "component": name,
                    "issue": "static-version-unverified",
                    "status": "unresolved",
                    "evidence": evidence,
                    "detail": (
                        f"{name} was detected in {libpython.name}, but its exact "
                        "statically linked version was not established from the "
                        "binary or verified build provenance."
                    ),
                }
            )
        else:
            resolved.append(
                {
                    "component": name,
                    "issue": "static-component-provenance",
                    "status": "resolved",
                    "evidence": evidence,
                    "detail": (
                        f"{name} {version} ({marker_info['license']}) statically "
                        f"linked into {libpython.name}."
                    ),
                }
            )
    # GNU Readline is only reported when libedit is absent; the standalone
    # runtime contains both documentation strings even when built with libedit.
    if not has_libedit and b"GNU readline" in data:
        components.append(
            {
                "name": "GNU Readline",
                "version": "NOASSERTION",
                "license": "GPL-3.0-or-later",
                "purl": None,
                "kind": "static-component",
                "classification": "bundled",
                "path": str(libpython),
                "sha256": digest,
                "parent": "CPython",
                "source": "GNU readline marker in libpython without libedit",
                "comment": "Statically linked GNU Readline.",
            }
        )
        gaps.append(
            {
                "component": "GNU Readline",
                "issue": "corresponding-source-review",
                "status": "unresolved",
                "evidence": "GNU readline marker in libpython without libedit",
                "detail": (
                    "GNU Readline is GPL-3.0-or-later; confirm corresponding "
                    "source and distribution obligations."
                ),
            }
        )
    if has_libedit:
        resolved.append(
            {
                "component": "libedit",
                "issue": "libedit-identification",
                "status": "resolved",
                "evidence": (
                    "EditLine wrapper / libedit strings in libpython; runtime "
                    "readline module reports libedit and _READLINE_VERSION=1026."
                ),
                "detail": (
                    "The runtime uses libedit (BSD-3-Clause), not GNU Readline; "
                    "the 'GNU readline' documentation string is not a linked "
                    "GNU Readline implementation."
                ),
            }
        )
    return components, gaps, resolved


def _ensurepip_wheels(stage: Path) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for wheel in sorted((stage / "runtime" / "lib").glob("python*/ensurepip/_bundled/*.whl")):
        if not wheel.is_file() or wheel.is_symlink():
            continue
        try:
            with zipfile.ZipFile(wheel) as archive:
                names = archive.namelist()
                metadata_name = next(
                    (n for n in names if n.endswith(".dist-info/METADATA")), None
                )
                if metadata_name is None:
                    continue
                metadata = email.parser.Parser().parsestr(
                    archive.read(metadata_name).decode("utf-8", errors="replace")
                )
                license_members = [
                    n
                    for n in names
                    if ".dist-info/" in n
                    and LICENSE_NAME_RE.match(Path(n).name)
                ]
                license_texts = {
                    Path(n).name: archive.read(n) for n in license_members
                }
        except (OSError, zipfile.BadZipFile):
            continue
        name = (metadata.get("Name") or "pip").strip()
        version = (metadata.get("Version") or "NOASSERTION").strip()
        results.append(
            {
                "name": name,
                "version": version,
                "license": _license_from_metadata(metadata),
                "purl": f"pkg:pypi/{_normalize_name(name)}@{version}",
                "kind": "ensurepip-wheel",
                "classification": "bundled",
                "path": str(wheel),
                "sha256": _sha256(wheel),
                "parent": "CPython",
                "source": "CPython ensurepip bundled wheel",
                "comment": (
                    "Bundled wheel used only for offline pip bootstrap; it is "
                    "not installed into site-packages."
                ),
                "license_texts": license_texts,
            }
        )
    return results


def _sbom_matches_library(sbom_name: str, library_key: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]+", "", sbom_name.lower())
    key = library_key.lower()
    aliases = {
        "libjpeg": ("libjpeg", "libjpegturbo"),
        "liblcms2": ("littlecms2", "lcms2"),
        "libfreetype": ("freetype",),
        "libharfbuzz": ("harfbuzz",),
        "libavif": ("libavif",),
        "libtiff": ("libtiff",),
        "libwebp": ("libwebp",),
        "libxcb": ("libxcb",),
        "libxau": ("libxau",),
        "libopenjp2": ("openjpeg",),
        "libpng16": ("libpng",),
        "libpng": ("libpng",),
        "libzstd": ("zstd", "libzstd"),
        "libbrotlicommon": ("brotlicommon", "brotli"),
        "libbrotlidec": ("brotlidec", "brotli"),
        "libsharpyuv": ("sharpyuv",),
        "liblzma": ("liblzma", "xz"),
        "openblas": ("openblas",),
    }
    for token in aliases.get(key, (key,)):
        if token in normalized:
            return True
    return False


# Pillow SBOM entries that are compiled or vendored into the wheel even though
# no standalone shared-library file exists in ``pillow.libs``.  Evidence:
# Pillow's upstream SBOM description plus symbols in the installed PIL
# extensions (for example ``have_raqm`` in ``_imagingft``).
PILLOW_STATIC_BUNDLED = {
    "fribidi-shim",
    "raqm",
}
# Header-only / build-time / disabled entries declared by Pillow's SBOM.
# libimagequant is optional and disabled in this wheel:
# PIL.features.check("libimagequant") is False and Pillow's LICENSE has no
# imagequant notice.
PILLOW_BUILD_ONLY = {
    "pybind11",
    "pythoncapi_compat",
    "libimagequant",
}
# Pillow SBOM entries that refer to host system libraries rather than files
# bundled in pillow.libs: fribidi-shim dlopen()s system libfribidi, and
# PIL/_imaging*.so dynamically links system libz.so.1.
PILLOW_SYSTEM_PROVIDED = {
    "fribidi",
    "zlib",
}


def _classify_pillow_sbom_item(item: dict[str, Any]) -> str:
    description = item.get("description", "").lower()
    name = item["name"].lower()
    if name in PILLOW_SYSTEM_PROVIDED:
        return "system-provided"
    if name in PILLOW_BUILD_ONLY or "build-time" in description:
        return "build-only"
    if name in PILLOW_STATIC_BUNDLED:
        return "bundled"
    if "vendored" in description:
        return "bundled"
    if "required" in description:
        return "bundled"
    if "optional" in description:
        # Optional at build time, but the wheel SBOM lists it because this
        # wheel was built with it; without a matching file or known static
        # linkage, keep the provenance unresolved rather than guessing.
        return "unresolved"
    return "unresolved"


def _gcc_versions(data: bytes) -> list[str]:
    """Return distinct GCC toolchain versions embedded in a binary."""
    versions: list[str] = []
    for match in re.finditer(rb"GCC: \(GNU\) ([0-9]+(?:\.[0-9]+)*)", data):
        version = match.group(1).decode("ascii", "replace")
        if version not in versions:
            versions.append(version)
    return versions


def _pillow_avif_static_codecs(
    lib: Path, component: dict[str, Any], parent: str
) -> list[dict[str, Any]]:
    """Detect static codecs compiled into Pillow's libavif shared library."""
    try:
        data = lib.read_bytes()
    except OSError:
        return []
    codecs = [
        (
            "aom",
            "BSD-2-Clause",
            (b"aom_codec_", b"AOMedia Project AV1 Encoder"),
            rb"AOMedia Project AV1 Encoder ([0-9]+(?:\.[0-9]+)*)",
        ),
        (
            "dav1d",
            "BSD-2-Clause",
            (b"dav1d_", b"dav1d-worker"),
            rb"dav1d ([0-9]+(?:\.[0-9]+)*)",
        ),
        (
            "libyuv",
            "BSD-3-Clause",
            (b"libyuv",),
            rb"libyuv ([0-9]+(?:\.[0-9]+)*)",
        ),
    ]
    results: list[dict[str, Any]] = []
    for name, license_id, markers, version_re in codecs:
        if not any(marker in data for marker in markers):
            continue
        match = re.search(version_re, data)
        version = match.group(1).decode("ascii", "replace") if match else "NOASSERTION"
        results.append(
            {
                "name": name,
                "version": version,
                "license": license_id,
                "purl": None,
                "kind": "static-component",
                "classification": "bundled",
                "path": str(lib),
                "sha256": component["sha256"],
                "parent": parent,
                "source": (
                    f"static codec markers in {lib.name}; Pillow's "
                    "dist-info/licenses/LICENSE includes the upstream notice"
                ),
                "comment": (
                    f"{name} is statically compiled into Pillow's libavif "
                    f"library {lib.name}; Pillow LICENSE includes its notice."
                ),
            }
        )
    return results


def _scan_system_libraries(
    stage: Path, runtime: Path
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    components: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    resolved: list[dict[str, Any]] = []
    bundled_names: set[str] = set()
    for path in stage.rglob("*"):
        if path.is_file() or path.is_symlink():
            bundled_names.add(path.name)
    needed_map: dict[str, set[str]] = {}
    for path in sorted(runtime.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        if path.suffix not in {".so", ".so.1", ".so.1.0"} and ".so." not in path.name and path.name != "python3.12":
            continue
        try:
            with path.open("rb") as handle:
                if handle.read(4) != b"\x7fELF":
                    continue
        except OSError:
            continue
        for needed in _elf_needed(path):
            if needed in bundled_names:
                continue
            if needed.startswith("$ORIGIN/"):
                # Relative RPATH references to a sibling bundled library.
                if Path(needed).name in bundled_names:
                    continue
            if needed.startswith("linux-vdso"):
                continue
            needed_map.setdefault(needed, set()).add(
                path.relative_to(stage).as_posix()
            )
    for needed in sorted(needed_map):
        key = _library_key(needed)
        if SYSTEM_LIBRARY_RE.match(needed):
            license_id = LIBRARY_LICENSES.get(key, "NOASSERTION")
            components.append(
                {
                    "name": needed,
                    "version": "NOASSERTION",
                    "license": license_id,
                    "purl": None,
                    "kind": "system-library",
                    "classification": "system-provided",
                    "path": None,
                    "sha256": None,
                    "parent": "QuickCuts",
                    "source": (
                        "DT_NEEDED of "
                        + ", ".join(sorted(needed_map[needed]))
                    ),
                    "comment": (
                        f"System-provided shared library {needed}; not bundled "
                        "in the QuickCuts package."
                    ),
                }
            )
            resolved.append(
                {
                    "component": needed,
                    "issue": "system-provided-dependency",
                    "status": "resolved",
                    "evidence": "DT_NEEDED of " + ", ".join(sorted(needed_map[needed])),
                    "detail": (
                        f"{needed} is provided by the host system and is not "
                        "redistributed in the QuickCuts package."
                    ),
                }
            )
        else:
            components.append(
                {
                    "name": needed,
                    "version": "NOASSERTION",
                    "license": "NOASSERTION",
                    "purl": None,
                    "kind": "system-library",
                    "classification": "unresolved",
                    "path": None,
                    "sha256": None,
                    "parent": "QuickCuts",
                    "source": (
                        "DT_NEEDED of "
                        + ", ".join(sorted(needed_map[needed]))
                    ),
                    "comment": (
                        f"Shared library {needed} is referenced but not found "
                        "inside the package; determine whether it is system-provided."
                    ),
                }
            )
            gaps.append(
                {
                    "component": needed,
                    "issue": "unresolved-native-dependency",
                    "status": "unresolved",
                    "evidence": "DT_NEEDED of " + ", ".join(sorted(needed_map[needed])),
                    "detail": (
                        f"{needed} is referenced by bundled binaries but is not "
                        "present in the package and was not recognized as a "
                        "standard system library."
                    ),
                }
            )
    return components, gaps, resolved


def scan_native(stage: Path) -> dict[str, Any]:
    """Return native components, gaps, resolved items, and license files."""
    stage = stage.resolve()
    components: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    resolved: list[dict[str, Any]] = []
    license_files: list[dict[str, Any]] = []

    for site, dist_info, metadata in _iter_distributions(stage):
        name = (metadata.get("Name") or dist_info.name.rsplit("-", 1)[0]).strip()
        version = (metadata.get("Version") or "NOASSERTION").strip()
        license_id = _license_from_metadata(metadata)
        normalized = _normalize_name(name)
        for path in _dist_license_files(site, dist_info):
            rel = path.relative_to(site).as_posix()
            license_files.append(
                {
                    "dest": f"distributions/{normalized}-{version}/{rel}",
                    "source": str(path),
                    "content": path.read_bytes(),
                }
            )

        sbom_components: list[dict[str, Any]] = []
        sboms = sorted((dist_info / "sboms").glob("*.json"))
        for sbom_path in sboms:
            if sbom_path.is_file() and not sbom_path.is_symlink():
                rel_sbom = sbom_path.relative_to(site).as_posix()
                license_files.append(
                    {
                        "dest": f"distributions/{normalized}-{version}/{rel_sbom}",
                        "source": str(sbom_path),
                        "content": sbom_path.read_bytes(),
                    }
                )
            for item in _parse_cyclonedx(sbom_path):
                if _normalize_name(item["name"]) == normalized:
                    continue
                item["parent"] = name
                item["kind"] = "nested-component"
                item["sha256"] = (
                    item["hashes"][0]["checksumValue"]
                    if item.get("hashes")
                    and item["hashes"][0].get("algorithm") in {"SHA-256", "SHA256"}
                    else None
                )
                sbom_components.append(item)

        # Native shared libraries shipped in this wheel's .libs directory.
        dist_prefix = dist_info.name[: -len(".dist-info")].rsplit("-", 1)[0]
        libs_dirs = [
            site / f"{dist_prefix}.libs",
            site / f"{dist_prefix.replace('-', '_')}.libs",
        ]
        sbom_by_name = {
            _normalize_name(item["name"]): item for item in sbom_components
        }
        matched_sbom: set[str] = set()
        for libs_dir in sorted({path for path in libs_dirs if path.is_dir()}):
            for lib in sorted(libs_dir.iterdir()):
                if not lib.is_file() or lib.is_symlink():
                    continue
                if not (".so" in lib.name or lib.suffix in {".so", ".dll", ".dylib"}):
                    continue
                component = _library_component(lib, parent=name)
                key = _library_key(lib.name)
                for sbom_key, sbom_item in sbom_by_name.items():
                    if sbom_key in matched_sbom:
                        continue
                    if _sbom_matches_library(sbom_item["name"], key):
                        matched_sbom.add(sbom_key)
                        if sbom_item.get("version") not in (None, "", "NOASSERTION"):
                            component["version"] = sbom_item["version"]
                        if sbom_item.get("purl"):
                            component["purl"] = sbom_item["purl"]
                        if sbom_item.get("license") not in (None, "", "NOASSERTION"):
                            component["license"] = sbom_item["license"]
                        component["source"] = (
                            f"bundled shared library matched to {sbom_item['source']}"
                        )
                        break
                if normalized == "pillow" and key == "libzstd":
                    component["license"] = "BSD-3-Clause"
                    component["licenseDeclared"] = "BSD-3-Clause OR GPL-2.0-only"
                    component["comment"] = (
                        "Pillow's dist-info/licenses/LICENSE elects BSD-3-Clause "
                        "(Copyright (c) Meta Platforms, Inc. and affiliates) "
                        "from Zstandard's dual BSD-3-Clause OR GPL-2.0-only "
                        "license."
                    )
                    resolved.append(
                        {
                            "component": component["name"],
                            "issue": "license-election",
                            "status": "resolved",
                            "evidence": (
                                "Pillow dist-info/licenses/LICENSE includes the "
                                "ZSTD section electing BSD-3-Clause: Copyright "
                                "(c) Meta Platforms, Inc. and affiliates."
                            ),
                            "detail": (
                                f"{component['name']} is bundled by Pillow under "
                                "the elected BSD-3-Clause option, not GPL-2.0."
                            ),
                        }
                    )
                components.append(component)
                if normalized == "pillow" and key == "libavif":
                    for codec in _pillow_avif_static_codecs(lib, component, name):
                        components.append(codec)
                        resolved.append(
                            {
                                "component": codec["name"],
                                "issue": "static-component-provenance",
                                "status": "resolved",
                                "evidence": codec["source"],
                                "detail": (
                                    f"{codec['name']} ({codec['license']}) is "
                                    f"statically compiled into {lib.name}; "
                                    "Pillow LICENSE includes its notice."
                                ),
                            }
                        )
                if component["name"] == "OpenBLAS":
                    components.append(
                        {
                            "name": "LAPACK",
                            "version": "NOASSERTION",
                            "license": "BSD-3-Clause-Open-MPI",
                            "purl": "pkg:generic/lapack",
                            "kind": "native-library",
                            "classification": "bundled",
                            "path": str(lib),
                            "sha256": component["sha256"],
                            "parent": name,
                            "source": "bundled inside OpenBLAS library",
                            "comment": (
                                "LAPACK is bundled in the OpenBLAS shared "
                                "library; see the NumPy LICENSE.txt."
                            ),
                        }
                    )
                    if normalized == "numpy":
                        try:
                            gcc_versions = _gcc_versions(lib.read_bytes())
                        except OSError:
                            gcc_versions = []
                        gfortran_version = (
                            " / ".join(gcc_versions) if gcc_versions else "NOASSERTION"
                        )
                        components.append(
                            {
                                "name": "libgfortran",
                                "version": gfortran_version,
                                "gccVersions": gcc_versions,
                                "license": "GPL-3.0-or-later WITH GCC-exception-3.1",
                                "purl": "pkg:generic/libgfortran",
                                "kind": "static-component",
                                "classification": "bundled",
                                "path": str(lib),
                                "sha256": component["sha256"],
                                "parent": name,
                                "source": (
                                    "NumPy LICENSE.txt declares GCC runtime "
                                    "libgfortran statically linked into "
                                    "numpy.libs/libscipy_openblas*.so; embedded "
                                    "GCC toolchain strings: "
                                    + (
                                        ", ".join(gcc_versions)
                                        if gcc_versions
                                        else "none detected"
                                    )
                                ),
                                "comment": (
                                    "Static GCC runtime component inside the "
                                    "OpenBLAS library; GCC Runtime Library "
                                    "Exception 3.1 text is included in NumPy's "
                                    "LICENSE.txt and licenses/GCC-Runtime.txt. "
                                    + (
                                        "Embedded GCC toolchain versions "
                                        + ", ".join(gcc_versions)
                                        + " indicate an Eligible Compilation "
                                        "Process under GCC Runtime Library "
                                        "Exception 3.1 section 1."
                                        if gcc_versions
                                        else "No GCC toolchain version string was "
                                        "detected in the binary."
                                    )
                                ),
                            }
                        )
                        if gcc_versions:
                            resolved.append(
                                {
                                    "component": "libgfortran",
                                    "issue": "gcc-runtime-exception",
                                    "status": "resolved",
                                    "evidence": (
                                        "NumPy LICENSE.txt includes the GCC Runtime "
                                        "Library Exception 3.1; embedded GCC "
                                        "toolchain strings in "
                                        "numpy.libs/libscipy_openblas*.so: "
                                        + ", ".join(gcc_versions)
                                        + "; licenses/GCC-Runtime.txt is bundled."
                                    ),
                                    "detail": (
                                        "NumPy documents libgfortran under "
                                        "GPL-3.0-or-later WITH GCC-exception-3.1. "
                                        "The embedded GCC toolchain versions "
                                        + ", ".join(gcc_versions)
                                        + " indicate an Eligible Compilation "
                                        "Process, so GCC Runtime Library Exception "
                                        "3.1 section 1 coverage is recorded as "
                                        "resolved rather than a standalone GPLv3 "
                                        "corresponding-source gap."
                                    ),
                                }
                            )
                        else:
                            gaps.append(
                                {
                                    "component": "libgfortran",
                                    "issue": "static-version-unverified",
                                    "status": "unresolved",
                                    "evidence": (
                                        "NumPy LICENSE.txt declares libgfortran "
                                        "statically linked into "
                                        "numpy.libs/libscipy_openblas*.so; no "
                                        "GCC toolchain version string was found."
                                    ),
                                    "detail": (
                                        "The GCC toolchain version statically "
                                        "linked into NumPy's OpenBLAS library is "
                                        "not established; confirm before distribution."
                                    ),
                                }
                            )
                            resolved.append(
                                {
                                    "component": "libgfortran",
                                    "issue": "gcc-runtime-exception",
                                    "status": "resolved",
                                    "evidence": (
                                        "NumPy LICENSE.txt includes the GCC Runtime "
                                        "Library Exception 3.1; "
                                        "licenses/GCC-Runtime.txt is bundled."
                                    ),
                                    "detail": (
                                        "NumPy documents libgfortran under "
                                        "GPL-3.0-or-later WITH GCC-exception-3.1 "
                                        "and includes the exception text."
                                    ),
                                }
                            )
                if component["license"] == "NOASSERTION":
                    gaps.append(
                        {
                            "component": component["name"],
                            "issue": "unknown-license",
                            "status": "unresolved",
                            "evidence": f"no license mapping for {lib.name}",
                            "detail": (
                                f"No license mapping for bundled library "
                                f"{lib.name}; add an authentic upstream notice."
                            ),
                        }
                    )

        # Process upstream SBOM components.
        for item in sbom_components:
            sbom_key = _normalize_name(item["name"])
            if sbom_key in matched_sbom:
                continue
            if normalized == "pydantic-core":
                item["kind"] = "rust-crate"
                if item.get("scope") == "excluded":
                    item["classification"] = "build-only"
                    item["comment"] = (
                        "Declared by pydantic-core's CycloneDX SBOM with "
                        "scope=excluded (build-time only; not linked into the "
                        "Linux wheel)."
                    )
                elif item["name"] in NON_LINUX_RUST_CRATES:
                    item["classification"] = "build-only"
                    item["comment"] = (
                        "Declared by pydantic-core's all-targets SBOM but "
                        "targets a non-Linux platform; not linked into the "
                        "Linux wheel."
                    )
                elif item["name"] in PROC_MACRO_RUST_CRATES:
                    item["classification"] = "build-only"
                    item["comment"] = (
                        "Compile-time proc-macro/build crate that runs inside "
                        "rustc at build time; not linked into the "
                        "pydantic-core extension."
                    )
                else:
                    item["classification"] = "bundled"
                    item["comment"] = (
                        "Rust crate statically linked into the pydantic-core "
                        "extension (scope=required, Linux target)."
                    )
                components.append(item)
                continue
            if normalized == "pillow":
                if item["name"].startswith("PIL."):
                    # Pillow codec extensions are inventoried from the actual
                    # installed .so files below.
                    continue
                classification = _classify_pillow_sbom_item(item)
                item["classification"] = classification
                item_name = item["name"].lower()
                if classification == "build-only":
                    if item_name == "libimagequant":
                        item["comment"] = (
                            "Pillow SBOM lists libimagequant as optional; "
                            "PIL.features.check('libimagequant') is False and "
                            "Pillow's LICENSE contains no imagequant notice, so "
                            "it is disabled/not linked into this wheel."
                        )
                        resolved.append(
                            {
                                "component": item["name"],
                                "issue": "optional-component-disabled",
                                "status": "resolved",
                                "evidence": (
                                    "PIL.features.check('libimagequant') is False; "
                                    "Pillow dist-info/licenses/LICENSE has no "
                                    "imagequant notice; no libimagequant file is "
                                    "present in pillow.libs."
                                ),
                                "detail": (
                                    "libimagequant (GPL-3.0-or-later) is a "
                                    "build-only/disabled optional component and is "
                                    "not bundled or linked in this wheel."
                                ),
                            }
                        )
                    else:
                        item["comment"] = (
                            "Declared by Pillow's upstream SBOM as optional or "
                            "build-time only and no matching bundled file was found; "
                            "not bundled in this package."
                        )
                elif classification == "system-provided":
                    if item_name == "fribidi":
                        item["comment"] = (
                            "Pillow's fribidi-shim dlopen()s the host system "
                            "libfribidi at runtime; FriBiDi is not bundled in "
                            "pillow.libs."
                        )
                        resolved.append(
                            {
                                "component": item["name"],
                                "issue": "system-provided-dependency",
                                "status": "resolved",
                                "evidence": (
                                    "Pillow SBOM describes fribidi-shim as "
                                    "runtime-loading and FriBiDi as loaded at "
                                    "runtime; no libfribidi file is present in "
                                    "pillow.libs."
                                ),
                                "detail": (
                                    "FriBiDi (LGPL-2.1-or-later) is provided by "
                                    "the host system and loaded via dlopen by "
                                    "Pillow's MIT-CMU fribidi-shim; it is not "
                                    "redistributed in the QuickCuts package."
                                ),
                            }
                        )
                    elif item_name == "zlib":
                        item["comment"] = (
                            "Pillow's zlib SBOM entry refers to the host system "
                            "libz.so.1 dynamically linked by PIL/_imaging*.so; "
                            "no bundled zlib file exists in pillow.libs."
                        )
                        resolved.append(
                            {
                                "component": item["name"],
                                "issue": "system-provided-dependency",
                                "status": "resolved",
                                "evidence": (
                                    "PIL/_imaging*.so DT_NEEDED includes "
                                    "libz.so.1; no zlib shared library is present "
                                    "in pillow.libs."
                                ),
                                "detail": (
                                    "Pillow's zlib SBOM entry is satisfied by the "
                                    "host system libz.so.1 and is not a bundled "
                                    "static library."
                                ),
                            }
                        )
                    else:
                        item["comment"] = (
                            "Declared by Pillow's upstream SBOM as a host "
                            "system-provided dependency; not bundled in this "
                            "package."
                        )
                elif classification == "bundled":
                    item["comment"] = (
                        "Declared by Pillow's upstream SBOM as vendored/required "
                        "and compiled into Pillow; no standalone file exists."
                    )
                else:
                    item["comment"] = (
                        "Declared by Pillow's upstream SBOM but not matched to a "
                        "bundled file; provenance unresolved."
                    )
                    gaps.append(
                        {
                            "component": item["name"],
                            "issue": "nested-sbom-provenance",
                            "status": "unresolved",
                            "evidence": item["source"],
                            "detail": (
                                f"Pillow SBOM component {item['name']} could not "
                                "be classified as bundled or build-only."
                            ),
                        }
                    )
                components.append(item)
                continue
            # Unknown SBOM component: retain as unresolved provenance.
            item["classification"] = "unresolved"
            item["comment"] = (
                "Declared by an upstream SBOM but not matched to a bundled file."
            )
            components.append(item)
            gaps.append(
                {
                    "component": item["name"],
                    "issue": "nested-sbom-provenance",
                    "status": "unresolved",
                    "evidence": item["source"],
                    "detail": (
                        f"{item['name']} is declared by {item['source']} but "
                        "could not be matched to a bundled file."
                    ),
                }
            )

        # Native Python extension modules (hashed individually).
        top_level = dist_info / "top_level.txt"
        top_names: list[str] = []
        if top_level.is_file():
            top_names = [
                line.strip()
                for line in top_level.read_text(encoding="utf-8", errors="replace").splitlines()
                if line.strip() and "/" not in line and "\\" not in line
            ]
        package_dirs = [
            site / top_name
            for top_name in top_names
            if (site / top_name).is_dir()
        ]
        if not package_dirs:
            package_dirs = [
                path
                for path in (site / name, site / name.replace("-", "_"))
                if path.is_dir()
            ]
        for package_dir in package_dirs:
            for ext in sorted(package_dir.rglob("*.so")):
                if not ext.is_file() or ext.is_symlink():
                    continue
                rel = ext.relative_to(site).as_posix()
                if normalized == "pillow" and ext.parent.name == "PIL":
                    codec = ext.name.split(".cpython")[0]
                    components.append(
                        {
                            "name": f"Pillow codec {codec}",
                            "version": version,
                            "license": license_id,
                            "purl": None,
                            "kind": "pillow-codec",
                            "classification": "bundled",
                            "path": str(ext),
                            "sha256": _sha256(ext),
                            "parent": name,
                            "source": "installed Pillow wheel extension module",
                            "comment": f"Native Pillow codec extension {rel}",
                        }
                    )
                    continue
                components.append(
                    {
                        "name": f"{name} extension {ext.name}",
                        "version": version,
                        "license": license_id,
                        "purl": None,
                        "kind": "python-extension",
                        "classification": "bundled",
                        "path": str(ext),
                        "sha256": _sha256(ext),
                        "parent": name,
                        "source": "installed wheel extension module",
                        "comment": f"Native extension {rel}",
                    }
                )

    # Bundled ensurepip wheel(s).
    for wheel_component in _ensurepip_wheels(stage):
        texts = wheel_component.pop("license_texts", {})
        components.append(wheel_component)
        for filename, content in sorted(texts.items()):
            license_files.append(
                {
                    "dest": (
                        f"distributions/{_normalize_name(wheel_component['name'])}-"
                        f"{wheel_component['version']}-ensurepip/{filename}"
                    ),
                    "source": wheel_component["path"],
                    "content": content,
                }
            )

    # Standalone CPython runtime and its native libraries.
    runtime = stage / "runtime"
    python_version = "NOASSERTION"
    for license_path in sorted((runtime / "lib").glob("python*/LICENSE.txt")):
        if license_path.is_file() and not license_path.is_symlink():
            match = re.search(r"python(\d+\.\d+)", license_path.parent.name)
            if match:
                python_version = match.group(1)
            license_files.append(
                {
                    "dest": f"distributions/cpython-{python_version}/LICENSE.txt",
                    "source": str(license_path),
                    "content": license_path.read_bytes(),
                }
            )
            break
    libpython = runtime / "lib" / "libpython3.12.so.1.0"
    if not libpython.is_file():
        candidates = sorted((runtime / "lib").glob("libpython3*.so*"))
        libpython = candidates[0] if candidates else libpython
    build_file = runtime / "BUILD"
    build_id = "NOASSERTION"
    if build_file.is_file() and not build_file.is_symlink():
        build_id = build_file.read_text(encoding="utf-8", errors="replace").strip() or "NOASSERTION"
    interpreter = runtime / "bin" / "python3.12"
    interpreter_sha256 = (
        _sha256(interpreter)
        if interpreter.is_file() and not interpreter.is_symlink()
        else None
    )
    libpython_sha256 = (
        _sha256(libpython)
        if libpython.is_file() and not libpython.is_symlink()
        else None
    )
    components.append(
        {
            "name": "CPython",
            "version": python_version,
            "license": "PSF-2.0",
            "purl": (
                f"pkg:generic/cpython@{python_version}"
                if python_version != "NOASSERTION"
                else None
            ),
            "kind": "runtime",
            "classification": "bundled",
            "path": str(runtime),
            "sha256": interpreter_sha256,
            "build_id": build_id,
            "interpreter_sha256": interpreter_sha256,
            "libpython_sha256": libpython_sha256,
            "parent": "QuickCuts",
            "source": (
                "pinned python-build-standalone CPython 3.12.14 "
                f"(runtime BUILD={build_id})"
            ),
            "comment": (
                f"Bundled interpreter runtime; runtime BUILD={build_id}; "
                f"bin/python3.12 SHA256={interpreter_sha256}; "
                f"libpython SHA256={libpython_sha256}; see licenses/Python.txt "
                "and licenses/PBS-*.txt."
            ),
        }
    )
    if build_id == VERIFIED_PBS_BUILD:
        resolved.append(
            {
                "component": "CPython",
                "issue": "runtime-provenance",
                "status": "resolved",
                "evidence": (
                    "runtime BUILD=20260901 matches pinned python-build-standalone "
                    "asset cpython-3.12.14+20260901-x86_64-unknown-linux-gnu-"
                    "install_only_stripped.tar.gz SHA-256 "
                    f"{VERIFIED_PBS_ASSET_SHA256}"
                ),
                "detail": (
                    "The standalone runtime is pinned and SHA-256 verified by "
                    "scripts/package-quickcuts.sh; runtime modifications are "
                    "documented in licenses/NATIVE_COMPONENTS.md."
                ),
            }
        )
    else:
        gaps.append(
            {
                "component": "CPython",
                "issue": "runtime-provenance",
                "status": "unresolved",
                "evidence": f"runtime BUILD={build_id}",
                "detail": (
                    "The standalone CPython runtime build does not match the "
                    "pinned verified python-build-standalone release 20260901; "
                    "record and verify its upstream asset before distribution."
                ),
            }
        )

    if libpython.is_file():
        static_components, static_gaps, static_resolved = _detect_static_components(
            libpython, build_id
        )
        components.extend(static_components)
        gaps.extend(static_gaps)
        resolved.extend(static_resolved)

    # Native modules in lib-dynload (for example _crypt) and any remaining
    # shared libraries in runtime/lib.
    classified = {
        Path(component["path"]).resolve()
        for component in components
        if component.get("path")
    }
    for dynload in sorted((runtime / "lib").glob("python*/lib-dynload")):
        if not dynload.is_dir():
            continue
        for module in sorted(dynload.glob("*.so")):
            if not module.is_file() or module.is_symlink():
                continue
            components.append(
                {
                    "name": f"CPython extension {module.name}",
                    "version": python_version,
                    "license": "PSF-2.0",
                    "purl": None,
                    "kind": "cpython-extension",
                    "classification": "bundled",
                    "path": str(module),
                    "sha256": _sha256(module),
                    "parent": "CPython",
                    "source": "standalone CPython lib-dynload extension module",
                    "comment": (
                        f"Bundled CPython native extension {module.name}; "
                        "DT_NEEDED dependencies are inventoried separately."
                    ),
                }
            )
            classified.add(module.resolve())
    for lib in sorted((runtime / "lib").glob("*.so*")):
        if not lib.is_file() or lib.is_symlink() or lib.resolve() in classified:
            continue
        key = _library_key(lib.name)
        if key.startswith("libpython"):
            continue
        components.append(_library_component(lib, parent="CPython"))
        gaps.append(
            {
                "component": lib.name,
                "issue": "unclassified-native-library",
                "status": "unresolved",
                "evidence": f"bundled runtime library {lib.name}",
                "detail": (
                    f"Bundled runtime library {lib.name} was not matched to a "
                    "known component; review its upstream license."
                ),
            }
        )

    system_components, system_gaps, system_resolved = _scan_system_libraries(
        stage, runtime
    )
    components.extend(system_components)
    gaps.extend(system_gaps)
    resolved.extend(system_resolved)

    # Corresponding-source and copyleft obligations are manual release gaps,
    # not cleared by this inventory.  Only bundled GPL/LGPL/GCC-exception
    # components are flagged; system-provided libraries are not redistributed.
    for component in components:
        if component.get("classification") != "bundled":
            continue
        license_id = str(component.get("license") or "")
        if component.get("gccVersions") and "GCC-exception" in license_id:
            # GCC Runtime Library Exception 3.1 section 1 coverage is recorded
            # as resolved above when the embedded GCC toolchain versions are
            # present; do not also emit a standalone GPLv3 source-review gap.
            continue
        if any(token in license_id for token in ("GPL", "LGPL", "GCC-exception")):
            gaps.append(
                {
                    "component": component["name"],
                    "issue": "corresponding-source-review",
                    "status": "unresolved",
                    "evidence": f"bundled component license {license_id}",
                    "detail": (
                        f"{component['name']} is under {license_id}. Confirm "
                        "corresponding source availability and notice/relink "
                        "obligations before distributing the binary bundle; "
                        "this inventory does not clear them."
                    ),
                }
            )

    # Deduplicate components by name/version/path/classification while
    # preserving order.
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for component in components:
        key = (
            component.get("name", ""),
            component.get("version", ""),
            component.get("path", "") or "",
            component.get("classification", ""),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(component)

    deduped_gaps: list[dict[str, Any]] = []
    seen_gaps: set[tuple[str, str]] = set()
    for gap in gaps:
        key = (str(gap.get("component", "")), str(gap.get("issue", "")))
        if key in seen_gaps:
            continue
        seen_gaps.add(key)
        deduped_gaps.append(gap)

    deduped_resolved: list[dict[str, Any]] = []
    seen_resolved: set[tuple[str, str]] = set()
    for item in resolved:
        key = (str(item.get("component", "")), str(item.get("issue", "")))
        if key in seen_resolved:
            continue
        seen_resolved.add(key)
        deduped_resolved.append(item)

    return {
        "components": deduped,
        "gaps": deduped_gaps,
        "resolved": deduped_resolved,
        "license_files": license_files,
    }


def _sanitize_string(value: str, stage: Path) -> str:
    stage_text = str(stage)
    if stage_text and stage_text in value:
        value = value.replace(stage_text + "/", "").replace(stage_text, ".")
    return value


def public_report(stage: Path, report: dict[str, Any]) -> dict[str, Any]:
    """Return a JSON-safe report with all stage paths made relative."""
    stage = stage.resolve()
    components: list[dict[str, Any]] = []
    for component in report.get("components", []):
        item = dict(component)
        raw_path = item.get("path")
        if raw_path:
            try:
                item["path"] = Path(raw_path).resolve().relative_to(stage).as_posix()
            except (OSError, ValueError):
                item["path"] = Path(raw_path).name
        for key, value in list(item.items()):
            if isinstance(value, str):
                item[key] = _sanitize_string(value, stage)
        components.append(item)
    gaps: list[dict[str, Any]] = []
    for gap in report.get("gaps", []):
        item = {
            key: _sanitize_string(value, stage) if isinstance(value, str) else value
            for key, value in gap.items()
        }
        gaps.append(item)
    resolved: list[dict[str, Any]] = []
    for entry in report.get("resolved", []):
        item = {
            key: _sanitize_string(value, stage) if isinstance(value, str) else value
            for key, value in entry.items()
        }
        resolved.append(item)
    categories: dict[str, list[str]] = {
        "bundled": [],
        "system-provided": [],
        "build-only": [],
        "separately-downloaded": list(SEPARATELY_DOWNLOADED),
        "unresolved": [],
    }
    for component in components:
        classification = str(component.get("classification") or "unresolved")
        categories.setdefault(classification, []).append(
            str(component.get("name") or "NOASSERTION")
        )
    for key in categories:
        categories[key] = sorted(set(categories[key]))
    return {
        "components": components,
        "gaps": gaps,
        "resolved": resolved,
        "categories": categories,
        "license_file_count": len(report.get("license_files", [])),
    }


TEXT_SUFFIXES = {
    ".json",
    ".md",
    ".txt",
    ".html",
    ".py",
    ".sh",
    ".cfg",
    ".ini",
    ".toml",
    ".pth",
    ".egg-link",
    ".csv",
    ".tsv",
    ".yml",
    ".yaml",
    ".xml",
    ".js",
    ".css",
    ".map",
}
TEXT_NAMES = {
    "RECORD",
    "METADATA",
    "PKG-INFO",
    "BUILD",
    "LICENSE",
    "NOTICE",
    "COPYING",
    "AUTHORS",
}


def find_stage_path_leaks(stage: Path) -> list[dict[str, str]]:
    """Find build-stage absolute paths leaked into packaged metadata/scripts."""
    stage = stage.resolve()
    stage_text = str(stage)
    needle = stage_text.encode("utf-8")
    leaks: list[dict[str, str]] = []
    if not stage.is_dir():
        return leaks
    for path in sorted(stage.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        rel = path.relative_to(stage).as_posix()
        if "__pycache__" in path.parts:
            continue
        in_bin = rel.startswith("runtime/bin/")
        if not (
            in_bin
            or path.suffix.lower() in TEXT_SUFFIXES
            or path.name in TEXT_NAMES
        ):
            continue
        try:
            if path.stat().st_size > 10 * 1024 * 1024:
                continue
            data = path.read_bytes()
        except OSError:
            continue
        if needle in data:
            leaks.append(
                {
                    "path": rel,
                    "issue": "absolute-stage-path",
                    "detail": "Packaged file contains the absolute build stage path.",
                }
            )
            continue
        if in_bin and data.startswith(b"#!") and b"python" in data.splitlines()[0].lower():
            first = data.splitlines()[0]
            if first.startswith(b"#!") and not first.startswith(b"#!/bin/sh"):
                leaks.append(
                    {
                        "path": rel,
                        "issue": "absolute-shebang",
                        "detail": (
                            "Runtime launcher has an absolute interpreter shebang "
                            "instead of a self-relative trampoline."
                        ),
                    }
                )
    return leaks


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", required=True, type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--check-leaks", action="store_true")
    args = parser.parse_args(argv)
    if args.check_leaks:
        leaks = find_stage_path_leaks(args.stage)
        if leaks:
            print(json.dumps({"leaks": leaks}, indent=2, sort_keys=True))
            return 1
        print("No absolute stage path leaks detected")
        return 0
    report = scan_native(args.stage)
    serializable = public_report(args.stage, report)
    text = json.dumps(serializable, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
