

## v0.8.2 — Functional QA (status)
All eight functional defects from the browser audit are FIXED and locked by
automated tests (static + browser E2E). Every screen passes interaction
testing; the complete fixture competition workflow succeeds through the UI.
Still honest boundaries: real-model inference UNVERIFIED (no model servers in
the build environment), physical telemetry UNVERIFIED, third-party platforms
NOT VERIFIED. Features that remain genuinely unimplemented (advanced swarm
auto-reassignment heuristics; resizable spectator panels) are labeled in
IMPLEMENTATION_STATUS.md and the UI does not present them as working controls.
