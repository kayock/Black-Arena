# Energy Observatory Guide (v0.6.0)
## Configuration
Settings → API `POST /api/energy/configure`: `{"sources": [...], "price": {"currency": "USD", "price_per_kwh": 0.20, "time_of_use": [{"from_hour":8,"to_hour":22,"price_per_kwh":0.30}]}, "baseline_watts": 45, "boundary": "entire_match"}`. Per-match overrides: match config keys `energy_sources`, `energy_price`, `energy_boundary`, `energy_baseline_watts`, `energy_budget_wh`, `hw_sample_s`.
## Sources (all READ-ONLY; self_test before trusting)
`simulated` (deterministic fixtures: profiles constant/ramp/burst/unreliable — labeled SIMULATED, never physical), `manual` (cumulative kWh readings via `POST /api/energy/manual_reading`), `http_json` (url + watts_path), `shelly` (Gen1 /status, Gen2 /rpc/Shelly.GetStatus; never touches relays), `kasa` (local TCP 9999 XOR JSON, get_realtime only; verify your model), `mqtt` (subscribe-only QoS0 client + topic + watts_path), `homeassistant` (url, token, entity), `rapl` (Linux /sys/class/powercap — CPU component), `nvml` (nvidia-smi — GPU component), `amd` (hwmon power1_average), `user_defined` (a local .py exposing read_samples(config)). Tapo: honestly UNAVAILABLE (use an http_json exporter).
## Integrity rules
Samples carry scope (whole_machine/component/estimated/manual/simulated) and availability. Component power is never summed into machine totals; machines never mix; gaps >120 s are excluded from integration and reported; meters handle resets; Wh/objective is UNDEFINED (not 0/∞) at zero objectives. Replay recomputes from stored samples without touching sensors.
## API
`GET /api/energy/status|sessions|session?id=|match?match_id=|leaderboard`, `POST /api/energy/configure|test_source|manual_reading|replay`.
