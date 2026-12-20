#!/usr/bin/env python3
"""Create the matching QuickCuts source archive from a strict safe allowlist.

The archive is intentionally built from project source paths only.  It never
walks the repository wholesale, so user media, model caches, virtual
environments, node_modules, build output, local configuration, credentials,
and .git cannot leak into a production package.
"""

from __future__ import annotations

import argparse
import gzip
import os
import re
import subprocess
import sys
import tarfile
from pathlib import Path

ALLOWED_FILES = {
    ".gitignore",
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
    "DEPENDENCIES.md",
    "SECURITY.md",
    "CONTRIBUTING.md",
    "README.md",
    "package.json",
    "package-lock.json",
    "index.html",
    "tsconfig.json",
    "tsconfig.app.json",
    "tsconfig.node.json",
    "vite.config.ts",
    "backend/pyproject.toml",
    "backend/uv.lock",
    "backend/.gitignore",
}

ALLOWED_EXACT_FILES = {
    "public/quickcuts-icon.svg",
    "public/demo/demo-short.mp4",
    "docs/screenshots/import.png",
    "docs/screenshots/results.png",
    "docs/screenshots/engines.png",
}

# Directory prefix -> allowed file suffixes.  Only these directories are
# walked, and only files with these suffixes are included.
ALLOWED_DIRS: dict[str, set[str]] = {
    "src": {".ts", ".tsx", ".css", ".json", ".svg"},
    "scripts": {".sh", ".py"},
    "docs": {".md"},
    ".github": {".yml", ".yaml", ".md"},
    "licenses": {".txt", ".md"},
    "backend/clipforge_backend": {".py", ".txt", ".ttf", ".md"},
    "backend/tests": {".py"},
    "backend/scripts": {".py"},
}

BANNED_COMPONENTS = {
    ".git",
    ".superpowers",
    "node_modules",
    "dist",
    "dist-package",
    "dist-ssr",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "work",
    "models",
    "build",
    "coverage",
    ".vite",
}

BANNED_SUFFIXES = {
    ".pyc",
    ".pyo",
    ".onnx",
    ".pt",
    ".pth",
    ".ckpt",
    ".safetensors",
    ".gguf",
    ".tflite",
    ".mlmodel",
    ".bin",
    ".so",
    ".dll",
    ".dylib",
    ".mp4",
    ".mov",
    ".mkv",
    ".webm",
    ".wav",
    ".mp3",
    ".m4a",
    ".flac",
    ".ogg",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".pdf",
    ".zip",
    ".tar",
    ".gz",
    ".xz",
    ".whl",
    ".egg",
}

BANNED_BASENAMES = {
    ".env",
    "credentials",
    "credentials.json",
    "secrets.json",
    "id_rsa",
    "id_ed25519",
}


def _is_banned_name(name: str) -> bool:
    lowered = name.lower()
    if lowered in BANNED_BASENAMES:
        return True
    if lowered.startswith(".env"):
        return True
    if lowered.endswith(".egg-info"):
        return True
    return False


def _allowed_file(rel: str, suffix: str) -> bool:
    if rel in ALLOWED_FILES or rel in ALLOWED_EXACT_FILES:
        return True
    for directory, suffixes in ALLOWED_DIRS.items():
        if rel.startswith(directory + "/"):
            if suffix.lower() in suffixes:
                return True
    return False


TEXT_SUFFIXES = {
    ".md", ".txt", ".py", ".sh", ".ts", ".tsx", ".css", ".json", ".svg",
    ".toml", ".lock", ".yml", ".yaml", ".html", ".gitignore",
}

PRIVACY_PATTERNS = [
    re.compile(r"/home/(?!user(?:/|$))[A-Za-z0-9._-]+"),
    re.compile(r"/Users/(?!user(?:/|$))[A-Za-z0-9._-]+"),
    re.compile(r"/run/media/[A-Za-z0-9._-]+"),
    re.compile(r"/tmp/" + "opencode"),
    re.compile(r"[A-Za-z]:\\Users\\[A-Za-z0-9._-]+"),
]

CREDENTIAL_PATTERNS = [
    re.compile(r"-----BEGIN " + r"(?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{35}"),
]


def _scan_text(rel: str, text: str) -> list[str]:
    violations: list[str] = []
    for pattern in PRIVACY_PATTERNS:
        if pattern.search(text):
            violations.append(f"{rel}: host-specific path or identifier ({pattern.pattern})")
    for pattern in CREDENTIAL_PATTERNS:
        if pattern.search(text):
            violations.append(f"{rel}: possible credential ({pattern.pattern})")
    return violations


