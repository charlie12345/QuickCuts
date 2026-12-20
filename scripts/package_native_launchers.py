#!/usr/bin/env python3
"""Rewrite pip-generated runtime/bin launchers to be relocatable.

pip writes console-script launchers with an absolute shebang pointing at the
build-time runtime path (or a shell wrapper for long paths).  This module
replaces those launchers with a POSIX shell/Python polyglot trampoline that
resolves the sibling bundled ``python3.12`` relative to the launcher itself,
including paths containing spaces.  It also updates the owning dist-info
RECORD hashes/sizes so installed metadata remains accurate.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
from pathlib import Path

TRAMPOLINE = (
    "#!/bin/sh\n"
    "'''exec' \"$(CDPATH= cd -- \"$(dirname -- \"$(command -v \"$0\" 2>/dev/null || printf '%s' \"$0\")\")\" && pwd)/python3.12\" \"$0\" \"$@\"\n"
    "' '''\n"
)


def _record_digest(data: bytes) -> str:
    digest = hashlib.sha256(data).digest()
    return "sha256=" + base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _update_records(stage: Path, script_name: str, data: bytes) -> int:
    updated = 0
    site_packages = list((stage / "runtime" / "lib").glob("python*/site-packages"))
    candidates = {
        f"../../../bin/{script_name}",
        f"../../bin/{script_name}",
        f"bin/{script_name}",
    }
    digest = _record_digest(data)
    size = str(len(data))
    for site in site_packages:
        for record in site.glob("*.dist-info/RECORD"):
            try:
                lines = record.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            changed = False
            new_lines: list[str] = []
            for line in lines:
                parts = line.split(",")
                if len(parts) >= 3 and parts[0] in candidates:
                    parts[1] = digest
                    parts[2] = size
                    new_lines.append(",".join(parts))
                    changed = True
                else:
                    new_lines.append(line)
            if changed:
                record.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
                updated += 1
    return updated


def _rewrite_script(text: str) -> str | None:
    lines = text.splitlines(keepends=True)
    if not lines or not lines[0].startswith("#!"):
        return None
    first = lines[0].strip()
    if first == "#!/bin/sh":
        head = "".join(lines[:8])
        if "'''exec'" not in head:
            return None
        for index, line in enumerate(lines[:8]):
            if line.strip() == "' '''":
                return TRAMPOLINE + "".join(lines[index + 1 :])
        return None
    if "python" in first.lower():
        return TRAMPOLINE + "".join(lines[1:])
    return None


def rewrite_launchers(stage: Path) -> list[str]:
    stage = stage.resolve()
    bin_dir = stage / "runtime" / "bin"
    rewritten: list[str] = []
    if not bin_dir.is_dir():
        return rewritten
    for path in sorted(bin_dir.iterdir()):
        if not path.is_file() or path.is_symlink():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        new_text = _rewrite_script(text)
        if new_text is None or new_text == text:
            continue
        data = new_text.encode("utf-8")
        path.write_bytes(data)
        _update_records(stage, path.name, data)
        rewritten.append(path.name)
    return rewritten


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", required=True, type=Path)
    args = parser.parse_args(argv)
    rewritten = rewrite_launchers(args.stage)
    print(f"Rewrote {len(rewritten)} runtime launchers: {', '.join(rewritten)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
