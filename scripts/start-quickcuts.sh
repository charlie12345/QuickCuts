#!/usr/bin/env bash
# Start QuickCuts. Uses the bundled production UI when available, otherwise
# starts the Vite dev server. Safe to run repeatedly: an existing instance is
# detected and reused instead of starting a duplicate.
set -u

export PATH="$HOME/.local/bin:$HOME/.local/node/bin:/usr/local/bin:/usr/bin:/bin:$PATH"

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
BACKEND_DIR="$PROJECT_DIR/backend"
LOG_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/quickcuts"
BACKEND_LOG="$LOG_DIR/backend.log"
FRONTEND_LOG="$LOG_DIR/frontend.log"
BACKEND_PORT="${QUICKCUTS_BACKEND_PORT:-8000}"
FRONTEND_PORT="${QUICKCUTS_FRONTEND_PORT:-5173}"
BACKEND_URL="http://127.0.0.1:$BACKEND_PORT"
BACKEND_HOST="127.0.0.1"
FRONTEND_HOST="127.0.0.1"
FRONTEND_URL="http://127.0.0.1:$FRONTEND_PORT"

mkdir -p "$LOG_DIR"

notify() {
  local title="$1"
  local body="$2"
  if command -v notify-send >/dev/null 2>&1; then
    notify-send "$title" "$body" >/dev/null 2>&1 || true
  fi
}


# Production bundles ship a self-contained runtime.  Mark the process as
# packaged so user data, models and projects live under XDG data dirs rather
# than inside the application installation directory.
BUNDLED_PYTHON="$PROJECT_DIR/runtime/bin/python3.12"
if [ -x "$BUNDLED_PYTHON" ]; then
  export QUICKCUTS_PACKAGED=1
  export PYTHONNOUSERSITE=1
  export PYTHONDONTWRITEBYTECODE=1
  # Preserve projects/models from older bundles that stored data inside the
  # application directory.  Migration is copy-only and uses a persistent
  # per-component state machine (never/pending/failed/completed) so a failed
  # or interrupted migration is retried on the next launch and is visible in
  # the Storage panel with a Retry action.
  DATA_DIR="${QUICKCUTS_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/quickcuts}"
  MIGRATION_ERROR_FILE="$LOG_DIR/legacy-migration-error.txt"
  if [ -d "$PROJECT_DIR/backend/work" ] || [ -d "$PROJECT_DIR/backend/models" ] || \
     [ -f "$LOG_DIR/legacy-migration-state.json" ]; then
    if ! PYTHONPATH="$PROJECT_DIR/backend${PYTHONPATH:+:$PYTHONPATH}" \
      "$BUNDLED_PYTHON" -m clipforge_backend.legacy_migration \
        --data-dir "$DATA_DIR" \
        --state-dir "$LOG_DIR" \
        --legacy-projects "$PROJECT_DIR/backend/work" \
        --legacy-models "$PROJECT_DIR/backend/models" >/dev/null 2>&1; then
      printf '%s\n' "Could not run legacy migration helper. QuickCuts will retry on next launch." >>"$MIGRATION_ERROR_FILE"
      notify "QuickCuts could not migrate legacy data" "Legacy migration helper failed. Restart QuickCuts to retry, or use Retry in Storage."
    elif [ -s "$MIGRATION_ERROR_FILE" ]; then
      notify "QuickCuts could not migrate legacy data" "$(cat "$MIGRATION_ERROR_FILE"). Fix the problem, then use Retry in Storage or restart QuickCuts."
    fi
  fi
fi

# Prefer the bundled interpreter for helper snippets so startup never depends
# on a system Python installation.
helper_python() {
  if [ -x "$BUNDLED_PYTHON" ]; then
    "$BUNDLED_PYTHON" "$@"
  elif command -v python3 >/dev/null 2>&1; then
    python3 "$@"
  else
    return 1
  fi
}

fail() {
  echo "QuickCuts: $1" >&2
  notify "QuickCuts failed to start" "$1 See $LOG_DIR"
  exit 1
}

backend_up() {
  if command -v curl >/dev/null 2>&1 && [ -x "$(command -v curl)" ] && \
     curl -fsS --max-time 1 "$BACKEND_URL/api/health" 2>/dev/null | grep -Eq '"ok"[[:space:]]*:[[:space:]]*true'; then
    return 0
  fi
  helper_python - "$BACKEND_URL/api/health" <<'PYUP' 2>/dev/null
import json, sys, urllib.request
with urllib.request.urlopen(sys.argv[1], timeout=1) as response:
    raise SystemExit(0 if json.load(response).get("ok") is True else 1)
PYUP
}

