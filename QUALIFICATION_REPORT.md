# Black Arena 1.1.0 Qualification Report

**Status:** Qualified and staged for Station deployment upon Eric's approval. Live Station `v1.0.1` (`127.0.0.1:8787` / `10.0.0.202:8787`) remains untouched and running during staging.

---

## Summary of Qualification Gates

| Gate | Outcome | Evidence Summary |
|---|---|---|
| **Python Suite (Forward order)** | **PASS** | **`431 passed, 1 skipped, 9 subtests passed`** (`pytest -n 4 -q --tb=short`, `263.90s`). The 1 skipped test is the opt-in `BLACK_ARENA_LIVE_ENDPOINT` acceptance check; real live cross-host inference was executed explicitly below. |
| **Python Suite (Reversed module order)** | **PASS** | **`431 passed, 1 skipped, 9 subtests passed`** across 34 modules in reversed order (`268.60s`). |
| **Python Suite (Seeded shuffled order)** | **PASS** | **`431 passed, 1 skipped, 9 subtests passed`** across 34 modules (`seed=20261206`, `270.94s`). |
| **Operational Regression Suite** | **PASS** | `tests/test_v110_operational.py` (`8/8` tests): capabilities/modes/providers/models discovery, query filtering & pagination, idempotency replay/409, scoped LAN auth/403/503/non-secret audit, 100-round engine execution & bounded prompt/memory growth, provider 503/parse failures/model-identity-mismatch/mid-match cancel truthfulness, tournament & campaign async start/cancel/export, and schema v11 migration preserving history. |
| **Browser Interface E2E** | **PASS (Chromium)** | Playwright headless Chromium passed **`11/11`** workflows (`W1`–`W10` incl. `W4b`, `77.6s`). Firefox and WebKit Playwright binaries are not installed in this Station test environment (`v1.0.7` previously exercised Chromium, Firefox, and WebKit). |
| **Node SSE Client** | **PASS** | `tests/test_sse_client.mjs`: **`1/1`** passed. |
| **Live Production DB Compatibility & Replay Repair** | **PASS** | Cloned `/home/kayock/Applications/Black-Arena/data/black_arena.db` via SQLite Backup API (`PRAGMA integrity_check == ok`). Side-by-side startup (`start.sh`/`stop.sh` on port `18799`) migrated schema `9 -> 11` cleanly preserving `5` matches and `1,058` events (`idempotency_records` added). Live historical match `match_ead580242b3764bb` (`completed`, `18/30`, `263` events) verified **`intact=True, replay_verified=True, mismatch_count=0, trust=verified`** (`match_27811649e894bb5b` also verified cleanly; pre-v1.0.1 crash/seed-bug records remain honestly flagged without rewriting history). |
| **Real Cross-Host Live AI Competition** | **PASS** | Executed end-to-end through the scoped LAN operational proxy (`POST /api/matches/validate` -> `POST /api/preflight` -> `POST /api/matches` with `Idempotency-Key` replay verification -> `POST /api/matches/<id>/start` -> `/progress` -> `/results`, `/verify`, `/replay`). **Purple (`qwen2.5:3b` via Station Ollama `127.0.0.1:11434`)** defeated **Orange (`Bryce-ALS-Q4_K_M` via Portable llama.cpp `10.0.0.45:12451`)** in `2/2` rounds (`479.24s`), `4/4` accepted actions (`0` parse/provider/rule failures, `0` duplicate actions), both models `exact_match`, `score_status="final"`, `purple: 17.67` vs `orange: -9.33`, `54` Witness events, `replay_verified=True`, `result_trustworthiness={"trustworthy": true, "status": "verified"}`. |
| **Real Live Match Cancellation** | **PASS** | Started live cross-host match `match_3d120271b5dd1a8f` and cancelled mid-run via scoped LAN `POST /api/matches/<id>/cancel` -> `status="cancelled"`, `winner=""`, `score_status="provisional"`, `result_trustworthiness.trustworthy=False`. |
| **Long-Running 100-Round Qualification** | **PASS (Engine) / Unrun (Live CPU)** | Deterministic `100`-round (`200` actions) engine test verified bounded prompt growth (`max prompt <= 4265 chars`), `0` duplicate actions, turn ordering, memory stability, and exact deterministic replay (`mismatches=0`). Based on measured CPU cross-host latency (`~195–285s/round` on full 1.4k–2k token arena prompts), a 100-round live CPU competition would take ~6–8 hours and was not executed live; engine limits up to `max_turns=400` are verified. |

---

## Live Provider Compatibility Snapshot (Verified Read-Only)

| Provider | Endpoint | Kind | Reachable | Models Observed | Notes |
|---|---|---|---|---|---|
| Station Ollama | `http://127.0.0.1:11434` | `ollama` | Yes | `8` stored tags incl. `qwen2.5:3b`, `deepseek-r1:1.5b`, `als-bryce-q4km:latest` | `qwen2.5:3b` (`exact_match`) competed cleanly in live match. |
| Portable llama.cpp (:12451) | `http://10.0.0.45:12451` | `openai_compat` | Yes | `Bryce-ALS-Q4_K_M` loaded/served | `Bryce-ALS-Q4_K_M` (`exact_match`) competed cleanly in live match. |
| Portable llama.cpp (:11435, :12452) | `http://10.0.0.45:11435`, `:12452` | `openai_compat` | Yes (at probe) | `als-bryce-q4km`, `Bryce-ALS-F16` | Inspected without altering host residency. |
| Portable Ollama | `http://10.0.0.45:11434` | `ollama` | Yes (at probe) | `35` stored tags, `0` loaded | Swap tight per Atlas; avoided loading extra tags. |
| Windows Inference | `10.0.0.104:12434-12436` | — | Closed / disabled | — | Windows treated read-only; never started or mutated. |
