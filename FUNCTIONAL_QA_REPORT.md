# Functional QA Report — v0.8.4

## Verified in browser (labeled fixtures, no real models)
1. Endpoint registration/edit/save/discovery + per-endpoint protocol — PASS
2. First-Competition Setup flow + persistence — PASS
3. Role/objective compatibility: scenario-derived defaults (Guardian purple,
   Hunter orange on hvgrd_glass_key) — PASS; contradiction rejected in
   preflight — PASS; deliberate reversal validated + fingerprinted — PASS
4. Configuration persistence across navigation — PASS
5. Live-vs-fixture enforcement — PASS (v0.8.3 suites unchanged)
6. Native / ALS text-helper / OpenAI tool-call parsing end-to-end with
   scripted fixtures — PASS; identifier resolution provenance
   (Courtyard→courtyard, Gatehouse→gatehouse, Room A→room_a) — PASS
7. Malformed + conflicting responses rejected forensically — PASS
8. 1800 s defaults visible + explicit timeouts preserved — PASS
9. Toolbar no-overlap at 1280/1440/1920 widths — PASS
10. Panel resize + persisted layout + restore — PASS
11. Arena pan/zoom/fit/reset/fullscreen (live render, clean exit) — PASS
12. Witness filters/sanitized export/manifest — PASS
13. Lifecycle chips + team-panel states + selector sync on terminal events — PASS
14. Replay integrity on an ALS-protocol fixture match (seed 42) — PASS
15. Version footer = running API version (v0.8.4) — PASS
16. No `[object HTMLSpanElement]` in the confirmation modal — PASS

## Final round (extracted package)
All 166 browser checks pass against the final extracted ZIP (69 + 34 + 44 +
4 + 9 + 6) and the full backend discovery (296 tests OK / 1 skip). The
confirmation-modal [object ...] defect and the unreachable in-fullscreen exit
control were found and fixed in this round; fullscreen engagement is proven
with exact assertions during an ACTIVE competition.

## Not verified here
- Real Bryce ALS models (lab-only); 30-minute real-inference waits
  (controlled fixtures used); laboratory machines untouched.
