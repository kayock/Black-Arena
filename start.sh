#!/usr/bin/env bash
# Start Black Arena. Port/host configurable via env or args.
# v0.8.5 (D19): the health check uses the Python standard library — the
# operator does not need curl installed to run Black Arena.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"
PORT="${BLACK_ARENA_PORT:-${1:-8787}}"
HOST="${BLACK_ARENA_HOST:-127.0.0.1}"
DATA="${BLACK_ARENA_DATA:-$HERE/data}"
mkdir -p "$DATA"
PIDFILE="$DATA/server.pid"
if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "Black Arena already running (pid $(cat "$PIDFILE")) at http://$HOST:$PORT"
  exit 0
fi
nohup python3 -m black_arena serve --host "$HOST" --port "$PORT" >> "$DATA/server.log" 2>&1 &
SERVER_PID=$!
echo "$SERVER_PID" > "$PIDFILE"
for i in $(seq 1 40); do
  if python3 - "$HOST" "$PORT" <<PYEOF
import sys, urllib.request
host, port = sys.argv[1], sys.argv[2]
try:
    urllib.request.urlopen(f"http://{host}:{port}/api/health", timeout=2)
except Exception:
    sys.exit(1)
sys.exit(0)
PYEOF
  then
    echo "Black Arena running (pid $SERVER_PID) at http://$HOST:$PORT  —  log: $DATA/server.log"
    exit 0
  fi
  sleep 0.25
done
echo "server did not report healthy within 10s — check $DATA/server.log" >&2
exit 1
