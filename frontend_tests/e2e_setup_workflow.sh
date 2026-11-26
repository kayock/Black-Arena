#!/usr/bin/env bash
# First-competition Setup: preflight gate + start enablement + navigation.
set -u; cd "$(dirname "$0")" && source lib.sh "$1"
agent-browser close >/dev/null 2>&1
open_page setup
if agent-browser eval "!!document.getElementById('su-purple-ep')" | grep -q true; then ok "setup form renders"; else fail "setup form missing"; fi
if agent-browser eval "!!document.getElementById('su-purple-ep') && !!document.getElementById('su-orange-ep') && document.getElementById('su-purple-ep').options.length > 0" | grep -q true; then ok "both endpoint selectors populated"; else fail "endpoint selectors empty"; fi
agent-browser find text "run preflight validation" click >/dev/null 2>&1; agent-browser wait 1200 >/dev/null 2>&1
txt=$(agent-browser eval "document.getElementById('su-preflight').textContent" 2>/dev/null | tr -d '"')
assert_contains "preflight produces verdict" "$txt" "READY"
if agent-browser eval "!document.getElementById('su-start').disabled" | grep -q true; then ok "start competition enabled after preflight"; else fail "start button still disabled"; fi
summary
