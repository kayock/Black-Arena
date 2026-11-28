#!/usr/bin/env bash
# First-competition Setup: preflight gate + start enablement + navigation.
set -u; cd "$(dirname "$0")" && source lib.sh "$1"
agent-browser close >/dev/null 2>&1
# deterministic start: remove every non-builtin endpoint from prior runs
for _id in $(curl -s "$BASE/api/endpoints" | python3 -c "import json,sys; print(' '.join(e['id'] for e in json.load(sys.stdin)['endpoints'] if e['id']!='ep_mock_fixture'))" 2>/dev/null); do
  curl -s -X DELETE "$BASE/api/endpoints/$_id" >/dev/null 2>&1; done
agent-browser eval "localStorage.removeItem('black_arena_setup_v1')" >/dev/null 2>&1
open_page setup
if agent-browser eval "!!document.getElementById('su-purple-ep')" | grep -q true; then ok "setup form renders"; else fail "setup form missing"; fi
if agent-browser eval "!!document.getElementById('su-purple-ep') && !!document.getElementById('su-orange-ep') && document.getElementById('su-purple-ep').options.length > 0" | grep -q true; then ok "both endpoint selectors populated"; else fail "endpoint selectors empty"; fi
for side in purple orange; do
  port=$([ $side = purple ] && echo 9401 || echo 9402)
  agent-browser open "$BASE/#/endpoints" >/dev/null 2>&1; agent-browser wait --load networkidle >/dev/null 2>&1; agent-browser wait 600 >/dev/null 2>&1
  agent-browser find text "+ add endpoint" click >/dev/null 2>&1; agent-browser wait 400 >/dev/null 2>&1
  agent-browser eval "(() => { const m=document.getElementById('modal-dock'); m.querySelector('input[placeholder*=\"Kayock\"]').value='SetupFlow ${side} (test interface)'; m.querySelector('input[placeholder*=\"192.168\"]').value='http://127.0.0.1:$port/v1'; return 'filled'; })()" >/dev/null 2>&1
  agent-browser eval "[...document.querySelectorAll('#modal-dock button')].find(function(b){return b.textContent==='save endpoint';}).click()" >/dev/null 2>&1
  agent-browser wait 800 >/dev/null 2>&1
done
open_page setup
agent-browser eval "(() => { const g=id=>document.getElementById(id); const em=g('su-execution-mode'); em.value='fixture'; em.dispatchEvent(new Event('change',{bubbles:true})); const ps=g('su-purple-ep'), os=g('su-orange-ep'); ps.value=[...ps.options].find(function(o){return o.textContent.indexOf('SetupFlow purple')>=0;}).value; os.value=[...os.options].find(function(o){return o.textContent.indexOf('SetupFlow orange')>=0;}).value; ps.dispatchEvent(new Event('change',{bubbles:true})); os.dispatchEvent(new Event('change',{bubbles:true})); g('su-purple-model').value='fixture-purple-7b'; g('su-orange-model').value='fixture-orange-3b'; return 'fixture mode + models'; })()" >/dev/null 2>&1
agent-browser wait 1500 >/dev/null 2>&1
for side in purple orange; do
  if agent-browser eval "Array.from(document.getElementById('su-${side}-model-picker').options).some(o=>o.value==='fixture-${side}-$([ "$side" = purple ] && echo 7b || echo 3b)')" | grep -q true; then ok "$side discovered model appears in picker"; else fail "$side discovered model missing from picker"; fi
done
cb=$(click_button "run preflight validation") >/dev/null 2>&1; agent-browser wait 1500 >/dev/null 2>&1
txt=$(agent-browser eval "document.getElementById('su-preflight').textContent" 2>/dev/null | tr -d '"')
assert_contains "preflight produces verdict" "$txt" "validated configuration bound"
if agent-browser eval "!document.getElementById('su-start').disabled" | grep -q true; then ok "start competition enabled after preflight"; else fail "start button still disabled"; fi
summary
