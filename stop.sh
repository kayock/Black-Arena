#!/usr/bin/env bash
# Stop Black Arena gracefully (v0.8.5, D19).
# SIGTERM triggers Black Arena's ordered shutdown: match runners persist
# recoverable state and drain inference workers before the database closes.
# SIGKILL is only used if the graceful drain does not finish in time.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${BLACK_ARENA_DATA:-$HERE/data}"
PIDFILE="$DATA/server.pid"
GRACE_SECONDS="${BLACK_ARENA_STOP_GRACE:-30}"
if [ -f "$PIDFILE" ]; then
  PID=$(cat "$PIDFILE")
  rc=0
  python3 "$HERE/black_arena/process_guard.py" "$PID" "$HERE" "$DATA" || rc=$?
  if [ "$rc" -ne 0 ] && [ "$rc" -ne 1 ]; then
    echo "PID ownership uncertain; refusing to signal process" >&2
    exit 1
  fi
  if [ "$rc" -eq 0 ]; then
    kill "$PID"
    waited=0
    while python3 "$HERE/black_arena/process_guard.py" "$PID" "$HERE" "$DATA"; do
      if [ "$waited" -ge "$((GRACE_SECONDS * 4))" ]; then
        echo "graceful drain exceeded ${GRACE_SECONDS}s — sending SIGKILL; persistence is not guaranteed" >&2
        if python3 "$HERE/black_arena/process_guard.py" "$PID" "$HERE" "$DATA"; then
          kill -9 "$PID" 2>/dev/null || true
        fi
        break
      fi
      sleep 0.25
      waited=$((waited + 1))
    done
    echo "Black Arena stopped (pid $PID, waited $((waited / 4))s)"
  else
    echo "stale pidfile; process $PID not running"
  fi
  rm -f "$PIDFILE"
else
  echo "no pidfile at $PIDFILE — is it running?"
fi
