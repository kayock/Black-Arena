# Black Arena — Development Roadmap & Progress Ledger

**Branch:** `develop/v1.0.0` (from `main` @ `71cb39e`, v0.8.4 audit baseline)
**Directive:** From v0.8.4 to v1.0.0 — The Competitor's Edition
**Ledger rule:** this file is updated after every completed defect/milestone so a
future session can resume without re-auditing. Status values:
`pending` → `in_progress` → `verified` (with evidence reference).

## Baseline (established 2026-11-27)

- HEAD at clone == `71cb39e` == audit baseline ⇒ none of the 20 findings were
  corrected upstream; all are verified present (see AUDIT_RECONCILIATION.md).
- Python 3.12.16, sqlite3 stdlib, pytest available. No third-party runtime deps
  (requirements.txt is documentation-only for the standard library).
- Baseline test suites: core suites pass (engine 34, security 8, scoring 12,
  replay 9, adapters 13, reliability 7, api 18). Version suites: run recorded in
  `verify/baseline_v084.log`. Known baseline warning: conductor thread writes to
  a closed DB after test teardown (live symptom of D19/D20).

## Milestone ledger

| Milestone | Version | Status | Evidence |
|---|---|---|---|
| M0 baseline + branch | — | verified | this file, verify/baseline_v084.log |
| M1 reliability repair D1–D20 | v0.8.5 | COMPLETE — incl. dedicated regression tests | docs/AUDIT_RECONCILIATION.md |
| M2 operator independence | v0.8.6 | code complete (Quick Match, rematch, Connection Center) | docs/AUDIT_RECONCILIATION.md |
| M3 entertainment core | v0.9.0 | code complete (commentary, celebration, navigation) | docs/AUDIT_RECONCILIATION.md |
| M4 trophy room / careers | v0.9.5 | code complete (career.py + trophy.js) | docs/AUDIT_RECONCILIATION.md |
| M5 polish / stable release | v1.0.0 | pending — seasons + browser E2E + final audit remain | docs/RELEASE_VERIFICATION.md |

## D1–D20 implementation order (M1)

Backend first, then frontend, then docs:

1. D1 openai_compat parser (`adapters/openai_compat.py`) + conductor adapter-defect
   classification (no unfair suspension; reasoning never becomes an action).
2. D14 budget defaults + actionable validation (`server/integrity.py`).
3. D15 pre-inference token budget enforcement (`server/conductor.py`).
4. D5 explicit fixture classification (`server/integrity.py`, `server/api.py`,
   db migration v7, `frontend/js/screens/setup.js`).
5. D17 schema version constant + duplicate-route detection (`storage/db.py`,
   `server/api.py`).
6. D18 static containment (`server/http.py`).
7. D19 graceful shutdown ordering (`__main__.py`, `start.sh`, `stop.sh`).
8. D6 research summaries exclude fixtures (`server/api.py`).
9. D7 match counting + stable model identity (`server/api.py`).
10. D12 shared authoritative validation path (all creation routes).
11. D8/D9 async tournament progression + real bracket generation
    (`server/tournament.py` new module, `server/api.py`,
    `frontend/js/screens/tournaments.js`).
12. D13 SSE sequence IDs + catch-up + dedup + backoff (`server/sse.py`,
    `server/http.py`, `frontend/js/api.js`, `frontend/js/screens/command.js`).
13. D2/D3/D20 spectator route fix + lifecycle (`frontend/js/screens/spectator.js`,
    `frontend/js/screens/setup.js`).
14. D4/D11 endpoint editor param preservation + real-connection pre-save test
    (`frontend/js/screens/endpoints.js`).
15. D10 searchable model pickers with manual entry (`frontend/js/screens/teams.js`).
16. D16 documentation truth pass (README/Settings; mode count derived from
    registry — verified 29 modes at baseline).

## Session log

- 2026-11-27: repo cloned; branch created; baseline verified; ledger written.
- M1 implemented: D1–D20 backend+frontend fixes per docs/AUDIT_RECONCILIATION.md.
  Version bumped to 0.8.5. Suites green after contract updates:
  integrity 27, api 18, v084 45, v07 8, v08_live 7, acceptance 20,
  engine/scoring/security/replay 63 (all passed, 2-3 skips).
- 2026-11-28 (session 2): M1 leftovers DONE (frontend pieces, D4/D6/D7/D18/D19
  regression tests, tournament API tests, SSE replay/gap tests). MAJOR FIX:
  tournament worker spin on stale bye rows (looked like a DB hang) + roster_id
  resolution in preflight + spec propagation + migration v8 + per-thread
  writer connections + reader cursor hygiene + drain persists interrupted
  state. M2 Quick Match/rematch/Connection Center, M3 commentary/celebration,
  M4 career.py/Trophy Room implemented. Version 0.9.5.
- RESUME POINT for next session (M5 only):
  1. Remaining M1 hardening tests (see AUDIT_RECONCILIATION 'Remaining
     limitations' 1-5): D4/D6/D7 dedicated regression tests, containment
     tests, SIGTERM recovery test, GUI tournament run, browser SSE catch-up.
  2. Frontend pieces still pending for M1: tournaments.js UI (formats +
     async run + standings), teams.js searchable model picker (D10 edit),
     command.js newMatchModal preflight flow (D12 UI side).
     NOTE: teams.js and command.js UI edits were NOT yet applied this session;
     tournaments.js UI was NOT yet updated for the new async API.
  3. Then proceed to M2 (v0.8.6): Connection Center, persistent config,
     Quick Match — per directive.

## Boundary reminders (from the directive, restated for every session)

- No access to the owner's Windows computer or real remote systems.
- No new credentials/API keys/auth requirements.
- No reduced contexts, timeouts, or token budgets.
- No cloud services or online runtime dependencies; stdlib-only backend.
- Fixture tests never claim real-model compatibility.
- Never substitute simulated results for genuine inference.
