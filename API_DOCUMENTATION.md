# Kayock Black Arena v1.1.0 — API & LAN Operational Surface

Base URLs on Ubuntu Station:
- **Loopback Command Center (full local control):** `http://127.0.0.1:8787`
- **LAN Scoped Operational Surface (for Samwise / Windows MCP Bridge):** `http://10.0.0.202:8787`

---

## 1. Access Tiers on the LAN Surface

| Tier | Auth Required | Response Header | Scope |
|---|---|---|---|
| **Public Read** | None (client IP & Host allowlist still enforced) | `X-Black-Arena-Access: read-only` | `GET`/`HEAD` on `/`, `/api/health`, `/api/seasons*`, `/api/tournaments*`, `/api/matches*`, `/api/campaigns*`, `/api/events/stream` |
| **Operational Discovery & Control** | `Authorization: Bearer <token>` or `X-Black-Arena-Token: <token>` (fail-closed `503` if unconfigured; `401` if invalid) | `X-Black-Arena-Access: scoped-operational` | `GET` discovery (`/api/capabilities`, `/api/modes*`, `/api/protocols`, `/api/scenarios*`, `/api/providers*`, `/api/models`, `/api/endpoints*`, `/api/rosters*`, `/api/agents*`, `/api/roles*`, `/api/teams`, `/api/career`) + `POST` validation/preflight & match/tournament/campaign lifecycle controls |
| **Forbidden Admin / Destructive** | Blocked (`403`, `code: "forbidden_scope"`) even with valid token | `X-Black-Arena-Access: read-only` | `/api/settings*`, endpoint/agent/scenario/roster CRUD, `/api/lessons*`, `/api/experiments*`, `/api/proposals*`, `/api/participants*`, `/api/fed*`, `/api/energy*`, `/api/hardware*`, `/api/scheduler*`, `DELETE *`, `POST /api/matches/<id>/reset`, `POST /api/matches/<id>/twinforge`, `POST /api/matches/<id>/human` |

Optional operation/target declaration headers on operational requests:
- `X-Black-Arena-Operation: <operation>` (e.g. `competition.preflight`, `match.create`, `match.start`)
- `X-Black-Arena-Target: <target>` (e.g. `config`, `matches`, `match_...`)
Mismatches are rejected with `400` (`operation_mismatch` / `target_mismatch`). Tokens are SHA-256 hashed, compared with `hmac.compare_digest`, stripped before route dispatch, and never returned or logged.

---

## 2. Discovery & Provider Inspection

- `GET /api/capabilities` — returns version, API version (`1.1`), supported `game_modes`, `objective_types`, `endpoint_kinds`, `tournament_formats`, `protocols`, `competition_options` (`max_turns_min: 1`, `max_turns_max: 400`, `default_budget`), boolean `capabilities` flags, and explicit `unsupported_operations`.
- `GET /api/modes` / `GET /api/modes/<mode_id>` — game mode catalog & default constitutions.
- `GET /api/scenarios` — supports `?mode=`, `?builtin=true|false`, `?q=`, `?limit=`, `?offset=`.
- `GET /api/scenarios/<scenario_id>` — full scenario topology, turn limit, roles, and constitution.
- `GET /api/providers` / `GET /api/providers/<provider_id>` — read-only inspection (`?refresh=1`, `?kind=`, `?enabled=`, `?reachable=`, `?fixture=`, `?q=`, `?limit=`, `?offset=`). Strips `api_key`. Distinguishes `stored_model_ids`, `loaded_model_ids`, `available_models`, `configured_models`, `reachable`, `compatible`, and `latency_ms`. Never loads, stops, or switches host models.
- `GET /api/models` — flattened model catalog across providers (`?refresh=1`, `?provider_id=`, `?kind=`, `?available_only=1`, `?loaded_only=1`, `?q=`, `?limit=`, `?offset=`).
- `GET /api/endpoints/<id>/inspect` & `POST /api/endpoints/<id>/test` — non-mutating provider probe.

