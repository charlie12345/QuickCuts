#!/usr/bin/env python3
"""Minimize the staged standalone CPython runtime for production.

Only files inside the newly staged production package are removed.  The
original Python installation on the build host is never modified.  The
removed components are unused by QuickCuts: the Berkeley DB ``_dbm`` module
and the Tcl/Tk GUI stack (``_tkinter``, Tcl, Tk, Itcl, Thread, idlelib,
tkinter, turtle, and their launchers/scripts).

Any ``RECORD`` file under the staged runtime is updated so it does not list
files that were removed.  Retained files keep their existing hashes.
"""

from __future__ import annotations

import argparse
import csv
import io
import shutil
from pathlib import Path

REMOVED_RELATIVE_PATHS = [
    "bin/idle3",
    "bin/idle3.12",
    "lib/python3.12/lib-dynload/_dbm.cpython-312-x86_64-linux-gnu.so",
    "lib/python3.12/lib-dynload/_tkinter.cpython-312-x86_64-linux-gnu.so",
    "lib/python3.12/dbm",
    "lib/python3.12/idlelib",
    "lib/python3.12/tkinter",
    "lib/python3.12/turtledemo",
    "lib/python3.12/turtle.py",
    "lib/tcl9",
    "lib/tcl9.0",
    "lib/tk9.0",
    "lib/itcl4.3.8",
    "lib/thread3.0.6",
    "lib/libtcl9.0.so",
    "lib/libtcl9tk9.0.so",
    "lib/pkgconfig/tcl9.pc",
    "lib/pkgconfig/tk9.pc",
    "lib/pkgconfig/itcl.pc",
    "share/terminfo/t/tkterm",
]

REMOVED_GLOBS = [
    "lib/python3.12/lib-dynload/_dbm*.so",
    "lib/python3.12/lib-dynload/_tkinter*.so",
    "lib/libtcl*.so*",
    "lib/libitcl*.so*",
    "lib/pkgconfig/tcl*.pc",
    "lib/pkgconfig/tk*.pc",
    "lib/pkgconfig/itcl*.pc",
]


def _remove(path: Path) -> bool:
    if not path.exists() and not path.is_symlink():
        return False
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)
    return True


def _update_records(runtime: Path, removed: set[Path]) -> int:
    updated = 0
    for record in sorted(runtime.rglob("RECORD")):
        if not record.is_file() or record.is_symlink():
            continue
        # RECORD paths are relative to the installation root (the directory
        # containing the ``*.dist-info`` directory), not to the metadata
        # directory itself.
        base = record.parent
        if base.name.endswith((".dist-info", ".egg-info")):
            base = base.parent
        try:
            text = record.read_text(encoding="utf-8")
        except OSError:
            continue
        rows = list(csv.reader(io.StringIO(text)))
        kept: list[list[str]] = []
        changed = False
        for row in rows:
            if not row:
                continue
            rel = row[0]
            target = (base / rel).resolve()
            if target in removed or not target.exists():
                changed = True
                continue
            kept.append(row)
        if changed:
            out = io.StringIO()
            writer = csv.writer(out, lineterminator="\n")
            writer.writerows(kept)
            record.write_text(out.getvalue(), encoding="utf-8")
            updated += 1
    return updated


def sync_records(runtime: Path) -> int:
    """Remove RECORD rows whose target files no longer exist.

    This is run after pip install and after deleting local-path metadata such
    as ``direct_url.json`` so every installed ``.dist-info/RECORD`` matches the
    staged files.  Only RECORD files are rewritten; upstream files such as
    ``pip/_vendor/distlib/*.exe`` are never modified.
    """
    runtime = runtime.resolve()
    updated = 0
    for record in sorted(runtime.rglob("RECORD")):
        if not record.is_file() or record.is_symlink():
            continue
        base = record.parent
        if base.name.endswith((".dist-info", ".egg-info")):
            base = base.parent
        try:
            text = record.read_text(encoding="utf-8")
        except OSError:
            continue
        rows = list(csv.reader(io.StringIO(text)))
        kept: list[list[str]] = []
        changed = False
        for row in rows:
            if not row:
                continue
            rel = row[0]
            target = (base / rel).resolve()
            if not target.exists():
                changed = True
                continue
            kept.append(row)
        if changed:
            out = io.StringIO()
            writer = csv.writer(out, lineterminator="\n")
            writer.writerows(kept)
            record.write_text(out.getvalue(), encoding="utf-8")
            updated += 1
    return updated


def prune_runtime(stage: Path) -> list[str]:
    stage = stage.resolve()
    runtime = stage / "runtime"
    if not runtime.is_dir():
        return []
    removed: set[Path] = set()
    removed_rel: list[str] = []
    for rel in REMOVED_RELATIVE_PATHS:
        path = runtime / rel
        if _remove(path):
            removed.add(path.resolve())
            removed_rel.append(rel)
    for pattern in REMOVED_GLOBS:
        for path in sorted(runtime.glob(pattern)):
            if _remove(path):
                removed.add(path.resolve())
                removed_rel.append(path.relative_to(runtime).as_posix())
    _update_records(runtime, removed)
    return sorted(set(removed_rel))


def verify_pruned(stage: Path) -> list[str]:
    runtime = stage.resolve() / "runtime"
    violations: list[str] = []
    if not runtime.is_dir():
        return violations
    forbidden = [
        "lib/python3.12/lib-dynload/_dbm*.so",
        "lib/python3.12/lib-dynload/_tkinter*.so",
        "lib/libtcl*.so*",
        "lib/libitcl*.so*",
        "lib/tcl9",
        "lib/tcl9.0",
        "lib/tk9.0",
        "lib/itcl4.3.8",
        "lib/thread3.0.6",
        "lib/python3.12/tkinter",
        "lib/python3.12/idlelib",
        "bin/idle3",
        "bin/idle3.12",
    ]
    for pattern in forbidden:
        for path in sorted(runtime.glob(pattern)):
            violations.append(path.relative_to(runtime).as_posix())
    return violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path)
    parser.add_argument(
        "--sync-records",
        type=Path,
        metavar="RUNTIME",
        help="Remove stale RECORD rows for missing files under RUNTIME and exit.",
    )
    args = parser.parse_args(argv)
    if args.sync_records is not None:
        updated = sync_records(args.sync_records)
        print(f"Synchronized RECORD metadata in {updated} distribution(s)")
        return 0
    if args.stage is None:
        parser.error("--stage or --sync-records is required")
    removed = prune_runtime(args.stage)
    violations = verify_pruned(args.stage)
    if violations:
        print("Runtime pruning failed; forbidden files remain:")
        for item in violations:
            print(f"  {item}")
        return 1
    print(f"Pruned {len(removed)} runtime paths: {', '.join(removed)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
