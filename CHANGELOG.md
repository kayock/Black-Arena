## v1.1.0 — Native Operational API, Replay Integrity Repair & Samwise Integration

- **Reconciled baseline**: Built cleanly atop the unpackaged `v1.0.8` candidate tree (preserving all `v1.0.6` final-round fairness & native tool calling and `v1.0.7` outcome/protection-credit/pause-resume/inline-reasoning/transport-bounding repairs).
- **Scoped LAN Operational Surface (`lan_policy.py`, `lan_proxy.py`, `http.py`, `deploy/`)**: Preserved existing unauthenticated read-only LAN routes (`/api/health`, `/api/seasons*`, `/api/tournaments*`, `/api/matches*`, `/api/campaigns*`, `/api/events/stream`) while adding SHA-256 constant-time token authorization (`Authorization: Bearer` / `X-Black-Arena-Token`), fail-closed `503` when unconfigured, optional `X-Black-Arena-Operation` / `X-Black-Arena-Target` enforcement, header secret stripping, non-secret audit logging (`lan_audit.jsonl`), `HEAD` support (including SSE), dual-listener (`--lan-host` / `--lan-port`), and explicit `403` blocking of administrative, credential, and destructive routes.
- **Discovery & Non-Mutating Provider Inspection (`api.py`, `adapters/*.py`)**: Added `GET /api/capabilities`, `/api/modes`, `/api/modes/<id>`, `/api/providers`, `/api/providers/<id>`, `/api/models`, and `/api/endpoints/<id>/inspect` distinguishing `configured_models`, `stored_model_ids`, `loaded_model_ids`, `available_models`, `reachable`, and `compatible` without loading, stopping, or switching host models or exposing `api_key`.
- **Native Filtering, Pagination & Idempotency (`api.py`, `storage/db.py`)**: Added query filters (`status`, `mode`, `scenario_id`, `kind`, `execution_mode`, `season_id`, `parent_match_id`, `winner`, `q`, `limit`, `offset`) across list endpoints while keeping full lists when omitted. Bumped `SCHEMA_VERSION = 11` with `idempotency_records` and atomic `BEGIN IMMEDIATE` replay/conflict handling (`200` with `idempotent_replay=True`, `409` on payload mismatch) on match, tournament, and campaign creation.
- **Pause Race, Cancellation, Model Identity & Campaign Fixes (`conductor.py`, `tournament.py`, `campaigns.py`)**: Eliminated the `MatchRunner.pause()` step-boundary race (`_step_cv`, `_pause_abort`, `_active_pending.cancel()`), prevented restarting `"cancelled"` matches, recorded explicit `configured_model` vs `served_model` identity status on `E_MODEL_RESPONSE`, fixed `_agent_drift()` partial-budget handling and campaign round-2 carried `budget` initialization, and added async `cancel`/`export` for tournaments and campaigns plus `max_turns` (`[1, 400]`) propagation.
- **Replay Integrity Repair (`witness/recorder.py`, `engine/events.py`, `agents/memory.py`)**: Repaired live `match_ead580242b3764bb` replay divergence (seq 258 / final `state_hash` mismatch) by emitting Witness cognitive events (`E_NOTE_APPENDED`, `E_PRIORITIES_UPDATED`, `E_BELIEF_UPDATED`, `E_AGENT_SUSPENDED`) and backward-compatibly reconstructing pre-v1.1.0 cognitive and `fault_domain`-aware error state during replay without mutating historical DB rows.
- **Truthful Competition Reporting (`reporting.py`, `api.py`)**: Added `GET /api/matches/<id>/progress`, `/metrics`, and `/results` explicitly separating execution completion, full-round completion, early termination, provider failures, parse failures, rejected actions, duplicate actions, model mismatches, provisional vs final scores, replay verification, and overall `result_trustworthiness`.

# v1.0.7 candidate

- Wait for the actual match status and season text in the browser regressions.
- Award draw bonuses only for completed ties. Determine the winning team before applying outcome bonuses. Cancelled matches have no winner.
- Limit protection credit to elapsed rounds in active and finished games.
- Save the next scheduled agent with each checkpoint and resume unfinished rounds without repeating scheduled world events.
- Discard leading inline reasoning and reject ambiguous delimiters before parsing actions.
- Bound provider JSON at 16 MiB and classify truncated transfers as connection failures.

# v1.0.6

