from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"


def load_tool(name: str):
    path = SCRIPTS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"quickcuts_{name}", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_root_licensing_docs_and_metadata():
    license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert "GNU AFFERO GENERAL PUBLIC LICENSE" in license_text
    assert "Version 3, 19 November 2007" in license_text

    package = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    assert package["license"] == "AGPL-3.0-only"
    lock = json.loads((ROOT / "package-lock.json").read_text(encoding="utf-8"))
    assert lock["packages"][""]["license"] == "AGPL-3.0-only"

    expected = {
        "Inter.txt": "SIL OPEN FONT LICENSE Version 1.1",
        "DejaVu.txt": "Bitstream Vera",
        "React.txt": "MIT License",
        "Lucide.txt": "ISC License",
        "Scheduler.txt": "MIT License",
        "OPTIONAL_ENGINES.md": "not bundled",
    }
    for name, marker in expected.items():
        text = (ROOT / "licenses" / name).read_text(encoding="utf-8")
        assert marker in text, name

    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    assert "AGPL-3.0-only" in notices
    assert "not a legal opinion" in notices
    assert "not bundled" in notices
    assert "CPython" in notices and "PSF-2.0" in notices
    optional = (ROOT / "licenses" / "OPTIONAL_ENGINES.md").read_text(encoding="utf-8")
    assert "FFmpeg" in optional and "YuNet" in optional
    assert "nested native component" in " ".join(notices.split())

    dependencies = (ROOT / "DEPENDENCIES.md").read_text(encoding="utf-8")
    assert "fastapi" in dependencies and "numpy" in dependencies
    assert "Optional engines and models (not bundled)" in dependencies
    assert "CPython" in dependencies and "PSF-2.0" in dependencies
    assert "nested native components" in " ".join(dependencies.split())
    assert (ROOT / "SECURITY.md").is_file()
    assert (ROOT / "CONTRIBUTING.md").is_file()

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "/licenses/index.html" in readme
    assert "/licenses/quickcuts-source.tar.gz" in readme
    assert "AGPL-3.0-only" in readme


def test_package_script_uses_locked_deps_and_packaging_tools():
    script = (SCRIPTS / "package-quickcuts.sh").read_text(encoding="utf-8")
    assert "uv export --project \"$PROJECT_DIR/backend\" --frozen --no-dev --no-emit-project" in script
    assert "--require-hashes --no-deps -r \"$STAGE/requirements.lock\"" in script
    assert '--no-deps "$STAGE/backend"' in script
    assert "package_source.py" in script
    assert "package_sbom.py" in script
    assert "package_licenses.py" in script
    assert "package_scan.py" in script
    assert "npm ci" in script
    assert "git " not in script

    # Preserve the existing portability contract.
    assert "uv venv" not in script
    assert "pip install -e" not in script
    assert '-e "$STAGE/backend"' not in script
    assert 'cp -a "$PYTHON_EXTRACT/python/." "$STAGE/runtime/"' in script
    assert "package_runtime.py" in script
    assert "72748da13197c1fb161e3afeef20a6a385ff24f2165e6e2758e47008e7faba4c" in script
    assert "direct_url.json" in script
    assert "--sync-records" in script
    assert script.index("direct_url.json") < script.index("--sync-records")
    assert 'find "$STAGE/runtime" -type d -name __pycache__' in script
    assert 'find "$STAGE/backend" -type d -name __pycache__' in script
    assert 'find "$STAGE" -type d -name __pycache__' in script
    assert "PYTHONDONTWRITEBYTECODE=1" in script
    assert "EXTERNALLY-MANAGED" in script
    assert "--break-system-packages" not in script


