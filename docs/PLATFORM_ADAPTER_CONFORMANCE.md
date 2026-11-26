# Platform Adapter Conformance (v0.8.0)
`conformance/black_arena_conformance.py` is the runnable checklist an external adapter must pass before any integration claim. Checks: registration, identity, observation-channel responsiveness, permitted-observations-only, observations delivered, independent decision generation, valid action submission, resource reporting, failure honesty (no fabricated actions), match completion, replay-compatible event log, execution classification recorded.

Usage: `python3 conformance/black_arena_conformance.py --arena http://127.0.0.1:8787 --participant-url http://...`.

Passing conformance demonstrates PROTOCOL compliance. It does NOT certify a third-party product: LocalForge, Agent Mesh and ALS remain UNVERIFIED (interfaces never inspected — COMPATIBILITY_MATRIX.md).
