# Samwise MCP Handoff — Kayock Black Arena v1.1.0

Target host: Ubuntu Station (`10.0.0.202`)
LAN API base URL: `http://10.0.0.202:8787`
Local Command Center (loopback only, never exposed on LAN): `http://127.0.0.1:8787`
Minimum compatible Black Arena version: `1.1.0`

**Notice on deployment status:** Black Arena `v1.1.0` is staged and qualified on Station alongside the untouched `v1.0.1` production installation. Once Eric approves deployment cutover on Station, `http://10.0.0.202:8787` switches from the `v1.0.1` read-only proxy to the `v1.1.0` scoped operational proxy.

---

## 1. Authentication & Network Configuration (Windows Freebuff)

Do **not** embed or commit secret tokens in code, tool manifests, or handoff docs.

### Required Bridge Environment Variables (Windows)

```text
BLACK_ARENA_BASE_URL=http://10.0.0.202:8787
BLACK_ARENA_LAN_TOKEN=<operator-provisioned secret matching Station ~/.config/black-arena/lan_token>
```

### Request Headers

- **Public read tier** (backward-compatible with MCP Bridge `v0.2.5` read tools):
  - No token required on `GET`/`HEAD` `/api/health`, `/api/seasons*`, `/api/tournaments*`, `/api/matches*`, `/api/campaigns*`, `/api/events/stream`.
  - Response header: `X-Black-Arena-Access: read-only`.
- **Operational tier** (discovery + competition controls):
  - Send **either** `Authorization: Bearer $BLACK_ARENA_LAN_TOKEN` **or** `X-Black-Arena-Token: $BLACK_ARENA_LAN_TOKEN`.
  - Recommended intent-declaration headers for audit clarity & target binding (verified server-side; mismatches return `400`):
    - `X-Black-Arena-Operation: <operation>` (e.g. `match.create`, `match.start`, `competition.preflight`)
    - `X-Black-Arena-Target: <target>` (e.g. `match_...`, `tour_...`, `camp_...`, `config`, `matches`)
  - Response headers: `X-Black-Arena-Access: scoped-operational`, `X-Black-Arena-Operation: <operation>`.
- **Fail-closed & security invariants**:
  - If Station's token store is unconfigured, all operational-tier requests fail closed with `503` (`code: "auth_not_configured"`).
  - Missing or invalid token returns `401` (`code: "unauthorized"`).
  - Unallowlisted client IP or `Host` header returns `403` (`code: "forbidden_client"` / `"forbidden_host"`).
  - Administrative routes (`/api/settings`, endpoint/agent/scenario/roster CRUD, `/api/lessons`, `/api/experiments`, `/api/fed`, `/api/energy`, `DELETE`, `match.reset`) return `403` (`code: "forbidden_scope"`) even with a valid operational token.
  - Tokens are hashed with SHA-256 in memory, compared in constant time (`hmac.compare_digest`), stripped from headers before route handlers, and never returned in responses or `lan_audit.jsonl`.

### Idempotency Protection (Duplicate Submission Prevention)

State-changing create endpoints (`POST /api/matches`, `POST /api/tournaments`, `POST /api/campaigns`) honor an idempotency key via any of:

- HTTP Header: `Idempotency-Key: <key>` or `X-Idempotency-Key: <key>`
- JSON Body: `"idempotency_key": "<key>"` or `"client_request_id": "<key>"`

Behavior:
- Same key + identical payload -> `200` returning the original resource with `"idempotent_replay": true` (no duplicate match/tournament/campaign created).
- Same key + different payload -> `409` error (`"idempotency key '...' already used with a different request payload"`).

---

## 2. Bridge Approval Classifications

Classify every Black Arena MCP tool in the Windows Samwise MCP Bridge as follows:

| Classification | Description | Tools |
|---|---|---|
| `read_only` (no bridge approval) | Read-only status, discovery, provider inspection, progress, metrics, results, replay, verification, and non-mutating JSON/CSV export (`GET`) | `black_arena_get_capabilities`, `black_arena_list_modes`, `black_arena_list_providers`, `black_arena_list_models`, `black_arena_list_scenarios`, `black_arena_get_scenario`, `black_arena_list_rosters`, `black_arena_list_matches`, `black_arena_get_match_progress`, `black_arena_get_match_results`, `black_arena_verify_replay`, `black_arena_list_tournaments`, `black_arena_get_tournament`, `black_arena_list_campaigns`, `black_arena_get_campaign`, `black_arena_export_results` (via `GET`) |
| `read_probe` (no bridge approval; bounded probe) | Non-mutating validation/connectivity checks (`POST` read-equivalent) that do not create, start, load, or switch models | `black_arena_validate_match`, `black_arena_preflight` |
| `approval_required` (existing bridge write approval) | Creates or changes competition lifecycle state, spawns local/LAN inference workloads, pauses, resumes, or cancels competitions | `black_arena_create_match`, `black_arena_start_match`, `black_arena_pause_match`, `black_arena_resume_match`, `black_arena_cancel_match`, `black_arena_create_tournament`, `black_arena_start_tournament`, `black_arena_cancel_tournament`, `black_arena_create_campaign`, `black_arena_start_campaign`, `black_arena_pause_campaign`, `black_arena_resume_campaign`, `black_arena_cancel_campaign` |

---

## 3. Core Lifecycles & Operational Workflows

### A. Capability & Model Discovery

