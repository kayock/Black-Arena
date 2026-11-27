#!/usr/bin/env bash
# v0.8.3 browser E2E: the 30-step live-competition-integrity workflow.
# Uses LABELED mock inference fixtures as stand-in "real" openai_compat
# endpoints (named WITHOUT mock/fixture so they classify as live) plus the
# builtin mock fixture endpoint for the fixture-mode workflow.
set -u; cd "$(dirname "$0")" && source lib.sh "$1"
if ! curl -s --max-time 2 http://127.0.0.1:9401/v1/models | grep -q fixture; then
  echo "[SKIP] labeled fixture servers not running — start frontend_tests/fixture_servers.py"; exit 0; fi
agent-browser close >/dev/null 2>&1

# steps 1-2: open Setup with NO real endpoints registered → live cannot start
open_page endpoints
agent-browser eval "fetch('/api/endpoints', {method:'DELETE'})" >/dev/null 2>&1
for id in $(curl -s "$BASE/api/endpoints" | python3 -c "import json,sys; print(' '.join(e['id'] for e in json.load(sys.stdin)['endpoints'] if e['id']!='ep_mock_fixture'))" 2>/dev/null); do
  curl -s -X DELETE "$BASE/api/endpoints/$id" >/dev/null; done
open_page setup
agent-browser eval "localStorage.removeItem('black_arena_setup_v1')" >/dev/null 2>&1
agent-browser reload >/dev/null 2>&1; agent-browser wait --load networkidle >/dev/null 2>&1; agent-browser wait 800 >/dev/null 2>&1
agent-browser eval "(() => { const s=document.getElementById('su-execution-mode'); s.value='live'; s.dispatchEvent(new Event('change',{bubbles:true})); return s.value; })()" >/dev/null 2>&1
agent-browser wait 400 >/dev/null 2>&1
dis=$(agent-browser eval "document.getElementById('su-invalidated').textContent" 2>/dev/null | tr -d '"')
assert_contains "live mode without real endpoints shows config requirement" "$dis" "LIVE"
en=$(agent-browser eval "document.getElementById('su-start').disabled" 2>/dev/null | tr -d '"')
assert_eq "start disabled with no real endpoints (live)" "$en" "true"

# step 3: register two labeled test inference endpoints (openai_compat, real-kind)
for side in purple orange; do
  port=$([ $side = purple ] && echo 9401 || echo 9402)
  agent-browser open "$BASE/#/endpoints" >/dev/null 2>&1; agent-browser wait --load networkidle >/dev/null 2>&1; agent-browser wait 600 >/dev/null 2>&1
  agent-browser find text "+ add endpoint" click >/dev/null 2>&1; agent-browser wait 400 >/dev/null 2>&1
  agent-browser eval "(() => { const m=document.getElementById('modal-dock'); m.querySelector('input[placeholder*=\"Kayock\"]').value='Bryce ALS ${side} (test interface)'; m.querySelector('input[placeholder*=\"192.168\"]').value='http://127.0.0.1:$port/v1'; return 'filled'; })()" >/dev/null 2>&1
  agent-browser eval "[...document.querySelectorAll('#modal-dock button')].find(function(b){return b.textContent==='save endpoint';}).click()" >/dev/null 2>&1
  agent-browser wait 800 >/dev/null 2>&1
done
n_real=$(curl -s "$BASE/api/endpoints" | python3 -c "import json,sys; d=json.load(sys.stdin)['endpoints']; print(sum(1 for e in d if e['id']!='ep_mock_fixture'))")
assert_eq "two labeled test inference endpoints registered" "$n_real" "2"

