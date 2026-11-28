# Verification evidence

The original logs and browser screenshots below are historical evidence from earlier releases, not tests of v1.0.1. The independent repair checks are recorded in `repair-targeted-1.0.1.log`, `repair-js-1.0.1.log` and `../REPAIR_REPORT.md`.

# v0.8.4 Verification Directory — FINAL extracted-package runs

Every log below is from the FINAL package (extracted to a clean directory,
app booted from it, VERSION 0.8.4 verified via /api/meta and CLI).

- backend_full_FINAL.log  — full backend discovery: 296 tests OK, 1 skipped, 0 failures (744 s)
- e2e_v084_FINAL.log      — v0.8.4 browser suite: 69 passed, 0 failed
- e2e_competition_integrity_FINAL.log — 34 passed, 0 failed
- e2e_screens_FINAL.log   — 44 passed, 0 failed
- e2e_setup_workflow_FINAL.log — 4 passed, 0 failed
- e2e_competition_workflow_FINAL.log — 9 passed, 0 failed
- e2e_endpoints_FINAL.log — 6 passed, 0 failed
- baseline_v083_full.log  — pristine v0.8.3 baseline discovery floor: 240 OK (1 skip)

Browser totals: 166/166 checks pass. The eight assertions that failed at the
start of this verification round are all PASSING; their root causes (two
application defects, three harness defects) are documented in TEST_REPORT.md.