---

## 3. Match Operations & Truthful Reporting

- `GET /api/matches` — supports `?status=` (comma-separated), `?mode=`, `?scenario_id=`, `?kind=`, `?execution_mode=`, `?season_id=`, `?parent_match_id=`, `?winner=`, `?q=`, `?limit=` (`[1, 500]`), `?offset=` (`>= 0`).
- `POST /api/matches/validate` — validates config (`scenario_id`, `roster`, `execution_mode`, `max_turns` in `[1, 400]`, `budget`, `seed`) without side effects; returns `{valid, ready, checks, config, fingerprint, classification}`.
- `POST /api/preflight` — validates config + connectivity and returns `fingerprint`.
- `POST /api/matches` — creates validated competition bound to `preflight_fingerprint`. Supports `Idempotency-Key` / `X-Idempotency-Key` header or `idempotency_key` / `client_request_id` body field (`200` with `idempotent_replay: true` on matching payload; `409` on payload mismatch).
- `POST /api/matches/<id>/start`, `/pause`, `/resume`, `/cancel`, `/terminate`, `/rematch`.
  - `cancel` stops active match progression cleanly, sets `status="cancelled"`, `winner=""`, and preserves partial scores as `"provisional"`. Idempotent when already `"cancelled"`; returns `409` for `completed`/`terminated`/`failed`.
- `GET /api/matches/<id>/progress` — live round progress, agent state/budgets, and provisional/final scores.
- `GET /api/matches/<id>/metrics` & `GET /api/matches/<id>/results` — truthful structured reporting:
  - Flags: `execution_completed`, `all_expected_rounds_completed`, `early_legitimate_termination`, `incomplete_competition`, `provider_failure`, `has_invalid_model_responses`, `has_rejected_actions`, `score_status` (`"final"` | `"provisional"`).
  - Metrics: `expected_rounds`, `actual_rounds`, `expected_actions`, `submitted_actions`, `accepted_actions`, `rejected_actions`, `parse_rejected_actions`, `rule_rejected_actions`, `duplicate_actions`, `repeated_identical_actions`, `inference_attempts`, `model_responses`, `provider_failures`, `provider_failures_by_domain`, `provider_failures_by_kind`, `parse_failures`, `timeouts`, `retries`, `failed_agent_turns`, `agent_suspensions`.
  - `model_identities` (`configured_model` vs `served_models_observed` and `model_identity_mismatch`).
  - `replay_verification` (`log_intact`, `replay_verified`, `mismatch_count`, `first_bad_seq`, `verdict`).
  - `result_trustworthiness` (`trustworthy`, `status` in `verified | verified_fixture | provisional | incomplete | untrusted`, `reasons`, `warnings`).
- `GET /api/matches/<id>/events?since=<seq>`, `/score`, `/replay?states=0|1`, `/verify`, `/export?sanitize=1`.

---

## 4. Tournament & Campaign Operations

- `GET /api/tournaments` (`?status=`, `?scenario_id=`, `?format=`, `?season_id=`, `?q=`, `?limit=`, `?offset=`)
- `POST /api/tournaments` (`scenario_id`, `competitors` roster IDs, `format`, `config` incl. `max_turns` & `budget`, supports `Idempotency-Key`)
- `POST /api/tournaments/<id>/start` (alias `/run`), `POST /api/tournaments/<id>/cancel`, `GET /api/tournaments/<id>/standings`, `GET|POST /api/tournaments/<id>/export?format=json|csv`
- `GET /api/campaigns` (`?status=`, `?scenario_id=`, `?mode=`, `?q=`, `?limit=`, `?offset=`)
- `POST /api/campaigns` (flat or `definition` payload, `rounds` in `[1, 64]`, `max_turns` in `[1, 400]`, supports `Idempotency-Key`)
- `POST /api/campaigns/<id>/start`, `/run-next`, `/pause`, `/resume`, `/cancel`, `GET|POST /api/campaigns/<id>/export?format=json|csv`