# steps 4-7: select endpoints, model ids, Hunter/Guardian, hvgrd scenario, seed, budgets
open_page setup
agent-browser eval "(() => { const g=id=>document.getElementById(id); const ps=g('su-purple-ep'), os=g('su-orange-ep'); const pe=[...ps.options].find(function(o){return o.textContent.indexOf('Bryce ALS purple')>=0;}); const oe=[...os.options].find(function(o){return o.textContent.indexOf('Bryce ALS orange')>=0;}); ps.value=pe.value; os.value=oe.value; ps.dispatchEvent(new Event('change',{bubbles:true})); os.dispatchEvent(new Event('change',{bubbles:true})); g('su-purple-model').value='fixture-purple-7b'; g('su-orange-model').value='fixture-orange-3b'; /* v0.8.4: roles are derived from the selected scenario (corrected HvG defect) — defaults asserted below */ const ms=g('su-mode'); ms.value='hunter_vs_guardian'; ms.dispatchEvent(new Event('change',{bubbles:true})); const ss=g('su-scenario'); if([...ss.options].some(function(o){return o.value==='hvgrd_glass_key';})) ss.value='hvgrd_glass_key'; g('su-seed').value='42'; g('su-actions').value='60'; g('su-tokens').value='30000'; const em=g('su-execution-mode'); em.value='live'; em.dispatchEvent(new Event('change',{bubbles:true})); return 'configured'; })()" >/dev/null 2>&1
agent-browser wait 600 >/dev/null 2>&1
scen=$(agent-browser eval "document.getElementById('su-scenario').value" 2>/dev/null | tr -d '"')
assert_contains "hunter_vs_guardian mode selects compatible scenario" "$scen" "hvgrd"

# step 8: preflight
cb=$(click_button "run preflight validation") >/dev/null 2>&1; agent-browser wait 1500 >/dev/null 2>&1
pf=$(agent-browser eval "document.getElementById('su-preflight').textContent" 2>/dev/null | tr -d '"')
assert_contains "preflight READY with validated fingerprint" "$pf" "validated configuration bound"

# steps 9-10: navigate away and return → settings persist
agent-browser open "$BASE/#/agents" >/dev/null 2>&1; agent-browser wait 700 >/dev/null 2>&1
open_page setup
agent-browser wait 400 >/dev/null 2>&1
pe2=$(agent-browser eval "(() => { const s=document.getElementById('su-purple-ep'); return s.selectedOptions[0].textContent; })()" 2>/dev/null | tr -d '"')
assert_contains "purple endpoint survives navigation" "$pe2" "Bryce ALS purple"
mo2=$(agent-browser eval "document.getElementById('su-purple-model').value" 2>/dev/null | tr -d '"')
assert_eq "purple model survives navigation" "$mo2" "fixture-purple-7b"
ro2=$(agent-browser eval "document.getElementById('su-purple-role').value" 2>/dev/null | tr -d '"')
assert_eq "purple role Guardian survives navigation (v0.8.4 scenario-derived correction)" "$ro2" "agt_brass_guardian"
ro3=$(agent-browser eval "document.getElementById('su-orange-role').value" 2>/dev/null | tr -d '"')
assert_eq "orange role Hunter survives navigation (v0.8.4 scenario-derived correction)" "$ro3" "agt_pip_hunter"
se2=$(agent-browser eval "document.getElementById('su-seed').value" 2>/dev/null | tr -d '"')
assert_eq "seed survives navigation" "$se2" "42"
ac2=$(agent-browser eval "document.getElementById('su-actions').value" 2>/dev/null | tr -d '"')
assert_eq "action budget survives navigation" "$ac2" "60"
em2=$(agent-browser eval "document.getElementById('su-execution-mode').value" 2>/dev/null | tr -d '"')
assert_eq "execution mode survives navigation" "$em2" "live"
fp2=$(agent-browser eval "(JSON.parse(localStorage.getItem('black_arena_setup_v1')||'{}').preflight_fingerprint||'').length" 2>/dev/null | tr -d '"')
[ "$fp2" != "0" ] && [ -n "$fp2" ] && ok "validated fingerprint survives navigation" || fail "fingerprint lost on navigation"

# step 11-12: refresh the browser → persistence
agent-browser reload >/dev/null 2>&1; agent-browser wait --load networkidle >/dev/null 2>&1; agent-browser wait 800 >/dev/null 2>&1
om2=$(agent-browser eval "document.getElementById('su-orange-model').value" 2>/dev/null | tr -d '"')
assert_eq "orange model survives refresh" "$om2" "fixture-orange-3b"
roo=$(agent-browser eval "document.getElementById('su-orange-role').value" 2>/dev/null | tr -d '"')
assert_eq "orange role Hunter survives refresh (v0.8.4 scenario-derived correction)" "$roo" "agt_pip_hunter"
fp3=$(agent-browser eval "(JSON.parse(localStorage.getItem('black_arena_setup_v1')||'{}').preflight_fingerprint||'').length" 2>/dev/null | tr -d '"')
[ "$fp3" != "0" ] && [ -n "$fp3" ] && ok "validated fingerprint survives refresh" || fail "fingerprint lost on refresh"

