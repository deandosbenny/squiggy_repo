#!/usr/bin/env bash
# Open Squiggy v6 (the image studio, formerly Taste Ranker): start the local server if it is not running, then open the browser.
set -u
PORT="${TASTE_APP_PORT:-8799}"
DIR="$(cd "$(dirname "$0")" && pwd)"
LOG="$HOME/.local/state/taste-app.log"
up() { curl -fsS -o /dev/null -H "Host: 127.0.0.1:$PORT" "http://127.0.0.1:$PORT/" 2>/dev/null; }
if ! up; then
  mkdir -p "$(dirname "$LOG")"
  (cd "$DIR" && setsid nohup python3 taste_app.py serve >>"$LOG" 2>&1 &)
  for _ in $(seq 1 40); do sleep 0.5; up && break; done
fi
exec xdg-open "http://127.0.0.1:$PORT/v6"
