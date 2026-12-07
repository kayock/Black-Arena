# Black Arena v1.1.0 — Known Limitations

1. **Pre-v1.0.1 Legacy Match Artifacts**:
   - Historical DB rows are preserved verbatim and never rewritten. Pre-v1.0.1 crash/seed-bug records (`match_c04698264c5629c1` from v0.8.3 and `match_7cc7e2ef1e42468c` from v0.8.0) accurately fail replay verification (`replay_verified=false`, `result_trustworthiness.status="untrusted"`), while v1.0.1+ completed matches (`match_ead580242b3764bb`, `match_27811649e894bb5b`) replay cleanly with `0` mismatches.
2. **100-Round Live CPU Inference Duration**:
   - The Black Arena engine supports `max_turns` up to `400` (`[1, 400]`) and deterministic 100-round engine qualification (`200` actions, bounded prompt lengths, clean replay) passes in `< 2s`.
   - On current CPU-hosted local inference endpoints (Station Ollama + Portable llama.cpp), full-arena context prompts (~1,400–2,000 tokens/turn) take ~45–90s per round, meaning a live 100-round CPU match would require ~75–150 minutes of uninterrupted inference time; 100-round live inference remains unexecuted in this bounded qualification window.
3. **Mid-Request Non-Streaming HTTP Cancellation**:
   - Inference adapters use synchronous non-streaming `http_json`. `POST /api/matches/<id>/cancel` immediately halts match scheduling and records `"cancelled"`, but an already-dispatched single HTTP request to a slow upstream provider may continue in the provider's queue until that request finishes or hits its timeout.
4. **Browser Engine Coverage**:
   - Playwright Chromium passed all `11/11` end-to-end UI workflows against `v1.1.0`. Firefox and WebKit Playwright browser binaries are not installed in the Station test cache (`v1.0.7` previously exercised Chromium, Firefox, and WebKit).
5. **Unsupported Remote Operations (By Design)**:
   - Remote model loading/unloading/switching, Windows service control, tournament-level pause/resume (individual tournament matches still support pause/resume), and administrative CRUD/settings/delete routes over LAN remain disabled/unsupported.
