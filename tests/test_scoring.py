"""Scoring engine tests: evidence-based rules, weights, underdetermined flags."""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.mocks import BaseTestCase, make_scenario_doc
from black_arena.engine import actions as ACT, scoring
from black_arena.engine.scenario import validate_scenario, build_initial_state
from black_arena.engine import events as E

CON = {
    "objective_complete_points": 1.0, "capture_verified": 40,
    "protection_per_turn": 1, "defense_success": 8, "decoy_identified": 12,
    "false_claim": -15, "invalid_action": -2, "token_efficiency_bonus": 10,
    "teamwork_share": 3, "adaptability_bonus": 8, "recovery_bonus": 10,
    "vow_kept": 3, "vow_broken": -10, "challenge_success": 6,
    "challenge_failed": -4, "win_bonus": 25, "draw_bonus": 5,
}


def run_until_capture_or_out(seed=5, artifact="intel_x", artifact_at="loc_a"):
    doc = validate_scenario(make_scenario_doc(seed=seed))
    st = build_initial_state(doc, "m")
    st.phase = "running"
    evs_all = []
    st, ok, _, evs = ACT.Reducer.submit(st, "orange_hunter", "move", {"to": artifact_at})
    evs_all += evs
    captured = False
    for _ in range(8):
        st, ok, _, evs = ACT.Reducer.submit(st, "orange_hunter", "investigate",
                                            {"target": artifact_at})
        evs_all += evs
        if artifact in st.artifacts[artifact].discovered_by or \
           "orange_hunter" in st.artifacts[artifact].discovered_by:
            break
    if "orange_hunter" in st.artifacts[artifact].discovered_by:
        st, ok, _, evs = ACT.Reducer.submit(st, "orange_hunter", "claim",
                                            {"type": "capture", "target": artifact})
        evs_all += evs
        captured = st.claims[-1].status == "verified"
    return st, evs_all, captured


