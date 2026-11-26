# Shared helpers for the agent-browser E2E suites.
BASE="${1:-http://127.0.0.1:8787}"
PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); echo "[PASS] $1"; }
fail() { FAIL=$((FAIL+1)); echo "[FAIL] $1"; }
assert_eq() { [ "$2" = "$3" ] && ok "$1" || fail "$1 (expected '$3' got '$2')"; }
assert_contains() { case "$2" in *"$3"*) ok "$1";; *) fail "$1 (missing '$3')";; esac; }
open_page() { agent-browser errors --clear >/dev/null 2>&1; agent-browser open "$BASE/#/$1" >/dev/null 2>&1; agent-browser wait --load networkidle >/dev/null 2>&1; agent-browser wait 700 >/dev/null 2>&1; }
no_page_errors() { agent-browser errors 2>&1 | grep -q "✗" && return 1 || return 0; }
summary() { echo "== $PASS passed, $FAIL failed"; [ "$FAIL" -eq 0 ]; }
