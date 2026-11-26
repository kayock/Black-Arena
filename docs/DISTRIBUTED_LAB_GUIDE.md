# Distributed Lab Guide — two or more independent Black Arena instances

## Principles
- Local-first: federation is OFF until a pairing exists AND ingest is explicitly enabled.
- Narrow exchange: labs trade signed game-event envelopes, shared scenario packages, and offline match packages. Nothing else crosses the boundary — no OS access, no inference administration, no credentials, no model files.
- Integrity: HMAC-SHA256 per pairing; strict sequence checks; any hash mismatch voids the transferred match.

## Setup (two stations)
1. On each instance: Federation screen → enable ingest (explicit opt-in).
2. Exchange identities: each side creates a pairing with the OTHER lab's id, the same shared secret, and (optionally) the remote URL.
3. Pairing without a URL = offline-only exchange (USB-stick packages).

## Shared competition (online)
1. Host shares a scenario: it appears on the guest as `[shared]` (via /api/fed/offer).
2. Host creates + starts the match, then "federate" it to the pairing (`POST /api/fed/federate`).
3. Events queue into an outbox; `POST /api/fed/flush` pushes signed envelopes to the guest.
4. The guest maintains a read-only mirror match (`kind: remote-mirror`) and can run the SAME hash-chain verification the host can.
5. Disconnects are legal: deliveries stay pending and complete after reconnection. Duplicates, out-of-order events, gaps, and bad signatures are rejected with explicit reasons (visible in the guest inbox).

## Offline exchange (USB stick)
1. `GET /api/matches/{id}/package` exports a signed package (scenario + events + scores + chain).
2. Import on the other lab (`POST /api/fed/import`). The importer RE-VERIFIES the chain itself — a tampered package is rejected as voided; a duplicate import is refused.

## Testing without Tim
`tests/test_v05_systems.py::TestFederation` runs TWO fully independent instances (separate databases, identities, configurations, labeled mock endpoints) in one development environment and verifies: shared competition completion, mirror integrity, duplicate/out-of-order/bad-signature rejection, disconnect-reconnect delivery, and offline package round-trips including tamper rejection. No external laboratory is required.