1. `GET /api/capabilities` — returns supported `game_modes`, `objective_types`, `endpoint_kinds`, `tournament_formats`, `protocols`, `competition_options` (`max_turns_min: 1`, `max_turns_max: 400`, `default_budget`), boolean `capabilities` flags, and explicit `unsupported_operations`.
2. `GET /api/providers?refresh=1` — non-mutating inspection of configured providers (strips `api_key`). Distinguishes `stored_model_ids`, `loaded_model_ids`, `available_models`, `configured_models`, `reachable`, `compatible`, and `latency_ms`. Never loads, stops, or switches host models.
3. `GET /api/models?available_only=1` — flattened model inventory across providers with `stored`, `loaded`, `available`, `configured`, `reachable`, `compatible`, `fixture`, `parameter_size`, `quantization`, `size_bytes`, and `context`. Do **not** substitute models silently; pass the exact `model_id` and `provider_id` (`endpoint_id`) returned here.

### B. Match Lifecycle (`validate -> preflight -> create -> start -> monitor -> results/verify`)

1. Optional validation without side effects: `POST /api/matches/validate`
2. Mandatory readiness & fingerprint binding: `POST /api/preflight` -> returns `ready` (`bool`), `checks`, `config`, `fingerprint`.
3. Create match: `POST /api/matches` with exact same config + `preflight_fingerprint` + `Idempotency-Key`.
   - Any config drift between preflight and create returns `409`.
   - Passing a fixture/mock endpoint with `execution_mode="live"` returns `400`.
4. Start match: `POST /api/matches/<match_id>/start` (async background execution; returns immediately with `{"ok": true, "status": "started"}`).
5. Monitor live progress:
   - Poll `GET /api/matches/<match_id>/progress` (or stream `GET /api/events/stream?match_id=<id>&since=<seq>`).
   - `progress_pct`, `turn`, `max_turns`, `elapsed_s`, `event_count`, per-agent `actions_left` / `tokens_used` / `consecutive_errors`, `score_status` (`"provisional"` vs `"final"`).
6. Control mid-run:
   - `POST /api/matches/<match_id>/pause` — waits safely until current atomic step finishes (`status="paused"`).
   - `POST /api/matches/<match_id>/resume` — resumes paused or interrupted match.
   - `POST /api/matches/<match_id>/cancel` — stops active runner cleanly, records `status="cancelled"`, `winner=""`, preserves partial scores as `"provisional"`. Idempotent if already cancelled; returns `409` on `completed`/`terminated`/`failed`.
7. Final evaluation & truthful metrics:
   - `GET /api/matches/<match_id>/results` (and `/metrics`) returns:
     - `execution_completed`, `all_expected_rounds_completed`, `early_legitimate_termination`, `incomplete_competition`
     - `provider_failure`, `has_invalid_model_responses`, `has_rejected_actions`, `score_status`
     - `metrics`: `expected_rounds`, `actual_rounds`, `expected_actions`, `submitted_actions`, `accepted_actions`, `rejected_actions`, `duplicate_actions`, `repeated_identical_actions`, `inference_attempts`, `model_responses`, `provider_failures`, `provider_failures_by_domain`, `provider_failures_by_kind`, `parse_failures`, `timeouts`, `retries`, `failed_agent_turns`, `agent_suspensions`
     - `model_identities`: configured vs served model per agent + `model_identity_mismatch`
     - `replay_verification`: `log_intact`, `replay_verified`, `mismatch_count`, `first_bad_seq`, `verdict`
     - `result_trustworthiness`: `{trustworthy, status, reasons, warnings}` (`status` in `verified | verified_fixture | provisional | incomplete | untrusted`).
   - Standalone verification: `GET /api/matches/<match_id>/replay?states=0` verifies BOTH Witness hash-chain integrity (`log_integrity`) and deterministic state replay reproducibility (`replay_integrity`), while `GET /api/matches/<match_id>/verify` performs fast hash-chain-only verification.

### C. Tournament & Campaign Lifecycles

- **Tournaments**:
  - `POST /api/tournaments` (`name`, `scenario_id`, `format` in `round_robin | round_robin_repeated | round_robin_role_reversal | elimination`, `competitors` list of `roster_id`s, optional `config: {seed, max_turns, execution_mode, budget, repeats}`, optional `Idempotency-Key`)
  - `POST /api/tournaments/<id>/start` (background `TournamentProgressor`)
  - `GET /api/tournaments/<id>` and `GET /api/tournaments/<id>/standings`
  - `POST /api/tournaments/<id>/cancel` (cancels active round runner + marks pending/running rounds `cancelled`)
  - `GET /api/tournaments/<id>/export?format=json|csv`
  - Note: Tournaments do not support tournament-level `pause`/`resume` (declared in `capabilities.unsupported_operations`). Individual active matches may be paused/resumed.
- **Campaigns**:
  - `POST /api/campaigns` (supports flat fields or wrapped `definition`, `rounds` in `[1, 64]`, `max_turns` in `[1, 400]`, `execution_mode`, `budget`, `carry`, `sides`, optional `Idempotency-Key`)
  - `POST /api/campaigns/<id>/start` (async `CampaignProgressor`) or `POST /api/campaigns/<id>/run-next` (single round synchronous step)
  - `POST /api/campaigns/<id>/pause` / `POST /api/campaigns/<id>/resume` (optionally `{"autostart": true}`)
  - `POST /api/campaigns/<id>/cancel`
  - `GET /api/campaigns/<id>/export?format=json|csv`

---

## 4. Files in This Handoff Directory

- `README.md` — setup, authentication, bridge approval matrix, lifecycle workflows.
- `endpoint_inventory.json` — complete machine-readable LAN route inventory (`public_read`, `operational`, `forbidden`).
- `schemas.json` — verified JSON request/response/error schemas for operational endpoints.
- `mcp_tools.json` — recommended MCP tool catalog adapted to verified native `v1.1.0` capabilities.
- `examples.json` — sanitized example payloads and responses captured from `v1.1.0` verification runs.
