# Compatibility Matrix (v0.8.0)
| Integration | Status | Evidence |
| --- | --- | --- |
| Native Black Arena agents (all roles/modes) | VERIFIED | full regression suite (tests/test_engine, test_scoring, test_v05_systems, test_v06_*, test_v07_universal) |
| Native swarm (hierarchical/shared memory) | VERIFIED | tests/test_v07_universal.TestSwarmCompetition |
| Reference external participant — centralized framework | VERIFIED (REFERENCE ONLY) | tests/test_v07_universal (separate process, own identity) |
| Reference external participant — decentralized mesh | VERIFIED (REFERENCE ONLY) | tests/test_v07_universal (external vs external) |
| Reference external participant — individual agent | DELIVERED (import-tested; use like the others) | examples/reference_participants/ |
| Reference inference-driven competitors (7 architectures) | VERIFIED adapter paths via LABELED mock inference fixture; real-model runs UNVERIFIED (no model servers here) | tests/test_v08_live.py |
| Adapter conformance suite | DELIVERED + executed against reference candidates | conformance/black_arena_conformance.py |
| LocalForge | NOT VERIFIED — real interfaces never inspected | — |
| Agent Mesh | NOT VERIFIED — real interfaces never inspected | — |
| ALS / other platforms | NOT VERIFIED | — |
| Remote laboratory (federation) | VERIFIED (v0.6 harness + v0.7 retention) | tests/test_v06_distributed |
| Real inference endpoints | NOT VERIFIED — none available in the build environment | — |
| Physical energy telemetry (plugs/RAPL/NVML) | NOT VERIFIED — no hardware available; adapters return honest UNAVAILABLE | tests/test_v06_energy (fixtures + math only) |

REFERENCE implementations demonstrate the PROTOCOL, not any third-party product. Claim real platform compatibility only after inspecting the real interface and testing an adapter against it.