- Give every eligible agent its scheduled action in the final round when the round limit decides the match. Scenario objectives can still end a match mid-round.
- Forward configured native tool definitions to compatible providers and feed structured tool calls through the same reducer and permissions as text actions, including on the corrective retry.
- Reject malformed and multi-call native tool replies. Add HTTP-level regressions for final-round fairness and native tool-call handling.
- Keep the open Spectator lifecycle status in sync with the match while the connection indicator tracks the event stream.
- Forward Ollama's optional native structured-output format.

# Changelog

## v1.0.4 — Post-release reliability and integrity audit

- D21–D26: enforce exclusive data-directory server ownership and health PID checks; validate endpoint discovery and Ollama response shapes; distinguish advertised model IDs from unverified manual entries; reject contradictory roster sources, preserve resolved rematches, recheck participant configuration at startup, and avoid ambiguous season selection.
- D27–D28: stop incomplete experiment scheduling, exclude unfinished trials from completed statistics, register research match runners centrally, reject duplicate research execution, preserve campaign reputation before inference and during replay, recover existing campaign rounds and atomically commit completed checkpoints with their history.
- D29: validate complete inbound HTTP bodies, bound upload duration independently of inference, sanitize unexpected errors, and clean up SSE subscriptions after response-header disconnects.
- Additional lifecycle repairs: exception-safe fixture startup and cleanup, match-specific inference worker draining and scheduler cleanup, explicit recovery and teardown checks, accurate shutdown reports, and server-owned HTTP request tracking before database closure.
- Audit baseline commit `82142031df6ed9bc80e137bae7e89e5391e192a4` passed 415 Python tests with one genuine-inference acceptance test skipped, and Chromium CI passed (run 46231434022). An earlier candidate (`236fc1e`) passed local genuine inference and package qualification; those results do not cover subsequent repairs. The release workflow independently qualifies the final archive.

## v1.0.3 — Process safety and inference configuration integrity

- Validate Linux process ownership before trusting PID files or signaling a server; refuse uncertain ownership.
- Apply backend-specific thinking profiles, preserving explicit reasoning and chat template parameters. Generic compatible low reasoning is not guaranteed to disable reasoning.
- Bind external participant registration metadata to preflight fingerprints without including credentials or transient heartbeat/status data.
- Add 21 regression cases; report skipped test reasons in CI. The audit branch passed 372 Python tests (one skipped) and all 11 Chromium workflows using scripted inference fixtures. Real local inference is not independently verified.

## v1.0.2 — Upgrade and competition reliability

- Recover missing seasons tables in older and already-marked schema 9 databases via additive migration 10.
- Discover exact model IDs in faction dropdowns, auto-select a sole advertised model, and clear stale selections on endpoint changes.
- Reject stale preflight responses and configuration drift; open the exact successfully started match.
- Repair recursive arena mouse handlers and tournament competitor removal.
- Add upgrade lifecycle tests and Chromium CI, including model discovery. The repair branch and merge pull request passed all three Python jobs and all 11 browser workflows using scripted inference fixtures. Real local model inference remains unverified.

## v1.0.1 — Independent repairs

See `REPAIR_REPORT.md` for the changes, validation evidence and remaining limitations.

## v1.0.0 — Reliable Release (Milestones 1–5)

v1.0.0 completes the reliability-and-integrity milestone (M1), the operator
independence milestone (M2), the entertainment core (M3), the Trophy Room
(M4) and seasons (M5). It contains NO new inference behavior: all changes
are reliability, honesty-of-reporting, usability and derived-record work.

### Final stabilization pass
- Fixed the agent-id collision at match start: roster agents without an
  explicit id no longer inherit their template id (two agents from the same
  template — a legitimate lineup — previously failed validation with
  "duplicate agent id").
- Fixed the LIVE COMMENTARY panel (missing import — broken since M3), the
  tournament bracket modal freezing on terminal state (stale "pending"
  rounds shown instead of the outcome), and the spectator's inability to
  resume watching a match after an application restart (RECENT group now
  replays from the verified log).
- The arena badge now labels the execution classification (FIXTURE / MIXED /
  HUMAN) beside scenario and seed.
- Browser E2E: 10/10 workflows passing, verified twice consecutively; W6's
  intermittent create failure root-caused (agent-id collision + a silent
  roster fallback in the test) and eliminated. No timeouts were inflated to
  conceal stalls.

### Milestone 1 — reliability and integrity repair (D1–D20)
- Async tournament engine (black_arena/server/tournament.py): deterministic
  bracket generation (round robin, repeated, role reversal, elimination with
  byes), one match at a time in a background worker, resumable after restart
  (specs ride in the round record), authoritative winners mapped to bracket
  sides — never score sums.
