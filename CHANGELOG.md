# Changelog

All notable changes to Black Arena are documented here. The engine name is Meridian; the application and project identity is Black Arena.

## 0.8.1 — Stability Patch

### Fixed
- **First-Competition Setup**: the setup form panel was constructed but never appended to the screen body, so only the title/subtitle rendered. The panel is now attached; purple/orange endpoint selects each receive independent option nodes; mode filter, token budget, action budget, and optional energy telemetry controls are exposed using existing APIs.
- **Swarm Command**: initial `renderNodes()` called `document.getElementById("sw-count")` before the screen was attached to the document, throwing and blanking the screen. Layout now uses in-memory element references; agent add/remove, save/reload via localStorage, and roster JSON generation remain available.
- **Research History**: a second `@route("GET", "research", 1)` registration for architecture benchmarks overwrote the summary/export handler, so `/api/research/summary` returned 404. Research resources are dispatched from a single unified handler; architectures, summary, and export coexist.
- **Resource cleanup**: AppHarness / API / acceptance tearDown now close the app Database (writer + WAL reader pool). File reads in acceptance offline checks and version consistency tests use context managers.

### Docs
- Corrected the live-inference gate documentation: the executable test is
  `tests.acceptance.test_acceptance.TestAcceptance.test_live_inference_roundtrip`
  with `BLACK_ARENA_LIVE_ENDPOINT` and `BLACK_ARENA_LIVE_MODEL` (not `tests.test_live_endpoint`).

### Tests
- Added `tests/test_v081_stability.py` covering the three confirmed defects (frontend source contracts + API routing coexistence).

## [0.5.0] — Research Edition

### Added — Engine (Meridian v0.5)
- Six new verbs: revise, disclose (controlled excerpts), invalidate, message (public/team/direct), bid (auctions with scheduled settlement), plus content-hypothesis claims for mystery modes.
- Document warfare: revision history, provenance, supersession, information expiration, compartments, partial perception (documents reveal in portions; possession grants full contents).
- Social layer: engine-computed reputation (trust), binding bilateral contracts via bargain obligations, comms archive, relationship-graph data derived from recorded events.
- Worlds: restricted sectors with access facts/keys, time-windowed locations, seal-off events, transferable resource chits (action-credit economy).
- Agent cognition: eight configurable modes; model-provided plans/beliefs/priorities stored as explicit game artifacts (never hidden reasoning).

### Added — Modes
- 14 new implemented modes with distinct mechanics (Spy vs Spy, Counterintelligence, Intelligence Auction, Alliance Under Fog, Black Box, Resource Wars, Guardian Siege, Decoy Labyrinth, Multi-Faction FFA, Cooperative Research, Diplomatic Crisis, Digital Civilization, AI Escape Room, Memory Wars, Scar League, Generational Hardening, Human vs AI, Persistent Campaign, Blind Tournament flag) — 24 playable example scenarios total.

### Added — Distributed Laboratories (Phase 7)
- HMAC-signed game-event envelopes; strict duplicate/out-of-order/gap/bad-signature rejection; mirror matches with verifiable host chains; disconnect/reconnect retry; offline lab packages with fresh chain re-verification (tampering voids); opt-in narrow ingest; two-lab test harness with independent instances.

### Added — Research systems
- Experiment Builder (arms × trials, honest statistics, JSON/CSV/markdown), persistent campaigns (reputation + resource carry-over, checkpoints, pause/resume), self-hardening generations (analysis proposals → human approval → validated g(N+1) with regression hashes), memory types with evidence-referenced auto-proposed lessons (human-approved).

### Added — Reliability (Phase 1)
- Interrupted-match recovery with checkpoint resume; cancellation during active inference; wall-clock inference timeouts; hostile-response containment; small-model JSON repair (never inventing actions); backend compatibility profiles; soak tests; failure-injection suite; latent v0.1.0 bug fixed.

### Added — Human participation (Phase 13)
- Human player slots under identical rules (fogged projection, same verb validation, same penalties).

