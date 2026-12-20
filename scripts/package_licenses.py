#!/usr/bin/env python3
"""Install notices into a production package and link them from the UI.

The installer copies QuickCuts' own notices and source notice files, then
automatically aggregates the actual license/copyright files shipped by the
installed Python distributions, nested package notices, the ensurepip wheel,
and the bundled CPython runtime into ``dist/licenses`` so they are available
offline.  Machine-readable licensing gaps are written to ``gaps.json``.
"""

from __future__ import annotations

import argparse
import html
import importlib.util
import json
import shutil
from pathlib import Path

ROOT_NOTICES = [
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
    "DEPENDENCIES.md",
    "SECURITY.md",
    "CONTRIBUTING.md",
]


def _load_native_module():
    path = Path(__file__).with_name("package_native.py")
    spec = importlib.util.spec_from_file_location("quickcuts_package_native", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _copy_file(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def _write_bytes(destination: Path, content: bytes) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(content)


def _safe_dest(root: Path, relative: str) -> Path:
    parts = Path(relative).parts
    if not parts or any(part in {"", ".", ".."} for part in parts):
        raise ValueError(f"unsafe license destination: {relative!r}")
    destination = (root / relative).resolve()
    if root.resolve() not in destination.parents and destination != root.resolve():
        raise ValueError(f"license destination escapes root: {relative!r}")
    return destination


def install_notices(project: Path, stage: Path) -> None:
    project = project.resolve()
    stage = stage.resolve()
    dist_licenses = stage / "dist" / "licenses"
    dist_licenses.mkdir(parents=True, exist_ok=True)
    stage_licenses = stage / "licenses"
    stage_licenses.mkdir(parents=True, exist_ok=True)

    for name in ROOT_NOTICES:
        source = project / name
        if source.is_file():
            _copy_file(source, stage / name)
            _copy_file(source, dist_licenses / name)

    source_licenses = project / "licenses"
    if source_licenses.is_dir():
        for source in sorted(source_licenses.iterdir()):
            if (
                source.is_file()
                and not source.is_symlink()
                and source.suffix.lower() in {".txt", ".md"}
            ):
                _copy_file(source, stage_licenses / source.name)
                _copy_file(source, dist_licenses / source.name)

    # Use the bundled CPython runtime's own license notice.
    runtime_lib = stage / "runtime" / "lib"
    if runtime_lib.is_dir():
        for license_path in sorted(runtime_lib.glob("python*/LICENSE.txt")):
            if license_path.is_file() and not license_path.is_symlink():
                _copy_file(license_path, stage_licenses / "Python.txt")
                _copy_file(license_path, dist_licenses / "Python.txt")
                break

    # Aggregate actual distribution license/copyright files and nested
    # notices from the staged package (including ensurepip wheel contents).
    native_module = _load_native_module()
    raw_native = native_module.scan_native(stage)
    native = native_module.public_report(stage, raw_native)
    for item in raw_native["license_files"]:
        destination = _safe_dest(dist_licenses, item["dest"])
        _write_bytes(destination, item["content"])

    gaps_path = dist_licenses / "gaps.json"
    gaps_path.write_text(
        json.dumps(
            {
                "note": (
                    "Machine-readable licensing/provenance gaps and resolved "
                    "evidence. This file is informational and is not legal "
                    "clearance."
                ),
                "categories": native.get("categories", {}),
                "gaps": native["gaps"],
                "resolved": native.get("resolved", []),
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )


def write_license_index(dist_licenses: Path) -> None:
    dist_licenses = dist_licenses.resolve()
    entries = []
    for path in sorted(dist_licenses.rglob("*"), key=lambda item: item.as_posix().lower()):
        if not path.is_file() or path.name == "index.html":
            continue
        relative = path.relative_to(dist_licenses).as_posix()
        label = html.escape(relative)
        entries.append(
            f'<li><a href="{html.escape(relative)}">{label}</a></li>'
        )
    body = "\n".join(entries)
    document = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>QuickCuts licenses and source</title>
  <style>
    body {{ font-family: system-ui, sans-serif; max-width: 52rem; margin: 2rem auto; padding: 0 1rem; line-height: 1.5; }}
    code {{ background: #f3f3f3; padding: 0.1rem 0.25rem; }}
  </style>
</head>
<body>
  <h1>QuickCuts licenses and source</h1>
  <p>QuickCuts is licensed under <code>AGPL-3.0-only</code>. See
  <a href="LICENSE">LICENSE</a> for the full license text.</p>
  <p>The matching source archive is
  <a href="quickcuts-source.tar.gz">quickcuts-source.tar.gz</a>.
  The SPDX SBOM for this installed package is
  <a href="sbom.spdx.json">sbom.spdx.json</a>.
  Machine-readable licensing gaps are listed in
  <a href="gaps.json">gaps.json</a>.</p>
  <p>Optional engines and models are not bundled. See
  <a href="OPTIONAL_ENGINES.md">OPTIONAL_ENGINES.md</a>. These notices are
  informational and do not constitute legal clearance.</p>
  <h2>Included notices and files</h2>
  <ul>
{body}
  </ul>
  <p><a href="/">Back to QuickCuts</a></p>
</body>
</html>
"""
    (dist_licenses / "index.html").write_text(document, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--stage", required=True, type=Path)
    args = parser.parse_args(argv)
    install_notices(args.project, args.stage)
    dist_licenses = args.stage.resolve() / "dist" / "licenses"
    write_license_index(dist_licenses)
    print(f"Installed notices and license index in {dist_licenses}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
