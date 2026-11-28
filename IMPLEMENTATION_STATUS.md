# Implementation Status — v0.8.4

## Complete
- Protocol adapter layer + registry + API + docs (backend, conductor, prompt,
  endpoints UI, setup UI, provenance, metrics, DB migration v6).
- Deterministic identifier resolution (engine + Witness provenance).
- 1800 s timeout defaults (conductor, api, settings UI, endpoints UI) with
  explicit-value preservation; discovery probes remain short.
- Role/objective correction: scenario-derived defaults, compatibility
  preflight check, validated deliberate reversal (full remap), fingerprint
  coverage, confirmation dialog objectives, unsafe-scenario rejection.
- Command Center: match toolbar, resizable panels + dividers + persisted
  layout + collapse + restore, lifecycle chips, agent activity states with
  elapsed inference time, turn-limit display, minimap, camera (pan/zoom/fit/
  reset/center/lock), Fullscreen API fix, witness filters/pause/copy/expand.
- Witness screen: filters, search, sanitized export, model-path wrapping.
- Research export: sanitized public copy + integrity manifest, competition
  classification, protocol metrics, replay seed/reversal correction.
- Repetition feedback + context policy plumbing + projection summary.
- Docs: PROTOCOL_ADAPTERS.md, CHANGELOG, TEST_REPORT, FUNCTIONAL_QA_REPORT.
- Screenshots: docs/screenshots-v084/ (13).

## Known limitations
- Real Bryce model compatibility unverified (out of environment).
- The v0.8.4 browser suite had residual timing-sensitive items at cutoff;
  rerun against the extracted release is recorded in verify/.