# step 15-16: change a setting after successful preflight → start disabled
agent-browser eval "(() => { const g=document.getElementById('su-seed'); g.value='99'; g.dispatchEvent(new Event('change',{bubbles:true})); return 'seed changed'; })()" >/dev/null 2>&1
agent-browser wait 400 >/dev/null 2>&1
inv=$(agent-browser eval "document.getElementById('su-invalidated').textContent" 2>/dev/null | tr -d '"')
assert_contains "changing a setting invalidates preflight" "$inv" "no longer matches"
en2=$(agent-browser eval "document.getElementById('su-start').disabled" 2>/dev/null | tr -d '"')
assert_eq "start disabled pending fresh validation" "$en2" "true"

# step 17-18: attempt to submit a stale validated configuration → backend 409
pf_old=$(agent-browser eval "JSON.parse(localStorage.getItem('black_arena_setup_v1')).preflight_fingerprint" 2>/dev/null | tr -d '"')
stale=$(curl -s -o /dev/null -w "%{http_code}" -X POST "$BASE/api/matches" -H "Content-Type: application/json" -d "{\"scenario_id\":\"$scen\",\"execution_mode\":\"live\",\"preflight_fingerprint\":\"$pf_old\",\"seed\":99,\"budget\":{\"actions\":60,\"tokens\":30000},\"roster\":{\"purple\":{\"agents\":[{\"template_id\":\"agt_brass_guardian\",\"id\":\"p1\",\"endpoint_id\":\"$(curl -s "$BASE/api/endpoints" | python3 -c "import json,sys; print([e['id'] for e in json.load(sys.stdin)['endpoints'] if 'purple' in e['name']][0])")\",\"model\":\"fixture-purple-7b\",\"budget\":{\"actions\":60,\"tokens\":30000}}]},\"orange\":{\"agents\":[{\"template_id\":\"agt_pip_hunter\",\"id\":\"o1\",\"endpoint_id\":\"$(curl -s "$BASE/api/endpoints" | python3 -c "import json,sys; print([e['id'] for e in json.load(sys.stdin)['endpoints'] if 'orange' in e['name']][0])")\",\"model\":\"fixture-orange-3b\",\"budget\":{\"actions\":60,\"tokens\":30000}}]}}}")
assert_eq "stale validated configuration rejected by backend (409)" "$stale" "409"

# step 19-20: attempt a live competition with the builtin mock endpoints → both layers reject
open_page setup
agent-browser eval "(() => { localStorage.setItem('black_arena_setup_v1', JSON.stringify({purple_ep:'ep_mock_fixture', orange_ep:'ep_mock_fixture', purple_model:'', orange_model:'', purple_role:'agt_pip_hunter', orange_role:'agt_brass_guardian', mode:'hunter_vs_guardian', scenario:'hvgrd_glass_key', seed:42, actions:60, tokens:30000, energy:false, execution_mode:'live'})); return 'seeded mock config'; })()" >/dev/null 2>&1
agent-browser reload >/dev/null 2>&1; agent-browser wait --load networkidle >/dev/null 2>&1; agent-browser wait 800 >/dev/null 2>&1
cb=$(click_button "run preflight validation") >/dev/null 2>&1; agent-browser wait 1200 >/dev/null 2>&1
pfm=$(agent-browser eval "document.getElementById('su-preflight').textContent" 2>/dev/null | tr -d '"')
assert_contains "frontend preflight rejects live-with-mocks" "$pfm" "NOT READY"
mresp=$(curl -s -o /dev/null -w "%{http_code}" -X POST "$BASE/api/matches" -H "Content-Type: application/json" -d '{"scenario_id":"hvgrd_glass_key","execution_mode":"live","preflight_fingerprint":"x","seed":42,"budget":{"actions":60,"tokens":30000},"roster":{"purple":{"agents":[{"template_id":"agt_pip_hunter","id":"p1","endpoint_id":"ep_mock_fixture","model":"m","budget":{"actions":60,"tokens":30000}}]},"orange":{"agents":[{"template_id":"agt_brass_guardian","id":"o1","endpoint_id":"ep_mock_fixture","model":"m","budget":{"actions":60,"tokens":30000}}]}}}')
assert_eq "backend rejects live competition with mock endpoints (400)" "$mresp" "400"

