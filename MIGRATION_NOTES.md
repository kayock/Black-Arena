# Black Arena v1.1.0 — Configuration & Database Migration Notes

## Database Schema Migration (v9 / v10 -> v11)

- `v1.1.0` increments `SCHEMA_VERSION` from `10` to `11`.
- Additive migration (`_migrate_11` in `black_arena/storage/db.py`):
  - Creates `idempotency_records(scope, key, request_hash, resource_id, response_json, created_at)` with `PRIMARY KEY (scope, key)`.
  - Preserves all existing tables (`settings`, `endpoints`, `roles`, `agents`, `teams`, `rosters`, `scenarios`, `matches`, `events`, `scores`, `lessons`, `tournaments`, `tournament_rounds`, `seasons`, `campaigns`, `campaign_rounds`, `experiments`, `experiment_trials`, `participants`, `pairings`, `proposals`, `energy_readings`, `hw_samples`) and rows untouched.
  - Also includes `_migrate_10` recovery for legacy databases marked `user_version = 9` that lacked `seasons` columns/tables.
- **Safety requirement**: Always clone running WAL databases using SQLite's `.backup` / Backup API (`sqlite3.Connection.backup`), never raw `cp` of `black_arena.db` without `-wal`/`-shm` quiescing.

## LAN Operational Proxy Configuration Migration (`v1.0.1` -> `v1.1.0`)

- `v1.0.1` ran a standalone read-only proxy script at `/home/kayock/.config/black-arena/lan_proxy.py` with no credentials.
- `v1.1.0` supplies:
  - `black_arena/server/lan_policy.py` & `black_arena/server/lan_proxy.py`
  - `deploy/lan_proxy.py` & `deploy/black-arena-lan.service`
- Required operator configuration before enabling LAN operational routes:
  1. Generate a high-entropy random token into `/home/kayock/.config/black-arena/lan_token` (`chmod 600`).
  2. Create `/home/kayock/.config/black-arena/lan.env` (`chmod 600`) pointing `BLACK_ARENA_LAN_TOKEN_FILE` to that file and setting `BLACK_ARENA_LAN_CLIENTS=10.0.0.104,10.0.0.202`.
  3. Install `deploy/lan_proxy.py` and `deploy/black-arena-lan.service` and restart `black-arena-lan.service`.
  4. Configure the Windows Samwise MCP Bridge with `BLACK_ARENA_LAN_TOKEN` (same secret) and `BLACK_ARENA_BASE_URL=http://10.0.0.202:8787`.
- If `BLACK_ARENA_LAN_TOKEN` / `BLACK_ARENA_LAN_TOKEN_FILE` is missing or empty, `LanPolicy` **fails closed** (`503 auth_not_configured`) for all operational routes while keeping existing read-only `GET` routes working for bridge `v0.2.5`.
