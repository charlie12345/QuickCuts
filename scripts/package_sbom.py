#!/usr/bin/env python3
"""Generate an SPDX 2.3 JSON SBOM for the actual installed QuickCuts package.

Python packages are read from the bundled runtime's installed dist-info
metadata.  Frontend runtime packages are resolved from package-lock.json.
Optional engines and models are disclosed separately and are not listed as
bundled packages.
"""

from __future__ import annotations

import argparse
import email.parser
import hashlib
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

OPTIONAL_ENGINES_COMMENT = (
    "Scope: this SBOM is a package-level inventory of the installed Python "
    "distributions, npm runtime packages, bundled fonts, the minimized "
    "pinned CPython 3.12 standalone runtime, and native components discovered "
    "from the staged runtime and wheels (nested native components including CPython lib-dynload "
    "modules, statically linked runtime libraries such as OpenSSL, SQLite, "
    "zlib, expat, ncurses, mpdecimal, libffi, libedit, bzip2, liblzma and "
    "libuuid, Pillow codecs and bundled libraries, NumPy/OpenBLAS/LAPACK, "
    "pydantic-core Rust crates, and the ensurepip wheel). Components are "
    "classified as bundled, system-provided, build-only, separately-downloaded, "
    "or unresolved; machine-readable licensing gaps and resolved evidence are "
    "recorded in annotations and dist/licenses/gaps.json. This SBOM is "
    "informational and is not legal clearance. Optional engines and models are "
    "NOT bundled in this package: FFmpeg/FFprobe (third-party FFmpeg-Builds "
    "archive including libavcodec/format/filter/device/util, libswscale, "
    "libswresample, libpostproc, x264, x265), faster-whisper, CTranslate2, "
    "PyAV, onnxruntime, Silero VAD, Whisper model weights, OpenCV/cv2 (Haar "
    "cascades), YuNet ONNX model, torch, and the ROCm PyTorch/OpenAI Whisper "
    "runtime. See licenses/OPTIONAL_ENGINES.md."
)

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


def _spdx_id(name: str, version: str = "") -> str:
    safe = re.sub(r"[^A-Za-z0-9.-]+", "-", name).strip("-")
    if version:
        safe = f"{safe}-{re.sub(r'[^A-Za-z0-9.-]+', '-', version).strip('-')}"
    return f"SPDXRef-Package-{safe}"


def _normalize_pypi_name(name: str) -> str:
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
    classifiers = metadata.get_all("Classifier") or []
    mapped: list[str] = []
    for classifier in classifiers:
        license_id = CLASSIFIER_LICENSES.get(classifier.strip())
        if license_id and license_id not in mapped:
            mapped.append(license_id)
    if len(mapped) == 1:
        return mapped[0]
    if mapped:
        return " OR ".join(mapped)
    return "NOASSERTION"


def _read_python_packages(site_packages: Path) -> list[dict]:
    packages: list[dict] = []
    if not site_packages.is_dir():
        return packages
    parser = email.parser.Parser()
    for dist_info in sorted(site_packages.glob("*.dist-info")):
        metadata_path = dist_info / "METADATA"
        if not metadata_path.is_file():
            continue
        metadata = parser.parsestr(
            metadata_path.read_text(encoding="utf-8", errors="replace")
        )
        name = (metadata.get("Name") or dist_info.name.rsplit("-", 1)[0]).strip()
        version = (metadata.get("Version") or "").strip()
        normalized = _normalize_pypi_name(name)
        if normalized == "quickcuts-backend":
            license_id = "AGPL-3.0-only"
        else:
            license_id = _license_from_metadata(metadata)
        packages.append(
            {
                "name": name,
                "version": version,
                "license": license_id,
                "purl": f"pkg:pypi/{normalized}@{version}" if version else None,
                "kind": "python",
            }
        )
    return packages


def _runtime_python_version(stage: Path) -> str:
    runtime = stage / "runtime"
    candidates = [
        runtime / "bin" / "python3.12",
        runtime / "bin" / "python3",
        runtime / "bin" / "python",
    ]
    for candidate in candidates:
        if not candidate.is_file() or not os.access(candidate, os.X_OK):
            continue
        try:
            proc = subprocess.run(
                [
                    str(candidate),
                    "-I",
                    "-c",
                    "import platform; print(platform.python_version())",
                ],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            )
        except (OSError, subprocess.SubprocessError):
            continue
        version = proc.stdout.strip()
        if proc.returncode == 0 and re.fullmatch(r"\d+\.\d+\.\d+", version):
            return version
    lib_dir = runtime / "lib"
    if lib_dir.is_dir():
        for path in sorted(lib_dir.glob("python*")):
            match = re.fullmatch(r"python(\d+\.\d+)", path.name)
            if match and path.is_dir():
                return match.group(1)
    return "NOASSERTION"


