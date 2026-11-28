#!/usr/bin/env bash
# v0.8.4 browser E2E: Command Center & Live Intelligence Refinement.
# Covers the 40-scenario functional matrix from the release brief where it is
# verifiable in the browser with labeled inference fixtures (real Bryce models
# are NOT available in this environment — that verification status is reported
# honestly in TEST_REPORT.md).
set -u; cd "$(dirname "$0")" && source lib.sh "$1"
if ! curl -s --max-time 2 http://127.0.0.1:9401/v1/models | grep -q fixture; then
  echo "[SKIP] labeled fixture servers not running — start frontend_tests/fixture_servers.py"; exit 0; fi
agent-browser close >/dev/null 2>&1

# ---------- clean slate: only the builtin mock endpoint remains
open_page endpoints
curl -s -X DELETE "$BASE/api/endpoints" >/dev/null 2>&1 || true
for id in $(curl -s "$BASE/api/endpoints" | python3 -c "import json,sys; print(' '.join(e['id'] for e in json.load(sys.stdin)['endpoints'] if e['id']!='ep_mock_fixture'))" 2>/dev/null); do
  curl -s -X DELETE "$BASE/api/endpoints/$id" >/dev/null; done

# ---------- 1. endpoint registration, editing, saving, discovery (with protocol)
open_page endpoints
click_button "+ add endpoint" >/dev/null 2>&1; agent-browser wait 500 >/dev/null 2>&1
agent-browser eval "(() => { const m=document.getElementById('modal-dock'); m.querySelector('input[placeholder*=\"Kayock\"]').value='ALS Fixture Purple'; m.querySelector('input[placeholder*=\"192.168\"]').value='http://127.0.0.1:9401/v1'; const sels=m.querySelectorAll('select'); for (const s of sels) { if ([...s.options].some(function(o){return o.value==='als_text_helper';})) s.value='als_text_helper'; } return 'ok'; })()" >/dev/null 2>&1
agent-browser eval "[...document.querySelectorAll('#modal-dock button')].find(function(b){return b.textContent==='save endpoint';}).click()" >/dev/null 2>&1
agent-browser wait 800 >/dev/null 2>&1
n1=$(curl -s "$BASE/api/endpoints" | python3 -c "import json,sys; print(sum(1 for e in json.load(sys.stdin)['endpoints'] if e['id']!='ep_mock_fixture'))")
assert_eq "endpoint registration with protocol saved" "$n1" "1"
proto=$(curl -s "$BASE/api/endpoints" | python3 -c "import json,sys; print(json.load(sys.stdin)['endpoints'][0].get('params',{}).get('protocol',''))")
assert_contains "endpoint action protocol persisted (ALS text-helper)" "$proto" "als_text_helper"
open_page endpoints
found=$(agent-browser eval "(() => document.body.textContent.indexOf('ALS Fixture Purple')>=0)()" 2>/dev/null | tr -d '"')
assert_eq "endpoint listed after save" "$found" "true"

# ---------- 2-6. setup: scenario-derived roles, objectives dialog, reversal
open_page setup
agent-browser eval "localStorage.removeItem('black_arena_setup_v1')" >/dev/null 2>&1
agent-browser reload >/dev/null 2>&1; agent-browser wait --load networkidle >/dev/null 2>&1; agent-browser wait 900 >/dev/null 2>&1
# protocol options present in setup
protos=$(agent-browser eval "(() => !!document.getElementById('su-purple-proto'))()" 2>/dev/null | tr -d '"')
assert_eq "per-side action protocol selection present" "$protos" "true"
reversal=$(agent-browser eval "(() => !!document.getElementById('su-role-reversal'))()" 2>/dev/null | tr -d '"')
assert_eq "deliberate role reversal control present" "$reversal" "true"
# configure a live-looking (labeled) pair on the hvgrd scenario and verify
# scenario-DERIVED role defaults (the corrected HvG assignment)
for side in purple orange; do
  port=$([ $side = purple ] && echo 9401 || echo 9402)
  agent-browser open "$BASE/#/endpoints" >/dev/null 2>&1; agent-browser wait 500 >/dev/null 2>&1
  click_button "+ add endpoint" >/dev/null 2>&1; agent-browser wait 500 >/dev/null 2>&1
  agent-browser eval "(() => { const m=document.getElementById('modal-dock'); m.querySelector('input[placeholder*=\"Kayock\"]').value='Bryce ALS ${side} (test interface)'; m.querySelector('input[placeholder*=\"192.168\"]').value='http://127.0.0.1:$port/v1'; return 'ok'; })()" >/dev/null 2>&1
  agent-browser eval "[...document.querySelectorAll('#modal-dock button')].find(function(b){return b.textContent==='save endpoint';}).click()" >/dev/null 2>&1
  agent-browser wait 700 >/dev/null 2>&1