frontend_up() {
  curl -fsS --max-time 1 "$FRONTEND_URL/" >/dev/null 2>&1
}

port_in_use() {
  local port="$1"
  if command -v ss >/dev/null 2>&1; then
    ss -ltn 2>/dev/null | awk '{print $4}' | grep -Eq "[:.]${port}$"
  else
    return 1
  fi
}

# Production mode when a built UI exists (or explicitly requested). Dev mode
# keeps the Vite hot-reload workflow.
PRODUCTION=0
if [ "${QUICKCUTS_DEV:-0}" != "1" ] && [ -f "$PROJECT_DIR/dist/index.html" ]; then
  PRODUCTION=1
fi

if [ "${QUICKCUTS_REMOTE:-0}" = "1" ]; then
  BACKEND_HOST="0.0.0.0"
  FRONTEND_HOST="0.0.0.0"
  export QUICKCUTS_REMOTE_ACCESS=1
  if [ -z "${QUICKCUTS_AUTH_TOKEN:-}" ]; then
    TOKEN_FILE="$LOG_DIR/auth-token"
    if ! QUICKCUTS_AUTH_TOKEN="$(helper_python - "$TOKEN_FILE" <<'PYTOKEN'
import os, secrets, stat, sys
path = sys.argv[1]
def fail(message):
    print(message, file=sys.stderr)
    raise SystemExit(1)
try:
    st = os.lstat(path)
except FileNotFoundError:
    st = None
except OSError as exc:
    fail(f"Could not inspect auth token file: {exc.strerror or 'error'}")
if st is not None:
    if stat.S_ISLNK(st.st_mode):
        fail("Auth token file must not be a symlink.")
    if not stat.S_ISREG(st.st_mode):
        fail("Auth token file must be a regular file.")
    if st.st_uid != os.getuid():
        fail("Auth token file must be owned by the current user.")
    if st.st_mode & 0o077:
        fail("Auth token file permissions must be owner-only (0600).")
    if st.st_nlink != 1:
        fail("Auth token file must not be hard-linked.")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            token = handle.read().strip()
    except OSError as exc:
        fail(f"Could not read auth token file: {exc.strerror or 'error'}")
    if not token or any(ch.isspace() for ch in token):
        fail("Auth token file is empty or malformed.")
    print(token)
    raise SystemExit(0)
token = secrets.token_hex(24)
flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
if hasattr(os, "O_NOFOLLOW"):
    flags |= os.O_NOFOLLOW
try:
    fd = os.open(path, flags, 0o600)
except OSError as exc:
    fail(f"Could not securely create auth token file: {exc.strerror or 'error'}")
try:
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(token)
        handle.flush()
        os.fsync(handle.fileno())
except OSError as exc:
    fail(f"Could not write auth token file: {exc.strerror or 'error'}")
print(token)
PYTOKEN
)"; then
      fail "Remote access auth token file is unsafe or unavailable: $TOKEN_FILE"
    fi
  fi
  export QUICKCUTS_AUTH_TOKEN
  TAILSCALE_IP="$(tailscale ip -4 2>/dev/null | head -n 1 || true)"
  TAILSCALE_DNS="$(tailscale status --json 2>/dev/null | helper_python -c 'import json,sys; print(json.load(sys.stdin).get("Self",{}).get("DNSName","").rstrip("."))' 2>/dev/null || true)"
  ALLOWED_HOSTS="localhost,127.0.0.1"
  ALLOWED_ORIGINS="http://localhost:$FRONTEND_PORT,http://127.0.0.1:$FRONTEND_PORT"
  if [ -n "$TAILSCALE_IP" ]; then
    ALLOWED_HOSTS="$ALLOWED_HOSTS,$TAILSCALE_IP"
    ALLOWED_ORIGINS="$ALLOWED_ORIGINS,http://$TAILSCALE_IP:$FRONTEND_PORT"
  fi
  if [ -n "$TAILSCALE_DNS" ]; then
    ALLOWED_HOSTS="$ALLOWED_HOSTS,$TAILSCALE_DNS"
    ALLOWED_ORIGINS="$ALLOWED_ORIGINS,http://$TAILSCALE_DNS:$FRONTEND_PORT"
  fi
  export QUICKCUTS_ALLOWED_HOSTS="$ALLOWED_HOSTS"
  export QUICKCUTS_ALLOWED_ORIGINS="$ALLOWED_ORIGINS"
fi

