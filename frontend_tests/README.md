# Frontend functional tests (v0.8.2)

Browser-driven end-to-end regression tests. These are SEPARATE from production
runtime dependencies: they require only `agent-browser` (a dev CLI) and the
application itself. Run against a running instance:

    python3 -m http.server  # not needed — use start.sh
    ./start.sh &            # or any instance on :8787
    bash frontend_tests/run_all.sh http://127.0.0.1:8787

 Suites:
- e2e_endpoints.sh      Add Endpoint regression (the v0.8.1 blocking defect) +
                        save/test/discover/edit/persist/delete lifecycle.
- e2e_setup_workflow.sh First-competition Setup: preflight gate + start button
                        enablement + navigation to Spectator.
- e2e_screens.sh        Every screen renders without JS errors and its primary
                        controls are present and clickable.

Each suite exits non-zero on failure and prints PASS/FAIL per assertion.