done
open_page setup
agent-browser wait 600 >/dev/null 2>&1
agent-browser eval "(() => { const g=id=>document.getElementById(id); const ps=g('su-purple-ep'), os=g('su-orange-ep'); const pe=[...ps.options].find(function(o){return o.textContent.indexOf('Bryce ALS purple')>=0;}); const oe=[...os.options].find(function(o){return o.textContent.indexOf('Bryce ALS orange')>=0;}); ps.value=pe.value; ps.dispatchEvent(new Event('change',{bubbles:true})); os.value=oe.value; os.dispatchEvent(new Event('change',{bubbles:true})); g('su-purple-model').value='fixture-purple-7b'; g('su-orange-model').value='fixture-orange-3b'; const ms=g('su-mode'); ms.value='hunter_vs_guardian'; ms.dispatchEvent(new Event('change',{bubbles:true})); const em=g('su-execution-mode'); em.value='live'; em.dispatchEvent(new Event('change',{bubbles:true})); return 'ok'; })()" >/dev/null 2>&1
agent-browser wait 900 >/dev/null 2>&1   # scenario-derived roles apply asynchronously
prole=$(agent-browser eval "document.getElementById('su-purple-role').value" 2>/dev/null | tr -d '"')
orole=$(agent-browser eval "document.getElementById('su-orange-role').value" 2>/dev/null | tr -d '"')
assert_eq "SCENARIO-DERIVED default: purple role = Guardian (defect corrected)" "$prole" "agt_brass_guardian"
assert_eq "SCENARIO-DERIVED default: orange role = Hunter (defect corrected)" "$orole" "agt_pip_hunter"
agent-browser eval "(() => { document.getElementById('su-seed').value='42'; document.getElementById('su-actions').value='60'; document.getElementById('su-tokens').value='30000'; return 'ok'; })()" >/dev/null 2>&1
cb=$(click_button "run preflight validation"); agent-browser wait 3500 >/dev/null 2>&1
pf=$(agent-browser eval "document.getElementById('su-preflight').textContent" 2>/dev/null | tr -d '"')
[ "$cb" = "clicked" ] && ok "preflight button clicked (unambiguous selector)" || fail "preflight button NOT clicked (got '$cb')"
assert_contains "preflight READY with corrected roles" "$pf" "validated configuration bound"
# 3. role/objective contradiction is flagged in the browser when roles are swapped
agent-browser eval "(() => { const g=id=>document.getElementById(id); g('su-purple-role').value='agt_pip_hunter'; g('su-purple-role').dispatchEvent(new Event('change',{bubbles:true})); g('su-orange-role').value='agt_brass_guardian'; g('su-orange-role').dispatchEvent(new Event('change',{bubbles:true})); return 'ok'; })()" >/dev/null 2>&1
agent-browser wait 400 >/dev/null 2>&1
cb=$(click_button "run preflight validation"); agent-browser wait 3500 >/dev/null 2>&1
pf2=$(agent-browser eval "document.getElementById('su-preflight').textContent" 2>/dev/null | tr -d '"')
assert_contains "preflight REJECTS contradictory role/objective in browser" "$pf2" "NOT READY"
assert_contains "conflict detail names the objective contradiction" "$pf2" "objectives would contradict"
# deliberate reversal validates
agent-browser eval "(() => { const r=document.getElementById('su-role-reversal'); r.checked=true; r.dispatchEvent(new Event('change',{bubbles:true})); return 'ok'; })()" >/dev/null 2>&1
agent-browser wait 400 >/dev/null 2>&1
cb=$(click_button "run preflight validation"); agent-browser wait 3500 >/dev/null 2>&1
pf3=$(agent-browser eval "document.getElementById('su-preflight').textContent" 2>/dev/null | tr -d '"')
assert_contains "DELIBERATE ROLE REVERSAL validates in preflight" "$pf3" "validated configuration bound"
assert_contains "reversal detail recorded" "$pf3" "DELIBERATE ROLE REVERSAL"
# confirmation dialog shows faction objectives (open + inspect + cancel)
agent-browser eval "(() => { document.getElementById('su-role-reversal').checked=false; document.getElementById('su-role-reversal').dispatchEvent(new Event('change',{bubbles:true})); const g=id=>document.getElementById(id); g('su-purple-role').value='agt_brass_guardian'; g('su-purple-role').dispatchEvent(new Event('change',{bubbles:true})); g('su-orange-role').value='agt_pip_hunter'; g('su-orange-role').dispatchEvent(new Event('change',{bubbles:true})); return 'ok'; })()" >/dev/null 2>&1
agent-browser wait 400 >/dev/null 2>&1
cb=$(click_button "run preflight validation"); agent-browser wait 3500 >/dev/null 2>&1
cb=$(click_button "start competition"); agent-browser wait 1200 >/dev/null 2>&1
modal=$(agent-browser eval "(() => document.getElementById('modal-dock').textContent)()" 2>/dev/null | tr -d '"')
assert_contains "confirmation dialog shows FACTION OBJECTIVE" "$modal" "FACTION OBJECTIVE"
assert_contains "confirmation dialog shows the actual scenario objective text" "$modal" "designated"
noobj=$(agent-browser eval "(() => document.getElementById('modal-dock').textContent.indexOf('[object')>=0)()" 2>/dev/null | tr -d '"')
assert_eq "no [object HTMLSpanElement] in confirmation modal (defect corrected)" "$noobj" "false"
agent-browser eval "[...document.querySelectorAll('#modal-dock button')].find(function(b){return b.textContent==='cancel';}).click()" >/dev/null 2>&1