def _read_frontend_packages(project: Path) -> list[dict]:
    package_json = project / "package.json"
    lock_json = project / "package-lock.json"
    if not package_json.is_file() or not lock_json.is_file():
        return []
    root = json.loads(package_json.read_text(encoding="utf-8"))
    lock = json.loads(lock_json.read_text(encoding="utf-8"))
    lock_packages = lock.get("packages", {})
    queue = list((root.get("dependencies") or {}).keys())
    seen: set[str] = set()
    result: list[dict] = []
    while queue:
        name = queue.pop(0)
        if name in seen:
            continue
        seen.add(name)
        entry = lock_packages.get(f"node_modules/{name}")
        if not entry:
            continue
        version = entry.get("version", "")
        license_id = entry.get("license") or "NOASSERTION"
        result.append(
            {
                "name": name,
                "version": version,
                "license": license_id,
                "purl": f"pkg:npm/{quote(name, safe='/')}@{version}" if version else None,
                "kind": "npm",
            }
        )
        for dep in (entry.get("dependencies") or {}).keys():
            if dep not in seen:
                queue.append(dep)
    return sorted(result, key=lambda item: item["name"].lower())


def _load_native_module():
    import importlib.util

    path = Path(__file__).with_name("package_native.py")
    spec = importlib.util.spec_from_file_location("quickcuts_package_native", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _spdx_package(
    name: str,
    version: str,
    license_id: str,
    *,
    purl: str | None = None,
    spdx_id: str | None = None,
    purpose: str | None = None,
    sha256: str | None = None,
    source_info: str | None = None,
    comment: str | None = None,
) -> dict:
    package = {
        "SPDXID": spdx_id or _spdx_id(name, version),
        "name": name,
        "versionInfo": version or "NOASSERTION",
        "downloadLocation": "NOASSERTION",
        "filesAnalyzed": False,
        "licenseConcluded": license_id or "NOASSERTION",
        "licenseDeclared": license_id or "NOASSERTION",
        "copyrightText": "NOASSERTION",
        "supplier": "NOASSERTION",
    }
    if purl:
        package["externalRefs"] = [
            {
                "referenceCategory": "PACKAGE-MANAGER",
                "referenceType": "purl",
                "referenceLocator": purl,
            }
        ]
    if purpose:
        package["primaryPackagePurpose"] = purpose
    if sha256 and re.fullmatch(r"[0-9a-fA-F]{64}", sha256):
        package["checksums"] = [
            {"algorithm": "SHA256", "checksumValue": sha256.lower()}
        ]
    if source_info:
        package["sourceInfo"] = source_info
    if comment:
        package["comment"] = comment
    return package


def generate_sbom(
    stage: Path,
    project: Path,
    *,
    created: str | None = None,
) -> dict:
    stage = stage.resolve()
    project = project.resolve()
    root_package = json.loads((project / "package.json").read_text(encoding="utf-8"))
    app_version = root_package.get("version", "0.0.0")

    site_packages_dirs = sorted(
        (stage / "runtime" / "lib").glob("python*/site-packages")
    )
    python_packages: list[dict] = []
    for site_packages in site_packages_dirs:
        python_packages.extend(_read_python_packages(site_packages))
    frontend_packages = _read_frontend_packages(project)

    packages: list[dict] = []
    app_id = "SPDXRef-Package-quickcuts"
    packages.append(
        _spdx_package(
            "QuickCuts",
            app_version,
            "AGPL-3.0-only",
            spdx_id=app_id,
            purpose="APPLICATION",
        )
    )
    relationships: list[dict] = [
        {
            "spdxElementId": "SPDXRef-DOCUMENT",
            "relationshipType": "DESCRIBES",
            "relatedSpdxElement": app_id,
        }
    ]

    for item in python_packages + frontend_packages:
        package = _spdx_package(
            item["name"],
            item["version"],
            item["license"],
            purl=item.get("purl"),
        )
        packages.append(package)
        relationships.append(
            {
                "spdxElementId": app_id,
                "relationshipType": "DEPENDS_ON",
                "relatedSpdxElement": package["SPDXID"],
            }
        )

    # Bundled CPython runtime and font assets.
    for name, version, license_id in (
        ("CPython", _runtime_python_version(stage), "PSF-2.0"),
        ("Inter", "5.3.2", "OFL-1.1"),
        ("DejaVu Sans Mono", "bundled", "Bitstream-Vera"),
    ):
        package = _spdx_package(name, version, license_id)
        packages.append(package)
        relationships.append(
            {
                "spdxElementId": app_id,
                "relationshipType": "CONTAINS",
                "relatedSpdxElement": package["SPDXID"],
            }
        )

    # Nested native components, bundled runtime libraries, ensurepip wheel,
    # and machine-readable licensing gaps.
    native_module = _load_native_module()
    native = native_module.public_report(stage, native_module.scan_native(stage))
    by_name: dict[str, dict] = {}
    for package in packages:
        by_name.setdefault(_normalize_pypi_name(package["name"]), package)
    used_ids = {package["SPDXID"] for package in packages}
    for component in native["components"]:
        name = str(component.get("name") or "NOASSERTION")
        version = str(component.get("version") or "NOASSERTION")
        license_id = str(component.get("license") or "NOASSERTION")
        normalized = _normalize_pypi_name(name)
        if normalized == "cpython" and "cpython" in by_name:
            existing = by_name["cpython"]
            if component.get("purl"):
                purl = component["purl"]
                if (
                    purl.startswith("pkg:generic/cpython@")
                    and existing.get("versionInfo") not in (None, "", "NOASSERTION")
                ):
                    purl = f"pkg:generic/cpython@{existing['versionInfo']}"
                existing.setdefault(
                    "externalRefs",
                    [
                        {
                            "referenceCategory": "PACKAGE-MANAGER",
                            "referenceType": "purl",
                            "referenceLocator": purl,
                        }
                    ],
                )
            if component.get("source"):
                existing.setdefault("sourceInfo", component["source"])
            if component.get("comment"):
                existing.setdefault("comment", component["comment"])
            continue
        base_id = _spdx_id(name, version)
        spdx_id = base_id
        counter = 2
        while spdx_id in used_ids:
            spdx_id = f"{base_id}-{counter}"
            counter += 1
        used_ids.add(spdx_id)
        package = _spdx_package(
            name,
            version,
            license_id,
            purl=component.get("purl"),
            spdx_id=spdx_id,
            purpose="LIBRARY",
            sha256=component.get("sha256"),
            source_info=component.get("source"),
            comment=component.get("comment"),
        )
        packages.append(package)
        parent_name = _normalize_pypi_name(str(component.get("parent") or "quickcuts"))
        parent = by_name.get(parent_name)
        parent_id = parent["SPDXID"] if parent else app_id
        relationships.append(
            {
                "spdxElementId": parent_id,
                "relationshipType": "CONTAINS",
                "relatedSpdxElement": spdx_id,
            }
        )
        by_name.setdefault(normalized, package)

    # Deduplicate package SPDXIDs defensively.
    deduped: dict[str, dict] = {}
    for package in packages:
        deduped.setdefault(package["SPDXID"], package)
    packages = list(deduped.values())

    if created is None:
        epoch = os.environ.get("SOURCE_DATE_EPOCH")
        if epoch:
            created = datetime.fromtimestamp(int(epoch), tz=timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
        else:
            created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    digest = hashlib.sha256(
        "\n".join(
            f"{pkg['SPDXID']}:{pkg['versionInfo']}:{pkg['licenseDeclared']}"
            for pkg in sorted(packages, key=lambda item: item["SPDXID"])
        ).encode("utf-8")
    ).hexdigest()[:16]

    return {
        "spdxVersion": "SPDX-2.3",
        "dataLicense": "CC0-1.0",
        "SPDXID": "SPDXRef-DOCUMENT",
        "name": f"QuickCuts-{app_version}",
        "documentNamespace": (
            f"https://quickcuts.invalid/spdx/QuickCuts-{app_version}-{digest}"
        ),
        "creationInfo": {
            "created": created,
            "creators": ["Tool: quickcuts-package-sbom-0.1.0"],
        },
        "documentDescribes": [app_id],
        "packages": packages,
        "relationships": relationships,
        "annotations": [
            {
                "annotationDate": created,
                "annotationType": "OTHER",
                "annotator": "Tool: quickcuts-package-sbom-0.1.0",
                "comment": OPTIONAL_ENGINES_COMMENT,
            },
            {
                "annotationDate": created,
                "annotationType": "OTHER",
                "annotator": "Tool: quickcuts-package-sbom-0.1.0",
                "comment": json.dumps(
                    {
                        "nativeLicensingGaps": native["gaps"],
                        "resolvedEvidence": native.get("resolved", []),
                        "componentCategories": native.get("categories", {}),
                    },
                    sort_keys=True,
                ),
            },
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", required=True, type=Path)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--created", default=None)
    args = parser.parse_args(argv)
    sbom = generate_sbom(args.stage, args.project, created=args.created)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(sbom, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(f"Wrote SPDX SBOM {args.output} with {len(sbom['packages'])} packages")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
