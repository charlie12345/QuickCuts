"""Generate and install a standards-compliant per-user desktop launcher."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def _desktop_string_escape(value: str) -> str:
    """Escape a Desktop Entry string value (applied before Exec quoting)."""
    out: list[str] = []
    for ch in value:
        if ch == "\\":
            out.append("\\\\")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\r":
            out.append("\\r")
        else:
            out.append(ch)
    return "".join(out)


def desktop_exec_quote(argument: str) -> str:
    """Quote one Exec argument according to the freedesktop Desktop Entry spec.

    The Exec quoting rules are applied first, then the general string-value
    escaping is applied to the complete value.  This handles spaces, quotes,
    dollar signs, backticks, backslashes and literal percent signs.
    """
    exec_escaped: list[str] = []
    for ch in argument:
        if ch == "%":
            exec_escaped.append("%%")
        elif ch == "\\":
            exec_escaped.append("\\\\")
        elif ch == '"':
            exec_escaped.append('\\"')
        elif ch == "`":
            exec_escaped.append("\\`")
        elif ch == "$":
            exec_escaped.append("\\$")
        else:
            exec_escaped.append(ch)
    quoted = '"' + "".join(exec_escaped) + '"'
    return _desktop_string_escape(quoted)


def desktop_entry_text(
    launcher: Path,
    *,
    icon: str = "quickcuts",
    name: str = "QuickCuts",
    comment: str = "Turn long videos into vertical captioned shorts",
) -> str:
    exec_value = desktop_exec_quote(str(launcher))
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={_desktop_string_escape(name)}\n"
        f"Comment={_desktop_string_escape(comment)}\n"
        f"Exec={exec_value}\n"
        f"Icon={_desktop_string_escape(icon)}\n"
        "Terminal=false\n"
        "Categories=AudioVideo;Video;\n"
        "StartupNotify=true\n"
    )


def install_desktop_entry(
    app_dir: Path,
    *,
    data_home: Path | None = None,
    launcher: Path | None = None,
    icon_source: Path | None = None,
) -> dict:
    app_dir = Path(app_dir).expanduser().resolve()
    if data_home is None:
        raw = os.environ.get("XDG_DATA_HOME")
        data_home = Path(raw).expanduser() if raw else Path.home() / ".local" / "share"
    data_home = Path(data_home).expanduser()
    apps_dir = data_home / "applications"
    icons_dir = data_home / "icons" / "hicolor" / "scalable" / "apps"
    apps_dir.mkdir(parents=True, exist_ok=True)
    icons_dir.mkdir(parents=True, exist_ok=True)

    if launcher is None:
        candidate = app_dir / "QuickCuts"
        if not candidate.is_file():
            candidate = app_dir / "scripts" / "start-quickcuts.sh"
        launcher = candidate
    launcher = Path(launcher).expanduser().resolve()

    if icon_source is None:
        icon_source = app_dir / "share" / "icons" / "hicolor" / "scalable" / "apps" / "quickcuts.svg"
    icon_dest = icons_dir / "quickcuts.svg"
    icon_installed = False
    if icon_source is not None and Path(icon_source).is_file():
        shutil.copyfile(icon_source, icon_dest)
        icon_installed = True

    desktop_path = apps_dir / "quickcuts.desktop"
    text = desktop_entry_text(launcher, icon="quickcuts")
    tmp = desktop_path.with_name(f".{desktop_path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.chmod(0o755)
    tmp.replace(desktop_path)
    return {
        "installed": True,
        "desktopFile": str(desktop_path),
        "launcher": str(launcher),
        "icon": str(icon_dest) if icon_installed else "",
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("usage: python -m clipforge_backend.desktop_entry APP_DIR [DATA_HOME]", file=sys.stderr)
        return 2
    app_dir = Path(args[0])
    data_home = Path(args[1]) if len(args) > 1 else None
    result = install_desktop_entry(app_dir, data_home=data_home)
    print(f"Installed launcher: {result['desktopFile']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
