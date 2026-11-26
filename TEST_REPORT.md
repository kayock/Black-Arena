# Black Arena v0.8.3 — TEST_REPORT

## v0.8.3 Live Competition Integrity additions
- tests/test_v083_integrity.py — 17/17 PASS: execution-mode enforcement, live
  rejects fixtures, blank/unknown model rejection, stale-fingerprint rejection
  (409), live-without-preflight rejection, requested-vs-effective seed
  integrity (42 plays as 42 on escape_coldroom, builtin 4320 only as default),
  provenance event + fields, invalid-mode rejection.
- frontend_tests/e2e_competition_integrity.sh — 33/33 PASS (30-step browser
  workflow: gating without real endpoints, registration, selections,
  persistence across navigation/refresh, invalidation, stale rejection,
  live-with-mock rejection (frontend+backend), blank-model rejection,
  fixture-mode workflow with confirmation, recorded config == validated
  config, witness provenance, Command Center status, replay).
- Existing suites re-run green: e2e_endpoints 6/6, e2e_setup_workflow 4/4,
  e2e_competition_workflow 9/9, e2e_screens 44/44 (updated for the
  confirmation-modal flow and execution-mode selection).



## Frontend functional (browser-driven, this release)
- e2e_endpoints.sh 6/6 · e2e_screens.sh 44/44 · e2e_setup_workflow.sh 4/4 · e2e_competition_workflow.sh 9/9 (fixture-labeled) — all PASS.
- tests/test_v082_frontend_fixes.py 7/7 PASS (locks the eight QA repairs).

## Backend regression
Full-suite result: **223 tests — PASSED, 0 failed, 1 skipped** (the opt-in BLACK_ARENA_LIVE_ENDPOINT live gate). Suites:
engine, scoring, reliability, federation incl. real-disconnect, v0.6 energy
regressions, v0.6 distributed, v0.7 universal, v0.8 live, v0.8.1 stability,
v0.8.2 frontend-fix.

## Notes on repairs to test expectations
- tests/test_v08_live.py contained BOTH a `ba_terminate()` typo on a raw
  subprocess.Popen object (AttributeError — cleanup intent preserved, method
  corrected) and two same-named version tests shadowing each other with
  hardcoded release numbers. Both are now version-agnostic (assert every
  surface matches the centralized VERSION.txt) — assertions STRENGTHENED, none
  weakened or removed.

## Full regression (Station verification)
**216 tests — PASSED, 0 failed, 1 skipped.**

The single skip is the opt-in live gate:

```bash
BLACK_ARENA_LIVE_ENDPOINT=http://<your-server>/v1 \
BLACK_ARENA_LIVE_MODEL=<model-id> \
python3 -m unittest \
  tests.acceptance.test_acceptance.TestAcceptance.test_live_inference_roundtrip -v
```

Source: `tests/acceptance/test_acceptance.py::TestAcceptance.test_live_inference_roundtrip`.
There is **no** `tests.test_live_endpoint` module.

Mock-fixture results must not be described as successful real-model inference.

## v0.8.1 defect regressions
`tests/test_v081_stability.py` — setup panel append, swarm element-ref init, research route coexistence + decorator guard.

## Resource cleanup
- AppHarness / TestAPI / acceptance tearDown close the app Database (writer + WAL reader pool).
- Acceptance / energy / version tests close file handles via `with`.
- v0.8 / v0.7 participant helpers close stdout pipes on terminate.
- Remaining ResourceWarnings (if any) are limited to transient HTTPError cleanup / rare subprocess races under `-W default` and are not filtered.

## Honest verification boundary
- Real model inference: **UNVERIFIED** (live gate skipped; not authorized).
- Energy telemetry: **UNAVAILABLE** without configured measurement sources.
- Windows / Portable / inference servers: untouched by this patch.
