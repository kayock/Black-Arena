#!/usr/bin/env bash
# Black Arena installer — Ubuntu Linux primary target.
# Zero third-party runtime dependencies: Python 3.9+ standard library only.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"

bold() { printf '\033[1m%s\033[0m\n' "$*"; }
ok()   { printf '  \033[32m✔\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
fail() { printf '  \033[31m✘\033[0m %s\n' "$*"; exit 1; }

BA_VERSION="$(python3 -c "import sys; sys.path.insert(0, '.'); from black_arena import __version__; print(__version__)" 2>/dev/null || echo unknown)"
bold "Black Arena v${BA_VERSION} installer"
echo "  primary target: Ubuntu Linux (works on any POSIX system with python3)"

# 1. python3
if command -v python3 >/dev/null 2>&1; then
  PY=$(python3 -c 'import sys; print(".".join(map(str, sys.version_info[:2])))')
  MAJOR=$(echo "$PY" | cut -d. -f1); MINOR=$(echo "$PY" | cut -d. -f2)
  if [ "$MAJOR" -lt 3 ] || { [ "$MAJOR" -eq 3 ] && [ "$MINOR" -lt 9 ]; }; then
    fail "python3 >= 3.9 required (found $PY). On Ubuntu: sudo apt install python3"
  fi
  ok "python3 $PY found"
else
  fail "python3 not found. On Ubuntu: sudo apt install python3"
fi

# 2. sqlite3 python module
python3 -c "import sqlite3" 2>/dev/null && ok "sqlite3 module available" \
  || fail "python sqlite3 module missing (it ships with python3)"

# 3. no pip dependencies needed
ok "no third-party runtime dependencies — nothing to pip install"
ok "offline operation supported once local inference endpoints are configured"

# 4. initialize database + seed builtin content
python3 -m black_arena init && ok "database initialized at ./data/black_arena.db"

# 5. make CLI executable
chmod +x start.sh stop.sh create-launcher.sh 2>/dev/null || true

cat <<'SUMMARY'

  Installation complete.
  ─────────────────────────────────────────────────────────
    start:    ./start.sh            (http://127.0.0.1:8787)
    stop:     ./stop.sh
    launcher: ./create-launcher.sh  (optional desktop icon)
    tests:    python3 -m unittest discover -s tests -v
  ─────────────────────────────────────────────────────────
  Configure your inference endpoints in Models & Endpoints
  (e.g., the Windows machine and Ubuntu Portable machines),
  compose rosters in Team Builder, then start a match.
SUMMARY