- Fixed the tournament worker infinite loop on stale bye rows (the worker
  re-marked the same byes forever — previously indistinguishable from a
  database hang).
- Preflight now resolves roster_id references: saved rosters are validated
  as the actual competitors they contain, and the fingerprint binds them.
- Schema migration v8 (round seq), v9 (seasons) — additive, preserving all
  existing data.
- Storage hardening: per-thread writer connections, bounded write-lock
  acquisition (a stalled writer fails honestly instead of hanging workers),
  reader cursors always closed (WAL snapshot hygiene), graceful drain marks
  interrupted matches honestly.
- Frontend: tournament bracket UI with live standings; searchable model
  picker with manual entry (D10); mandatory preflight flow in the Command
  Center (D12); stable modal hooks for testing.
- Dedicated regression suites for D4/D6/D7/D18/D19 + tournament API + SSE
  replay/gap semantics (tests/test_v085_reliability.py).

### Milestone 2 — operator independence (v0.8.6)
- Connection Center status: GET /api/connections/status — concurrent short
  probes, 10 s cache, refresh parameter.
- One-click REMATCH: POST /api/matches/{id}/rematch — same roster and
  configuration, deterministic new seed, validated afresh through the shared
  authoritative creation path.
- Quick Match screen: persistent configuration (server-side settings),
  one-click LIVE start (auto preflight → create → start → Command Center),
  labeled fixture-test start, connection status strip.

### Milestone 3 — entertainment core (v0.9.0)
- Local deterministic commentary (frontend/js/arena/commentary.js):
  play-by-play derived ONLY from Witness events — no external AI, no extra
  model requests, nothing invented.
- Winner celebration banner in the Command Center driven by the
  authoritative match winner; rematch + replay shortcuts on the banner.
- Spectator commentary ticker.

### Milestone 4 — Trophy Room (v0.9.5)
- GET /api/career: per-model careers (stable identity D7 semantics, fixture
  competitions excluded D6, per-match dedup), verified champions
  (elimination finals / declared championships), rule-based achievements
  with cited evidence (First Blood, Iron Mind, Undefeated Streak,
  Marathoner, Champion).
- Trophy Room screen: champions, career leaderboard, achievements gallery.

### Milestone 5 — seasons (v1.0.0)
- Seasons: purely organizational periods. New matches, rematches and
  tournaments join the ACTIVE season automatically — stamped on the record
  row, OUTSIDE the validated configuration, so preflight fingerprints are
  unaffected. Closing a season preserves its standings forever.
- Per-season standings derived at query time with the same integrity
  semantics as careers (completed non-fixture competitions only, stable
  model identities, wins from authoritative outcomes).
- Season management in the Trophy Room (create → active → close →
  standings); active season indicator in Quick Match.
- Deletion guard: a season with recorded competitions can only be closed,
  never deleted — history is never rewritten.

### Efficiency and resource discipline
- No new polling, background workers or memory consumers; seasons and the
  Trophy Room are computed on demand from stored rows.
- No additional LLM requests anywhere in M2–M5.
- Existing context limits, timeouts and budgets untouched.


## v0.8.4 — Command Center & Live Intelligence Refinement

Baseline: GitHub kayock/Black-Arena @ c7ec2fba4c55e0a61aed815fe7a0ffc3c5ded853 (v0.8.3).

### First live competition learnings
The first genuine live AI-vs-AI trial (Bryce ALS F16 vs Q4_K_M on
hvgrd_glass_key, manually terminated at turn 10) exposed usability,
compatibility and experimental-quality defects. This release corrects them;
the terminated trial is a terminated trial — never represented as completed.

### Added
- Action protocol adapter layer: Meridian native, ALS text-helper
  (`{"tool": ..., "args": {...}}`), OpenAI-compatible native tool calling,
  deterministic auto-detection with conflict rejection, documented custom
  adapter registry (`black_arena/agents/protocols.py`, docs/PROTOCOL_ADAPTERS.md).
- Per-side / per-endpoint / per-agent action protocol selection with
  protocol-specific prompt instructions (ALS models are instructed in ALS syntax).
- Deterministic identifier resolution (`black_arena/engine/identifiers.py`):
  exact > unique case-insensitive > unique display-alias; ambiguity and unknowns
  rejected; hidden artifacts never leak; submitted vs resolved ids recorded in
  Witness. Ends the live trial's `Courtyard` vs `courtyard` rejections.
- Per-agent action protocol research metrics (parses, failures, retries,
  tokens, latency by detected protocol) in Witness + provenance.
