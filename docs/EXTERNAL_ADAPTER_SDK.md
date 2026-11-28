# External Adapter SDK (v0.7.0)
`sdk/black_arena_participant.py` — reference client, standard library only.

```python
from black_arena_participant import ParticipantServer

def decide(observation):
    # YOUR architecture decides here (planners, swarms, meshes, humans...)
    return {"verb": "inspect", "params": {"target": observation["projection"]["location"]}}

srv = ParticipantServer(port=8901)
info = srv.serve(decide, register_with="http://127.0.0.1:8787",
                 name="MyPlatform", architecture="my-orchestration-v1")
srv.set_meta_reporter(lambda obs: {"tokens_estimated": 0})  # optional, REPORTED
srv.run_forever()
```

Includes: registration, match connection management, protocol schemas, capability declaration templates, decision dispatch (functions or generator state machines), optional self-reported resource statistics, error handling, heartbeat loop. No remote code execution, no host shell access, no network targeting beyond the configured arena.

## Reference participants (examples/reference_participants/)
- `centralized_framework.py` — one planner brain decides for all agents (centralized pattern).
- `decentralized_mesh.py` — independent nodes + emergent quorum votes (mesh pattern).
- `individual_agent.py` — one loop, one agent, no orchestration.

All are REFERENCE implementations. They are NOT claims of compatibility with LocalForge, Agent Mesh, or ALS — see COMPATIBILITY_MATRIX.md. To integrate a real platform: implement `decide(observation)` on top of the platform's own orchestration loop, or build a thin adapter exposing its native interface as the wire protocol above; no Black Arena core changes are needed or permitted by design.
