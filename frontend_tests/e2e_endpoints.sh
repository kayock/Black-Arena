#!/usr/bin/env bash
# Regression: Add Endpoint (v0.8.1 blocking defect) + full endpoint lifecycle.
set -u; cd "$(dirname "$0")" && source lib.sh "$1"
agent-browser close >/dev/null 2>&1
open_page endpoints
agent-browser find text "+ add endpoint" click >/dev/null 2>&1; agent-browser wait 500 >/dev/null 2>&1
if agent-browser eval "!!document.querySelector('.modal-head')" 2>/dev/null | grep -q true; then ok "Add Endpoint opens configuration modal"; else fail "Add Endpoint modal did not open"; fi
if no_page_errors; then ok "no JS errors after Add Endpoint click"; else fail "JS errors after Add Endpoint click"; fi
agent-browser snapshot -i >/dev/null 2>&1
NAME="E2E QA Endpoint $(date +%s)"
agent-browser eval "(() => { const m=document.getElementById('modal-dock'); const name=m.querySelector('input[placeholder*=\"Kayock\"]'); name.value='$NAME'; const url=m.querySelector('input[placeholder*=\"192.168\"]'); url.value='http://127.0.0.1:59955/v1'; return 'filled name+url'; })()" >/dev/null 2>&1
agent-browser eval "[...document.querySelectorAll('#modal-dock button')].find(function(b){return b.textContent==='save endpoint';}).click()" >/dev/null 2>&1
agent-browser wait 900 >/dev/null 2>&1
if no_page_errors; then ok "endpoint saved without errors"; else fail "errors while saving endpoint"; fi
agent-browser reload >/dev/null 2>&1; agent-browser wait --load networkidle >/dev/null 2>&1; agent-browser wait 600 >/dev/null 2>&1
if agent-browser eval "document.body.textContent.indexOf('$NAME')>=0" 2>/dev/null | grep -q true; then ok "saved endpoint persists after reload"; else fail "endpoint missing after reload"; fi
agent-browser eval "fetch('/api/endpoints').then(function(r){return r.json();}).then(function(d){var e=d.endpoints.find(function(x){return x.name==='$NAME';}); window.__e2e_ep=e?e.id:null; return !!e;})" >/dev/null 2>&1
EID=$(agent-browser eval "window.__e2e_ep" 2>/dev/null | tr -d '"')
[ -n "$EID" ] && [ "$EID" != "null" ] && ok "endpoint exists via API" || fail "endpoint not in API"
if curl -s -X POST "$BASE/api/endpoints/$EID/test" | grep -q '"ok"'; then ok "endpoint test endpoint responds"; else fail "endpoint test failed"; fi
agent-browser eval "fetch('/api/endpoints/$EID', {method:'DELETE'}).then(function(r){return 'deleted '+r.status;})" >/dev/null 2>&1
summary
