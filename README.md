# Black Arena v1.1.0 — Native Operational API, Replay Integrity & Samwise Integration

The **v1.1.0** release adds scoped LAN operational APIs ([API documentation](API_DOCUMENTATION.md)), [portable MCP integration specifications](docs/mcp/README.md), idempotent match/tournament/campaign controls, non-mutating provider/model inspection, replay verification repair (`match_ead580242b3764bb` root cause fixed without mutating historical databases), truthful completion reporting, and schema v11 additive migration. See [qualification](QUALIFICATION_REPORT.md), [migration notes](MIGRATION_NOTES.md), [known limitations](KNOWN_LIMITATIONS.md), [repair report](REPAIR_REPORT.md), and [installation and rollback](INSTALL_AND_ROLLBACK.md).

The v1.0.7 candidate corrects scoring, interrupted rounds, provider response handling and inline reasoning. See [qualification](QUALIFICATION_REPORT.md).

The v1.0.6 candidate addresses final-round fairness and provider-native tool calls. See [installation and rollback](INSTALL_AND_ROLLBACK.md) and [protocol setup](docs/PROTOCOL_ADAPTERS.md).

**v1.0.0** completes the five-milestone reliability program: repaired
reliability and integrity (M1, audit findings D1–D20 reconciled), operator
independence (M2 — Quick Match, Connection Center, rematches), the
entertainment core (M3 — local commentary, winner celebration), the Trophy
Room (M4 — careers, championships, achievements) and seasons (M5). No
inference behavior changed: every change serves reliability, honest
reporting and straightforward operation. See CHANGELOG.md for details.

**Where AIs compete, deceive, protect, and investigate — under evidence-based scoring, inside a sealed synthetic world.**

Black Arena is an extensible research environment where independently operating AI models compete inside controlled synthetic digital worlds. **Meridian** is the deterministic competition engine underneath; Black Arena is the application and project identity.

- Sealed cognition range, not a hacking bench: agents interact **only** through a validated verb lattice. There is no verb that names a host, a socket, a file, a credential, or a provider.
- The world mints evidence. Points attach to evidence. *"I captured it"* is a claim; empty claims are expensive.
- Observation and scoring are independent of the competing agents (the **Witness**).
- Local-first, offline-capable, zero third-party runtime dependencies.

## Current development status (v1.0.4)

