#!/usr/bin/env bash
# Install a per-user desktop launcher for this QuickCuts bundle.
set -euo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
PYTHON_BIN="$APP_DIR/runtime/bin/python3.12"
if [ ! -x "$PYTHON_BIN" ]; then
  PYTHON_BIN="$(command -v python3 || true)"
fi
if [ -z "$PYTHON_BIN" ]; then
  echo "QuickCuts runtime Python was not found; cannot install launcher." >&2
  exit 1
fi
PYTHONPATH="$APP_DIR/backend${PYTHONPATH:+:$PYTHONPATH}" \
  "$PYTHON_BIN" -m clipforge_backend.desktop_entry "$APP_DIR" "$@"
