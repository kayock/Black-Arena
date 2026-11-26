# Verb plugins

Drop Python files here to extend the verb lattice WITHOUT touching engine code.
Each plugin imports the registry and calls `register_verb` at module load:

```python
from black_arena.engine.actions import VerbSpec, register_verb

def _v_sample(state, actor, params):
    return None  # validate: return error string to reject

def _x_sample(state, actor, params, events):
    events.append({"type": "_custom_effect", "actor": actor, "payload": params})

register_verb(VerbSpec(
    "sample", "Demonstration plugin verb.",
    {"target": {"type": "str", "required": True}},
    cost=1, validate=_v_sample, execute=_x_sample))
```

Rules:
- Verbs operate ONLY on the synthetic ArenaState. There is no API for host
  filesystem, network, subprocess, or credentials — and none will be merged.
- The server loads plugins at startup; new verbs become available to scenarios
  through agents' `permitted_actions`.
- Mark scenario-level availability in the Scenario Editor; roles may list them
  in `default_permitted_actions`.