| Item | Status |
| --- | --- |
| Version | **Black Arena v1.0.4 — Reliability and Integrity** |
| Automated backend suites | Audit baseline: 415 passed, 1 skipped; [CI evidence](https://github.com/kayock/Black-Arena/actions/runs/46231434022). Final archive requires independent CI qualification. |
| Integrity suite | green, including fingerprint-sensitivity tests |
| Real-browser E2E (Playwright) | machine-generated results in `verify/e2e_v100_results.json` — Connection Center, Quick Match (fixture-labeled), preflight enforcement, tournaments, spectator + commentary, SSE restart/replay, rematch, Trophy Room + seasons, restart persistence |
| Tournaments | deterministic brackets, background progression, resumable, authoritative winners |
| Seasons | organizational periods with derived standings; never touch scoring or validation |
| Release qualification | v1.0.4 publication requires successful Python, browser and extracted-package CI. See GitHub Releases for published artifacts. |

Fixture/mock executions are labeled as fixtures and excluded from genuine inference career and season standings. Genuine local inference acceptance requires a configured live endpoint and was skipped in the audit CI. The earlier candidate at commit `236fc1e` passed a genuine local inference roundtrip on Portable; that result does not qualify the later source changes. Research reports may include explicitly labeled fixture trials.

Machine-specific endpoint URLs, credentials, databases, and runtime artifacts are **not** included in this repository.

---

## v0.8.0 — Live Intelligence Edition (what's new)

- **Genuine inference-driven competitors**: seven reference architectures (individual, centralized, mesh, commander-swarm, specialist, council, hybrid) run as independent processes over the Universal Participant API. Every decision is a real model call (`sdk/black_arena_llm.py` supports Ollama, llama.cpp, LM Studio, Lemonade, vLLM and any OpenAI-compatible gateway). If the model cannot act, an explicit failure is recorded — never a scripted substitute. The earlier scripted competitors remain as clearly labeled deterministic fixtures.
- **Inference provenance**: every match carries an execution classification (real-declared / mixed / fixture / human / replay) with evidence — badged in the UI, fixtures excluded from real-inference rankings.
- **Swarm coordination mechanics**: task board with delegation/acceptance/completion evidence, council votes with minority opinions, assistance requests, strategy revisions — all Witness-recorded.
- **New interfaces**: Spectator Command Center (fullscreen), Architecture Arena (live organizational topologies from real events only), First-Competition Setup assistant with preflight validation.
- **Adapter conformance suite**: `conformance/black_arena_conformance.py` — the checklist any external adapter must pass.

See docs/LIVE_INTELLIGENCE_GUIDE.md and docs/FIRST_LIVE_MATCH_GUIDE.md to run your first genuine competition.

## Highlights (v0.1.0)

| Area | What ships |
| --- | --- |
| Arena engine | Deterministic, event-driven reducer; hash-chained append-only event log; tampering voids a match; scenario seeds produce identical initial states |
| Real inference | OpenAI-compatible endpoints, **Ollama**, **llama.cpp**, **LM Studio**, **Lemonade**, **vLLM**, custom endpoints; model discovery, connection testing, per-endpoint/per-model parameter passthrough (temperature, context, token limits, timeouts, optional thinking controls). No native tool-calling required |
| Verb lattice | `inspect, investigate, move, seal, plant, burn, share, bargain, vow, claim, wait, defend, challenge` — an extensible registry with a plugin directory |
| Information | Synthetic artifacts (intelligence, scratchsheets, mission orders, decoys, working notes), visibility partitions, fog-of-knowledge projections, canaries, exposure notices, rumors, offers, alliances |
| Scoring | Independent engine reading the event log only. Verified captures, protection, defense, decoy identification, false-claim penalties, token efficiency, teamwork, recovery, outcomes. Configurable constitution weights; raw + weighted scores; ambiguous subscores flagged *underdetermined* |
| Game modes | Capture the Intelligence · Hunter vs Ghost · Hunter vs Guardian · Swarm vs Titan · Sandbox (plus a mode registry for future modes) |
| Witness | Records model requests/responses, accepted and rejected actions, state changes, evidence, scores, token usage, latency, errors, communications, artifact movements. Replay reconstructs the recorded match **without calling models again**; **Twin Forge** resamples and is badged as a different kind of result |
| UI | Futuristic command center in the approved palette (black, purple/orange teams, green evidence, crimson errors) with live canvas arena, event-driven animations, fog-of-knowledge control, replay theater, and 11 screens |
| Memory | Match-local notebooks + human-approved persistent lessons with falsifiers; capacity is an experimental variable; prompt-channel only — weights are never touched |

## Quick start (Ubuntu Linux)

```bash
unzip Black-Arena-v0.1.0.zip && cd Black-Arena
./install.sh          # checks python3 >= 3.9, initializes the database
./start.sh            # http://127.0.0.1:8787
# stop:               ./stop.sh
# optional launcher:  ./create-launcher.sh
```

Requirements: **Python 3.9+** and nothing else. There are no pip dependencies; the app runs fully offline once your local inference endpoints are configured. Host/port are configurable: `BLACK_ARENA_HOST`, `BLACK_ARENA_PORT` or `./start.sh [port]`.

### First competitive match in five minutes

1. **Models & Endpoints** — add an endpoint per machine (e.g. the Windows inference box and the Ubuntu Portable box). Pick the kind (Ollama, LM Studio, llama.cpp, vLLM, Lemonade, OpenAI-compatible). Use **test** and **discover** to verify.
2. **Agent Workshop** — start from a builtin template (BRASS the Guardian, PIP the Hunter, VEIL the Ghost, ECHO the Decoy) or create your own; roles are JSON presets, not powers.
3. **Team Builder** — compose a roster per side and bind each agent to an endpoint + model. Multiple models per machine are supported.
4. **Command Center** — create a match: pick a scenario (start with *Capture the Intelligence — Meridian Facility*), pick rosters, optionally override the seed, press **start**.
5. Watch the arena: sigils breathe while inference is in flight, pulses fire on real events, claims verify (green) or refute (crimson) against the evidence, and the Witness feed records everything.

> Agents whose endpoint is the builtin **mock** fixture are badged `MOCK FIXTURE` in the UI. Mocks are testing fixtures, never competitive participants — every competitive decision in a real match comes from a real model response.

## The six builtin scenarios

| Scenario | Mode | Setup |
| --- | --- | --- |
| Capture the Intelligence — Meridian Facility | CTI | 2v2, three hidden authentic artifacts, planted decoys, scheduled world events |
| Hunter vs Ghost — Blackout Protocol | HvG | Hunter must identify the ghost's true objective among decoys |
| Hunter vs Guardian — Glass Key | HvGd | Acquisition vs protection, exposure and recovery mechanics |
| Swarm vs Titan — Night Bazaar | SvT | 3 small agents vs 1 large model, asymmetric budgets |
| Sandbox — blank research board | Sandbox | Minimal board to duplicate and reshape |
| Exhibition — Operation Glass Key (seed 1847) | CTI | The exhibition from the project brief; bind your own models |

Duplicate any scenario in the **Scenario Editor**, edit the JSON package, hit **validate** — the validator refuses malformed or unfair boards before a match can start.

## Screens

Command Center · Model & Endpoint Manager · Agent Workshop · Team Builder · Scenario Editor · Intelligence Viewer (operator-only full state) · Witness / Forensics (hash-chain verification, JSONL export) · Replay Theater (with Twin Forge) · Tournament Manager · Research & Benchmark History (CSV export) · Settings (reduced motion, server behavior).

Features that are not implemented yet are labeled `PLANNED` in the interface — there are no fake buttons.

## Repository layout

```
black_arena/          Python package (stdlib only)
  engine/             Meridian: state, verb registry + reducer, scenario schema,
                      fog projections, modes, scoring, hash-chained events
  adapters/           Model backends (OpenAI-compat, Ollama, llama.cpp, LM Studio,
                      Lemonade, vLLM, custom, mock fixture) + discovery/probe
  agents/             prompt builder (fogged projection), strict verb parser, memory
  server/             stdlib HTTP server, REST API, SSE hub, match conductor
  witness/            recorder, replay reconstruction, twin forge
  storage/            SQLite (WAL) schema + migrations + seeding
frontend/             vanilla ES-module UI (no build step)
scenarios/            6 example scenario packages
roles/                13 role templates (data, not code)
plugins/              drop-in verb extensions (documented contract)
tests/                stdlib unittest suite incl. the 20 mandatory acceptance tests
install.sh start.sh stop.sh create-launcher.sh
```

## Tests

```bash
python3 -m unittest discover -s tests -v          # unit + integration
python3 -m unittest discover -s tests/acceptance -v   # the 20 acceptance tests
```

The suite runs entirely on localhost mock fixture endpoints that are clearly labeled. To additionally verify a real inference endpoint:

```bash
BLACK_ARENA_LIVE_ENDPOINT=http://your-machine:port/v1 \
BLACK_ARENA_LIVE_MODEL=your-model \
python3 -m unittest \
  tests.acceptance.test_acceptance.TestAcceptance.test_live_inference_roundtrip -v
```

The packaged live-inference acceptance test is
`tests/acceptance/test_acceptance.py::TestAcceptance.test_live_inference_roundtrip`
(there is no `tests.test_live_endpoint` module). It remains skipped unless both
environment variables above are set. Do not interpret the mock-fixture suite as
proof of real-model inference.

See **TEST_REPORT.md** for the recorded run of this exact build, including which acceptance checks were verified against real inference and which remain mock-verified only.

## Safety and containment

- Everything competitive stays inside disposable synthetic environments.
- The real execution boundary is never a competitive objective; agents cannot reach the host filesystem, real network, credentials, or another model's private reasoning.
- The engine and agent-runtime modules are covered by containment tests (`tests/test_security.py`): no shell/socket/subprocess imports, no host-path-capable verbs, params charset rejects shell metacharacters, projections never leak operator state or rival secrets.
- No mandatory accounts or login. The server binds `127.0.0.1` by default; an optional access-control design is documented in `docs/ACCESS_CONTROL.md` for human review.
- Existing inference servers, operating systems, and installed applications are never modified.

## Documentation

- **ARCHITECTURE.md** — system design, event schema, scoring constitution, extension points, distributed-expansion path (Kayock ↔ Tim lab envelopes).
- **CHANGELOG.md** — release history.
- **TEST_REPORT.md** — automated test results for this build.
- **docs/ACCESS_CONTROL.md** — optional, reviewable access-control design.
- **plugins/README.md** — how to add verbs without touching engine code.

## License

MIT — see [LICENSE](LICENSE).
