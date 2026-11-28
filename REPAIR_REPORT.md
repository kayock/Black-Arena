# Black Arena v1.0.1 — Independent repair package

Base: uploaded Black-Arena-v1.0.0 (2).zip, reported upstream commit 218a4f9.
This is an edited copy, not a new upstream GitHub release. The original archive is unchanged.

## Changes

- SSE: historical replay for a selected match even when `since` is omitted; replay cursor advancement and queued duplicate filtering; explicit replay errors; no silent 5,000-event cap. Client sequence keys include match identity, obsolete connections are ignored, and reconnects use the persisted cursor. Command Center refresh requests are coalesced and stale responses guarded. Spectator event text uses safe DOM construction.
- Regression tests: replay reads until the completion marker with a bounded deadline, checking exact event sequence; the overflow test reads the expected events instead of waiting for approximately 100 heartbeats.
- Inference: scheduler gates track in-flight requests through actual local future completion, dynamic endpoint/model limits take effect, and worker drain has a bounded waiting path. Cancellation cannot guarantee cancellation of computation inside a remote inference server. Existing endpoint timeout settings are honored.
- Adapter and accounting: malformed OpenAI-compatible responses raise classified errors; unsupported streaming is rejected; llama.cpp chat uses max_tokens and native completion uses n_predict. Requests reserve estimated prompt consumption, including corrective retries, and distinguish provider-reported usage from estimated reservation. Completion overshoot is compared to the completion limit. No universal tokenizer is available: the conservative UTF-8-byte/framing estimate may stop a small-budget agent early and cannot guarantee exact provider-side budget enforcement. External participant and federated inference remain separate paths.
- Competition provenance: preflight fingerprints bind inference parameters, configuration and scenario hashes, with endpoint configuration checked at start. New competitions store scenario definitions for replay, reset and scoring; old matches without snapshots still use current scenario definitions. This is not a guarantee that remote model binaries or runtime settings are immutable.
- Research: self-play is a separate neutral outcome rather than an arbitrary win/loss; excluded from directional win-rate denominators. Fixture championships are excluded, achievements deduplicate models and inspect the full event log, and season careers use season matches rather than lifetime records. Missing token usage receives no efficiency advantage (maximum consumption penalty when a budget exists); trust changes use initial and final trust. These are explicit accounting policies selected for this repair.
- Tournament recovery: persist round-to-match link before execution, reuse linked matches, synchronize worker registration, preserve interrupted rounds, resolve bracket standings to roster identities and use actual team totals. Shutdown signals tournament workers before database closure. Reset refuses to erase history while its runner is still stopping.
- Deployment: stop.sh uses the configured grace period in seconds, not quarter-second ticks, and no longer claims forced shutdown guarantees persistence. Both version files identify 1.0.1. A negative animation progress value is clamped; the previously reported browser RangeError has not been independently reproduced or ruled out.

## Verification

Final targeted command (local fixture endpoints and temporary databases only):

```
python -m pytest -q tests/test_v101_repairs.py tests/test_v085_reliability.py::TestSSEReplayAndGaps tests/test_scoring.py tests/test_replay.py tests/test_adapters.py
```

Result: 49 passed in 31.79 seconds. Includes 12 new regression cases and the actual SSE replay class.

`node --test tests/test_sse_client.mjs`: 1 passed (mock EventSource, not a real browser).
Python compile checks, shell syntax check, frontend module syntax checks and CLI version check performed during repair. A broader 130-test targeted run was stopped before completion; it is not represented as a passing suite. The full original suite and real-browser E2E were not rerun on this repaired package. No real-model or target-hardware testing was performed. Historical reports in the archive do not validate the repaired version.

## Use

Keep the existing installation and data backed up. Extract separately for controlled testing, using a separate data directory and available port. Do not overwrite existing data or inference configuration. No new runtime dependencies, authentication requirements, live service modifications or repository publication were performed. No database schema migration was added by this repair.
