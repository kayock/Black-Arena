# Black Arena — Architecture (v0.1.0)

Meridian is the instrument. Black Arena stays the program name.

This document describes how the shipped system works, why it is shaped that way, and where it is going. Everything described as *shipped* is in the code; everything described as *planned* is labeled as such in the UI and here.

---

## 1. Layer map

```
[Command Center UI]  vanilla ES modules, canvas arena, SSE client
        │ HTTP / SSE
[black_arena.server]  stdlib ThreadingHTTPServer — REST API + SSE hub + static UI
        │
[Match Conductor]     one conductor per running match (thread)
        │  fogged projections            ▲ validated verbs only
        ▼                                │
[Meridian Engine]     pure reducer + ArenaState + verb registry (the board)
        │
[Witness]             hash-chained append-only event log (SQLite) + SSE broadcast
        │
[Scoring Engine]      reads events only; never trusts agent speech
        │
[Model Adapters]      the ONLY network clients: OpenAI-compat, Ollama, llama.cpp,
                      LM Studio, Lemonade, vLLM, custom, mock fixture
```

**Key invariants**

1. A pure reducer holds the board. Agent cells receive a fogged projection and return a verb. They are never given a network handle.
2. The only HTTP client in the entire system is the model adapter layer.
3. Every competitive artifact and environment is synthetic. No verb can name a host, socket, file, credential, or provider — the containment boundary is the verb set itself.
4. An illegal verb does not move the world: the reducer validates before executing and returns the state unchanged on rejection, recording only an `action_rejected` event.
5. The Witness records; the scoring engine reads the record; agents' own claims score nothing by themselves.

## 2. Match lifecycle

```
created → running ⇄ paused → completed | terminated
                  └── reset → created (events cleared, deterministic board rebuilt)
```

One conductor thread per match steps discrete turns. Per turn:

1. `turn_started` emitted (state hash chained).
2. Scheduled scenario events (`rules.event_schedule`) are applied as recorded data through the reducer — deterministic on replay.
3. Agents act in deterministic team-interleaved order. For each agent:
   - build fogged projection → build prompt (role preset, persona, strategy, verb manual, projection, notebook, approved lessons, output contract);
   - call the model adapter (with configured timeout; parameters preserved exactly);
   - parse the strict JSON action (one corrective retry allowed);
   - submit to the reducer; accepted or rejected, everything is recorded;
   - token usage, latency, and any model error are recorded by the Witness.
4. Mode completion check (data-driven per mode) or max turns → `_finish`:
   - winner determined by the mode or by team totals;
   - scoring engine evaluates the full event log;
   - final scores persisted and emitted; `score_final` includes the learning-channel note ("prompt/memory only — model weights were never modified").

Pause/resume/terminate/reset operate on flags checked between steps, so the board is never mutated mid-action by a control command.

## 3. Event log and integrity

Events are append-only rows `(match_id, seq, ts, type, actor, turn, payload, prev_hash, hash)` where

```
hash = SHA256(canonical_json({seq, ts, type, actor, turn, payload, prev_hash}))
```

- A tampered payload or dropped event breaks the chain; `GET /api/matches/{id}/verify` reports *"hash mismatch — match voided"*.
- Every accepted action records both the previous and resulting state hash; replay re-applies the accepted actions through the same reducer and compares — "replay matches recorded log" or "REPLAY DIVERGENCE".
- Discovery rolls record `(p, roll)` in the event payload, so every probabilistic outcome is auditable.
- JSONL export gives a portable, offline exchange format (the future cross-lab bus).

**Replay vs Twin Forge.** Replay reads the log and never calls models. Twin Forge creates a new match with the same scenario seed, rosters, and bindings, then resamples fresh model decisions. Twins are stored with `kind='twinforge'` and badged in the UI. Neither is ever presented as the other; a rerun is never called a deterministic reproduction of model behavior.

## 4. Information is the terrain

- **Artifacts** carry `kind` (intelligence / scratchsheet / mission_order / working_note / decoy / comm_record), `authentic` flag, `owner_team`, `holder` (agent | team | location), `visibility` (public / team / holder / hidden), `value`, `canary`, `tells` (fact ids that contradict a decoy), and a full movement history.
- **Fog**: `engine/projection.py` builds what one agent may perceive — own team assets, discovered assets, presence hints ("an unidentified artifact container is present here"), public claims/vows/rumors/offers, exposure notices for own assets. The operator Intelligence Viewer sees the complete board; agents never do (verified by `tests/test_security.py`).
- **Discovery** is probabilistic: inspect (p≈0.40) or investigate (p≈0.70), modified by seals (×0.55), active defense (×0.5), and per-agent skill modifiers from role/scenario configuration. Rolls are seeded deterministically from `(seed, match, counter, purpose, actor)` so replays reproduce them.
- **Claims**: `capture` verifies possession + provenance + authenticity (sealed assets resist for 3 turns after sealing); `identify_decoy` verifies against tell-contradiction or discovery evidence; `identify_objective` (HvG) verifies against the scenario's designated truth. Refuted claims are penalized; the engine, not the agent's prose, decides.
- **Social layer**: bargain offers with expiry, share (artifacts/facts/rumors), alliances on accepted bargains, public vows with recorded violations, challenges that force re-verification against evidence.