def _safe_member_name(name: str) -> bool:
    if not name or name.startswith("/") or "\\" in name or "\x00" in name:
        return False
    parts = Path(name).parts
    if not parts or any(part in {"", ".", ".."} for part in parts):
        return False
    return True


def _allowed_archive_rel(rel: str) -> bool:
    if rel in ALLOWED_FILES or rel in ALLOWED_EXACT_FILES:
        return True
    suffix = Path(rel).suffix.lower()
    if suffix in BANNED_SUFFIXES:
        return False
    return _allowed_file(rel, suffix)


def scan_source_archive(archive: Path) -> list[str]:
    """Scan a source tarball for privacy leaks, credentials, and unsafe paths."""
    archive = archive.resolve()
    violations: list[str] = []
    try:
        tar = tarfile.open(archive, "r:gz")
    except (OSError, tarfile.TarError) as exc:
        return [f"{archive}: cannot read source archive: {exc}"]
    with tar:
        for member in tar.getmembers():
            name = member.name
            if not _safe_member_name(name):
                violations.append(f"{name}: unsafe archive path")
                continue
            if member.issym() or member.islnk():
                violations.append(f"{name}: links are not allowed in source archive")
                continue
            if not member.isfile():
                violations.append(f"{name}: non-regular archive member")
                continue
            parts = Path(name).parts
            if len(parts) < 2:
                violations.append(f"{name}: missing archive prefix")
                continue
            rel = Path(*parts[1:]).as_posix()
            if any(part in BANNED_COMPONENTS for part in Path(rel).parts):
                violations.append(f"{rel}: disallowed component in source archive")
                continue
            if _is_banned_name(Path(rel).name):
                violations.append(f"{rel}: disallowed file name in source archive")
                continue
            if not _allowed_archive_rel(rel):
                violations.append(f"{rel}: file is not on the source allowlist")
                continue
            if Path(rel).suffix.lower() in TEXT_SUFFIXES or Path(rel).name in {".gitignore"}:
                handle = tar.extractfile(member)
                if handle is None:
                    violations.append(f"{rel}: unreadable archive member")
                    continue
                text = handle.read().decode("utf-8", "replace")
                violations.extend(_scan_text(rel, text))
    return sorted(set(violations))


def scan_source_tree(root: Path) -> list[str]:
    """Scan allowlisted source files for host paths and credentials."""
    root = root.resolve()
    violations: list[str] = []
    for path in collect_source_files(root):
        rel = path.relative_to(root).as_posix()
        if path.suffix.lower() not in TEXT_SUFFIXES and path.name != ".gitignore":
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        violations.extend(_scan_text(rel, text))
    return sorted(set(violations))


def collect_source_files(root: Path) -> list[Path]:
    root = root.resolve()
    collected: list[Path] = []

    for rel in sorted(ALLOWED_FILES | ALLOWED_EXACT_FILES):
        path = root / rel
        if not path.exists():
            continue
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Refusing non-regular allowlisted file: {rel}")
        if not path.resolve().is_relative_to(root):
            raise ValueError(f"Allowlisted path escapes root: {rel}")
        collected.append(path)

    for directory in sorted(ALLOWED_DIRS):
        base = root / directory
        if not base.exists():
            continue
        if base.is_symlink() or not base.is_dir():
            raise ValueError(f"Refusing non-directory allowlisted path: {directory}")
        for current, dirnames, filenames in os.walk(base, followlinks=False):
            current_path = Path(current)
            rel_dir = current_path.relative_to(root)
            # Prune banned or hidden directories before descending.
            dirnames[:] = sorted(
                name
                for name in dirnames
                if name not in BANNED_COMPONENTS
                and (not name.startswith(".") or name == ".github")
                and not _is_banned_name(name)
            )
            for name in sorted(filenames):
                path = current_path / name
                rel = (rel_dir / name).as_posix()
                if any(part in BANNED_COMPONENTS for part in Path(rel).parts):
                    continue
                if _is_banned_name(name):
                    continue
                if path.is_symlink():
                    raise ValueError(f"Refusing symlink in source tree: {rel}")
                if not path.is_file():
                    continue
                suffix = path.suffix.lower()
                if suffix in BANNED_SUFFIXES:
                    continue
                if not _allowed_file(rel, suffix):
                    continue
                if not path.resolve().is_relative_to(root):
                    raise ValueError(f"Source path escapes root: {rel}")
                collected.append(path)

    # Deduplicate while preserving deterministic order.
    unique = {path.relative_to(root).as_posix(): path for path in collected}
    return [unique[key] for key in sorted(unique)]