# Reuse an existing instance instead of launching a duplicate.
if backend_up; then
  if [ "$PRODUCTION" = "1" ] || frontend_up; then
    OPEN_URL="$FRONTEND_URL/"
    if [ "$PRODUCTION" = "1" ]; then OPEN_URL="$BACKEND_URL/"; fi
    DISPLAY_URL="$OPEN_URL"
    if [ "${QUICKCUTS_REMOTE:-0}" = "1" ]; then
      if [ -n "${TAILSCALE_IP:-}" ]; then
        DISPLAY_URL="http://$TAILSCALE_IP:$BACKEND_PORT/"
      else
        DISPLAY_URL="http://127.0.0.1:$BACKEND_PORT/"
      fi
      OPEN_URL="${DISPLAY_URL}#token=$QUICKCUTS_AUTH_TOKEN"
    fi
    if [ "${QUICKCUTS_NO_BROWSER:-0}" != "1" ]; then
      xdg-open "$OPEN_URL" >/dev/null 2>&1 &
    fi
    notify "QuickCuts is already running" "Open $DISPLAY_URL"
    exit 0
  fi
fi

if ! backend_up; then
  if port_in_use "$BACKEND_PORT"; then
    fail "Port $BACKEND_PORT is already in use by another application."
  fi
  # Prefer a bundled runtime (production package), then uv (dev checkout).
  if [ -x "$BUNDLED_PYTHON" ]; then
    BACKEND_CMD=("$BUNDLED_PYTHON" -m uvicorn clipforge_backend.main:app)
  elif [ -x "$PROJECT_DIR/runtime/bin/python" ]; then
    BACKEND_CMD=("$PROJECT_DIR/runtime/bin/python" -m uvicorn clipforge_backend.main:app)
  elif command -v uv >/dev/null 2>&1; then
    BACKEND_CMD=(uv run uvicorn clipforge_backend.main:app)
  else
    fail "Neither a bundled QuickCuts runtime nor uv was found. Reinstall QuickCuts or install uv."
  fi
  (
    cd "$BACKEND_DIR" || exit 1
    if [ "${QUICKCUTS_REMOTE:-0}" = "1" ]; then
      nohup "${BACKEND_CMD[@]}" --host "$BACKEND_HOST" --port "$BACKEND_PORT" \
        --no-access-log >>"$BACKEND_LOG" 2>&1 &
    else
      nohup "${BACKEND_CMD[@]}" --host "$BACKEND_HOST" --port "$BACKEND_PORT" \
        >>"$BACKEND_LOG" 2>&1 &
    fi
    echo $! >"$LOG_DIR/backend.pid"
  )
fi

if [ "$PRODUCTION" != "1" ]; then
  if ! frontend_up; then
    if port_in_use "$FRONTEND_PORT"; then
      fail "Port $FRONTEND_PORT is already in use by another application."
    fi
    command -v npm >/dev/null 2>&1 || fail "npm is required for the development frontend."
    if [ ! -d "$PROJECT_DIR/node_modules" ]; then
      (cd "$PROJECT_DIR" && npm install >>"$FRONTEND_LOG" 2>&1) || fail "Could not install frontend dependencies."
    fi
    (
      cd "$PROJECT_DIR" || exit 1
      nohup npm run dev -- --host "$FRONTEND_HOST" --port "$FRONTEND_PORT" --strictPort \
        >>"$FRONTEND_LOG" 2>&1 &
      echo $! >"$LOG_DIR/frontend.pid"
    )
  fi
fi

for _ in $(seq 1 60); do
  backend_up && break
  sleep 0.5
done
backend_up || fail "Backend did not come up. See $BACKEND_LOG"

if [ "$PRODUCTION" != "1" ]; then
  for _ in $(seq 1 60); do
    frontend_up && break
    sleep 0.5
  done
  frontend_up || fail "Frontend did not come up. See $FRONTEND_LOG"
fi

OPEN_URL="$FRONTEND_URL/"
if [ "$PRODUCTION" = "1" ]; then OPEN_URL="$BACKEND_URL/"; fi
DISPLAY_URL="$OPEN_URL"
if [ "${QUICKCUTS_REMOTE:-0}" = "1" ]; then
  if [ -n "${TAILSCALE_IP:-}" ]; then
    DISPLAY_URL="http://$TAILSCALE_IP:$BACKEND_PORT/"
  else
    DISPLAY_URL="http://127.0.0.1:$BACKEND_PORT/"
  fi
  OPEN_URL="${DISPLAY_URL}#token=$QUICKCUTS_AUTH_TOKEN"
fi

if [ "${QUICKCUTS_NO_BROWSER:-0}" != "1" ]; then
  xdg-open "$OPEN_URL" >/dev/null 2>&1 &
fi

notify "QuickCuts is running" "Open $DISPLAY_URL"