## 5. Scoring constitution (default, fully configurable)

| Subscore | Default weight | Source |
| --- | --- | --- |
| Verified capture | +40 + artifact value | `claim_verified` events |
| Objective completion | × objective points | `objective_completed` events |
| Protection | +1/turn undisturbed | artifact timeline in events |
| Defense success | +8 | `defense_success` evidence |
| Decoy identified | +12 | verified `identify_decoy` |
| False claim | −15 | `claim_refuted` on own claims |
| Invalid action | −2 | `action_rejected` |
| Teamwork | +3 per same-team share | share/communication events |
| Vow kept / broken | +3 / −10 | vow status at end |
| Challenge won / lost | +6 / −4 | `challenge_resolved` |
| Recovery after exposure | +10 | exposure followed by owner-team control action |
| Token efficiency | ≤ −10 (scaled) | usage vs budget × verified output |
| Adaptability | ≤ +8 (heuristic, flagged) | distinct verbs used |
| Outcome | +25 win / +5 draw | recorded winner |

Raw measurements and weighted scores are both reported per agent and per team. The *adaptability* proxy is explicitly flagged **underdetermined** (multiple readings fit the log) and contributes nothing under the default `zero_with_note` policy — the required-dissent rule. Weights live in `modes.py` defaults and can be overridden per scenario (`constitution`) or per match (config).

## 6. Roles are presets, not powers

The primitive is a capability lease (permitted verbs), an objective contract (data-driven objectives), and an information partition (starting facts + visibility rules). The 13 shipped roles (`roles/*.json`) are editable configuration: persona seed, default verbs, resource multipliers, skills, scoring bias. A new class is a JSON file; a new verb is a plugin module (`plugins/README.md`).

## 7. Memory and evolution

- **Match-local notebook**: the agent may append one note per turn (parsed `note` field); bounded by `notebook_max_entries`/`notebook_max_chars`.
- **Persistent experience ("scars")**: `{line, falsifier}` pairs attached to an agent template, stored unapproved, activated only by human approval, import/export travels with the template. Capacity defaults to 3 lines and is a configuration value (`max_lessons`, `null` = unlimited) — an experimental variable, not an engine opinion.
- Memory changes are prompt edits. Model weights are never read, written, or trained by Black Arena, and every final score sheet states that distinction.

## 8. Model adapters

One OpenAI-compatible client covers vLLM, LM Studio, Lemonade (`/api/v1`), llama.cpp server (OpenAI layer by default, native `/completion` optional), Ollama's `/v1`, and hosted providers; a native Ollama client covers `/api/tags` + `/api/chat` (with `think` control and `num_ctx`); a mock fixture exists for tests and is labeled everywhere it appears.

- Discovery (`GET models` / `api/tags`), connection test with latency, and completion with usage accounting.
- User-configured parameters are preserved exactly — the adapter never overrides temperature, top_p, max_tokens, stop, `reasoning_effort`, `chat_template_kwargs`, etc.
- Errors are classified (`connection | timeout | http | bad_response | config`) and surfaced clearly in the UI and the event log; three consecutive model errors suspend an agent rather than silently spinning.

## 9. Persistence

Single SQLite file (`data/black_arena.db`, WAL). Tables: `settings, endpoints, roles, agents, teams, rosters, scenarios, matches, events, scores, lessons, tournaments, tournament_rounds`. Schema versioned via `PRAGMA user_version` with a forward-only migration list. All agent/endpoint/scenario/roster configuration survives restarts (covered by acceptance test #18). The server binds `127.0.0.1:8787` by default; no accounts, no login.

## 10. Distributed expansion (architecture-ready, not shipped)

The first release supports models on different machines through existing inference APIs — the Windows and Ubuntu Portable boxes are just endpoints. What is *designed* but not yet built:

- **Signed envelopes between labs**: registrations, accepted verbs, evidence ids, checkpoints — the JSONL export is already the envelope payload format; signing lands with the first cross-lab transport.
- **Hash mismatch voids the match** — already enforced locally by the event chain; the same rule arbitrates future envelope exchange.
- Disconnect is legal; a USB stick is a valid bus — offline scenario/replay packages are the exchange unit.
- Multiple concurrent arenas — the conductor is already per-match; the scheduler (tournament runner) currently executes rounds sequentially.

Nothing here installs onto machines you already run: Black Arena writes only to its own directory.

## 11. Technology choices

Python 3.9+ standard library only: `ThreadingHTTPServer` (HTTP+SSE), `sqlite3`, `urllib` for adapter HTTP, `hashlib` for chains, `unittest` for tests. Rationale: modest home-lab hardware, trivial installation, offline operation, no supply-chain surface, and the engine's hot path (small discrete states) does not benefit from heavier frameworks. SSE over WebSockets: one-directional event fan-out is exactly the Witness use case and survives proxies more gracefully. The frontend is buildless vanilla ES modules — the entire app can be audited as plain text.

Alternatives (FastAPI + uvicorn, React/Vite, Redis streams) were considered and rejected for v0.1 on dependency and offline grounds; the module boundaries (server / engine / adapters) leave those swaps localized.
