#!/usr/bin/env bash
# Deandos Editor launcher: start the local editor server if needed, open browser.
set -u
PORT="${DEANDOS_EDITOR_PORT:-8802}"
DIR="$(cd "$(dirname "$0")" && pwd)"
LOG="$HOME/.local/state/deandos-editor.log"
up() { curl -fsS -o /dev/null -H "Host: 127.0.0.1:$PORT" "http://127.0.0.1:$PORT/" 2>/dev/null; }
if ! up; then
  mkdir -p "$(dirname "$LOG")"
  (cd "$DIR" && setsid nohup python3 deandos_editor.py >>"$LOG" 2>&1 &)
  for _ in $(seq 1 40); do sleep 0.5; up && break; done
fi
exec xdg-open "http://127.0.0.1:$PORT/"
