#!/usr/bin/env python3
"""Automated production package scan for banned engines, models, and links.

The scan checks file/directory names, installed Python distribution metadata,
and ELF DT_NEEDED native links.  QuickCuts' own Python integration modules and
manifest files are allowed because they contain integration code and pinned
metadata, not the optional engines themselves.
"""

from __future__ import annotations

import argparse
import os
import re
import struct
import sys
from pathlib import Path

BANNED_DIR_NAMES = {
    "cv2",
    "opencv",
    "opencv_python",
    "opencv-python",
    "opencv_python_headless",
    "opencv-python-headless",
    "faster_whisper",
    "faster-whisper",
    "ctranslate2",
    "onnxruntime",
    "torch",
    "torchaudio",
    "torchvision",
    "av",
    "pyav",
    "silero",
    "silero_vad",
    "silero-vad",
    "whisper",
    "openai_whisper",
    "openai-whisper",
    "scipy",
    "fonttools",
    "watchfiles",
}

BANNED_DISTRIBUTIONS = {
    "av",
    "pyav",
    "faster-whisper",
    "ctranslate2",
    "onnxruntime",
    "opencv-python",
    "opencv-python-headless",
    "opencv-contrib-python",
    "opencv-contrib-python-headless",
    "torch",
    "torchaudio",
    "torchvision",
    "openai-whisper",
    "whisper",
    "silero",
    "silero-vad",
    "onnx",
    "scipy",
    "fonttools",
    "watchfiles",
}

BANNED_BASENAME_PATTERNS = [
    re.compile(r"^(ffmpeg|ffprobe|ffplay)([-._].*)?$", re.IGNORECASE),
    re.compile(r"^libav(codec|format|filter|device|util|resample)([-._]|$)", re.IGNORECASE),
    re.compile(r"^libswscale", re.IGNORECASE),
    re.compile(r"^libswresample", re.IGNORECASE),
    re.compile(r"^libpostproc", re.IGNORECASE),
    re.compile(r"^libx264", re.IGNORECASE),
    re.compile(r"^libx265", re.IGNORECASE),
    re.compile(r"^x264", re.IGNORECASE),
    re.compile(r"^x265", re.IGNORECASE),
    re.compile(r"opencv", re.IGNORECASE),
    re.compile(r"(^|[-_.])cv2([-_.]|$)", re.IGNORECASE),
    re.compile(r"haarcascade", re.IGNORECASE),
    re.compile(r"yunet", re.IGNORECASE),
    re.compile(r"faster[-_]whisper", re.IGNORECASE),
    re.compile(r"ctranslate2", re.IGNORECASE),
    re.compile(r"onnxruntime", re.IGNORECASE),
    re.compile(r"silero", re.IGNORECASE),
    re.compile(r"pyav", re.IGNORECASE),
    re.compile(r"(^|[-_.])whisper([-_.]|$)", re.IGNORECASE),
    re.compile(r"\.onnx$", re.IGNORECASE),
    re.compile(r"\.(pt|pth|ckpt|safetensors|gguf|tflite|mlmodel)$", re.IGNORECASE),
    re.compile(r"^(model|pytorch_model).*\.bin$", re.IGNORECASE),
    re.compile(r"^libtorch", re.IGNORECASE),
    re.compile(r"^libonnxruntime", re.IGNORECASE),
    re.compile(r"^libctranslate2", re.IGNORECASE),
    re.compile(r"^libopencv", re.IGNORECASE),
    re.compile(r"^libgfortran", re.IGNORECASE),
    re.compile(r"^libquadmath", re.IGNORECASE),
    re.compile(r"^_dbm(\..*)?$", re.IGNORECASE),
    re.compile(r"^_tkinter(\..*)?$", re.IGNORECASE),
    re.compile(r"^libtcl", re.IGNORECASE),
    re.compile(r"^libtk", re.IGNORECASE),
    re.compile(r"^itcl", re.IGNORECASE),
    re.compile(r"^tcl9", re.IGNORECASE),
    re.compile(r"^tk9", re.IGNORECASE),
    re.compile(r"^thread3", re.IGNORECASE),
]

BANNED_NATIVE_PATTERN = re.compile(
    r"(^|/)("
    r"libav(codec|format|filter|device|util|resample).*|"
    r"libswscale.*|libswresample.*|libpostproc.*|"
    r"libx264.*|libx265.*|x264.*|x265.*|"
    r"libopencv.*|libonnxruntime.*|libctranslate2.*|libtorch.*|libsilero.*|"
    r"libgfortran.*|libquadmath.*|libtcl.*|libtk.*|itcl.*|"
    r".*opencv.*|.*cv2.*|.*onnxruntime.*|.*ctranslate2.*|.*torch.*|.*silero.*|"
    r".*avcodec.*|.*avformat.*|.*avutil.*|.*swscale.*|.*swresample.*"
    r")",
    re.IGNORECASE,
)

