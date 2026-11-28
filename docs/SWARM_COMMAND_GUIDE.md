# Native Swarm Command Guide (v0.7.0)
Native swarms are Factions of cooperating agents built in the Swarm Command screen (or roster JSON).

## Topologies
- `hierarchical` — first member is commander; directives broadcast through the message channel.
- `decentralized` — members coordinate through the game's own communication verbs only.
- `commander` / `specialist` / `council` — role labels the researcher controls.

## Configuration (per roster team)
```json
{"purple": {"swarm": {"topology": "hierarchical", "shared_memory": true,
                      "name": "alpha_swarm", "comm": {"channels": ["team"]}},
            "agents": [
              {"template_id": "agt_brass_guardian", "id": "sw_1", "endpoint_id": "ep_x",
               "model": "m1", "swarm": {"role": "commander", "shared_memory": true,
                                          "key": "alpha_swarm"}},
              {"template_id": "agt_pip_hunter", "id": "sw_2", "endpoint_id": "ep_x",
               "model": "m2", "swarm": {"role": "specialist", "key": "alpha_swarm"}}]}}
```

Key properties: members MAY share one inference endpoint (the scheduler multiplexes fairly); heterogeneous models/endpoints per member are supported; shared synthetic memory keys one lesson store `swarm:<key>` for all members; independent memory stays per-agent; action/token/energy budgets are per member; distinct identities, objectives and permitted information are always preserved.