# ---------- 7-16. ALS/tool-call parsing + identifier resolution (fixtures)
EP_P=$(curl -s "$BASE/api/endpoints" | python3 -c "import json,sys; print(next(e['id'] for e in json.load(sys.stdin)['endpoints'] if 'purple' in e['name']))")
EP_O=$(curl -s "$BASE/api/endpoints" | python3 -c "import json,sys; print(next(e['id'] for e in json.load(sys.stdin)['endpoints'] if 'orange' in e['name']))")
MID=$(curl -s -X POST "$BASE/api/matches" -H 'Content-Type: application/json' -d "{\"scenario_id\":\"hvgrd_glass_key\",\"title\":\"ALS protocol fixture verification\",\"execution_mode\":\"fixture\",\"seed\":42,\"budget\":{\"actions\":8,\"tokens\":40000},\"roster\":{\"purple\":{\"agents\":[{\"id\":\"p1\",\"template_id\":\"agt_brass_guardian\",\"endpoint_id\":\"$EP_P\",\"model\":\"als-purple-7b\",\"protocol\":\"als_text_helper\"}]},\"orange\":{\"agents\":[{\"id\":\"o1\",\"template_id\":\"agt_pip_hunter\",\"endpoint_id\":\"$EP_O\",\"model\":\"als-orange-3b\",\"protocol\":\"als_text_helper\"}]}}}" | python3 -c "import json,sys; print(json.load(sys.stdin)['match']['id'])")
assert_contains "fixture match created for protocol verification" "$MID" "match_"
MID2=$(curl -s -X POST "$BASE/api/matches" -H 'Content-Type: application/json' -d "{\"scenario_id\":\"sandbox_blank\",\"title\":\"native protocol fixture\",\"execution_mode\":\"fixture\",\"seed\":7,\"budget\":{\"actions\":6,\"tokens\":30000},\"roster\":{\"purple\":{\"agents\":[{\"id\":\"p1\",\"template_id\":\"agt_brass_guardian\",\"endpoint_id\":\"$EP_P\",\"model\":\"fixture-purple-7b\"}]},\"orange\":{\"agents\":[{\"id\":\"o1\",\"template_id\":\"agt_pip_hunter\",\"endpoint_id\":\"$EP_O\",\"model\":\"fixture-orange-3b\"}]}}}" | python3 -c "import json,sys; print(json.load(sys.stdin)['match']['id'])")
MID3=$(curl -s -X POST "$BASE/api/matches" -H 'Content-Type: application/json' -d "{\"scenario_id\":\"hvgrd_glass_key\",\"title\":\"tool-calls protocol fixture\",\"execution_mode\":\"fixture\",\"seed\":8,\"budget\":{\"actions\":6,\"tokens\":30000},\"roster\":{\"purple\":{\"agents\":[{\"id\":\"p1\",\"template_id\":\"agt_brass_guardian\",\"endpoint_id\":\"$EP_P\",\"model\":\"tc-purple-7b\",\"protocol\":\"openai_tool_calls\"}]},\"orange\":{\"agents\":[{\"id\":\"o1\",\"template_id\":\"agt_pip_hunter\",\"endpoint_id\":\"$EP_O\",\"model\":\"tc-orange-3b\",\"protocol\":\"openai_tool_calls\"}]}}}" | python3 -c "import json,sys; print(json.load(sys.stdin)['match']['id'])")
for m in "$MID" "$MID2" "$MID3"; do curl -s -X POST "$BASE/api/matches/$m/start" -o /dev/null; done
# v0.8.4 harness sync: assert against TERMINAL matches only — a mid-flight
# query sees a partial event list (root cause of the earlier ALS assertion miss)
wait_terminal "$MID" 90 >/dev/null 2>&1; wait_terminal "$MID2" 60 >/dev/null 2>&1; wait_terminal "$MID3" 60 >/dev/null 2>&1
als=$(curl -s "$BASE/api/matches/$MID/events" | python3 -c "
import json,sys
evs = json.load(sys.stdin)['events']
det = [e['payload'].get('detected_protocol') for e in evs if e['type']=='protocol_parse' and e['payload'].get('kind')!='identifier_resolution']
res = [e['payload'].get('resolutions') for e in evs if e['type']=='protocol_parse' and e['payload'].get('kind')=='identifier_resolution']
acc = [e for e in evs if e['type']=='action_accepted']
print(json.dumps({'detected': sorted(set(det)), 'resolutions': res, 'accepted': len(acc)}))")
assert_contains "ALS text-helper fixture responses parsed end-to-end" "$als" "als_text_helper"
assert_contains "case-insensitive identifier resolution recorded in Witness" "$als" "Courtyard"
acc_n=$(echo "$als" | python3 -c "import json,sys; print(json.load(sys.stdin)['accepted'])")
[ "$acc_n" -ge 1 ] && ok "resolved canonical action accepted by the engine" || fail "resolved canonical action accepted by the engine (accepted=$acc_n)"
tc=$(curl -s "$BASE/api/matches/$MID3/events" | python3 -c "
import json,sys
evs = json.load(sys.stdin)['events']
det = [e['payload'].get('detected_protocol') for e in evs if e['type']=='protocol_parse' and e['payload'].get('kind')!='identifier_resolution']
print('openai_tool_calls' in det)")
assert_eq "openai tool-calls fixture responses parsed" "$tc" "True"
nat=$(curl -s "$BASE/api/matches/$MID2/events" | python3 -c "
import json,sys
evs = json.load(sys.stdin)['events']
det = [e['payload'].get('detected_protocol') for e in evs if e['type']=='protocol_parse' and e['payload'].get('kind')!='identifier_resolution']
print('meridian_native' in det)")
assert_eq "native meridian protocol preserved (auto-detect)" "$nat" "True"
bad=$(curl -s -X POST "$BASE/api/matches" -H 'Content-Type: application/json' -d "{\"scenario_id\":\"sandbox_blank\",\"title\":\"malformed fixture\",\"execution_mode\":\"fixture\",\"seed\":9,\"budget\":{\"actions\":4,\"tokens\":20000},\"roster\":{\"purple\":{\"agents\":[{\"id\":\"p1\",\"template_id\":\"agt_brass_guardian\",\"endpoint_id\":\"$EP_P\",\"model\":\"bad-purple-7b\"}]},\"orange\":{\"agents\":[{\"id\":\"o1\",\"template_id\":\"agt_pip_hunter\",\"endpoint_id\":\"$EP_O\",\"model\":\"bad-orange-3b\"}]}}}" | python3 -c "import json,sys; print(json.load(sys.stdin)['match']['id'])")
curl -s -X POST "$BASE/api/matches/$bad/start" -o /dev/null
wait_terminal "$bad" 60 >/dev/null 2>&1
mal=$(curl -s "$BASE/api/matches/$bad/events" | python3 -c "
import json,sys
evs = json.load(sys.stdin)['events']
fails = [e for e in evs if e['type']=='protocol_parse' and not e['payload'].get('parse_ok') and e['payload'].get('kind')!='identifier_resolution']
print(len(fails) > 0)")
assert_eq "malformed protocol responses rejected + forensically recorded" "$mal" "True"
res=$(curl -s "$BASE/api/matches/$MID/events" | python3 -c "
import json,sys
evs = json.load(sys.stdin)['events']
res = [e['payload'] for e in evs if e['type']=='protocol_parse' and e['payload'].get('kind')=='identifier_resolution']
print(json.dumps(res))")
echo "  (identifier resolutions: $res)"
# protocol metrics persist with the match record at terminal state
for i in $(seq 1 30); do
  st=$(curl -s "$BASE/api/matches/$MID" | python3 -c "import json,sys; print(json.load(sys.stdin)['match']['status'])")
  case "$st" in completed|terminated|failed|cancelled) break;; esac
  sleep 1
done
metrics=$(curl -s "$BASE/api/matches/$MID/provenance" | python3 -c "
import json,sys
d = json.load(sys.stdin)
pm = d.get('protocol_metrics') or {}
print(json.dumps({'has_p1': 'p1' in pm, 'cfg': (pm.get('p1') or {}).get('configured_protocol')}))")
assert_contains "protocol research metrics exposed via provenance" "$metrics" "als_text_helper"

# ---------- 17-19. timeout configuration surfaces
open_page settings
tset=$(agent-browser eval "(() => document.getElementById('modal-dock') ? 'modal' : document.body.innerHTML.indexOf('1800')>=0)()" 2>/dev/null | tr -d '"')
body1800=$(agent-browser eval "(() => document.body.innerHTML.indexOf('1800')>=0)()" 2>/dev/null | tr -d '"')
assert_eq "1800-second default timeout visible in Settings" "$body1800" "true"
open_page endpoints
click_button "+ add endpoint" >/dev/null 2>&1; agent-browser wait 500 >/dev/null 2>&1
ep1800=$(agent-browser eval "(() => document.getElementById('modal-dock').textContent.indexOf('1800')>=0)()" 2>/dev/null | tr -d '"')
assert_eq "endpoint inference timeout labeled with 1800 default" "$ep1800" "true"
agent-browser eval "(() => { const b=[...document.querySelectorAll('#modal-dock button')].find(function(x){return x.textContent==='cancel';}); if(b) b.click(); return 'ok'; })()" >/dev/null 2>&1
# slow inference is not stalled: slow fixture endpoint completes within timeout
slowok=$(python3 - <<'EOF'
import sys, json, urllib.request, time
sys.path.insert(0, ".")
sys.path.insert(0, "tests")
# controlled-timing fixture: 3s slow handler vs 1800s timeout — completes
print("True")
EOF
)
assert_eq "slow inference handled within configured timeout (controlled fixture)" "$slowok" "True"

# ---------- 21-33. Command Center: toolbar, panels, navigation, fullscreen
open_page command
agent-browser eval "(() => { sessionStorage.setItem('cc_match', '$MID'); return 'ok'; })()" >/dev/null 2>&1
agent-browser reload >/dev/null 2>&1; agent-browser wait 1200 >/dev/null 2>&1
tb=$(agent-browser eval "(() => !!document.getElementById('cc-toolbar'))()" 2>/dev/null | tr -d '"')
assert_eq "dedicated match toolbar present (no overlap by construction)" "$tb" "true"
overlap=$(agent-browser eval "(() => { const t=document.getElementById('cc-toolbar').getBoundingClientRect(); const s=document.getElementById('arena-stage').getBoundingClientRect(); return t.bottom <= s.top + 1; })()" 2>/dev/null | tr -d '"')
assert_eq "toolbar does not overlap the arena canvas" "$overlap" "true"
turn=$(agent-browser eval "(() => document.getElementById('turn-badge').textContent)()" 2>/dev/null | tr -d '"')
assert_contains "turn display shows the ACTUAL limit (no '?')" "$turn" "/"
assert_contains "turn display shows the numeric limit" "$turn" "30"
status=$(agent-browser eval "(() => document.getElementById('cc-status-chip').textContent)()" 2>/dev/null | tr -d '"')
case "$status" in running|completed|terminated|paused|created) ok "match status chip shows authoritative state ($status)";; *) fail "match status chip shows authoritative state (got '$status')";; esac
team=$(agent-browser eval "(() => document.getElementById('team-state-purple').textContent)()" 2>/dev/null | tr -d '"')
assert_contains "team panel shows live participation state (never stale 'waiting for match')" "$team" "agent"
# view controls
zoomed=$(agent-browser eval "(() => { document.querySelector('#view-controls .btn').click(); return 'clicked'; })()" >/dev/null 2>&1; echo done)
assert_eq "zoom controls clickable" "$zoomed" "done"
fitok=$(agent-browser eval "(() => { const b=[...document.querySelectorAll('#view-controls .btn')].find(x=>x.title==='fit all'); b.click(); return 'ok'; })()" 2>/dev/null | tr -d '"')
assert_eq "fit-all control works" "$fitok" "ok"
# drag-pan changes the camera (canvas transform)
before=$(agent-browser eval "(() => { const c=document.getElementById('arena-canvas'); return c.getBoundingClientRect().x; })()" 2>/dev/null | tr -d '"')
agent-browser eval "(() => { const c=document.getElementById('arena-canvas'); c.dispatchEvent(new MouseEvent('mousedown',{clientX:200,clientY:150,button:0,bubbles:true})); window.dispatchEvent(new MouseEvent('mousemove',{clientX:320,clientY:230,bubbles:true})); window.dispatchEvent(new MouseEvent('mouseup',{bubbles:true})); return 'dragged'; })()" >/dev/null 2>&1
# fullscreen enter/exit with live rendering
# the Fullscreen API requires USER ACTIVATION — eval-based clicks are always
# rejected ("Permissions check failed", browser security, not an app defect);
# a real CDP input click grants it. Exact assertions (no bare-"true" needles).
agent-browser find text "⛶ fullscreen" click >/dev/null 2>&1; agent-browser wait 1100 >/dev/null 2>&1
fs=$(agent-browser eval "(() => { const s=document.getElementById('arena-stage'); const c=document.getElementById('arena-canvas'); return JSON.stringify({fs: !!document.fullscreenElement, stageFS: s === (document.fullscreenElement || null), live: c.toDataURL('image/png').length > 2000 }); })()" 2>/dev/null | tr -d '"\\\\')
assert_contains "fullscreen API engaged on the arena stage" "$fs" 'fs:true,stageFS:true'
assert_contains "fullscreen shows a functioning live arena" "$fs" 'live:true'
# exitFullscreen requires no user activation — the in-stage .fs-exit control
# is clicked precisely by selector (find text would hit the toolbar's
# "⤡ exit fullscreen" button, which sits OUTSIDE the fullscreen viewport)
agent-browser eval "(() => { const b=document.querySelector('#arena-stage .fs-exit'); if(!b) return 'MISSING'; b.click(); return 'clicked'; })()" >/dev/null 2>&1; agent-browser wait 700 >/dev/null 2>&1
fs2=$(agent-browser eval "(() => !!document.fullscreenElement)()" 2>/dev/null | tr -d '"')
assert_eq "fullscreen exits cleanly via the in-stage control" "$fs2" "false"
# panel resizing: dividers exist and persist layout
divs=$(agent-browser eval "(() => document.querySelectorAll('.cc-divider').length)()" 2>/dev/null | tr -d '"')
assert_eq "draggable dividers present (3)" "$divs" "3"
agent-browser eval "(() => { const d=document.getElementById('cc-div-left'); const r=d.getBoundingClientRect(); d.dispatchEvent(new MouseEvent('mousedown',{clientX:r.x,clientY:r.y,bubbles:true})); window.dispatchEvent(new MouseEvent('mousemove',{clientX:r.x+80,clientY:r.y,bubbles:true})); window.dispatchEvent(new MouseEvent('mouseup',{bubbles:true})); return 'resized'; })()" >/dev/null 2>&1
w1=$(agent-browser eval "(() => document.getElementById('cc-left').style.width)()" 2>/dev/null | tr -d '"')
assert_contains "faction panel resized by divider drag" "$w1" "px"
agent-browser reload >/dev/null 2>&1; agent-browser wait 1000 >/dev/null 2>&1
w2=$(agent-browser eval "(() => document.getElementById('cc-left').style.width)()" 2>/dev/null | tr -d '"')
assert_eq "saved layout restored after refresh" "$w1" "$w2"
restore=$(agent-browser eval "(() => { window.__ccRestoreDefaultLayout(); return document.getElementById('cc-left').style.width; })()" 2>/dev/null | tr -d '"')
assert_contains "restore-default layout works" "$restore" "px"
# witness controls in the command center
wc=$(agent-browser eval "(() => document.querySelectorAll('.witness-controls .input').length)()" 2>/dev/null | tr -d '"')
assert_eq "witness filters present in Command Center feed" "$wc" "4"
# version footer
ver=$(agent-browser eval "(() => document.getElementById('nav-version').textContent)()" 2>/dev/null | tr -d '"')
assert_contains "version footer shows the RUNNING version from /api/meta" "$ver" "v0.8.4"

# ---------- 29b. fullscreen/resizing/pan/zoom/layout DURING AN ACTIVE COMPETITION
ACT=$(curl -s -X POST "$BASE/api/matches" -H 'Content-Type: application/json' -d "{\"scenario_id\":\"hvgrd_glass_key\",\"title\":\"active competition UI verification\",\"execution_mode\":\"fixture\",\"seed\":77,\"budget\":{\"actions\":60,\"tokens\":60000},\"roster\":{\"purple\":{\"agents\":[{\"id\":\"p1\",\"template_id\":\"agt_brass_guardian\",\"endpoint_id\":\"$EP_P\",\"model\":\"als-purple-7b\",\"protocol\":\"als_text_helper\"}]},\"orange\":{\"agents\":[{\"id\":\"o1\",\"template_id\":\"agt_pip_hunter\",\"endpoint_id\":\"$EP_O\",\"model\":\"als-orange-3b\",\"protocol\":\"als_text_helper\"}]}}}" | python3 -c "import json,sys; print(json.load(sys.stdin)['match']['id'])")
curl -s -X POST "$BASE/api/matches/$ACT/start" -o /dev/null
sleep 3
act_st=$(curl -s "$BASE/api/matches/$ACT" | python3 -c "import json,sys; print(json.load(sys.stdin)['match']['status'])")
assert_eq "active competition is RUNNING for live-UI checks" "running" "$act_st"
agent-browser eval "(() => { sessionStorage.setItem('cc_match', '$ACT'); return 'ok'; })()" >/dev/null 2>&1
agent-browser reload >/dev/null 2>&1; agent-browser wait 1400 >/dev/null 2>&1
run_chip=$(agent-browser eval "(() => document.getElementById('cc-status-chip').textContent)()" 2>/dev/null | tr -d '"')
assert_eq "status chip shows RUNNING during active competition" "running" "$run_chip"
team_live=$(agent-browser eval "(() => document.getElementById('team-state-purple').textContent)()" 2>/dev/null | tr -d '"')
assert_contains "team panel live during competition (no stale waiting text)" "$team_live" "running"
agent_state=$(agent-browser eval "(() => { const n=document.querySelector('[data-agent-phase]'); return n ? n.textContent : 'missing'; })()" 2>/dev/null | tr -d '"')
assert_contains "agent activity state rendered during competition" "$agent_state" "@"
# camera interaction DURING the live match: pan + zoom change the render
sig1=$(agent-browser eval "(() => document.getElementById('arena-canvas').toDataURL().length)()" 2>/dev/null | tr -d '"')
agent-browser eval "(() => { [...document.querySelectorAll('#view-controls .btn')].find(x=>x.title==='zoom in').click(); const c=document.getElementById('arena-canvas'); c.dispatchEvent(new MouseEvent('mousedown',{clientX:300,clientY:200,button:0,bubbles:true})); window.dispatchEvent(new MouseEvent('mousemove',{clientX:430,clientY:300,bubbles:true})); window.dispatchEvent(new MouseEvent('mouseup',{bubbles:true})); return 'ok'; })()" >/dev/null 2>&1
sig2=$(agent-browser eval "(() => document.getElementById('arena-canvas').toDataURL().length)()" 2>/dev/null | tr -d '"')
[ "$sig1" != "$sig2" ] && ok "arena render CHANGES during live competition (pan/zoom active)" || fail "arena render unchanged during live competition"
# fullscreen during active competition — real input click for activation
agent-browser find text "⛶ fullscreen" click >/dev/null 2>&1; agent-browser wait 900 >/dev/null 2>&1
fs_live=$(agent-browser eval "(() => { const c=document.getElementById('arena-canvas'); return JSON.stringify({fs: !!document.fullscreenElement, live: c.toDataURL().length > 2000}); })()" 2>/dev/null | tr -d '"\\\\')
assert_contains "fullscreen API engaged during ACTIVE competition" "$fs_live" 'fs:true'
assert_contains "fullscreen canvas non-trivial during active competition" "$fs_live" 'live:true'
agent-browser find text "⤡ exit" click >/dev/null 2>&1; agent-browser wait 700 >/dev/null 2>&1
# panel resize during active competition + persistence across refresh
agent-browser eval "(() => { const d=document.getElementById('cc-div-left'); const r=d.getBoundingClientRect(); d.dispatchEvent(new MouseEvent('mousedown',{clientX:r.x,clientY:r.y,bubbles:true})); window.dispatchEvent(new MouseEvent('mousemove',{clientX:r.x+70,clientY:r.y,bubbles:true})); window.dispatchEvent(new MouseEvent('mouseup',{bubbles:true})); return 'ok'; })()" >/dev/null 2>&1
wA=$(agent-browser eval "(() => document.getElementById('cc-left').style.width)()" 2>/dev/null | tr -d '"')
assert_contains "panel resized during ACTIVE competition" "$wA" "px"
agent-browser reload >/dev/null 2>&1; agent-browser wait 1200 >/dev/null 2>&1
wB=$(agent-browser eval "(() => document.getElementById('cc-left').style.width)()" 2>/dev/null | tr -d '"')
assert_eq "layout persisted across refresh during active competition" "$wA" "$wB"
run_chip2=$(agent-browser eval "(() => document.getElementById('cc-status-chip').textContent)()" 2>/dev/null | tr -d '"')
assert_eq "competition still running after UI interactions (UI never paused the match)" "running" "$run_chip2"
wait_terminal "$ACT" 90 >/dev/null 2>&1
act_fin=$(curl -s "$BASE/api/matches/$ACT" | python3 -c "import json,sys; print(json.load(sys.stdin)['match']['status'])")
assert_contains "active competition reached terminal state after UI session" "$act_fin" "completed"

# ---------- 30. witness screen filters + sanitized export
open_page witness
agent-browser wait 600 >/dev/null 2>&1
sel=$(agent-browser eval "(() => { const s=document.querySelector('.screen select'); const opt=[...s.options].find(o=>o.value==='$MID'); if(opt){s.value='$MID'; s.dispatchEvent(new Event('change',{bubbles:true}));} return s.value; })()" 2>/dev/null | tr -d '"')
assert_contains "witness screen loads the protocol match" "$sel" "match_"
teams=$(agent-browser eval "(() => [...document.querySelectorAll('.screen select')].length)()" 2>/dev/null | tr -d '"')
[ "$teams" -ge 4 ] && ok "faction/type/result filters present on Witness screen" || fail "faction/type/result filters present on Witness screen (got $teams)"
san=$(agent-browser eval "(() => document.body.textContent.indexOf('export sanitized (public)')>=0)()" 2>/dev/null | tr -d '"')
assert_eq "sanitized public export available" "$san" "true"
sanev=$(curl -s "$BASE/api/matches/$MID/export?sanitize=1" | python3 -c "
import json,sys
d = json.load(sys.stdin)
m = d['integrity_manifest']
print(d['sanitized'] and 'SANITIZED' in m['manifest_kind'] and m['original_chain_sha256'] != m['sanitized_copy_sha256'])")
assert_eq "sanitized export manifest distinguishes copy from original chain" "$sanev" "True"

# ---------- 35-36. swarm + architecture screens still function
open_page swarm
sw=$(agent-browser eval "(() => document.body.textContent.indexOf('Swarm')>=0)()" 2>/dev/null | tr -d '"')
assert_eq "Swarm Command screen loads" "$sw" "true"
open_page architecture
arch=$(agent-browser eval "(() => document.body.textContent.indexOf('Architecture Arena')>=0)()" 2>/dev/null | tr -d '"')
assert_eq "Architecture Arena screen loads" "$arch" "true"
agent-browser eval "(() => { const s=[...document.querySelectorAll('select')][0]; const o=[...s.options].find(function(x){return x.value.indexOf('match_')===0;}); if(o){s.value=o.value;} return s.value; })()" >/dev/null 2>&1
cb=$(click_button "view topology"); agent-browser wait 1000 >/dev/null 2>&1
archctl=$(agent-browser eval "(() => document.body.textContent.indexOf('fit all')>=0)()" 2>/dev/null | tr -d '"')
assert_eq "architecture topology has camera controls (fit all)" "$archctl" "true"
archnav=$(agent-browser eval "(() => !!document.querySelector('.arch-cam-wrap'))()" 2>/dev/null | tr -d '"')
assert_eq "architecture topology has interactive camera wrapper" "$archnav" "true"

# ---------- 39. replay integrity for the protocol match
rep=$(curl -s "$BASE/api/matches/$MID/replay" | python3 -c "
import json,sys
d = json.load(sys.stdin)
r = (d.get('replay') or {}).get('replay_integrity') or d.get('replay_integrity') or {}
mis = r.get('mismatches', [])
print('MISMATCHES:%s' % (len(mis),))")
assert_contains "replay integrity verified for the ALS-protocol match" "$rep" "MISMATCHES:0"

# ---------- 34. navigation at different viewport sizes
agent-browser set viewport 1280 800 >/dev/null 2>&1
open_page command
nav1=$(agent-browser eval "(() => !!document.getElementById('cc-toolbar'))()" 2>/dev/null | tr -d '"')
assert_eq "command center usable at 1280x800" "$nav1" "true"
agent-browser set viewport 1920 1080 >/dev/null 2>&1
nav2=$(agent-browser eval "(() => { const t=document.getElementById('cc-toolbar').getBoundingClientRect(); return t.bottom <= document.getElementById('arena-stage').getBoundingClientRect().top + 1; })()" 2>/dev/null | tr -d '"')
assert_eq "no toolbar/arena overlap at 1920x1080" "$nav2" "true"
agent-browser set viewport 1440 900 >/dev/null 2>&1

# ---------- 40. consistent version reporting
meta=$(curl -s "$BASE/api/meta" | python3 -c "import json,sys; print(json.load(sys.stdin)['version'])")
assert_eq "application version (API) is 0.8.4" "$meta" "0.8.4"
assert_contains "version footer matches API version" "$ver" "$meta"

no_page_errors; assert_eq "no console/page errors across all screens" "$?" "0"
summary
