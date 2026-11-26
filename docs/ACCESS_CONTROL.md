# Optional Access-Control Design (for human review — NOT enabled in v0.1)

Black Arena v0.1 ships **without** accounts, login screens, or authentication, per the project brief. The server binds to `127.0.0.1` by default, so the command center is reachable only from the station itself. This document records a minimal, opt-in design so that a future release can add access control without restructuring anything. It is intentionally conservative: the application is a single-operator research tool, not a multi-tenant service.

## Threat model (local station)

| Concern | v0.1 status | Optional future control |
| --- | --- | --- |
| Other local users reaching the UI | Server binds loopback only; set `BLACK_ARENA_HOST` deliberately | Shared-token gate |
| LAN exposure by misconfiguration | Documented; installer prints the bind address | Token gate + bind warning |
| Cross-lab envelope exchange (Phase 2) | Not shipped; JSONL export is the payload | Envelope signing (below) |
| Tampering with recorded matches | Hash-chained log; tamper voids the match | Offline signature of exported JSONL |

## Design A — shared station token (recommended, smallest surface)

1. On first start, the server generates `data/secret.token` (256-bit, file mode `0600`, readable by the owning user only).
2. If `data/require_token` exists (a marker file an operator creates opt-in), every non-static request must carry `Authorization: Bearer <token>`; the SSE endpoint accepts `?token=` for EventSource clients.
3. The UI, upon receiving HTTP 401, shows a single token prompt (session-persisted in `sessionStorage`). No user database, no password storage, no password reset flows.
4. Stopping enforcement = delete the marker file. Fail-closed: with the marker present, an absent/invalid token yields 401 on all `/api/` routes.

Rationale: the station has one trusted operator role today. A shared secret preserves that model, adds real protection when someone deliberately exposes the port (e.g., to view the arena from a laptop), and requires ~50 lines of middleware with no new dependencies.

## Design B — envelope signing for cross-lab exchange (Phase 2)

When Kayock's and Tim's labs exchange approved game events over files or HTTP:

1. Each lab generates an Ed25519 keypair; the public key is exchanged once, out of band (hand-verified fingerprint, like SSH host keys).
2. Every exported envelope (registrations, accepted verbs, evidence ids, checkpoints — the existing JSONL export) is signed over the log's final hash plus a monotonically increasing envelope counter.
3. Receivers verify: signature → log hash chain → state hashes. **Any hash mismatch voids the match**, exactly as the local integrity check already does.
4. Disconnect is legal; a USB stick is a valid bus; envelopes are idempotent by (lab_id, counter).

No lab can force another lab to run code or expose private models: participation stays voluntary and event-based, and signing prevents silent substitution of results.

## What we deliberately do NOT do

- No cloud identity, no third-party auth dependency, no telemetry, no phone-home.
- No multi-tenant user model inside one station database.
- No authorization beyond a single shared operator role (the arena has one Witness; separating operator privileges is unnecessary complexity at this scale).

## Implementation checklist (when approved)

- [ ] Token gate middleware in `black_arena/server/http.py` (Design A, ~50 LOC, no deps)
- [ ] Token prompt screen in `frontend/js/app.js`
- [ ] `install.sh --require-token` writes the marker file
- [ ] Envelope signer in `black_arena/util/signing.py` + receiver verification in the Phase 2 exchange tooling (stdlib `hashlib` now; Ed25519 via `cryptography` only if the operator accepts the dependency)
- [ ] Tests: 401 fail-closed, token roundtrip, envelope tamper rejection