def _make_source_fixture(root: Path) -> None:
    allowed = {
        "README.md": "readme",
        "package.json": "{}",
        "backend/pyproject.toml": "[project]\nname='x'\n",
        "backend/uv.lock": "version = 1\n",
        "scripts/package-quickcuts.sh": "#!/usr/bin/env bash\n",
        "scripts/package_source.py": "print('ok')\n",
        "backend/clipforge_backend/main.py": "print('main')\n",
        "backend/clipforge_backend/gpu_runtime_manifest.txt": "torch==1\n",
        "backend/tests/test_x.py": "def test_x(): pass\n",
        "src/App.tsx": "export default 1;\n",
        "docs/guide.md": "# guide\n",
        "licenses/Inter.txt": "OFL\n",
        "public/quickcuts-icon.svg": "<svg/>",
        "public/demo/demo-short.mp4": "demo",
    }
    for rel, content in allowed.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    (root / "scripts" / "package-quickcuts.sh").chmod(0o755)

    forbidden = {
        "backend/work/user-job/source.mp4": "user media",
        "backend/models/model.bin": "weights",
        "backend/models/face_detection_yunet_2023mar.onnx": "model",
        ".git/config": "git",
        ".env": "SECRET=1",
        "credentials.json": "{}",
        "secrets.json": "{}",
        "node_modules/pkg/index.js": "x",
        "dist/index.html": "x",
        "backend/.venv/bin/python": "x",
        "backend/clipforge_backend/__pycache__/main.pyc": "x",
        "public/user-upload.png": "x",
        "docs/private.bin": "x",
        "scripts/evil.so": "x",
    }
    for rel, content in forbidden.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def test_source_archive_uses_strict_allowlist(tmp_path):
    tool = load_tool("package_source")
    source = tmp_path / "project"
    _make_source_fixture(source)
    output = tmp_path / "quickcuts-source.tar.gz"
    members = tool.build_source_tar(source, output)
    assert "README.md" in members
    assert "scripts/package-quickcuts.sh" in members
    assert "backend/clipforge_backend/main.py" in members
    assert "backend/clipforge_backend/gpu_runtime_manifest.txt" in members
    assert "public/demo/demo-short.mp4" in members
    assert "backend/work/user-job/source.mp4" not in members
    assert "backend/models/model.bin" not in members
    assert ".git/config" not in members
    assert ".env" not in members
    assert "node_modules/pkg/index.js" not in members
    assert "dist/index.html" not in members
    assert "credentials.json" not in members

    with tarfile.open(output, "r:gz") as tar:
        names = tar.getnames()
        assert all(name.startswith("quickcuts-source/") for name in names)
        assert all(".." not in Path(name).parts for name in names)
        assert all(not member.issym() and not member.islnk() for member in tar.getmembers())
        assert "quickcuts-source/scripts/package-quickcuts.sh" in names
        assert "quickcuts-source/backend/uv.lock" in names
        assert not any(
            part in {".git", "node_modules", "work", "models", ".venv", "dist"}
            for name in names
            for part in Path(name).parts
        )


def test_source_archive_rejects_symlinks(tmp_path):
    tool = load_tool("package_source")
    source = tmp_path / "project"
    _make_source_fixture(source)
    (source / "src" / "link.ts").symlink_to(source / "README.md")
    with pytest.raises(ValueError, match="symlink"):
        tool.collect_source_files(source)


