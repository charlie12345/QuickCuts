from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import subprocess
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"


def load_tool(name: str):
    path = SCRIPTS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"quickcuts_{name}", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write(path: Path, content: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")


def _make_native_stage(tmp_path: Path) -> Path:
    stage = tmp_path / "stage"
    runtime = stage / "runtime"
    _write(
        runtime / "lib" / "python3.12" / "LICENSE.txt",
        "PYTHON SOFTWARE FOUNDATION LICENSE VERSION 2\n",
    )
    _write(runtime / "BUILD", "20260901")
    _write(runtime / "bin" / "python3.12", b"interpreter")
    _write(
        runtime / "lib" / "libpython3.12.so.1.0",
        b"OpenSSL 3.5.8\0deflate 1.3.2\0expat_2.8.4\0sqlite_version\03.53.1\0"
        b"mpdecimal.c\04.0.0\0ncurses 6.5.20240427\0EditLine wrapper\0"
        b"ffi_prep_cif\0Call to liblzma failed\0uuid_generate\0libbzip2\0",
    )
    _write(
        runtime / "lib" / "python3.12" / "lib-dynload" / "_crypt.cpython-312-x86_64-linux-gnu.so",
        b"crypt extension",
    )

    wheel = runtime / "lib" / "python3.12" / "ensurepip" / "_bundled" / "pip-25.0.1-py3-none-any.whl"
    wheel.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr(
            "pip-25.0.1.dist-info/METADATA",
            "Metadata-Version: 2.1\nName: pip\nVersion: 25.0.1\nLicense-Expression: MIT\n",
        )
        archive.writestr(
            "pip-25.0.1.dist-info/LICENSE.txt",
            "pip 25.0.1 license text\n",
        )

    site = runtime / "lib" / "python3.12" / "site-packages"
    numpy = site / "numpy-2.5.5.dist-info"
    _write(
        numpy / "METADATA",
        "Metadata-Version: 2.1\nName: numpy\nVersion: 2.5.5\n"
        "Classifier: License :: OSI Approved :: BSD License\n",
    )
    _write(
        numpy / "licenses" / "LICENSE.txt",
        "NumPy license\nOpenBLAS\nLAPACK\nGCC runtime libgfortran\n",
    )
    _write(
        site / "numpy.libs" / "libscipy_openblas64_-4b78795a.so",
        b"openblas\0GCC: (GNU) 14.2.1 20250110 (Red Hat 14.2.1-11)\0"
        b"GCC: (GNU) 8.5.0 20210514 (Red Hat 8.5.0-28)\0",
    )

    pillow = site / "pillow-13.0.0.dist-info"
    _write(
        pillow / "METADATA",
        "Metadata-Version: 2.1\nName: pillow\nVersion: 13.0.0\nLicense-Expression: MIT-CMU\n",
    )
    _write(pillow / "licenses" / "LICENSE", "Pillow license\n")
    _write(
        pillow / "sboms" / "pillow-13.0.0.cdx.json",
        json.dumps(
            {
                "bomFormat": "CycloneDX",
                "specVersion": "1.7",
                "components": [
                    {
                        "name": "libimagequant",
                        "version": "4.4.1",
                        "description": "Improved colour quantization (optional).",
                        "licenses": [{"license": {"id": "GPL-3.0-or-later"}}],
                    },
                    {
                        "name": "FriBiDi",
                        "version": "1.0.17",
                        "description": "Unicode bidirectional algorithm (optional, loaded at runtime).",
                        "licenses": [{"license": {"id": "LGPL-2.1-or-later"}}],
                    },
                    {
                        "name": "zlib",
                        "version": "2.3.3",
                        "description": "Compression library (required).",
                        "licenses": [{"license": {"id": "Zlib"}}],
                    },
                    {
                        "name": "libzstd",
                        "version": "1.5.7",
                        "description": "Zstandard compression (vendored).",
                        "licenses": [{"license": {"id": "BSD-3-Clause OR GPL-2.0-only"}}],
                    },
                    {
                        "name": "libavif",
                        "version": "1.4.2",
                        "description": "AVIF image codec (vendored).",
                        "licenses": [{"license": {"id": "BSD-2-Clause"}}],
                    },
                    {
                        "name": "pybind11",
                        "version": "3.0.0",
                        "description": "Parallel C compilation library (build-time dependency).",
                        "licenses": [{"license": {"id": "BSD-3-Clause"}}],
                    },
                ],
            }
        ),
    )
    _write(site / "PIL" / "_imaging.cpython-312-x86_64-linux-gnu.so", b"imaging")
    _write(site / "pillow.libs" / "libpng16-1d1ba958.so.16.58.0", b"png")
    _write(site / "pillow.libs" / "libzstd-40ad5e7e.so.1.5.7", b"zstd")
    _write(
        site / "pillow.libs" / "libavif-c6062d5f.so.16.4.2",
        b"avif\0aom_codec_\0AOMedia Project AV1 Encoder 3.14.1\0"
        b"dav1d_\0dav1d-worker\0libyuv\0",
    )
    _write(site / "pillow.libs" / "libmystery-abcdef12.so.1.0.0", b"mystery")

    pydantic = site / "pydantic_core-2.50.5.dist-info"
    _write(
        pydantic / "METADATA",
        "Metadata-Version: 2.1\nName: pydantic-core\nVersion: 2.50.5\nLicense-Expression: MIT\n",
    )
    _write(
        pydantic / "sboms" / "pydantic-core.cyclonedx.json",
        json.dumps(
            {
                "bomFormat": "CycloneDX",
                "specVersion": "1.5",
                "components": [
                    {
                        "name": "ahash",
                        "version": "0.8.12",
                        "scope": "required",
                        "licenses": [{"expression": "MIT OR Apache-2.0"}],
                    },
                    {
                        "name": "icu_collections",
                        "version": "1.5.0",
                        "scope": "required",
                        "licenses": [{"expression": "Unicode-3.0"}],
                    },
                    {
                        "name": "js-sys",
                        "version": "0.3.77",
                        "scope": "required",
                        "licenses": [{"expression": "MIT OR Apache-2.0"}],
                    },
                    {
                        "name": "proc-macro2",
                        "version": "1.0.95",
                        "scope": "required",
                        "licenses": [{"expression": "MIT OR Apache-2.0"}],
                    },
                    {
                        "name": "autocfg",
                        "version": "1.3.0",
                        "scope": "excluded",
                        "licenses": [{"expression": "Apache-2.0 OR MIT"}],
                    },
                ],
            }
        ),
    )
    _write(site / "pydantic_core" / "_pydantic_core.cpython-312-x86_64-linux-gnu.so", b"rust")

    unknown = site / "unknownpkg-1.0.dist-info"
    _write(
        unknown / "METADATA",
        "Metadata-Version: 2.1\nName: unknownpkg\nVersion: 1.0\n",
    )
    _write(site / "unknownpkg" / "native.so", b"native")
    return stage


def test_native_scan_inventories_real_components_and_gaps(tmp_path):
    tool = load_tool("package_native")
    stage = _make_native_stage(tmp_path)
    report = tool.scan_native(stage)
    by_name = {item["name"]: item for item in report["components"]}

    assert by_name["CPython"]["license"] == "PSF-2.0"
    assert by_name["CPython"]["build_id"] == "20260901"
    assert len(by_name["CPython"]["interpreter_sha256"]) == 64
    assert len(by_name["CPython"]["libpython_sha256"]) == 64
    assert by_name["OpenBLAS"]["license"] == "BSD-3-Clause"
    assert by_name["LAPACK"]["license"] == "BSD-3-Clause-Open-MPI"
    assert by_name["libgfortran"]["license"] == "GPL-3.0-or-later WITH GCC-exception-3.1"
    assert by_name["pip"]["version"] == "25.0.1"
    assert by_name["pip"]["purl"] == "pkg:pypi/pip@25.0.1"
    assert by_name["pip"]["sha256"]
    assert by_name["libimagequant"]["license"] == "GPL-3.0-or-later"
    assert by_name["libimagequant"]["classification"] == "build-only"
    assert by_name["FriBiDi"]["classification"] == "system-provided"
    zlib_entries = [c for c in report["components"] if c["name"] == "zlib"]
    pillow_zlib = [c for c in zlib_entries if c.get("version") == "2.3.3"]
    assert pillow_zlib and pillow_zlib[0]["classification"] == "system-provided"
    assert any(c.get("version") == "1.3.2" and c["classification"] == "bundled" for c in zlib_entries)
    assert by_name["libzstd-40ad5e7e"]["license"] == "BSD-3-Clause"
    assert by_name["libavif-c6062d5f"]["license"] == "BSD-2-Clause"
    assert by_name["aom"]["classification"] == "bundled"
    assert by_name["aom"]["kind"] == "static-component"
    assert by_name["aom"]["license"] == "BSD-2-Clause"
    assert by_name["aom"]["sha256"] == by_name["libavif-c6062d5f"]["sha256"]
    assert by_name["dav1d"]["license"] == "BSD-2-Clause"
    assert by_name["libyuv"]["license"] == "BSD-3-Clause"
    assert by_name["libgfortran"]["version"] == "14.2.1 / 8.5.0"
    assert by_name["pybind11"]["classification"] == "build-only"
    assert by_name["libpng16-1d1ba958"]["license"] == "libpng-2.0"
    assert by_name["unknownpkg extension native.so"]["license"] == "NOASSERTION"
    assert by_name["ahash"]["classification"] == "bundled"
    assert by_name["icu_collections"]["license"] == "Unicode-3.0"
    assert by_name["js-sys"]["classification"] == "build-only"
    assert by_name["proc-macro2"]["classification"] == "build-only"
    assert by_name["autocfg"]["classification"] == "build-only"
    assert by_name["OpenSSL"]["version"] == "3.5.8"
    assert by_name["SQLite"]["version"] == "3.53.1"
    assert by_name["libedit"]["license"] == "BSD-3-Clause"
    assert "GNU Readline" not in by_name
    assert "Tcl" not in by_name and "Tk" not in by_name
    assert "CPython extension _crypt.cpython-312-x86_64-linux-gnu.so" in by_name

    issues = {(gap["component"], gap["issue"]) for gap in report["gaps"]}
    assert ("libmystery-abcdef12", "unknown-license") in issues
    assert ("libgfortran", "corresponding-source-review") not in issues
    assert ("libgfortran", "static-version-unverified") not in issues
    assert ("libimagequant", "corresponding-source-review") not in issues
    assert ("FriBiDi", "corresponding-source-review") not in issues
    assert ("libzstd-40ad5e7e", "corresponding-source-review") not in issues
    assert ("liblzma", "static-version-unverified") not in issues
    assert ("CPython", "runtime-provenance") not in issues
    resolved = {(item["component"], item["issue"]) for item in report["resolved"]}
    assert ("CPython", "runtime-provenance") in resolved
    assert ("libedit", "libedit-identification") in resolved
    assert ("libgfortran", "gcc-runtime-exception") in resolved
    assert ("libimagequant", "optional-component-disabled") in resolved
    assert ("FriBiDi", "system-provided-dependency") in resolved
    assert ("zlib", "system-provided-dependency") in resolved
    assert ("libzstd-40ad5e7e", "license-election") in resolved
    assert ("aom", "static-component-provenance") in resolved
    assert ("dav1d", "static-component-provenance") in resolved
    assert ("libyuv", "static-component-provenance") in resolved

    dests = {item["dest"] for item in report["license_files"]}
    assert "distributions/numpy-2.5.5/numpy-2.5.5.dist-info/licenses/LICENSE.txt" in dests
    assert "distributions/pillow-13.0.0/pillow-13.0.0.dist-info/sboms/pillow-13.0.0.cdx.json" in dests
    assert "distributions/pydantic-core-2.50.5/pydantic_core-2.50.5.dist-info/sboms/pydantic-core.cyclonedx.json" in dests
    assert "distributions/pip-25.0.1-ensurepip/LICENSE.txt" in dests
    assert "distributions/cpython-3.12/LICENSE.txt" in dests


def test_license_installer_aggregates_distribution_and_wheel_notices(tmp_path):
    tool = load_tool("package_licenses")
    project = tmp_path / "project"
    (project / "licenses").mkdir(parents=True)
    for name in (
        "LICENSE",
        "THIRD_PARTY_NOTICES.md",
        "DEPENDENCIES.md",
        "SECURITY.md",
        "CONTRIBUTING.md",
    ):
        _write(project / name, f"root {name}\n")
    _write(project / "licenses" / "OpenBLAS.txt", "OpenBLAS notice\n")
    _write(project / "licenses" / "GCC-Runtime.txt", "GCC notice\n")
    stage = _make_native_stage(tmp_path)
    _write(stage / "dist" / "licenses" / "EXISTING_NOTICE.txt", "keep me\n")

    tool.install_notices(project, stage)
    tool.write_license_index(stage / "dist" / "licenses")

    dist = stage / "dist" / "licenses"
    assert (dist / "OpenBLAS.txt").read_text(encoding="utf-8") == "OpenBLAS notice\n"
    assert (dist / "Python.txt").is_file()
    assert (dist / "distributions" / "numpy-2.5.5" / "numpy-2.5.5.dist-info" / "licenses" / "LICENSE.txt").is_file()
    assert (dist / "distributions" / "pillow-13.0.0" / "pillow-13.0.0.dist-info" / "licenses" / "LICENSE").is_file()
    assert (dist / "distributions" / "pip-25.0.1-ensurepip" / "LICENSE.txt").read_text(encoding="utf-8") == "pip 25.0.1 license text\n"
    gaps = json.loads((dist / "gaps.json").read_text(encoding="utf-8"))
    assert any(gap["issue"] == "unknown-license" for gap in gaps["gaps"])
    index = (dist / "index.html").read_text(encoding="utf-8")
    assert "distributions/numpy-2.5.5/numpy-2.5.5.dist-info/licenses/LICENSE.txt" in index
    assert "gaps.json" in index
    assert (dist / "EXISTING_NOTICE.txt").read_text(encoding="utf-8") == "keep me\n"
    for path in dist.rglob("*"):
        if path.is_file() and path.suffix.lower() in {".json", ".md", ".txt", ".html"}:
            assert str(stage) not in path.read_text(encoding="utf-8", errors="replace"), path


def test_sbom_includes_native_components_purls_hashes_and_gaps(tmp_path):
    tool = load_tool("package_sbom")
    project = tmp_path / "project"
    project.mkdir()
    _write(
        project / "package.json",
        json.dumps({"name": "quickcuts", "version": "0.1.0", "license": "AGPL-3.0-only", "dependencies": {}}),
    )
    _write(project / "package-lock.json", json.dumps({"packages": {"": {"name": "quickcuts", "version": "0.1.0"}}}))
    stage = _make_native_stage(tmp_path)

    sbom = tool.generate_sbom(stage, project, created="2026-12-19T00:00:00Z")
    by_name = {pkg["name"]: pkg for pkg in sbom["packages"]}
    assert by_name["libgfortran"]["licenseDeclared"] == "GPL-3.0-or-later WITH GCC-exception-3.1"
    assert by_name["OpenBLAS"]["licenseDeclared"] == "BSD-3-Clause"
    assert by_name["LAPACK"]["licenseDeclared"] == "BSD-3-Clause-Open-MPI"
    assert by_name["pip"]["versionInfo"] == "25.0.1"
    assert by_name["pip"]["externalRefs"][0]["referenceLocator"] == "pkg:pypi/pip@25.0.1"
    assert by_name["OpenBLAS"]["checksums"][0]["algorithm"] == "SHA256"
    assert by_name["libimagequant"]["licenseDeclared"] == "GPL-3.0-or-later"
    assert by_name["libzstd-40ad5e7e"]["licenseDeclared"] == "BSD-3-Clause"
    assert by_name["aom"]["licenseDeclared"] == "BSD-2-Clause"
    assert by_name["ahash"]["licenseDeclared"] == "MIT OR Apache-2.0"
    assert by_name["OpenSSL"]["versionInfo"] == "3.5.8"
    assert by_name["libedit"]["licenseDeclared"] == "BSD-3-Clause"
    assert "Tcl" not in by_name and "Tk" not in by_name

    ids = {pkg["SPDXID"] for pkg in sbom["packages"]}
    assert len(ids) == len(sbom["packages"])
    rels = {(rel["spdxElementId"], rel["relationshipType"], rel["relatedSpdxElement"]) for rel in sbom["relationships"]}
    assert (by_name["numpy"]["SPDXID"], "CONTAINS", by_name["libgfortran"]["SPDXID"]) in rels
    assert (by_name["CPython"]["SPDXID"], "CONTAINS", by_name["OpenSSL"]["SPDXID"]) in rels
    payload = json.loads(sbom["annotations"][1]["comment"])
    gaps = payload["nativeLicensingGaps"]
    assert any(gap["issue"] == "unknown-license" for gap in gaps)
    assert not any(gap["issue"] == "corresponding-source-review" for gap in gaps)
    resolved = payload["resolvedEvidence"]
    assert any(item["component"] == "libgfortran" and item["issue"] == "gcc-runtime-exception" for item in resolved)
    assert any(item["component"] == "aom" and item["issue"] == "static-component-provenance" for item in resolved)
    assert "bundled" in payload["componentCategories"]
    assert "build-only" in payload["componentCategories"]
    assert str(stage) not in json.dumps(sbom)


def test_native_report_serializes_relative_paths_only(tmp_path):
    tool = load_tool("package_native")
    stage = _make_native_stage(tmp_path)
    report = tool.public_report(stage, tool.scan_native(stage))
    serialized = json.dumps(report, sort_keys=True)
    assert str(stage) not in serialized
    assert all(
        not str(component.get("path", "")).startswith("/")
        for component in report["components"]
    )
    assert any(
        component.get("path") == "runtime/lib/python3.12/lib-dynload/_crypt.cpython-312-x86_64-linux-gnu.so"
        for component in report["components"]
    )


def test_launcher_rewrite_is_relocatable_with_spaces_and_updates_record(tmp_path):
    tool = load_tool("package_native_launchers")
    stage = tmp_path / "stage with spaces" / "quickcuts"
    runtime = stage / "runtime"
    _write(
        runtime / "bin" / "python3.12",
        "#!/bin/sh\nshift\nprintf 'ARGS:%s\\n' \"$*\"\n",
    )
    (runtime / "bin" / "python3.12").chmod(0o755)
    absolute_shebang = f"#!{runtime / 'bin' / 'python3.12'}\nimport sys\nprint('hi')\n"
    _write(runtime / "bin" / "uvicorn", absolute_shebang)
    (runtime / "bin" / "uvicorn").chmod(0o755)
    long_wrapper = (
        "#!/bin/sh\n"
        "'''exec' '/very/long/build/path/runtime/bin/python3.12' \"$0\" \"$@\"\n"
        "' '''\n"
        "import sys\n"
        "print('long')\n"
    )
    _write(runtime / "bin" / "fonttools", long_wrapper)
    (runtime / "bin" / "fonttools").chmod(0o755)
    site = runtime / "lib" / "python3.12" / "site-packages"
    record = site / "uvicorn-0.57.0.dist-info" / "RECORD"
    _write(record, "../../../bin/uvicorn,sha256=old,1\n")

    rewritten = tool.rewrite_launchers(stage)
    assert set(rewritten) == {"uvicorn", "fonttools"}
    uvicorn_text = (runtime / "bin" / "uvicorn").read_text(encoding="utf-8")
    fonttools_text = (runtime / "bin" / "fonttools").read_text(encoding="utf-8")
    assert str(stage) not in uvicorn_text
    assert "/very/long/build/path" not in fonttools_text
    assert uvicorn_text.startswith("#!/bin/sh\n")
    assert "python3.12" in uvicorn_text.splitlines()[1]
    assert "import sys" in fonttools_text
    assert fonttools_text.count("'''exec'") == 1

    new_bytes = (runtime / "bin" / "uvicorn").read_bytes()
    expected_digest = "sha256=" + base64.urlsafe_b64encode(
        hashlib.sha256(new_bytes).digest()
    ).rstrip(b"=").decode("ascii")
    assert record.read_text(encoding="utf-8") == (
        f"../../../bin/uvicorn,{expected_digest},{len(new_bytes)}\n"
    )

    proc = subprocess.run(
        [str(runtime / "bin" / "uvicorn"), "hello world"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.strip() == "ARGS:hello world"


def test_leak_detection_finds_stage_paths_and_absolute_shebangs(tmp_path):
    tool = load_tool("package_native")
    stage = tmp_path / "stage"
    _write(stage / "dist" / "licenses" / "native-components.json", json.dumps({"path": str(stage)}))
    _write(
        stage / "runtime" / "bin" / "uvicorn",
        f"#!{stage / 'runtime' / 'bin' / 'python3.12'}\nimport sys\n",
    )
    _write(stage / "runtime" / "bin" / "clean", "#!/bin/sh\nexec true\n")
    leaks = tool.find_stage_path_leaks(stage)
    by_path = {item["path"]: item["issue"] for item in leaks}
    assert by_path["dist/licenses/native-components.json"] == "absolute-stage-path"
    assert by_path["runtime/bin/uvicorn"] in {
        "absolute-stage-path",
        "absolute-shebang",
    }
    assert "runtime/bin/clean" not in by_path


def test_package_script_rewrites_launchers_and_checks_leaks():
    script = (ROOT / "scripts" / "package-quickcuts.sh").read_text(encoding="utf-8")
    assert "export PYTHONDONTWRITEBYTECODE=1" in script
    assert "package_native_launchers.py" in script
    assert "--check-leaks" in script
    assert "package_native.py" in script
    assert script.index("find \"$STAGE\" -type f -name '*.pyc' -delete") < script.index(
        "package_scan.py"
    )


def test_source_notices_and_metadata_are_accurate():
    pyproject = (ROOT / "backend" / "pyproject.toml").read_text(encoding="utf-8")
    assert "AGPL-3.0-only" in pyproject
    openblas = (ROOT / "licenses" / "OpenBLAS.txt").read_text(encoding="utf-8")
    assert "2011-2014" in openblas
    gcc = (ROOT / "licenses" / "GCC-Runtime.txt").read_text(encoding="utf-8")
    assert "GPL-3.0-or-later WITH GCC-exception-3.1" in gcc
    assert "numpy.libs/libscipy_openblas*.so (statically linked)" in gcc
    assert "scipy.libs" not in gcc
    assert "libquadmath" not in gcc
    assert "LGPL-2.1-or-later" not in gcc
    rust = (ROOT / "licenses" / "Rust.txt").read_text(encoding="utf-8")
    assert "pydantic-core 2.50.5" in rust
    assert "Unicode-3.0" in rust
    assert "Unicode-DFS-2016" not in rust
    assert "LGPL-2.1-or-later" not in rust
    assert "Copyright © 2020-2024 Unicode, Inc." in rust
    assert "ICU 1.8.1" in rust
    assert "Copyright (c) 2024 Orson Peters" in rust
    assert "Copyright © 2004-2025" not in rust
    assert "Copyright [yyyy] [name of copyright owner]" not in rust
    assert "icu_collections" in rust and "ahash" in rust
    assert "Apache License" in rust and "MIT" in rust
    optional = (ROOT / "licenses" / "OPTIONAL_ENGINES.md").read_text(encoding="utf-8")
    assert "a1ca783619386ba677bc751b77d3835588e7f8a501004ca20d3fb241f8c9d3e6" in optional
    assert "autobuild-2026-12-17-12-44" in optional
    assert "n9.1-54-gc04ebf51dc" in optional
    assert "third-party" in optional.lower()
    pbs = sorted((ROOT / "licenses").glob("PBS-*.txt"))
    assert len(pbs) == 14
    assert not (ROOT / "licenses" / "PBS-LICENSE.libX11.txt").exists()
    assert not (ROOT / "licenses" / "TclTk.txt").exists()
    assert not (ROOT / "licenses" / "PBS-LICENSE.tcl.txt").exists()
    provenance = (ROOT / "licenses" / "NATIVE_COMPONENTS.md").read_text(encoding="utf-8")
    assert "72748da13197c1fb161e3afeef20a6a385ff24f2165e6e2758e47008e7faba4c" in provenance
    assert "f2e7bf187eaa66f88432b13cc560528c328b51d452de2fd0875561c82f7168e7" in provenance
    assert "20260901" in provenance
    assert "libedit" in provenance and "SciPy" not in provenance and "19 verbatim" not in provenance
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    assert "LGPL-2.1-or-later" not in notices
    assert "Unicode-DFS-2016" not in notices
    assert "GPL-3.0-or-later WITH GCC-exception-3.1" in notices
    assert "Rust" in notices
    assert "not legal clearance" in notices