# step 21-22: blank model identifiers rejected (live, real endpoints)
rids=$(curl -s "$BASE/api/endpoints" | python3 -c "import json,sys; d=[e['id'] for e in json.load(sys.stdin)['endpoints'] if e['id']!='ep_mock_fixture']; print(d[0]+' '+d[1])")
epa=$(echo $rids | cut -d' ' -f1); epb=$(echo $rids | cut -d' ' -f2)
blank=$(curl -s -o /dev/null -w "%{http_code}" -X POST "$BASE/api/matches" -H "Content-Type: application/json" -d "{\"scenario_id\":\"$scen\",\"execution_mode\":\"live\",\"preflight_fingerprint\":\"x\",\"seed\":42,\"budget\":{\"actions\":60,\"tokens\":30000},\"roster\":{\"purple\":{\"agents\":[{\"template_id\":\"agt_pip_hunter\",\"id\":\"p1\",\"endpoint_id\":\"$epa\",\"model\":\"\",\"budget\":{\"actions\":60,\"tokens\":30000}}]},\"orange\":{\"agents\":[{\"template_id\":\"agt_brass_guardian\",\"id\":\"o1\",\"endpoint_id\":\"$epb\",\"model\":\"\",\"budget\":{\"actions\":60,\"tokens\":30000}}]}}}")
assert_eq "blank model identifiers rejected by backend (400)" "$blank" "400"

