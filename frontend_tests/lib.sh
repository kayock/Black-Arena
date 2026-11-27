# Shared helpers for the agent-browser E2E suites.
BASE="${1:-http://127.0.0.1:8787}"
PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); echo "[PASS] $1"; }
fail() { FAIL=$((FAIL+1)); echo "[FAIL] $1"; }
# v0.8.4 QA: failures print the ACTUAL observed value for diagnosability.
assert_eq() { [ "$2" = "$3" ] && ok "$1" || fail "$1 (expected '$3' got '$2')"; }
assert_contains() { case "$2" in *"$3"*) ok "$1";; *) fail "$1 (expected to contain '$3'; actual: ${2:0:400})";; esac; }
open_page() { agent-browser errors --clear >/dev/null 2>&1; agent-browser open "$BASE/#/$1" >/dev/null 2>&1; agent-browser wait --load networkidle >/dev/null 2>&1; agent-browser wait 700 >/dev/null 2>&1; }
no_page_errors() { agent-browser errors 2>&1 | grep -q "✗" && return 1 || return 0; }
summary() { echo "== $PASS passed, $FAIL failed"; [ "$FAIL" -eq 0 ]; }

# v0.8.4 harness repairs (root-caused defects, assertions unchanged):
# 1) click_button — `find text` is substring-based and ambiguous: the phrase
#    "run preflight validation" also appears inside the invalidation-hint DIV
#    ("... run preflight validation again before starting"), so the click landed
#    on a no-op div and preflight never ran (reproduced on 2026-11-27: click
#    reported Done while #su-preflight still showed its placeholder). This
#    helper matches BUTTON elements by exact trimmed textContent.
click_button() {
  agent-browser eval "(() => { const b=[...document.querySelectorAll('button')].find(function(x){return x.textContent.trim()==='$1';}); if(!b) return 'BUTTON-MISSING'; b.click(); return 'clicked'; })()" 2>/dev/null | tr -d '"'
}
# 2) wait_terminal — event assertions must read a terminal match, never a
#    mid-flight prefix (an early query sees a partial event list).
wait_terminal() {
  local mid="$1" tries="${2:-60}"
  for i in $(seq 1 "$tries"); do
    st=$(curl -s --max-time 3 "$BASE/api/matches/$mid" 2>/dev/null | python3 -c "import json,sys; print(json.load(sys.stdin).get('match',{}).get('status',''))" 2>/dev/null)
    case "$st" in completed|terminated|failed|cancelled) echo "$st"; return 0;; esac
    sleep 1
  done
  echo "timeout-status=$st"; return 1
}