- Repetition feedback: per-agent action history + `recent_actions_summary` in
  the projection (productive vs unproductive repetition, seal status, no-new-info
  streak) — informational only; scoring untouched.
- Configurable context policy per agent template (`notebook_window`,
  `messages_window`, `artifact_content_chars`, `compact_map`); defaults preserve
  v0.8.3 behavior; policy travels with the roster and is visible in configs.
- Sanitized public research export (`/export?sanitize=1`) with a manifest that
  distinguishes the public copy from the original hash-chained event log.
- Competition classification in provenance (`completed_live_competition`,
  `terminated_live_trial`, failed/cancelled/fixture variants) — a terminated
  trial can never present as a completed match.
- GET /api/protocols endpoint; DB migration v6 (protocol_metrics column) —
  fully backward compatible with v0.8.3 databases.

### Changed
- Default inference timeout 90 s → 1800 s (application + endpoint), clearly
  labeled in seconds; explicit user timeouts preserved; discovery/health probes
  keep short independent timeouts; no hidden 90 s generation deadlines remain.
- Elapsed inference request time shown per agent in the Command Center; slow
  models are never auto-classified as stalled while their request is valid.
- Command Center rebuilt: dedicated match toolbar (selection, new match, status
  chip, turn + ACTUAL limit or Unlimited, start/pause/resume/terminate/reset,
  perspective, fullscreen, view controls) — nothing overlaps the arena.
- Resizable panels: draggable dividers (faction widths, witness height), panel
  collapse buttons, saved layout restored automatically, restore-default action.
- Interactive arena navigation: drag pan, cursor-centered wheel zoom, touch
  pinch, zoom in/out, fit all, reset view, center on agent/artifact, camera
  lock, minimap, auto-fit on scenario load; Architecture Arena got equivalent
  camera controls.
- Fullscreen fixed (root cause: CSS-only class collapsed grid tracks while the
  canvas kept stale pixel dimensions → black screen). Now the real Fullscreen
  API on the arena stage + ResizeObserver redraw; live events keep rendering;
  accessible pan/zoom/fit/reset/exit controls in fullscreen.
- Match lifecycle indicators: full status vocabulary (created/ready/running/
  waiting-for-inference/paused/completed/terminated/failed/cancelled); team
  panels show live participation state (never "waiting for match" during
  competition); agent states idle/queued/inference-in-progress/response
  received/validation/accepted/rejected/unavailable/finished; token-generation
  claims only from actual telemetry.
- Witness: faction/type/result filters, search, auto-follow toggle, visual
  pause (never pausing the competition), copy visible/report, expandable
  full-width inspection, sanitized export, seed display, wrapping for long
  Windows model paths.
- Campaigns nav glyph fixed (was a literal text token causing overlap).

### Fixed
- Hunter-vs-Guardian role/objective assignment (the confirmed defect): defaults
  now DERIVE FROM THE SELECTED SCENARIO; preflight hard-rejects contradictory
  role/objective assignments; the confirmation dialog shows each faction's
  ACTUAL objective; deliberate role reversal is a validated, fingerprinted
  mechanism that remaps objectives, intelligence, artifact ownership/placement,
  team metadata — or is rejected for unsafe scenarios.
- Confirmation modal `[object HTMLSpanElement]` — modal rebuilt with correct
  element handling; regression-tested for `[object` anywhere.
- Version footer now renders the RUNNING version from /api/meta (stale cached
  labels impossible); Campaigns glyph; turn display `10 / ?` → actual limit or
  Unlimited; stale match-selector status on terminal events.

### Engine corrections found during verification
- `apply_world_event` returned the full Reducer tuple but callers unpacked two
  values — every scheduled scenario event (hvgrd kiln_surge at turn 10) crashed
  the turn loop. Fixed (pre-existing engine defect).
- Replay ignored the match's authoritative seed and deliberate role reversal —
  any explicitly seeded match showed false REPLAY DIVERGENCE. Fixed.
- `_record_action_history` NameError and `sealed_turn` attribute error (new in
  v0.8.4 development, caught by the new browser suites). Fixed.

### Verification
- Backend: full discovery suite (baseline + new protocol/identifier/role/
  timeout/export/context tests) — see TEST_REPORT.md.
- Browser: new e2e_v084_refinement.sh (55 functional checks) + all v0.8.3
  suites re-run unchanged (one updated expectation documents the corrected
  scenario-derived role defaults).
- Screenshots: docs/screenshots-v084/ (13 new captures, none reused).
