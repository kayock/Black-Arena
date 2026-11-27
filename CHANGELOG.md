# Changelog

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
