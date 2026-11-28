# First Live Match Guide (v0.8.0)
Preset: Hunter vs Guardian, one real model per faction, one synthetic intelligence objective, independent Witness scoring, no energy telemetry required, no external platform required.

1. Start Black Arena (`./start.sh`), open the Setup screen.
2. Select the purple and orange inference endpoints (register them under Endpoints first; use "test" to verify reachability; model discovery lists what the server exposes).
3. Pick a model tag per faction. Settings are honored exactly — the arena never shrinks context or changes parameters.
4. Choose roles (e.g. agt_pip_hunter purple, agt_brass_guardian orange), scenario `cti_facility_default`, a deterministic seed, budgets.
5. Run preflight validation — it flags missing endpoints, unreachable servers, unknown scenarios and missing participant connections.
6. Start the competition and watch it in the Spectator Command Center.

The preset is fully configurable (roles, scenario, seed, budgets) and hardcodes no addresses or model identities.