def find_unallowlisted_source_files(root: Path) -> list[str]:
    """Return non-ignored project files omitted by the source allowlist.

    This guards AGPLv3 Corresponding Source completeness for forks that add
    source files outside the allowlisted directories or suffixes.  When the
    tree is a Git checkout, tracked and untracked-but-not-ignored files are
    considered so local ignored files do not create false positives.
    """
    root = root.resolve()
    candidates: list[str] = []
    git_dir = root / ".git"
    if git_dir.exists():
        try:
            proc = subprocess.run(
                [
                    "git",
                    "-C",
                    str(root),
                    "ls-files",
                    "-z",
                    "--cached",
                    "--others",
                    "--exclude-standard",
                ],
                capture_output=True,
                check=False,
            )
            if proc.returncode == 0:
                candidates = [
                    item.decode("utf-8", "replace")
                    for item in proc.stdout.split(b"\x00")
                    if item
                ]
        except OSError:
            candidates = []
    if not candidates:
        for current, dirnames, filenames in os.walk(root, followlinks=False):
            current_path = Path(current)
            rel_dir = current_path.relative_to(root)
            dirnames[:] = sorted(
                name
                for name in dirnames
                if name not in BANNED_COMPONENTS
                and (not name.startswith(".") or name == ".github")
                and not _is_banned_name(name)
            )
            for name in sorted(filenames):
                if name.startswith(".") and name not in {".gitignore"}:
                    continue
                candidates.append((rel_dir / name).as_posix())

    unallowlisted: list[str] = []
    for rel in sorted(set(candidates)):
        path = root / rel
        parts = Path(rel).parts
        if not parts:
            continue
        if any(part in BANNED_COMPONENTS for part in parts):
            continue
        if any(_is_banned_name(part) for part in parts):
            continue
        if path.is_symlink() or not path.is_file():
            continue
        suffix = path.suffix.lower()
        if suffix in BANNED_SUFFIXES:
            continue
        if not _allowed_file(rel, suffix):
            unallowlisted.append(rel)
    return sorted(set(unallowlisted))


def build_source_tar(
    root: Path,
    output: Path,
    *,
    prefix: str = "quickcuts-source",
) -> list[str]:
    root = root.resolve()
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    files = collect_source_files(root)
    epoch = int(os.environ.get("SOURCE_DATE_EPOCH", "0") or "0")
    members: list[str] = []

    with output.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=epoch) as gz:
            with tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tar:
                for path in files:
                    rel = path.relative_to(root).as_posix()
                    info = tar.gettarinfo(str(path), arcname=f"{prefix}/{rel}")
                    info.uid = 0
                    info.gid = 0
                    info.uname = ""
                    info.gname = ""
                    info.mtime = epoch
                    # Keep executable bits for scripts/launchers, normalize the rest.
                    info.mode = 0o755 if (path.stat().st_mode & 0o111) else 0o644
                    with path.open("rb") as handle:
                        tar.addfile(info, handle)
                    members.append(rel)
    violations = scan_source_archive(output)
    if violations:
        raise ValueError(
            "Source archive failed privacy/credential scan:\n" + "\n".join(violations)
        )
    return members


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--prefix", default="quickcuts-source")
    parser.add_argument("--scan-tree", type=Path, metavar="ROOT")
    parser.add_argument("--scan-archive", type=Path, metavar="ARCHIVE")
    parser.add_argument("--check-completeness", type=Path, metavar="ROOT")
    args = parser.parse_args(argv)
    if args.check_completeness:
        missing = find_unallowlisted_source_files(args.check_completeness)
        if missing:
            print("Source completeness check FAILED:", file=sys.stderr)
            for rel in missing:
                print(f"  {rel}: not included by the source allowlist", file=sys.stderr)
            return 1
        print(f"Source completeness check passed: {args.check_completeness}")
        return 0
    if args.scan_tree:
        violations = scan_source_tree(args.scan_tree)
        if violations:
            print("Source tree scan FAILED:", file=sys.stderr)
            for violation in violations:
                print(f"  {violation}", file=sys.stderr)
            return 1
        print(f"Source tree scan passed: {args.scan_tree}")
        return 0
    if args.scan_archive:
        violations = scan_source_archive(args.scan_archive)
        if violations:
            print("Source archive scan FAILED:", file=sys.stderr)
            for violation in violations:
                print(f"  {violation}", file=sys.stderr)
            return 1
        print(f"Source archive scan passed: {args.scan_archive}")
        return 0
    if not args.root or not args.output:
        parser.error("--root and --output are required unless scanning")
    members = build_source_tar(args.root, args.output, prefix=args.prefix)
    print(f"Wrote {args.output} with {len(members)} source files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