### Added — UI
- Intelligence Workbench, Player Console, Experiments, Campaigns, Arena Forge (visual scenario editor), Federation screens; spectator perspectives (operator/purple/orange/agent/witness); animation intensity; relationship graph; tournament brackets; performance chart; cognition fields in the Agent Workshop.

## [0.1.0] — Phase 1 initial release

### Added — Engine (Meridian)
- Deterministic, event-driven arena reducer with a pure state model (locations, agents, artifacts, facts, rumors, offers, alliances, objectives, claims, vows, evidence).
- 13-verb lattice: inspect, investigate, move, seal, plant, burn, share, bargain, vow, claim, wait, defend, challenge — plus a system-only world_event verb and a plugin directory for extensions.
- Rejection-safe semantics: illegal/invalid verbs never move the world (acceptance-tested).
- Hash-chained append-only event log; tampering voids a match; state hashes recorded per accepted action.
- Deterministic scenario seeds; identical seeds produce identical initial state hashes; replay reproduces recorded state hashes exactly.
- Probabilistic perception with auditable (p, roll) records; seals (3-turn decay), defenses, role/scenario skill modifiers.
- Evidence-based claim verification: capture, identify_decoy, identify_objective, possession; false claims penalized and score zero capture points.
- Five game modes (Capture the Intelligence, Hunter vs Ghost, Hunter vs Guardian, Swarm vs Titan, Sandbox) via a data-driven mode registry; five additional modes listed as PLANNED.

### Added — Inference
- Model adapters for OpenAI-compatible endpoints, Ollama (native), llama.cpp (OpenAI layer + optional native /completion), LM Studio, Lemonade, vLLM, custom prefixes, and an explicitly labeled mock fixture for tests.
- Endpoint discovery, connection testing with latency, model selection, and exact passthrough of user-configured parameters (temperature, top_p, max_tokens, stop, context size, timeouts, thinking/reasoning controls where supported).
- Clear classification of model errors (connection/timeout/http/bad_response/config) and agent suspension after repeated failures.

### Added — Observation
- The Witness: independent recorder of model requests/responses, accepted and rejected actions, state changes, evidence, scores, tokens, latency, errors, communications, artifact movements.
- Replay Theater: reconstructs the recorded arena from the log with zero model calls and verifies state hashes ("replay matches recorded log" or divergence verdict).
- Twin Forge: same seed/board, fresh model decisions, badged as a different kind of result — never presented as a reproduction.

### Added — Scoring
- Independent scoring engine reading the event log only: captures, protection, defense, decoys, false claims, invalid actions, resource consumption, token efficiency, teamwork, adaptability (flagged heuristic), recovery, vows, challenges, outcome.
- Configurable constitution weights per mode/scenario/match; raw + weighted reports; underdetermined subscores flagged under the required-dissent policy.