SITE_PACKAGES_CLIPFORGE = re.compile(
    r"(^|/)site-packages/clipforge_backend(/|$)"
)


def is_allowed_integration(rel: str) -> bool:
    rel = rel.replace("\\", "/")
    if SITE_PACKAGES_CLIPFORGE.search(rel):
        return rel.endswith(".py") or rel.endswith("/gpu_runtime_manifest.txt")
    if rel == "backend/clipforge_backend/gpu_runtime_manifest.txt":
        return True
    return rel.startswith("backend/clipforge_backend/") and rel.endswith(".py")


def _normalize_dist_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip()).lower()


def _banned_basename(name: str) -> str | None:
    for pattern in BANNED_BASENAME_PATTERNS:
        if pattern.search(name):
            return pattern.pattern
    return None


def _banned_native_library(name: str) -> bool:
    return bool(BANNED_NATIVE_PATTERN.search(name))


def elf_needed(path: Path) -> list[str]:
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
                sh_type = section[1]
                sh_offset = section[4]
                sh_size = section[5]
                sh_link = section[6]
                if sh_type != 6:  # SHT_DYNAMIC
                    continue
                if sh_link >= len(sections):
                    continue
                strtab = sections[sh_link]
                str_offset = strtab[4]
                str_size = strtab[5]
                handle.seek(str_offset)
                strings = handle.read(str_size)
                handle.seek(sh_offset)
                dynamic = handle.read(sh_size)
                for pos in range(0, len(dynamic) - dyn_size + 1, dyn_size):
                    tag, value = struct.unpack_from(dyn_fmt, dynamic, pos)
                    if tag == 0:  # DT_NULL
                        break
                    if tag != 1:  # DT_NEEDED
                        continue
                    end = strings.find(b"\x00", value)
                    if end == -1:
                        end = len(strings)
                    needed.append(strings[value:end].decode("utf-8", "replace"))
            return needed
    except (OSError, struct.error, ValueError):
        return []


def scan_package(stage: Path) -> list[str]:
    stage = stage.resolve()
    violations: list[str] = []
    if not stage.is_dir():
        return [f"{stage}: package stage is not a directory"]

    for current, dirnames, filenames in os.walk(stage, followlinks=False):
        current_path = Path(current)
        rel_dir = current_path.relative_to(stage).as_posix()
        for name in list(dirnames):
            rel = name if rel_dir == "." else f"{rel_dir}/{name}"
            if is_allowed_integration(rel):
                continue
            if name.lower() in BANNED_DIR_NAMES or _banned_basename(name):
                violations.append(f"{rel}: banned directory/name")
                dirnames.remove(name)
                continue
            path = current_path / name
            if path.is_symlink():
                target = os.readlink(path)
                if _banned_basename(name) or _banned_basename(Path(target).name):
                    violations.append(f"{rel}: banned symlink target {target}")

        for name in sorted(filenames):
            path = current_path / name
            rel = name if rel_dir == "." else f"{rel_dir}/{name}"
            if is_allowed_integration(rel):
                continue
            if path.is_symlink():
                target = os.readlink(path)
                if _banned_basename(name) or _banned_basename(Path(target).name):
                    violations.append(f"{rel}: banned symlink target {target}")
                continue
            if name.lower() in BANNED_DIR_NAMES or _banned_basename(name):
                violations.append(f"{rel}: banned file name")
                continue

            # Installed Python distribution metadata.
            if name in {"METADATA", "PKG-INFO"} and (
                ".dist-info" in rel or ".egg-info" in rel
            ):
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    text = ""
                for line in text.splitlines():
                    if line.lower().startswith("name:"):
                        dist_name = _normalize_dist_name(line.split(":", 1)[1])
                        if dist_name in BANNED_DISTRIBUTIONS:
                            violations.append(
                                f"{rel}: banned Python distribution {dist_name}"
                            )
                        break

            # Native ELF links.
            try:
                with path.open("rb") as handle:
                    magic = handle.read(4)
            except OSError:
                magic = b""
            if magic == b"\x7fELF":
                for needed in elf_needed(path):
                    if _banned_native_library(needed):
                        violations.append(
                            f"{rel}: banned native link {needed}"
                        )

    return sorted(set(violations))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path)
    args = parser.parse_args(argv)
    violations = scan_package(args.stage)
    if violations:
        print("Production package scan FAILED:", file=sys.stderr)
        for violation in violations:
            print(f"  {violation}", file=sys.stderr)
        return 1
    print(f"Production package scan passed: {args.stage}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
