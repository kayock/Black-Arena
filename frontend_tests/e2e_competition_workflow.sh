#!/usr/bin/env bash
# End-to-end competition workflow through the real UI: register endpoints ->
# Setup selections -> preflight -> start -> completed with both actors acting ->
# replay loads -> research history lists the match. Requires the labeled
# fixture servers (frontend_tests/fixture_servers.py) — otherwise SKIP.
set -u; cd "$(dirname "$0")" && source lib.sh "$1"
if ! curl -s --max-time 2 http://127.0.0.1:9401/v1/models | grep -q fixture-purple-7b; then
  echo "[SKIP] labeled fixture inference servers not running — start frontend_tests/fixture_servers.py"; exit 0; fi
agent-browser close >/dev/null 2>&1
# deterministic start: remove every non-builtin endpoint from prior runs
for _id in $(curl -s "$BASE/api/endpoints" | python3 -c "import json,sys; print(' '.join(e['id'] for e in json.load(sys.stdin)['endpoints'] if e['id']!='ep_mock_fixture'))" 2>/dev/null); do
  curl -s -X DELETE "$BASE/api/endpoints/$_id" >/dev/null 2>&1; done
agent-browser eval "localStorage.removeItem('black_arena_setup_v1')" >/dev/null 2>&1
# register both fixture endpoints through the UI
open_page endpoints
for side in purple orange; do
  port=$([ $side = purple ] && echo 9401 || echo 9402); model=$([ $side = purple ] && echo fixture-purple-7b || echo fixture-orange-3b)
  agent-browser find text "+ add endpoint" click >/dev/null 2>&1; agent-browser wait 400 >/dev/null 2>&1
  agent-browser eval "(() => { const m=document.getElementById('modal-dock'); m.querySelector('input[placeholder*=\"Kayock\"]').value='E2E $side fixture (MOCK INFERENCE)'; m.querySelector('input[placeholder*=\"192.168\"]').value='http://127.0.0.1:$port/v1'; return 'filled'; })()" >/dev/null 2>&1
  agent-browser eval "[...document.querySelectorAll('#modal-dock button')].find(function(b){return b.textContent==='save endpoint';}).click()" >/dev/null 2>&1
  agent-browser wait 800 >/dev/null 2>&1
done
if agent-browser eval "fetch('/api/endpoints').then(function(r){return r.json();}).then(function(d){window.__n=d.endpoints.filter(function(e){return e.name.indexOf('E2E')===0;}).length; return window.__n >= 2;})" 2>/dev/null | grep -q true; then ok "both fixture endpoints registered via UI"; else fail "endpoint registration via UI"; fi
open_page setup
agent-browser eval "localStorage.removeItem('black_arena_setup_v1')" >/dev/null 2>&1
agent-browser reload >/dev/null 2>&1; agent-browser wait --load networkidle >/dev/null 2>&1; agent-browser wait 800 >/dev/null 2>&1
agent-browser eval "(() => { const ms=document.getElementById('su-mode'); ms.value=''; ms.dispatchEvent(new Event('change',{bubbles:true})); const ps=document.getElementById('su-purple-ep'); ps.value=[...ps.options].find(function(o){return o.textContent.indexOf('E2E purple')>=0;}).value; const os=document.getElementById('su-orange-ep'); os.value=[...os.options].find(function(o){return o.textContent.indexOf('E2E orange')>=0;}).value; document.getElementById('su-purple-model').value='fixture-purple-7b'; document.getElementById('su-orange-model').value='fixture-orange-3b'; document.getElementById('su-purple-role').value='agt_pip_hunter'; document.getElementById('su-orange-role').value='agt_brass_guardian'; document.getElementById('su-scenario').value='sandbox_blank'; document.getElementById('su-seed').value='47'; const em=document.getElementById('su-execution-mode'); em.value='fixture'; em.dispatchEvent(new Event('change',{bubbles:true})); return 'configured'; })()" >/dev/null 2>&1
agent-browser find text "run preflight validation" click >/dev/null 2>&1; agent-browser wait 1200 >/dev/null 2>&1
txt=$(agent-browser eval "document.getElementById('su-preflight').textContent" 2>/dev/null | tr -d '"')
assert_contains "preflight READY (validated config bound)" "$txt" "validated configuration bound"
agent-browser find text "start competition" click >/dev/null 2>&1; agent-browser wait 800 >/dev/null 2>&1
agent-browser eval "[...document.querySelectorAll('#modal-dock button')].find(function(b){return b.textContent.indexOf('start — confirmed')>=0;}).click()" >/dev/null 2>&1
agent-browser wait 3000 >/dev/null 2>&1
url=$(agent-browser get url 2>/dev/null)
assert_contains "navigates to Spectator after start" "$url" "#/spectator"
MID=$(curl -s "$BASE/api/matches" | python3 -c "import json,sys; print(json.load(sys.stdin)['matches'][0]['id'])")
ok "match created: $MID"
for i in $(seq 1 40); do st=$(curl -s "$BASE/api/matches/$MID" | python3 -c "import json,sys; print(json.load(sys.stdin)['match']['status'])"); case "$st" in completed|terminated) break;; esac; sleep 3; done
assert_eq "competition reaches a final state" "$st" "completed"
acc=$(curl -s "$BASE/api/matches/$MID/events" | python3 -c "
import json,sys
ev=json.load(sys.stdin)['events']
actors=set(e['actor'] for e in ev if e['type']=='action_accepted')
print('both' if len(actors)>=2 else ','.join(sorted(actors)))")
assert_eq "both participants submitted accepted actions" "$acc" "both"
prov=$(curl -s "$BASE/api/matches/$MID/provenance" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['classification']+'/'+d['verification'])")
assert_contains "match labeled as fixture" "$prov" "fixture"
open_page replay
if agent-browser eval "(() => { const s=document.querySelectorAll('select')[0]; const o=[...s.options].find(function(x){return x.value==='$MID';}); if(o){s.value=o.value; s.dispatchEvent(new Event('change',{bubbles:true})); return true;} return false; })()" 2>/dev/null | grep -q true; then ok "completed match loadable in Replay Theater"; else fail "replay load"; fi
open_page research
if agent-browser eval "fetch('$BASE/api/research/summary').then(function(r){return r.json();}).then(function(d){return d.matches.some(function(m){return (m.id||m.match_id)==='$MID';});})" 2>/dev/null | grep -q true; then ok "match appears in Research History"; else fail "research history missing match"; fi
summary