# step 25-30: complete an EXPLICITLY SELECTED fixture competition; recorded
# configuration must match the validated one exactly
open_page setup
agent-browser eval "(() => { const g=id=>document.getElementById(id); const em=g('su-execution-mode'); em.value='fixture'; em.dispatchEvent(new Event('change',{bubbles:true})); const ps=g('su-purple-ep'), os=g('su-orange-ep'); ps.value='ep_mock_fixture'; os.value='ep_mock_fixture'; ps.dispatchEvent(new Event('change',{bubbles:true})); os.dispatchEvent(new Event('change',{bubbles:true})); const ms=g('su-mode'); ms.value=''; ms.dispatchEvent(new Event('change',{bubbles:true})); g('su-scenario').value='sandbox_blank'; g('su-purple-role').value='agt_pip_hunter'; g('su-orange-role').value='agt_brass_guardian'; g('su-seed').value='42'; g('su-actions').value='60'; g('su-tokens').value='30000'; return 'fixture config'; })()" >/dev/null 2>&1
cb=$(click_button "run preflight validation") >/dev/null 2>&1; agent-browser wait 1200 >/dev/null 2>&1
pf2=$(agent-browser eval "document.getElementById('su-preflight').textContent" 2>/dev/null | tr -d '"')
assert_contains "fixture-mode preflight READY (deliberate selection)" "$pf2" "validated configuration bound"
cb=$(click_button "start competition") >/dev/null 2>&1; agent-browser wait 600 >/dev/null 2>&1
conf=$(agent-browser eval "!!document.querySelector('.modal-head') && document.querySelector('.modal-head').textContent.indexOf('confirm competition startup')>=0" 2>/dev/null | tr -d '"')
assert_eq "confirmation summary modal shown before startup" "$conf" "true"
warn=$(agent-browser eval "(() => { const els=[...document.querySelectorAll('#modal-dock div')].map(function(d){return d.textContent;}); return els.some(function(t){return t.indexOf('FIXTURE COMPETITION')>=0;}); })()" 2>/dev/null | tr -d '"')
assert_eq "fixture competition prominently labeled in confirmation" "$warn" "true"
agent-browser eval "[...document.querySelectorAll('#modal-dock button')].find(function(b){return b.textContent.indexOf('start — confirmed')>=0;}).click()" >/dev/null 2>&1
agent-browser wait 2500 >/dev/null 2>&1
url=$(agent-browser get url 2>/dev/null)
assert_contains "navigates to Spectator after confirmed start" "$url" "#/spectator"
MID=$(curl -s "$BASE/api/matches" | python3 -c "import json,sys; print(json.load(sys.stdin)['matches'][0]['id'])")
title=$(curl -s "$BASE/api/matches/$MID" | python3 -c "import json,sys; print(json.load(sys.stdin)['match']['title'])")
assert_contains "fixture match NOT titled First live match" "$title" "fixture competition"
st="running"; for i in $(seq 1 40); do st=$(curl -s "$BASE/api/matches/$MID" | python3 -c "import json,sys; print(json.load(sys.stdin)['match']['status'])"); case "$st" in completed|terminated) break;; esac; sleep 3; done
assert_eq "fixture competition completes" "$st" "completed"
# recorded config must match validated config exactly
match_ok=$(python3 - "$MID" "$BASE" <<'PYEOF'
import json, sys, urllib.request
mid, base = sys.argv[1], sys.argv[2]
prov = json.load(urllib.request.urlopen(f"{base}/api/matches/{mid}/provenance"))
m = json.load(urllib.request.urlopen(f"{base}/api/matches/{mid}"))["match"]
vc = prov.get("validated_config") or {}
roster = m.get("roster") or {}
ok = True
for team in ("purple", "orange"):
    a0 = (roster.get(team, {}).get("agents") or [{}])[0]
    v_agents = (vc.get("roster") or {}).get(team) or []
    # validated snapshot shape: per-agent list (v0.8.3 fingerprint fix);
    # tolerate older flat shapes for robustness
    v = v_agents[0] if isinstance(v_agents, list) and v_agents else \
        (v_agents if isinstance(v_agents, dict) else {})
    if a0.get("endpoint_id") != v.get("endpoint_id"): ok = False
    if (a0.get("model") or "") != (v.get("model") or ""): ok = False
    if a0.get("template_id") != v.get("template_id"): ok = False
if vc.get("scenario_id") != m.get("scenario_id"): ok = False
if vc.get("seed") not in (None, m.get("seed")): ok = False
if prov.get("requested_seed") != prov.get("effective_seed"): ok = False
if prov.get("execution_mode") != "fixture": ok = False
print("match" if ok else "mismatch")
PYEOF
)
assert_eq "recorded configuration exactly matches validated configuration" "$match_ok" "match"
acts=$(curl -s "$BASE/api/matches/$MID/events" | python3 -c "
import json,sys
ev=json.load(sys.stdin)['events']
acc=[e for e in ev if e['type']=='action_accepted']
reqs=[e for e in ev if e['type']=='model_request']
actors=set(e['actor'] for e in acc)
print('both' if len(actors)>=2 and len(reqs)>=2 else 'missing')")
assert_eq "both participants performed fixture inference requests" "$acts" "both"
prov=$(curl -s "$BASE/api/matches/$MID/provenance" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['classification']+'/'+d['verification'])")
assert_contains "witness provenance records fixture classification" "$prov" "mock_inference_fixture"
evts=$(curl -s "$BASE/api/matches/$MID/events" | python3 -c "
import json,sys
ev=json.load(sys.stdin)['events']
print('yes' if any(e['type']=='competition_provenance' for e in ev) else 'no')")
assert_eq "witness recorded competition provenance event" "$evts" "yes"
open_page command
if agent-browser eval "(() => { const s=document.querySelectorAll('select')[0]; const o=[...s.options].find(function(x){return x.value==='$MID';}); return o ? o.textContent : ''; })()" 2>/dev/null | grep -q "completed"; then ok "Command Center selector shows completed status (Defect D)"; else fail "selector still shows stale status"; fi
open_page replay
if agent-browser eval "(() => { const s=document.querySelectorAll('select')[0]; const o=[...s.options].find(function(x){return x.value==='$MID';}); if(o){s.value=o.value; s.dispatchEvent(new Event('change',{bubbles:true})); return true;} return false; })()" 2>/dev/null | grep -q true; then ok "replay integrity: completed match loads in Replay Theater"; else fail "replay load"; fi
summary
