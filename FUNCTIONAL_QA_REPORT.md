# Black Arena v0.8.2 — FUNCTIONAL_QA_REPORT

Scope: browser-driven functional audit of every screen, all critical workflows
exercised through the actual UI, root-caused defects repaired, automated
regression added. Baseline: GitHub kayock/Black-Arena @ d645bde (v0.8.1).

## Defects found and corrected

| # | Defect | Root cause | Origin | Fix |
|---|--------|-----------|--------|-----|
| 1 | **BLOCKER: "+ add endpoint" does nothing** | `endpointModal` built its Cancel button with `onclick: close` as an argument to `openModal(...)` — `close` is a `const` declared by that same call → TDZ `ReferenceError` → modal never renders | **v0.8.0** (line identical at 70e310d; Cursor's diff never touched endpoints.js) | bound forwarder (`closeModal`) assigned after openModal returns; same pattern fixed in command.js "new match" modal |
| 2 | Command Center "+ new match" modal dead | same TDZ pattern | v0.8.0 | same fix |
| 3 | Campaigns "+ new campaign" dead | `openModal` called but never imported → ReferenceError | v0.8.0 (Cursor fixed Setup/Swarm/Research only) | added to ui.js import |
| 4 | Federation "+ pair a laboratory" dead | same missing import | v0.8.0 | added to ui.js import |
| 5 | Arena Forge "validate & save" silently dead | frontend posted `POST /api/scenarios/validate` which the backend router never registered (the arity-1 slot was import-only) | v0.8.0 backend | unified scenarios router handles `validate` (validate-only, synthetic id allowed) |
| 6 | Fresh Forge boards could never validate | default doc had empty `agents` list → structural validation always failed | v0.8.0 | starter agent per team in the default doc |
| 7 | Starter agents failed validation (no start location) | locations added after agents left `start_location` empty | v0.8.0 | addLocation seats any agent lacking a start location |
| 8 | Workbench blank on load | auto-load queried nonexistent `#workbench-wrap` id → `wrap.innerHTML` on null | v0.8.0 (same class as Cursor's sw-count fix) | pass the in-memory wrap node |

Every repair was verified through the actual browser (see matrix below), and
each is locked by an automated test (tests/test_v082_frontend_fixes.py and
frontend_tests/).

## Functional QA matrix (screen → workflows exercised → observed → status)

| Screen | Workflows exercised | Observed | Status |
|---|---|---|---|
| Models & Endpoints | add (modal, all backends), save, list, test (ok + unreachable-URL failure), discover models, edit params, reload persistence, app-restart persistence, delete + confirm dialog, validation toasts | modal opens; save→list→test "1 ms"→discover lists models→edit persists (timeout 75)→restart persists→delete confirmed→"fail — connection refused" shown for unreachable | **PASS** |
| First-Competition Setup | endpoint/model/role/scenario/seed/budget selection, preflight, start | preflight READY (honest fixture messaging); start enabled only after READY; navigates to Spectator | **PASS** |
| Competition (browser E2E) | full Hunter-vs-Guardian fixture workflow | both participants submitted accepted actions (p1+o1); match completed; final scores recorded; classified `mock_inference_fixture/fixture` | **PASS** |
| Command Center | new-match modal, match select, perspective + motion controls | modal opens (TDZ fixed); match loadable; live panels render | **PASS** |
| Agent Workshop | create (validation toast for empty verbs), list, duplicate, delete + confirm, persistence | agent created/persisted/duplicated/deleted | **PASS** |
| Team Builder | roster create with agent slot (validation: ≥1 agent), save, persistence | roster saved + persisted | **PASS** |
| Swarm Command | topology select, agent count +/−, layout, blueprint save/reload, persistence across reload | count 3→4→5; 5 node rows; blueprint persists (Cursor's repair intact) | **PASS** |
| Research History | summary/export/architectures routes, export CSV button, completed-match listing | all routes 200; match listed in Match History | **PASS** |
| Tournaments | create round-robin with sides | tournament created (status created) | **PASS** |
| Campaigns | create campaign with rounds/sides | campaign created (import fix verified) | **PASS** |
| Federation | pair laboratory, enable ingest | pairing saved + listed; ingest toggled true | **PASS** |
| Arena Forge | location/connection/artifact, validate & save, persistence | "✔ valid"; board persisted (`forge_board_*`) | **PASS** |
| Experiments | create experiment, arms, rosters, save | experiment created (≥2 arms validated) | **PASS** |
| Scenario Editor | blank board, create, per-scenario validate route | routes work; blank board created | **PASS** |
| Workbench | match/agent select, artifact panels | loads without TypeError (fix verified) | **PASS** |
| Witness / Forensics | match select, hash-chain evidence | hash-chain visible; 256 events recorded for the E2E match | **PASS** |
| Replay Theater | load completed match, play | replay loads; board renders; play runs | **PASS** |
| Spectator | live view, event stream | live updates driven by real SSE events | **PASS** |
| Architecture Arena | topology view of completed match | renders roster-derived topology + real activity | **PASS** |
| Compare / Player / Intelligence | controls present, error-free | render + controls OK | **PASS** |
| Energy / Hardware Observatory | read-only honest empty states | "no telemetry/UNAVAILABLE" honestly displayed; no fake controls | **PASS (by design)** |
| Settings | server settings save, reduced-motion toggle, persistence | `turn_delay_ms=300` persisted after reload | **PASS** |

Unimplemented-by-design controls are labeled as such in the UI (energy
observatory without a measurement source reports UNAVAILABLE rather than
showing a fake control).

## Automated test results

- Browser E2E suites (frontend_tests/, agent-browser CLI, dev-dependency only):
  - e2e_endpoints.sh — 6/6 PASS
  - e2e_screens.sh — 44/44 PASS
  - e2e_setup_workflow.sh — 4/4 PASS
  - e2e_competition_workflow.sh — 9/9 PASS
- Backend regression: see TEST_REPORT.md (full suite result).
- New static regression: tests/test_v082_frontend_fixes.py — 7/7 PASS.

## Honest boundaries

The E2E competition uses LABELED mock inference fixtures; it proves the
APPLICATION workflow, not model intelligence. Real-model verification and
physical telemetry remain unverified here (no hardware/model servers).


## v0.8.3 Live Competition Integrity — QA supplement

Root causes confirmed by reproduction:
- Defect A: Setup defaults were the first-listed option of each select (mock
  endpoint, Guardian/Guardian, escape room) — corrected preset with explicit
  real-endpoint selection and no silent mock fallback.
- Defect B: preflight marked mock endpoints ok:true with a note only, and
  match creation had no execution-mode concept — modes now enforced on both
  layers (frontend + backend), live requires preflight + fingerprint.
- Defect C: the Setup screen held NO state at all; every render rebuilt the
  defaults, and the preflight payload (endpoints+scenario) was structurally
  different from the start payload (roster+models+budgets) — full persistence
  implemented and the payloads unified into one validated configuration.
- Defect D: selector labels were fetched once at render — now refreshed on
  every authoritative lifecycle event.
- Seed: conductor.start() used the scenario definition's builtin seed
  (escape_coldroom ships 4320) and ignored the match's requested seed — the
  requested seed is now authoritative and both values are recorded.

Recorded-config verification (browser E2E, fixture-mode workflow): the
created match's roster endpoints/models/templates, scenario, seed and
execution mode equal the validated configuration exactly; requested seed ==
effective seed; witness records competition_provenance with
seed_matches_requested=true.
