# Black Arena v0.8.1 — TEST_REPORT (Stability Patch)

## Full regression (Station verification)
**216 tests — PASSED, 0 failed, 1 skipped.**

The single skip is the opt-in live gate:

```bash
BLACK_ARENA_LIVE_ENDPOINT=http://<your-server>/v1 \
BLACK_ARENA_LIVE_MODEL=<model-id> \
python3 -m unittest \
  tests.acceptance.test_acceptance.TestAcceptance.test_live_inference_roundtrip -v
```

Source: `tests/acceptance/test_acceptance.py::TestAcceptance.test_live_inference_roundtrip`.
There is **no** `tests.test_live_endpoint` module.

Mock-fixture results must not be described as successful real-model inference.

## v0.8.1 defect regressions
`tests/test_v081_stability.py` — setup panel append, swarm element-ref init, research route coexistence + decorator guard.

## Resource cleanup
- AppHarness / TestAPI / acceptance tearDown close the app Database (writer + WAL reader pool).
- Acceptance / energy / version tests close file handles via `with`.
- v0.8 / v0.7 participant helpers close stdout pipes on terminate.
- Remaining ResourceWarnings (if any) are limited to transient HTTPError cleanup / rare subprocess races under `-W default` and are not filtered.

## Honest verification boundary
- Real model inference: **UNVERIFIED** (live gate skipped; not authorized).
- Energy telemetry: **UNAVAILABLE** without configured measurement sources.
- Windows / Portable / inference servers: untouched by this patch.