def test_actual_source_archive_excludes_user_data_and_builds_without_git(tmp_path):
    tool = load_tool("package_source")
    output = tmp_path / "quickcuts-source.tar.gz"
    members = tool.build_source_tar(ROOT, output)
    assert "LICENSE" in members
    assert "package.json" in members
    assert "backend/uv.lock" in members
    assert "scripts/package-quickcuts.sh" in members
    assert "backend/clipforge_backend/main.py" in members
    assert "licenses/Inter.txt" in members
    for banned_prefix in (
        ".git/",
        "node_modules/",
        "dist/",
        "backend/work/",
        "backend/models/",
        "backend/.venv/",
        "backend/.pytest_cache/",
    ):
        assert not any(member.startswith(banned_prefix) for member in members)
    assert not any("__pycache__" in member for member in members)

    extracted = tmp_path / "extracted"
    extracted.mkdir()
    with tarfile.open(output, "r:gz") as tar:
        tar.extractall(extracted, filter="data")
    source_root = extracted / "quickcuts-source"
    assert not (source_root / ".git").exists()
    assert os.access(source_root / "scripts" / "package-quickcuts.sh", os.X_OK)
    if shutil.which("uv"):
        proc = subprocess.run(
            [
                "uv",
                "export",
                "--project",
                str(source_root / "backend"),
                "--frozen",
                "--no-dev",
                "--no-emit-project",
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        assert "fastapi==" in proc.stdout
        assert "faster-whisper" not in proc.stdout


def test_scanner_allows_integration_adapters_and_avif(tmp_path):
    tool = load_tool("package_scan")
    stage = tmp_path / "stage"
    files = {
        "backend/clipforge_backend/faster_whisper_cpu.py": "import faster_whisper\n",
        "backend/clipforge_backend/faces.py": "cv2 = None\n",
        "backend/clipforge_backend/gpu_runtime_manifest.txt": "torch==2\n",
        "backend/clipforge_backend/transcription/whisper_rocm.py": "import torch\n",
        "runtime/lib/python3.12/site-packages/clipforge_backend/transcription/faster_whisper_cpu.py": "import faster_whisper\n",
        "runtime/lib/python3.12/site-packages/clipforge_backend/gpu_runtime_manifest.txt": "torch==2\n",
        "runtime/lib/python3.12/site-packages/PIL/_avif.cpython-312-x86_64-linux-gnu.so": "not elf",
        "runtime/lib/python3.12/site-packages/pillow.libs/libavif-c6062d5f.so.16.4.2": "not elf",
        "runtime/lib/python3.12/site-packages/numpy/__init__.py": "x = 1\n",
        "dist/index.html": "<html></html>",
        "licenses/OPTIONAL_ENGINES.md": "FFmpeg torch OpenCV\n",
    }
    for rel, content in files.items():
        path = stage / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    assert tool.scan_package(stage) == []


@pytest.mark.parametrize(
    "rel,content",
    [
        ("runtime/bin/ffmpeg", "x"),
        ("runtime/bin/ffprobe", "x"),
        ("runtime/lib/libavcodec.so.60", "x"),
        ("runtime/lib/libavformat.so.60", "x"),
        ("runtime/lib/libavfilter.so.9", "x"),
        ("runtime/lib/libavdevice.so.60", "x"),
        ("runtime/lib/libavutil.so.58", "x"),
        ("runtime/lib/libswscale.so.8", "x"),
        ("runtime/lib/libswresample.so.5", "x"),
        ("runtime/lib/libpostproc.so.57", "x"),
        ("runtime/lib/libx264.so.164", "x"),
        ("runtime/lib/libx265.so.209", "x"),
        ("runtime/lib/python3.12/site-packages/cv2/__init__.py", "x"),
        ("runtime/lib/python3.12/site-packages/faster_whisper/__init__.py", "x"),
        ("runtime/lib/python3.12/site-packages/ctranslate2/__init__.py", "x"),
        ("runtime/lib/python3.12/site-packages/onnxruntime/__init__.py", "x"),
        ("runtime/lib/python3.12/site-packages/torch/__init__.py", "x"),
        ("runtime/lib/python3.12/site-packages/av/__init__.py", "x"),
        ("runtime/lib/python3.12/site-packages/silero/__init__.py", "x"),
        ("runtime/lib/python3.12/site-packages/opencv/data/haarcascade_frontalface_default.xml", "x"),
        ("runtime/lib/python3.12/site-packages/opencv_python_headless-4.14.dist-info/METADATA", "Name: opencv-python-headless\nVersion: 4.14\n"),
        ("runtime/lib/python3.12/site-packages/faster_whisper-1.2.dist-info/METADATA", "Name: faster-whisper\nVersion: 1.2\n"),
        ("runtime/lib/python3.12/site-packages/torch-2.0.dist-info/METADATA", "Name: torch\nVersion: 2.0\n"),
        ("runtime/lib/python3.12/site-packages/onnxruntime-1.0.dist-info/METADATA", "Name: onnxruntime\nVersion: 1.0\n"),
        ("models/model.bin", "x"),
        ("models/face_detection_yunet_2023mar.onnx", "x"),
        ("models/whisper.pt", "x"),
        ("runtime/lib/python3.12/site-packages/PIL/evil.onnx", "x"),
        ("runtime/lib/python3.12/site-packages/scipy/__init__.py", "x"),
        ("runtime/lib/python3.12/site-packages/fontTools/__init__.py", "x"),
        ("runtime/lib/python3.12/site-packages/watchfiles/__init__.py", "x"),
        ("runtime/lib/python3.12/lib-dynload/_dbm.cpython-312-x86_64-linux-gnu.so", "x"),
        ("runtime/lib/python3.12/lib-dynload/_tkinter.cpython-312-x86_64-linux-gnu.so", "x"),
        ("runtime/lib/libtcl9.0.so", "x"),
        ("runtime/lib/libtcl9tk9.0.so", "x"),
        ("runtime/lib/tcl9.0/init.tcl", "x"),
        ("runtime/lib/python3.12/site-packages/numpy.libs/libgfortran-040039e1.so.5.0.0", "x"),
        ("runtime/lib/python3.12/site-packages/numpy.libs/libquadmath-2284e583.so.0.0.0", "x"),
    ],
)
def test_scanner_rejects_banned_files_and_distributions(tmp_path, rel, content):
    tool = load_tool("package_scan")
    stage = tmp_path / "stage"
    path = stage / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    violations = tool.scan_package(stage)
    assert violations, rel


def test_scanner_detects_banned_native_links_but_not_libavif(tmp_path):
    if not shutil.which("gcc"):
        pytest.skip("gcc not available")
    tool = load_tool("package_scan")
    build = tmp_path / "build"
    build.mkdir()
    (build / "dummy.c").write_text("int dummy(void) { return 0; }\n", encoding="utf-8")
    (build / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
    for soname in ("libavcodec.so.60", "libavif.so.16"):
        subprocess.run(
            [
                "gcc", "-shared", "-fPIC", f"-Wl,-soname,{soname}",
                "-o", str(build / soname), str(build / "dummy.c"),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        subprocess.run(
            [
                "gcc", "-o", str(build / f"app-{soname}"), str(build / "main.c"),
                "-L", str(build), "-Wl,--no-as-needed", f"-l:{soname}",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
    assert "libavcodec.so.60" in tool.elf_needed(build / "app-libavcodec.so.60")
    assert "libavif.so.16" in tool.elf_needed(build / "app-libavif.so.16")

    stage = tmp_path / "stage"
    (stage / "runtime" / "lib").mkdir(parents=True)
    shutil.copy2(build / "app-libavcodec.so.60", stage / "runtime" / "lib" / "app")
    violations = tool.scan_package(stage)
    assert any("libavcodec.so.60" in item for item in violations)

    clean = tmp_path / "clean"
    (clean / "runtime" / "lib").mkdir(parents=True)
    shutil.copy2(build / "app-libavif.so.16", clean / "runtime" / "lib" / "app")
    assert tool.scan_package(clean) == []


def test_sbom_generation_uses_installed_metadata_and_optional_disclosure(tmp_path):
    tool = load_tool("package_sbom")
    project = tmp_path / "project"
    project.mkdir()
    (project / "package.json").write_text(
        json.dumps(
            {
                "name": "quickcuts",
                "version": "0.1.0",
                "license": "AGPL-3.0-only",
                "dependencies": {"react": "^19.3.1", "react-dom": "^19.3.1"},
            }
        ),
        encoding="utf-8",
    )
    (project / "package-lock.json").write_text(
        json.dumps(
            {
                "packages": {
                    "": {"name": "quickcuts", "version": "0.1.0"},
                    "node_modules/react": {"version": "19.3.1", "license": "MIT"},
                    "node_modules/react-dom": {
                        "version": "19.3.1",
                        "license": "MIT",
                        "dependencies": {"scheduler": "^0.28.0"},
                    },
                    "node_modules/scheduler": {"version": "0.28.0", "license": "MIT"},
                }
            }
        ),
        encoding="utf-8",
    )
    stage = tmp_path / "stage"
    python_bin = stage / "runtime" / "bin" / "python3.12"
    python_bin.parent.mkdir(parents=True, exist_ok=True)
    python_bin.write_text("#!/bin/sh\necho 3.12.14\n", encoding="utf-8")
    python_bin.chmod(0o755)
    site = stage / "runtime" / "lib" / "python3.12" / "site-packages"
    for dist, metadata in {
        "example-1.2.dist-info": "Metadata-Version: 2.1\nName: example\nVersion: 1.2\nLicense-Expression: MIT\n",
        "apachepkg-2.0.dist-info": "Metadata-Version: 2.1\nName: apachepkg\nVersion: 2.0\nLicense: Apache 2.0\n",
        "classifierpkg-3.0.dist-info": "Metadata-Version: 2.1\nName: classifierpkg\nVersion: 3.0\nClassifier: License :: OSI Approved :: BSD License\n",
        "quickcuts_backend-0.1.0.dist-info": "Metadata-Version: 2.1\nName: quickcuts-backend\nVersion: 0.1.0\n",
    }.items():
        path = site / dist / "METADATA"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(metadata, encoding="utf-8")

    sbom = tool.generate_sbom(stage, project, created="2026-12-19T00:00:00Z")
    assert sbom["spdxVersion"] == "SPDX-2.3"
    assert sbom["dataLicense"] == "CC0-1.0"
    by_name = {pkg["name"]: pkg for pkg in sbom["packages"]}
    assert by_name["QuickCuts"]["licenseDeclared"] == "AGPL-3.0-only"
    assert by_name["quickcuts-backend"]["licenseDeclared"] == "AGPL-3.0-only"
    assert by_name["example"]["licenseDeclared"] == "MIT"
    assert by_name["apachepkg"]["licenseDeclared"] == "Apache-2.0"
    assert by_name["classifierpkg"]["licenseDeclared"] == "BSD-3-Clause"
    assert by_name["react"]["licenseDeclared"] == "MIT"
    assert by_name["scheduler"]["licenseDeclared"] == "MIT"
    assert by_name["CPython"]["versionInfo"] == "3.12.14"
    assert by_name["CPython"]["licenseDeclared"] == "PSF-2.0"
    assert by_name["Inter"]["licenseDeclared"] == "OFL-1.1"
    assert by_name["DejaVu Sans Mono"]["licenseDeclared"] == "Bitstream-Vera"
    comment = sbom["annotations"][0]["comment"]
    assert "Optional engines and models are NOT bundled" in comment
    assert "package-level inventory" in comment
    assert "nested native component" in comment
    assert any(
        rel["relationshipType"] == "DEPENDS_ON"
        and rel["relatedSpdxElement"] == by_name["example"]["SPDXID"]
        for rel in sbom["relationships"]
    )


def test_license_installer_creates_index_and_preserves_existing_notices(tmp_path):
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
        (project / name).write_text(f"root {name}\n", encoding="utf-8")
    (project / "licenses" / "Inter.txt").write_text("OFL\n", encoding="utf-8")
    (project / "licenses" / "OPTIONAL_ENGINES.md").write_text("optional\n", encoding="utf-8")

    stage = tmp_path / "stage"
    (stage / "dist" / "licenses").mkdir(parents=True)
    runtime_license = stage / "runtime" / "lib" / "python3.12" / "LICENSE.txt"
    runtime_license.parent.mkdir(parents=True)
    runtime_license.write_text(
        "PYTHON SOFTWARE FOUNDATION LICENSE VERSION 2\n", encoding="utf-8"
    )
    (stage / "dist" / "index.html").write_text(
        "<html><body><div id=\"root\"></div></body></html>", encoding="utf-8"
    )
    (stage / "dist" / "licenses" / "EXISTING_NOTICE.txt").write_text(
        "keep me\n", encoding="utf-8"
    )

    tool.install_notices(project, stage)
    tool.write_license_index(stage / "dist" / "licenses")

    assert (stage / "LICENSE").read_text(encoding="utf-8") == "root LICENSE\n"
    assert (stage / "licenses" / "Inter.txt").is_file()
    assert "PYTHON SOFTWARE FOUNDATION" in (
        stage / "dist" / "licenses" / "Python.txt"
    ).read_text(encoding="utf-8")
    index = (stage / "dist" / "licenses" / "index.html").read_text(encoding="utf-8")
    for link in (
        "LICENSE",
        "quickcuts-source.tar.gz",
        "sbom.spdx.json",
        "OPTIONAL_ENGINES.md",
        "Inter.txt",
        "Python.txt",
        "EXISTING_NOTICE.txt",
    ):
        assert link in index
    assert (stage / "dist" / "licenses" / "EXISTING_NOTICE.txt").read_text(encoding="utf-8") == "keep me\n"
    # The GUI ticket owns in-app links; packaging must not inject a footer.
    assert (stage / "dist" / "index.html").read_text(encoding="utf-8") == (
        "<html><body><div id=\"root\"></div></body></html>"
    )


def _write_tar(path: Path, members: list[tuple[str, str | bytes]]) -> None:
    with tarfile.open(path, "w:gz") as tar:
        for name, content in members:
            data = content.encode("utf-8") if isinstance(content, str) else content
            info = tarfile.TarInfo(name)
            info.size = len(data)
            import io
            tar.addfile(info, io.BytesIO(data))


def test_source_archive_scan_detects_privacy_credentials_and_unsafe_paths(tmp_path):
    tool = load_tool("package_source")
    clean = tmp_path / "clean.tar.gz"
    _write_tar(clean, [("quickcuts-source/README.md", "# QuickCuts\n")])
    assert tool.scan_source_archive(clean) == []

    host = tmp_path / "host.tar.gz"
    _write_tar(host, [("quickcuts-source/README.md", "built in " + "/home/" + "alice/project\n")])
    assert any("host-specific" in item for item in tool.scan_source_archive(host))

    secret = tmp_path / "secret.tar.gz"
    _write_tar(secret, [("quickcuts-source/docs/notes.md", "token ghp_" + "a" * 36 + "\n")])
    assert any("credential" in item for item in tool.scan_source_archive(secret))

    unsafe = tmp_path / "unsafe.tar.gz"
    _write_tar(unsafe, [("quickcuts-source/../escape.txt", "x")])
    assert any("unsafe archive path" in item for item in tool.scan_source_archive(unsafe))

    disallowed = tmp_path / "disallowed.tar.gz"
    _write_tar(disallowed, [("quickcuts-source/backend/models/model.onnx", "x")])
    assert any("disallowed" in item or "allowlist" in item for item in tool.scan_source_archive(disallowed))

    symlink = tmp_path / "symlink.tar.gz"
    with tarfile.open(symlink, "w:gz") as tar:
        info = tarfile.TarInfo("quickcuts-source/README.md")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        tar.addfile(info)
    assert any("links are not allowed" in item for item in tool.scan_source_archive(symlink))


def test_source_allowlist_includes_ci_and_backend_gitignore():
    tool = load_tool("package_source")
    assert "backend/.gitignore" in tool.ALLOWED_FILES
    assert ".github" in tool.ALLOWED_DIRS
    assert ".yml" in tool.ALLOWED_DIRS[".github"]


def test_ci_workflow_is_least_privilege_pinned_and_secret_free():
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "permissions:\n  contents: read" in workflow
    assert "secrets." not in workflow
    assert "publish" not in workflow.lower()
    assert "UV_PYTHON_PREFERENCE: only-managed" in workflow
    assert "uv==0.13.5" in workflow
    assert "uv python install 3.12.14" not in workflow
    assert "239208b7ac287b3cf5d9a9af23f9d69863971102a5e1587a27a398b43490b89b" in workflow
    assert "jsonschema" in workflow
    assert "ffmpeg" in workflow and "iproute2" in workflow
    assert "cd \"$RUNNER_TEMP/no-git-src/quickcuts-source\"" in workflow
    import re
    refs = re.findall(r"uses:\s*([^\s#]+)", workflow)
    assert refs
    for ref in refs:
        assert re.search(r"@[0-9a-f]{40}$", ref), ref


def test_spdx_validator_accepts_generated_sbom_and_rejects_bad_documents():
    tool = load_tool("validate_spdx")
    sbom = {
        "spdxVersion": "SPDX-2.3",
        "dataLicense": "CC0-1.0",
        "SPDXID": "SPDXRef-DOCUMENT",
        "name": "QuickCuts",
        "documentNamespace": "https://quickcuts.invalid/spdx/test",
        "creationInfo": {
            "created": "2026-12-19T00:00:00Z",
            "creators": ["Tool: quickcuts-test"],
        },
        "packages": [
            {
                "SPDXID": "SPDXRef-Package-QuickCuts",
                "name": "QuickCuts",
                "downloadLocation": "NOASSERTION",
                "filesAnalyzed": False,
                "licenseConcluded": "AGPL-3.0-only",
                "licenseDeclared": "AGPL-3.0-only",
                "copyrightText": "NOASSERTION",
            }
        ],
        "relationships": [
            {
                "spdxElementId": "SPDXRef-DOCUMENT",
                "relationshipType": "DESCRIBES",
                "relatedSpdxElement": "SPDXRef-Package-QuickCuts",
            }
        ],
    }
    assert tool.validate_spdx_document(sbom) == []
    bad = dict(sbom)
    bad["spdxVersion"] = "SPDX-2.2"
    assert tool.validate_spdx_document(bad)
    bad_rel = dict(sbom)
    bad_rel["relationships"] = [
        {
            "spdxElementId": "SPDXRef-DOCUMENT",
            "relationshipType": "DESCRIBES",
            "relatedSpdxElement": "SPDXRef-Missing",
        }
    ]
    assert tool.validate_spdx_document(bad_rel)


def test_provenance_and_release_checklist_document_evidence_and_uncertainty():
    provenance = (ROOT / "docs" / "provenance.md").read_text(encoding="utf-8")
    for digest in (
        "71f9c6f2dca0becb28365a8c635ab4e58271daac0f674f95cc46e8e6a95f872a",
        "beeec94c5233a9bf55b41c3a56fb875e511a91eb839aaa6666790bcc0e04c492",
        "21713fdeca46a51327506b818f29ff813a9c647ef212b3938676e82466c9a910",
        "a54dca07c76d6289e717e75e0a58c0128f6d7269ef3faf76417c9d7d3bba37ab",
    ):
        assert digest in provenance
    assert "not independently verified" in provenance
    checklist = (ROOT / "docs" / "release-checklist.md").read_text(encoding="utf-8")
    assert "Private vulnerability reporting" in checklist
    assert "history" in checklist.lower()
    assert "Optional hardware" in checklist
    security = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    assert "Report a vulnerability" in security
    assert "Before private vulnerability reporting is enabled" in security
    assert "QUICKCUTS_AUTH_TOKEN" in security


def test_source_completeness_catches_unallowlisted_files_and_passes_repo(tmp_path):
    tool = load_tool("package_source")
    source = tmp_path / "project"
    _make_source_fixture(source)
    assert tool.find_unallowlisted_source_files(source) == []
    assert tool.main(["--check-completeness", str(source)]) == 0

    extra = source / "backend" / "clipforge_backend" / "new_component.rs"
    extra.write_text("fn main() {}\n", encoding="utf-8")
    missing = tool.find_unallowlisted_source_files(source)
    assert "backend/clipforge_backend/new_component.rs" in missing
    assert tool.main(["--check-completeness", str(source)]) == 1

    assert tool.find_unallowlisted_source_files(ROOT) == []
    assert tool.main(["--check-completeness", str(ROOT)]) == 0
