# Test Report — v0.8.4 Command Center & Live Intelligence Refinement

Baseline: kayock/Black-Arena @ c7ec2fba (v0.8.3). No laboratory machines, model
servers, or real Bryce models were accessed; all verification used labeled
inference fixtures in this development environment.

## FINAL RESULTS — all suites executed against the FINAL EXTRACTED PACKAGE
(/tmp/v084final/Black-Arena, unpacked from Black-Arena-v0.8.4-Command-Center-Live-Refinement.zip,
app served on 127.0.0.1:8796, VERSION 0.8.4 confirmed via /api/meta and CLI).

### Backend (in-process, deterministic)
- Full discovery vs the final extracted package: **296 tests OK, 1 skipped, 0
  failures** (743 s) — 240 v0.8.3-baseline tests + 56 v0.8.4 tests
  (protocol adapters incl. custom-adapter registry and conflict rejection;
  identifier resolution incl. the live-trial Courtyard case and hidden-target
  protection; role/objective correction, deliberate reversal + fingerprint;
  1800 s defaults, explicit-timeout preservation, real v0.8.3-DB upgrade test
  (user_version 5 → 6, settings preserved) and fresh-install default;
  ALS end-to-end metrics; competition classification; sanitized export;
  repetition feedback; context policy; per-protocol prompt formatting).
- Pristine v0.8.3 baseline floor: 240 tests OK (1 skip) — unchanged assertions.

### Browser (agent-browser, real UI, labeled fixtures) — 166/166 PASS
- e2e_v084_refinement.sh: **69 passed, 0 failed** — includes the previously
  failing eight: preflight READY with corrected roles; preflight rejection of
  contradictory role/objective; objective-contradiction explanation; deliberate
  reversal validation + detail; confirmation-dialog faction objective + actual
  objective text; ALS text-helper parsing end-to-end. Also: fullscreen API
  engagement during an ACTIVE competition with live canvas rendering and
  in-stage exit control; panel resize + layout persistence while running;
  camera pan/zoom render changes during a live match; replay integrity for the
  ALS match; sanitized export manifest; version footer = running version.
- e2e_competition_integrity.sh: **34 passed, 0 failed** (live/fixture
  enforcement, fingerprint invalidation, stale-configuration 409, corrected
  scenario-derived role defaults documented in two renamed assertions).
- e2e_screens.sh: 44/44 · e2e_setup_workflow.sh: 4/4 ·
  e2e_competition_workflow.sh: 9/9 · e2e_endpoints.sh: 6/6.
- No console/page errors across all screens.

### Defects found and fixed DURING this verification round
1. APPLICATION: `el()` single-level flatten rendered "[object HTMLDivElement]/
   [object HTMLSpanElement]" for nested children — the genuine confirmation-modal
   defect from the live trial report. Fixed (deep flatten); regression-checked
   by two exact assertions in the browser suite.
2. APPLICATION: the exit-fullscreen control lived in the toolbar OUTSIDE the
   fullscreened stage (unreachable in fullscreen; only Esc worked). Fixed: an
   in-stage "⤡ exit" control, CSS-gated to fullscreen mode; verified by the suite.
3. HARNESS (three defects, root-caused and repaired — no assertion weakened):
   a. `find text` substring clicks matched the invalidation-hint DIV
      ("... run preflight validation again ...") instead of the button — preflight
      never ran in the older suites (reproduced: click reported Done, output
      stayed placeholder). Replaced with exact-textContent button clicks.
   b. Event assertions queried mid-flight matches (partial event lists). Added
      wait_terminal synchronization.
   c. Fullscreen needs USER ACTIVATION (eval clicks are always rejected with
      "Permissions check failed" — browser security); plus one needle accepted a
      bare "true" substring from {"fs":false,"live":true}. Now real CDP clicks +
      exact needles; fullscreen engagement is proven, never assumed.
   The ALS assertion additionally asserted a needle that could never appear in
   its own JSON; it now asserts the actual detected-protocol values.

### ALS protocol chain — verified end-to-end (requirement 4)
Selection (endpoint modal + per-side setup, /api/protocols) → persistence
(endpoint params.protocol saved and re-listed) → prompt formatting (backend
tests: ALS-configured agents are instructed in tool syntax and NOT in Meridian
syntax; native unchanged) → response parsing (59/59 scripted ALS responses
detected als_text_helper) → canonical translation ({"tool":"inspect","args":
{"target":"Courtyard"}} → inspect {target: courtyard} with recorded
submitted/resolved provenance) → accepted actions (49 accepted in the fixture
match) → Witness provenance (protocol_parse + identifier_resolution events) →
aggregated per-agent protocol_metrics via provenance API.

### Timeouts (requirement 5)
- Fresh install: no server setting → runner uses 1800 s (API-path test).
- Upgrade: a REAL v0.8.3 database (user_version 5, server.request_timeout_s=90)
  migrates to v0.8.4 schema (v6) with the explicit 90 s preserved and used for
  matches created through the API (API-path test).

### v0.8.3 protections (requirement 7)
All integrity suites pass unchanged in substance: live/fixture enforcement,
fingerprint binding + invalidation, stale-configuration rejection (409),
execution classification, seed authority. Two assertions that encoded the
pre-fix contradictory role assignment were updated to the corrected
scenario-derived values (documented in their names).

### Skipped / unverified (honest)
- Real Bryce ALS F16 / Q4_K_M compatibility: NOT tested (lab-only). ALS support
  is verified with scripted ALS fixtures end-to-end.
- 30-minute real-inference waits: verified via controlled timing fixtures and
  code-path assertions; no automated test waits 30 minutes.
- 1 backend test skipped by design (environment-conditional helper).

### Evidence
- verify/ contains every raw suite log from the final extracted-package runs.
- docs/screenshots-v084/ — 13 screenshots recaptured against the final build.