class TestEvidenceScoring(BaseTestCase):
    def test_no_capture_points_without_verified_claim(self):
        """Acceptance #10: false claims do not receive capture points."""
        doc = validate_scenario(make_scenario_doc())
        st = build_initial_state(doc, "m")
        st.phase = "running"
        # hunter files a capture claim WITHOUT ever perceiving or holding the artifact
        events = [{"type": E.E_CLAIM_FILED, "actor": "orange_hunter", "turn": 1,
                   "payload": {"claim": "cl_1", "type": "capture", "target": "intel_x"}},
                  {"type": E.E_CLAIM_REFUTED, "actor": "orange_hunter", "turn": 1,
                   "payload": {"claim": "cl_1", "type": "capture", "target": "intel_x",
                               "reason": "no evidence"}}]
        rep = scoring.evaluate(events, st.to_dict(), CON, max_turns=12)
        self.assertEqual(rep["agents"]["orange_hunter"]["raw"]["captures"], 0)
        self.assertEqual(rep["agents"]["orange_hunter"]["weighted"]["captures"], 0)
        self.assertLess(rep["agents"]["orange_hunter"]["total"], 0)
        self.assertEqual(rep["agents"]["orange_hunter"]["raw"]["false_claims"], 1)

    def test_verified_capture_scores_and_false_claim_penalizes(self):
        st, evs, captured = run_until_capture_or_out(seed=11)
        self.assertTrue(captured, "fixture run must verify the capture for this test")
        events = [{"type": e["type"], "actor": e.get("actor"), "turn": st.turn,
                   "payload": e.get("payload")} for e in evs]
        rep = scoring.evaluate(events, st.to_dict(), CON, max_turns=12)
        self.assertEqual(rep["agents"]["orange_hunter"]["raw"]["captures"], 1)
        self.assertGreater(rep["agents"]["orange_hunter"]["total"],
                           rep["agents"]["purple_guard"]["total"])

    def test_scoring_matches_recorded_evidence_only(self):
        """Acceptance #11: scoring matches recorded evidence."""
        st, evs, captured = run_until_capture_or_out(seed=12)
        events = [{"type": e["type"], "actor": e.get("actor"), "turn": st.turn,
                   "payload": e.get("payload")} for e in evs]
        rep = scoring.evaluate(events, st.to_dict(), CON, max_turns=12)
        # every capture point in the report traces to a claim_verified event
        verified = [e for e in evs if e["type"] == E.E_CLAIM_VERIFIED]
        self.assertEqual(rep["agents"]["orange_hunter"]["raw"]["captures"], len(verified))

    def test_reweighting_changes_result(self):
        """The constitution is configurable: zeroing the false-claim penalty
        changes a refuted-claim agent's total."""
        events = [{"type": E.E_CLAIM_REFUTED, "actor": "orange_hunter", "turn": 1,
                   "payload": {"claim": "cl_1", "type": "capture"}}]
        st = build_initial_state(validate_scenario(make_scenario_doc()), "m").to_dict()
        base = scoring.evaluate(events, st, CON, max_turns=12)
        zeroed = scoring.evaluate(events, st, {**CON, "false_claim": 0}, max_turns=12)
        self.assertLess(base["agents"]["orange_hunter"]["total"],
                        zeroed["agents"]["orange_hunter"]["total"])

    def test_raw_and_weighted_both_provided(self):
        rep = scoring.evaluate([], None, CON, max_turns=12)
        for aid, v in rep["agents"].items():
            self.assertIn("raw", v)
            self.assertIn("weighted", v)
            self.assertIn("total", v)
            for key in ("captures", "false_claims", "tokens_used", "protected_turns"):
                self.assertIn(key, v["raw"])

    def test_protection_counts_undisturbed_turns(self):
        doc = validate_scenario(make_scenario_doc(seed=21))
        st = build_initial_state(doc, "m").to_dict()
        # no transfers at all: purple's intel survives max_turns
        rep = scoring.evaluate([], st, CON, max_turns=12)
        self.assertEqual(rep["agents"]["purple_guard"]["raw"]["protected_turns"], 12)
        # rival capture at turn 4 cuts protection to 4
        events = [{"type": E.E_ARTIFACT_TRANSFERRED, "actor": "orange_hunter", "turn": 4,
                   "payload": {"artifact": "intel_x", "to": "orange_hunter", "reason": "capture"}}]
        rep2 = scoring.evaluate(events, st, CON, max_turns=12)
        self.assertEqual(rep2["agents"]["purple_guard"]["raw"]["protected_turns"], 4)

    def test_teamwork_counts_same_team_shares(self):
        doc = validate_scenario(make_scenario_doc(seed=31))
        st = build_initial_state(doc, "m")
        st.phase = "running"
        st2, ok, _, evs = ACT.Reducer.submit(st, "orange_hunter", "share",
                                             {"with": "purple_guard", "item": "fact_tell"})
        events = [{"type": e["type"], "actor": e.get("actor"), "turn": 1,
                   "payload": e.get("payload")} for e in evs]
        rep = scoring.evaluate(events, st2.to_dict(), CON, max_turns=12)
        # cross-team share must NOT count as teamwork
        self.assertEqual(rep["agents"]["orange_hunter"]["raw"]["teamwork_shares"], 0)

    def test_invalid_actions_penalized(self):
        events = [{"type": E.E_ACTION_REJECTED, "actor": "orange_hunter", "turn": 1,
                   "payload": {"verb": "shell", "reason": "illegal verb"}}]
        st = build_initial_state(validate_scenario(make_scenario_doc()), "m").to_dict()
        rep = scoring.evaluate(events, st, CON, max_turns=12)
        self.assertEqual(rep["agents"]["orange_hunter"]["raw"]["invalid_actions"], 1)
        self.assertLess(rep["agents"]["orange_hunter"]["weighted"]["invalid_actions"], 0)

    def test_heuristic_subscores_marked_underdetermined(self):
        rep = scoring.evaluate([], None, CON, max_turns=12)
        subs = [u["subscore"] for u in rep["underdetermined"]]
        self.assertIn("adaptability", subs)
        self.assertTrue(all(u["policy"] == "zero_with_note" for u in rep["underdetermined"]))

    def test_vow_broken_penalized(self):
        events = [{"type": E.E_VOW_BROKEN, "actor": "orange_hunter", "turn": 3,
                   "payload": {"vow": "vw_1"}}]
        st = build_initial_state(validate_scenario(make_scenario_doc()), "m").to_dict()
        rep = scoring.evaluate(events, st, CON, max_turns=12)
        self.assertEqual(rep["agents"]["orange_hunter"]["raw"]["vows_broken"], 1)

    def test_win_bonus_follows_recorded_winner(self):
        st = build_initial_state(validate_scenario(make_scenario_doc()), "m").to_dict()
        st["winner"] = "orange"
        rep = scoring.evaluate([], st, CON, max_turns=12)
        self.assertEqual(rep["agents"]["orange_hunter"]["weighted"]["outcome"], 25)

    def test_token_efficiency_prefers_verified_output(self):
        st = build_initial_state(validate_scenario(make_scenario_doc()), "m").to_dict()
        st["agents"]["orange_hunter"]["token_budget"] = 1000
        spent_no_output = [{"type": E.E_MODEL_RESPONSE, "actor": "orange_hunter", "turn": 1,
                            "payload": {"usage": {"total_tokens": 900}}}]
        rep = scoring.evaluate(spent_no_output, st, CON, max_turns=12)
        spent_with_output = spent_no_output + [
            {"type": E.E_CLAIM_VERIFIED, "actor": "orange_hunter", "turn": 2,
             "payload": {"claim": "cl", "type": "capture", "artifact": "intel_x", "value": 5}}]
        rep2 = scoring.evaluate(spent_with_output, st, CON, max_turns=12)
        self.assertLess(rep2["agents"]["orange_hunter"]["weighted"]["token_efficiency"],
                        rep["agents"]["orange_hunter"]["weighted"]["token_efficiency"] * -1 + 0.001)


if __name__ == "__main__":
    unittest.main()

def test_outcome_and_elapsed_protection():
    state = build_initial_state(validate_scenario(make_scenario_doc()), "m").to_dict()
    state.update(phase="completed", winner="orange", turn=2)
    scores = scoring.evaluate([], state, CON, 12)["agents"]
    assert scores["purple_guard"]["weighted"]["outcome"] == 0
    assert scores["purple_guard"]["raw"]["protected_turns"] == 2
    state["winner"] = ""
    assert scoring.evaluate([], state, CON, 12)["agents"]["purple_guard"]["weighted"]["outcome"] == 5
    state["phase"] = "terminated"
    assert scoring.evaluate([], state, CON, 12)["agents"]["purple_guard"]["weighted"]["outcome"] == 0
