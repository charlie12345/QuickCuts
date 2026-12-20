from __future__ import annotations

import csv
import io
from pathlib import Path

from test_native_licensing import load_tool


def _write(path: Path, content: str | bytes = "x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")


def test_prune_runtime_removes_unused_components_and_updates_record(tmp_path):
    tool = load_tool("package_runtime")
    stage = tmp_path / "stage"
    runtime = stage / "runtime"
    site = runtime / "lib" / "python3.12" / "site-packages"
    dist = site / "pip-26.2.1.dist-info"
    _write(runtime / "bin" / "python3.12", b"python")
    _write(runtime / "bin" / "idle3", "#!/bin/sh\n")
    _write(runtime / "bin" / "idle3.12", "#!/bin/sh\n")
    _write(runtime / "lib" / "python3.12" / "lib-dynload" / "_dbm.cpython-312-x86_64-linux-gnu.so", b"dbm")
    _write(runtime / "lib" / "python3.12" / "lib-dynload" / "_tkinter.cpython-312-x86_64-linux-gnu.so", b"tk")
    _write(runtime / "lib" / "python3.12" / "lib-dynload" / "_crypt.cpython-312-x86_64-linux-gnu.so", b"crypt")
    _write(runtime / "lib" / "python3.12" / "tkinter" / "__init__.py", "")
    _write(runtime / "lib" / "python3.12" / "idlelib" / "__init__.py", "")
    _write(runtime / "lib" / "python3.12" / "dbm" / "__init__.py", "")
    _write(runtime / "lib" / "python3.12" / "turtle.py", "")
    _write(runtime / "lib" / "tcl9.0" / "init.tcl", "")
    _write(runtime / "lib" / "tk9.0" / "tk.tcl", "")
    _write(runtime / "lib" / "itcl4.3.8" / "x", "")
    _write(runtime / "lib" / "thread3.0.6" / "x", "")
    _write(runtime / "lib" / "libtcl9.0.so", b"tcl")
    _write(runtime / "lib" / "libtcl9tk9.0.so", b"tk")
    _write(runtime / "lib" / "pkgconfig" / "tcl9.pc", "")
    _write(runtime / "share" / "terminfo" / "t" / "tkterm", "")
    _write(dist / "METADATA", "Name: pip\nVersion: 26.2.1\n")
    _write(dist / "top_level.txt", "pip\n")
    record = dist / "RECORD"
    rows = [
        ["pip-26.2.1.dist-info/METADATA", "sha256=abc", "10"],
        ["pip-26.2.1.dist-info/top_level.txt", "sha256=def", "5"],
        ["../../../bin/idle3", "", ""],
        ["../../../lib/python3.12/lib-dynload/_dbm.cpython-312-x86_64-linux-gnu.so", "", ""],
        ["pip-26.2.1.dist-info/RECORD", "", ""],
    ]
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(rows)
    record.write_text(out.getvalue(), encoding="utf-8")

    removed = tool.prune_runtime(stage)

    assert "bin/idle3" in removed
    assert "lib/python3.12/lib-dynload/_dbm.cpython-312-x86_64-linux-gnu.so" in removed
    assert not (runtime / "bin" / "idle3").exists()
    assert not (runtime / "lib" / "libtcl9.0.so").exists()
    assert not (runtime / "lib" / "python3.12" / "tkinter").exists()
    assert (runtime / "bin" / "python3.12").exists()
    assert (runtime / "lib" / "python3.12" / "lib-dynload" / "_crypt.cpython-312-x86_64-linux-gnu.so").exists()
    assert tool.verify_pruned(stage) == []

    kept = list(csv.reader(io.StringIO(record.read_text(encoding="utf-8"))))
    names = [row[0] for row in kept]
    assert "pip-26.2.1.dist-info/METADATA" in names
    assert "pip-26.2.1.dist-info/top_level.txt" in names
    assert "pip-26.2.1.dist-info/RECORD" in names
    assert "../../../bin/idle3" not in names
    assert not any("_dbm" in name for name in names)


def test_prune_runtime_is_idempotent_and_does_not_touch_other_dirs(tmp_path):
    tool = load_tool("package_runtime")
    stage = tmp_path / "stage"
    runtime = stage / "runtime"
    outside = tmp_path / "outside" / "idle3"
    _write(outside, "keep")
    _write(runtime / "bin" / "idle3", "remove")
    assert tool.prune_runtime(stage) == ["bin/idle3"]
    assert tool.prune_runtime(stage) == []
    assert outside.read_text(encoding="utf-8") == "keep"


def test_pyproject_package_data_includes_caption_fonts():
    root = Path(__file__).resolve().parents[2]
    pyproject = (root / "backend" / "pyproject.toml").read_text(encoding="utf-8")
    assert 'assets/*.ttf' in pyproject
    assert (root / "backend" / "clipforge_backend" / "assets" / "InterVariable.ttf").is_file()
    assert (root / "backend" / "clipforge_backend" / "assets" / "DejaVuSansMono.ttf").is_file()


def test_sync_records_removes_deleted_direct_url_and_missing_rows(tmp_path):
    tool = load_tool("package_runtime")
    runtime = tmp_path / "runtime"
    site = runtime / "lib" / "python3.12" / "site-packages"
    dist = site / "example-1.0.dist-info"
    _write(dist / "METADATA", "Name: example\nVersion: 1.0\n")
    _write(dist / "direct_url.json", "{}")
    _write(site / "example" / "__init__.py", "")
    record = dist / "RECORD"
    rows = [
        ["example-1.0.dist-info/METADATA", "sha256=a", "1"],
        ["example-1.0.dist-info/direct_url.json", "sha256=b", "2"],
        ["example/__init__.py", "sha256=c", "0"],
        ["example/missing.py", "sha256=d", "0"],
        ["example-1.0.dist-info/RECORD", "", ""],
    ]
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(rows)
    record.write_text(out.getvalue(), encoding="utf-8")
    (dist / "direct_url.json").unlink()

    updated = tool.sync_records(runtime)
    assert updated == 1
    kept = [row[0] for row in csv.reader(io.StringIO(record.read_text(encoding="utf-8")))]
    assert "example-1.0.dist-info/METADATA" in kept
    assert "example/__init__.py" in kept
    assert "example-1.0.dist-info/RECORD" in kept
    assert "example-1.0.dist-info/direct_url.json" not in kept
    assert "example/missing.py" not in kept
    assert tool.sync_records(runtime) == 0
