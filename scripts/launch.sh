#!/usr/bin/env bash
# Local label runtime for macOS and Linux. Optional legacy hosted deployment:
# ./scripts/launch.sh --deployment [--no-app|--stop]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if [[ "${1:-}" == "--deployment" ]]; then
  shift
  exec bash "$ROOT/scripts/launch-deployment.sh" "$@"
fi
STOP=0; NO_APP=0; NO_BUILD=0
for arg in "$@"; do
  case "$arg" in
    --stop) STOP=1;;
    --no-app) NO_APP=1;;
    --no-build) NO_BUILD=1;;
    *) echo "Unknown option: $arg" >&2; exit 2;;
  esac
done

# Treat .env as literal settings, including paths with spaces. Existing caller
# settings take precedence. Never source arbitrary shell commands from .env.
if [[ -f "$ROOT/.env" ]]; then
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%$'\r'}"
    if [[ "$line" =~ ^[[:space:]]*([A-Za-z_][A-Za-z0-9_]*)[[:space:]]*=(.*)$ ]]; then
      name="${BASH_REMATCH[1]}"; value="${BASH_REMATCH[2]}"
      if [[ -z "${!name+x}" ]]; then
        value="${value%\"}"; value="${value#\"}"
        value="${value%\'}"; value="${value#\'}"
        export "$name=$value"
      fi
    fi
  done < "$ROOT/.env"
fi
if [[ -n "${AI_RECORD_LABEL_DATA:-}" ]]; then
  DATA_DIR="$AI_RECORD_LABEL_DATA"
elif [[ "$(uname)" == Darwin ]]; then
  DATA_DIR="$HOME/Library/Application Support/ai-record-label"
else
  DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/ai-record-label"
fi
mkdir -p "$DATA_DIR/inbox"
DATA_DIR="$(cd "$DATA_DIR" && pwd)"
export AI_RECORD_LABEL_DATA="$DATA_DIR"
if [[ -f "$DATA_DIR/provider.env" ]]; then
  while IFS= read -r line || [[ -n "$line" ]]; do
    if [[ "$line" =~ ^(OPENROUTER_API_KEY|ELEVENLABS_API_KEY|FISH_API_KEY)=(.+)$ ]]; then
      export "${BASH_REMATCH[1]}=${BASH_REMATCH[2]}"
    fi
  done < "$DATA_DIR/provider.env"
fi
export API_PORT="${PORT:-${API_PORT:-8086}}"
export API_BIND_HOST="${API_BIND_HOST:-127.0.0.1}"
DB_FILE="$DATA_DIR/hermes.db"
cd "$ROOT"

# Only stop a process whose command still belongs to this checkout/data set.
stop_service() {
  local file="$DATA_DIR/.$1.pid" expected="$2" pid command
  [[ -f "$file" ]] || return 0
  read -r pid < "$file"
  if [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null; then
    command="$(ps -p "$pid" -o args=)"
    if [[ "$command" != *"$ROOT"* || "$command" != *"$expected"* ]]; then
      echo "Refusing to stop another process recorded in $file" >&2; return 1
    fi
    kill "$pid"
    for _ in 1 2 3 4 5; do
      kill -0 "$pid" 2>/dev/null || break
      sleep 1
    done
  fi
  rm -f "$file"
}
if (( STOP )); then
  stop_service api http_api.py
  stop_service watcher file_watcher.watcher
  echo "AI Record Label stopped."
  exit 0
fi

if [[ ! -x "$ROOT/.venv/bin/python" ]]; then
  command -v uv >/dev/null || { echo "Install uv first: https://docs.astral.sh/uv/getting-started/installation/" >&2; exit 1; }
  uv sync --python 3.12 --project "$ROOT"
fi
PYTHON="$ROOT/.venv/bin/python"
if [[ -z "${OPENROUTER_API_KEY:-}" ]]; then
  echo "OpenRouter key is required for AI reviews. Connect OpenRouter in Settings before submitting music, then restart Hermes."
fi
"$PYTHON" "$ROOT/scripts/migrate_db.py" "$DB_FILE"
"$PYTHON" "$ROOT/scripts/seed_demo.py" "$DB_FILE"
if (( ! NO_BUILD )); then
  command -v npm >/dev/null || { echo "Install Node.js LTS (including npm) to build the app." >&2; exit 1; }
  (
    cd "$ROOT/desktop-app"
    [[ -d node_modules ]] || npm ci
    npm run build
  )
fi
WATCH_DIR="${WATCH_FOLDER:-$DATA_DIR/inbox}"
[[ -d "$WATCH_DIR" ]] || { echo "Watch folder does not exist: $WATCH_DIR" >&2; exit 1; }
stop_service api http_api.py
stop_service watcher file_watcher.watcher
if curl -fsS --max-time 2 "http://127.0.0.1:$API_PORT/health" >/dev/null 2>&1; then
  echo "API port $API_PORT is already serving an application. Choose a free API_PORT." >&2; exit 1
fi
nohup "$PYTHON" -m file_watcher.watcher "$WATCH_DIR" "$DB_FILE" >> "$DATA_DIR/watcher.log" 2>&1 &
echo "$!" > "$DATA_DIR/.watcher.pid"
nohup "$PYTHON" "$ROOT/http_api.py" >> "$DATA_DIR/api.log" 2>&1 &
echo "$!" > "$DATA_DIR/.api.pid"
READY=0
for _ in {1..40}; do
  if curl -fsS --max-time 2 "http://127.0.0.1:$API_PORT/health" >/dev/null 2>&1; then READY=1; break; fi
  kill -0 "$(cat "$DATA_DIR/.api.pid")" 2>/dev/null || break
  sleep 0.25
done
if (( ! READY )) || ! kill -0 "$(cat "$DATA_DIR/.watcher.pid")" 2>/dev/null; then
  stop_service api http_api.py; stop_service watcher file_watcher.watcher
  echo "Startup failed. Check $DATA_DIR/api.log and watcher.log." >&2; exit 1
fi
URL="http://localhost:$API_PORT/"
if (( ! NO_APP )); then
  if [[ "$(uname)" == Darwin ]]; then open "$URL" || true
  elif command -v xdg-open >/dev/null; then xdg-open "$URL" >/dev/null 2>&1 || true; fi
fi
printf 'AI Record Label is running.\n  App: %s\n  Data: %s\n  Stop: %s --stop\n' "$URL" "$DATA_DIR" "$0"