### Added — Application
- Command center (approved palette: #05070A black base, purple #8B5CF6 / orange #F97316 team identity, green #22C55E evidence, crimson #DC2626 errors) with live canvas arena, role sigils, event-driven pulses/trails/breathing glows, fog-of-knowledge selector, timeline with event spikes, witness feed, animated scores, fullscreen arena, reduced-motion option.
- Eleven screens: Command Center, Model & Endpoint Manager, Agent Workshop, Team Builder, Scenario Editor, Intelligence Viewer (operator-only), Witness/Forensics (integrity verification + JSONL export), Replay Theater, Tournament Manager, Research & Benchmark History (CSV), Settings. Unimplemented features are labeled PLANNED; no fake buttons.
- Agent Workshop: create/edit/duplicate/import/export/delete templates; 13 builtin role templates as JSON; memory configuration with human-approved lessons (falsifier required).
- Six example scenarios including the seed-1847 exhibition board; JSON scenario validator that refuses unfair or malformed boards.
- Memory: match-local notebooks, persistent lessons with falsifiers, configurable capacity (experimental variable), import/export; prompt-channel only — model weights never modified.
- SQLite persistence (WAL, versioned migrations), config survival across restarts (acceptance-tested), start/stop/install/launcher scripts, stdlib-only installation.
- Automated tests: 130+ unit/integration/acceptance tests including the 20 mandatory acceptance checks mapped one-to-one; live-inference checks gated behind BLACK_ARENA_LIVE_ENDPOINT and reported honestly in TEST_REPORT.md.

### Security
- Containment by verb lattice: no verb names a host, socket, file, credential, or provider; param charset rejects shell metacharacters; engine/agent modules import no subprocess/socket/pty/ctypes (tested).
- No mandatory accounts; server binds localhost by default; optional access-control design documented for human review (docs/ACCESS_CONTROL.md).


## 0.7.0 — Universal Arena Edition
- Universal Participant API (protocol_v 1): registry, capability declarations, match-scoped observation/action loop, containment by construction.
- Platform Adapter SDK (sdk/) + three reference external participants (centralized framework, decentralized mesh, individual) run as separate processes.
- Native Swarm Command: topologies, per-member heterogeneous endpoints/models, shared synthetic memory (swarm:<key> lessons), commander roles.
- Inference resource scheduler: per-endpoint/model concurrency, fair faction alternation, queue-wait recorded separately from latency, backpressure as recorded error (never parameter shrinkage).
- CONFIRMED ENERGY DEFECTS FIXED (each with a regression test): missing telemetry is unavailable/undefined (never zero-"measured"); component readings never become machine totals; per-machine power stats; LIVE energy-budget accumulation; measurement boundaries actually enforced (active-inference windows scope every integration); verified points/Wh from real scores; time-of-use billed from timestamped energy; explicit data-quality block (completeness/confidence/source attribution/missing intervals); rankings exclude or classify non-comparable sessions.
- RELIABILITY: db read/write split (WAL reader pool) fixes poll-vs-conductor lock contention; root cause of the v0.6 skipped test found (missing /start call in the test — fixed, test passes unskipped); federation outbox retries failed envelopes (v0.5 disconnect test now genuinely exercises disconnection); Participant route containment.
- UI: Participant Registry, Swarm Command builder, Hardware Observatory screen, Match Comparison screen; approved visual identity preserved.
- Architecture benchmarking report (/api/research/architectures) with observed-vs-reported separation and trial-count honesty flags.
- DB migration v4 (participants, participant_events). Version 0.7.0 across CLI/API/UI/README.


## 0.8.0 — Live Intelligence Edition
- GENUINE inference-driven reference competitors: individual, centralized, mesh, commander-swarm, specialist, council, hybrid — every decision is a real model call through sdk/black_arena_llm.py (OpenAI-compatible stacks: Ollama/llama.cpp/LM Studio/Lemonade/vLLM/custom; optional remote providers). Honest failure reports (protocol v1.1): no valid action -> explicit failure, never a programmed substitute. The v0.7 scripted competitors are retained as LABELED deterministic fixtures; mock_llm_server.py is a labeled mock inference fixture for testing adapter paths.
- Inference provenance: per-match execution classification + verification with evidence (endpoint identity, timing, queue waits, parse outcomes, retries); fixture badges in UI; fixture results excluded from real-inference rankings.
- Swarm coordination mechanics: synthetic task board (assign/accept/complete with evidence/reject), commander delegation (team- and permission-bounded), council votes with recorded minority opinions, assistance requests, strategy revisions — all Witness-recorded.
- Adapter conformance suite (conformance/) — 11 checks, runnable against any candidate process.
- UI: Spectator Command Center (fullscreen, live SSE-driven), Architecture Arena (organizational topologies: hierarchical/mesh/council layouts from real events only), First-Competition Setup assistant with preflight validation, provenance badges; reduced-motion support; approved visual identity preserved.
- Reliability: centralized VERSION source (black_arena/VERSION.txt) consumed by CLI/API/UI/installer (v0.1.0 banner bug fixed); SDK/arena HTTP responses closed via context managers; subprocess lifecycle cleanup in suites.
- DB migration v5 (endpoint fixture declaration). Acceptance suite tests/test_v08_live.py (7 tests) covering the mandatory v0.8 test list.


## 0.8.2 — Functional Quality Assurance Release
- FIXED (blocking): "+ add endpoint" modal never opened — TDZ ReferenceError (`onclick: close` referenced before initialization inside openModal args). Defect originated in v0.8.0; verified identical at 70e310d. Same crash fixed in the Command Center "+ new match" modal.
- FIXED: Campaigns and Federation modals dead (openModal used but never imported).
- FIXED: Arena Forge "validate & save" — backend now serves POST /api/scenarios/validate (validate-only; synthetic id allowed); fresh Forge boards ship starter agents and auto-seat start locations so validation can succeed.
- FIXED: Workbench auto-load queried a nonexistent #workbench-wrap id (TypeError on load) — passes the in-memory wrap node.
- Frontend functional browser audit of every screen (buttons, forms, modals, dialogs, persistence, error/empty states); all 24 screens pass; unimplemented-by-design controls remain honestly labeled.
- Browser E2E suites added under frontend_tests/ (dev dependency only): endpoint lifecycle 6/6, screen audit 44/44, setup workflow 4/4, competition workflow 9/9 (fixture-labeled).
- tests/test_v082_frontend_fixes.py locks every repair (7 tests).
- Version centralized 0.8.2 (VERSION.txt -> CLI/API/UI/footer).


## 0.8.3 — Live Competition Integrity Patch
- FIXED (seed): conductor.start() applied the scenario definition's builtin seed instead of the match's requested seed — a request for seed 42 on escape_coldroom played the builtin 4320. Requested seed is now authoritative; both values recorded in provenance (witness event competition_provenance).
- FIXED (Defect A): First-Competition Setup no longer defaults to mock endpoints and Guardian/Guardian on the escape room. The Hunter-vs-Guardian preset initializes hunter/guardian roles and a compatible hvgrd scenario; real endpoints are selected explicitly; the builtin mock fixture is never a silent default; LIVE mode with no real endpoint shows a configuration requirement and disables startup.
- FIXED (Defect B): explicit execution modes (live / fixture / human / mixed) enforced in BOTH frontend validation and backend match creation. Live rejects mock/fixture participants and requires preflight; mixed/human participation requires an explicit mode; all-fixture rosters are honestly auto-recorded as fixture; fixture testing stays available but must be selected deliberately and is prominently labeled (fixture matches are never titled "First live match").
- FIXED (Defect C): the selected competition configuration (both endpoints, both models, both roles, mode, scenario, seed, budgets, energy, execution mode) now persists across navigation, refresh and app restarts; restored configs are validated — a deleted endpoint surfaces a validation error instead of a silent substitution.
- FIXED (Defect D): the Command Center match selector re-fetches authoritative statuses on every match lifecycle event (created/started/paused/resumed/completed/terminated/reset) — completed competitions no longer display as running.
- NEW (preflight binding): preflight validates the COMPLETE configuration and returns an immutable fingerprint; starting requires that fingerprint; any setting change invalidates it (start disabled until fresh validation); the backend independently re-verifies and rejects stale configurations (409); the conductor fails safe if the initialized competition differs from its validated snapshot.
- NEW (confirmation): a startup confirmation summary shows purple/orange factions (endpoint, type, model, role, verification status) and competition settings with faction colors; fixture participants prominently labeled.
- NEW (models): model identifiers are required for live participants; models are checked against endpoint discovery where available; changing an endpoint invalidates incompatible model selections; manual ids preserved for providers without discovery.
- Provenance: matches record requested/validated/actual configuration, requested and effective seed, execution mode, and a witness competition_provenance event; /api/matches/{id}/provenance exposes the full chain.
- Tests: tests/test_v083_integrity.py (17 backend tests) + frontend_tests/e2e_competition_integrity.sh (33-step browser workflow).
