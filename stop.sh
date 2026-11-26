#!/usr/bin/env bash
# Stop Black Arena.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${BLACK_ARENA_DATA:-$HERE/data}"
PIDFILE="$DATA/server.pid"
if [ -f "$PIDFILE" ]; then
  PID=$(cat "$PIDFILE")
  if kill -0 "$PID" 2>/dev/null; then
    kill "$PID"
    for i in $(seq 1 20); do kill -0 "$PID" 2>/dev/null || break; sleep 0.25; done
    kill -9 "$PID" 2>/dev/null || true
    echo "Black Arena stopped (pid $PID)"
  else
    echo "stale pidfile; process $PID not running"
  fi
  rm -f "$PIDFILE"
else
  echo "no pidfile at $PIDFILE — is it running?"
fi
