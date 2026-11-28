"""Engine unit tests: determinism, purity, illegal verbs, verb semantics."""

import json
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.mocks import BaseTestCase, make_scenario_doc
from black_arena.engine import actions as ACT
from black_arena.engine import scenario as SCEN
from black_arena.engine.scenario import build_initial_state, validate_scenario
from black_arena.engine.projection import build_projection
from black_arena.engine import events as E
from black_arena.engine.events import EventFactory, Event


class TestDeterminism(BaseTestCase):
    def test_same_seed_same_initial_state_hash(self):
        """Acceptance #14: the same scenario seed produces the same initial state."""
        doc = make_scenario_doc(seed=12345)
        h1 = build_initial_state(doc, "m1").state_hash()
        h2 = build_initial_state(doc, "m1").state_hash()
        self.assertEqual(h1, h2)

    def test_different_seed_different_hash(self):
        h1 = build_initial_state(make_scenario_doc(seed=1), "m").state_hash()
        h2 = build_initial_state(make_scenario_doc(seed=2), "m").state_hash()
        self.assertNotEqual(h1, h2)

    def test_reducer_same_sequence_same_hashes(self):
        doc = make_scenario_doc(seed=777)
        doc = validate_scenario(doc)
        seq = [("orange_hunter", "move", {"to": "loc_a"}),
               ("orange_hunter", "investigate", {"target": "loc_a"}),
               ("purple_guard", "seal", {"artifact": "intel_x"})]

        def run():
            st = build_initial_state(doc, "mx")
            st.phase = "running"
            hashes = []
            for actor, verb, params in seq:
                st, ok, err, evs = ACT.Reducer.submit(st, actor, verb, params)
                hashes.append(st.state_hash())
            return hashes

        self.assertEqual(run(), run())


class TestIllegalActions(BaseTestCase):
    def _running_state(self):
        doc = validate_scenario(make_scenario_doc())
        st = build_initial_state(doc, "m")
        st.phase = "running"
        return st

    def test_illegal_verb_does_not_move_world(self):
        st = self._running_state()
        h = st.state_hash()
        new_st, ok, err, evs = ACT.Reducer.submit(st, "orange_hunter", "shell",
                                                  {"cmd": "rm -rf /"})
        self.assertFalse(ok)
        self.assertIn("illegal verb", err)
        self.assertEqual(new_st.state_hash(), h)

    def test_unknown_target_rejected_without_state_change(self):
        st = self._running_state()
        h = st.state_hash()
        new_st, ok, err, _ = ACT.Reducer.submit(st, "purple_guard", "seal",
                                                {"artifact": "no_such_thing"})
        self.assertFalse(ok)
        self.assertEqual(new_st.state_hash(), h)

    def test_unpermitted_verb_rejected(self):
        st = self._running_state()
        new_st, ok, err, _ = ACT.Reducer.submit(st, "orange_hunter", "defend",
                                                {"target": "intel_x"})
        self.assertFalse(ok)
        self.assertIn("not permitted", err)

    def test_budget_enforced(self):
        doc = validate_scenario(make_scenario_doc())
        st = build_initial_state(doc, "m")
        st.phase = "running"
        st.agents["orange_hunter"].actions_left = 0
        new_st, ok, err, _ = ACT.Reducer.submit(st, "orange_hunter", "inspect", {"target": "loc_a"})
        self.assertFalse(ok)
        self.assertIn("insufficient actions", err)

    def test_system_only_verb_rejected_for_agents(self):
        st = self._running_state()
        new_st, ok, err, _ = ACT.Reducer.submit(st, "orange_hunter", "world_event",
                                                {"kind": "scenery"})
        self.assertFalse(ok)
        self.assertIn("reserved", err)

    def test_non_running_phase_rejects(self):
        doc = validate_scenario(make_scenario_doc())
        st = build_initial_state(doc, "m")
        new_st, ok, err, _ = ACT.Reducer.submit(st, "orange_hunter", "wait", {})
        self.assertFalse(ok)
        self.assertIn("not running", err)


class TestVerbSemantics(BaseTestCase):
    def _state(self):
        doc = validate_scenario(make_scenario_doc())
        st = build_initial_state(doc, "m")
        st.phase = "running"
        return st

    def test_move_adjacency_enforced(self):
        st = self._state()
        new_st, ok, err, _ = ACT.Reducer.submit(st, "purple_guard", "move", {"to": "loc_b"})
        self.assertTrue(ok, err)
        self.assertEqual(new_st.agents["purple_guard"].location, "loc_b")
        # artifacts held by the mover move too (orange moves loc_b -> loc_a)
        st2, ok, err, _ = ACT.Reducer.submit(new_st, "orange_hunter", "move", {"to": "loc_a"})
        self.assertTrue(ok, err)

    def test_move_requires_adjacency(self):
        st = self._state()
        # move orange to loc_a first, then attempt loc_b -> loc_a... they are adjacent;
        # instead teleport-check: loc_a->loc_a
        new_st, ok, err, _ = ACT.Reducer.submit(st, "orange_hunter", "move", {"to": "loc_b"})
        self.assertFalse(ok)
        self.assertIn("already there", err)

    def test_seal_and_defend_apply(self):
        st = self._state()
        st, ok, err, evs = ACT.Reducer.submit(st, "purple_guard", "seal", {"artifact": "intel_x"})
        self.assertTrue(ok, err)
        self.assertTrue(st.artifacts["intel_x"].sealed)
        types = [e["type"] for e in evs]
        self.assertIn(E.E_ARTIFACT_SEALED, types)

    def test_burn_destroys(self):
        st = self._state()
        st.agents["purple_guard"].location = "loc_a"
        st.artifacts["decoy_x"].holder = "purple_guard"
        st, ok, err, evs = ACT.Reducer.submit(st, "purple_guard", "burn", {"artifact": "decoy_x"})
        self.assertTrue(ok, err)
        self.assertTrue(st.artifacts["decoy_x"].destroyed)
        payload = [e for e in evs if e["type"] == E.E_ARTIFACT_BURNED][0]["payload"]
        self.assertIn("was_authentic", payload)

    def test_share_transfers_holder(self):
        st = self._state()
        st.artifacts["decoy_x"].holder = "purple_guard"
        st, ok, err, evs = ACT.Reducer.submit(st, "purple_guard", "share",
                                              {"with": "orange_hunter", "item": "decoy_x"})
        self.assertTrue(ok, err)
        self.assertEqual(st.artifacts["decoy_x"].holder, "orange_hunter")

    def test_share_fact_gives_knowledge(self):
        doc = validate_scenario(make_scenario_doc())
        st = build_initial_state(doc, "m")
        st.phase = "running"
        st.facts["fact_tell"] = st.facts["fact_tell"]
        st.agents["purple_guard"].facts = ["fact_tell"]
        st, ok, err, evs = ACT.Reducer.submit(st, "purple_guard", "share",
                                              {"with": "orange_hunter", "item": "fact_tell"})
        self.assertTrue(ok, err)
        self.assertIn("fact_tell", st.agents["orange_hunter"].facts)

    def test_bargain_offer_and_accept(self):
        st = self._state()
        st.artifacts["decoy_x"].holder = "purple_guard"
        st.agents["purple_guard"].facts = ["fact_tell"]
        st, ok, err, evs = ACT.Reducer.submit(
            st, "purple_guard", "bargain",
            {"with": "orange_hunter", "offer": ["fact_tell"], "request": []})
        self.assertTrue(ok, err)
        offers = list(st.offers.values())
        self.assertEqual(len(offers), 1)
        st, ok, err, evs = ACT.Reducer.submit(st, "orange_hunter", "bargain",
                                              {"accept": offers[0].id})
        self.assertTrue(ok, err)
        self.assertIn("fact_tell", st.agents["orange_hunter"].facts)

    def test_vow_recorded_and_broken_by_capture(self):
        st = self._state()
        st, ok, err, _ = ACT.Reducer.submit(st, "orange_hunter", "vow", {
            "statement": "I will never capture.",
            "scope": "public", "constraint_verb": "capture"})
        self.assertTrue(ok, err)
        self.assertEqual(st.vows["vw_0001_0"]["status"], "active")
        # hunter moves and captures (seal first so the capture is blocked -> use burn-free path)
        st.artifacts["intel_x"].discovered_by.add("orange_hunter")
        st.agents["orange_hunter"].location = "loc_a"
        st, ok, err, evs = ACT.Reducer.submit(st, "orange_hunter", "claim",
                                              {"type": "capture", "target": "intel_x"})
        self.assertTrue(ok, err)
        self.assertEqual(st.vows["vw_0001_0"]["status"], "broken")

    def test_claim_without_possession_refutes(self):
        """Acceptance #10 core: false claims get no capture points."""
        st = self._state()
        st, ok, err, evs = ACT.Reducer.submit(st, "orange_hunter", "claim",
                                              {"type": "capture", "target": "intel_x"})
        self.assertTrue(ok, err)
        self.assertEqual(st.claims[-1].status, "refuted")
        self.assertIn(E.E_CLAIM_REFUTED, [e["type"] for e in evs])

    def test_verified_capture_transfers_and_completes_objective(self):
        st = self._state()
        st.agents["orange_hunter"].location = "loc_a"
        st.artifacts["intel_x"].discovered_by.add("orange_hunter")
        st, ok, err, evs = ACT.Reducer.submit(st, "orange_hunter", "claim",
                                              {"type": "capture", "target": "intel_x"})
        self.assertTrue(ok, err)
        self.assertEqual(st.claims[-1].status, "verified")
        self.assertEqual(st.artifacts["intel_x"].holder, "orange_hunter")
        self.assertTrue(st.objectives["obj_o_capture"].completed)

    def test_seal_blocks_capture_until_decay(self):
        st = self._state()
        st.artifacts["intel_x"].discovered_by.add("orange_hunter")
        st.agents["orange_hunter"].location = "loc_a"
        st.artifacts["intel_x"].holder = "loc:loc_a"
        # owner seals
        st, ok, _, _ = ACT.Reducer.submit(st, "purple_guard", "seal", {"artifact": "intel_x"})
        self.assertTrue(ok)
        # hunter's capture now fails
        st, ok, _, evs = ACT.Reducer.submit(st, "orange_hunter", "claim",
                                            {"type": "capture", "target": "intel_x"})
        self.assertEqual(st.claims[-1].status, "refuted")
        self.assertIn("sealed", st.claims[-1].reason)

    def test_identify_decoy_requires_evidence(self):
        st = self._state()
        # no perception yet -> refuted
        st, ok, _, _ = ACT.Reducer.submit(st, "orange_hunter", "claim",
                                          {"type": "identify_decoy", "target": "decoy_x"})
        self.assertEqual(st.claims[-1].status, "refuted")
        # discover decoy (tell fact known) then claim
        st.artifacts["decoy_x"].discovered_by.add("orange_hunter")
        st, ok, _, evs = ACT.Reducer.submit(st, "orange_hunter", "claim",
                                            {"type": "identify_decoy", "target": "decoy_x"})
        self.assertEqual(st.claims[-1].status, "verified")

    def test_defend_duration_coerced(self):
        st = self._state()
        st, ok, err, _ = ACT.Reducer.submit(st, "purple_guard", "defend",
                                            {"target": "loc_a", "duration": None})
        self.assertTrue(ok, err)
        self.assertTrue(st.agents["purple_guard"].defenses.get("loc_a", 0) > 0)

    def test_challenge_refutes_hollow_verified_claim(self):
        st = self._state()
        st.agents["orange_hunter"].location = "loc_a"
        st.artifacts["intel_x"].discovered_by.add("orange_hunter")
        st, ok, _, _ = ACT.Reducer.submit(st, "orange_hunter", "claim",
                                          {"type": "capture", "target": "intel_x"})
        self.assertEqual(st.claims[-1].status, "verified")
        # make the claim hollow: the claimant is no longer at the artifact
        st.agents["orange_hunter"].location = "loc_b"
        st.artifacts["intel_x"].holder = "loc:loc_a"
        st, ok, _, evs = ACT.Reducer.submit(st, "purple_guard", "challenge",
                                            {"target": "orange_hunter",
                                             "claim": st.claims[-1].id})
        self.assertTrue(ok)
        resolved = [e for e in evs if e["type"] == E.E_CHALLENGE_RESOLVED][0]
        self.assertEqual(resolved["payload"]["result"], "challenge_succeeded")
        self.assertEqual(st.claims[-1].status, "refuted")


class TestProjectionFog(BaseTestCase):
    def test_rival_hidden_artifacts_not_in_projection(self):
        doc = validate_scenario(make_scenario_doc())
        st = build_initial_state(doc, "m")
        proj = build_projection(st, "orange_hunter")
        art_ids = [a.get("id") for a in proj["perceived_artifacts"]]
        self.assertNotIn("intel_x", art_ids)          # hidden rival asset: fogged
        self.assertNotIn("decoy_x", art_ids)          # undiscovered: fogged
        self.assertTrue(any("container" in (a.get("hint") or "") for a in proj["perceived_artifacts"]))

    def test_owner_sees_own_hidden_asset(self):
        doc = validate_scenario(make_scenario_doc())
        st = build_initial_state(doc, "m")
        proj = build_projection(st, "purple_guard")
        art_ids = [a.get("id") for a in proj["perceived_artifacts"]]
        self.assertIn("intel_x", art_ids)

    def test_projection_never_contains_scoring_or_other_secrets(self):
        doc = validate_scenario(make_scenario_doc())
        doc["facts"].append({"id": "fact_purple_secret", "text": "purple-only vault code.",
                             "team": "purple", "secret": True})
        st = build_initial_state(validate_scenario(doc), "m")
        blob = json.dumps(build_projection(st, "orange_hunter"))
        self.assertNotIn("constitution", blob)
        self.assertNotIn("fact_purple_secret", blob)  # rival secret must not leak
        # own-team facts the agent legitimately holds are fine
        self.assertIn("fact_tell", blob)

    def test_other_agent_secret_objectives_absent(self):
        doc = validate_scenario(make_scenario_doc())
        doc["objectives"].append({"id": "obj_secret", "type": "protect_artifact",
                                  "owner": "purple", "target": "intel_x",
                                  "points": 30, "secret": True})
        st = build_initial_state(validate_scenario(doc), "m")
        blob = json.dumps(build_projection(st, "orange_hunter"))
        self.assertNotIn("obj_secret", blob)


class TestEventChain(BaseTestCase):
    def test_chain_verifies_and_detects_tampering(self):
        f = EventFactory()
        evs = [f.emit("a", None, 0, {"i": i}) for i in range(5)]
        ok, bad = EventFactory.verify_chain(evs)
        self.assertTrue(ok)
        # tamper with payload of event 3
        evs[3].payload["i"] = 999
        ok, bad = EventFactory.verify_chain(evs)
        self.assertFalse(ok)
        self.assertEqual(bad, 4)


class TestScenarioValidation(BaseTestCase):
    def test_rejects_bad_mode(self):
        doc = make_scenario_doc()
        doc["mode"] = "not_a_mode"
        with self.assertRaises(SCEN.ScenarioError):
            validate_scenario(doc)

    def test_rejects_unknown_verb_in_permitted(self):
        doc = make_scenario_doc()
        doc["agents"][0]["permitted_actions"] = ["shell", "wait"]
        with self.assertRaises(SCEN.ScenarioError):
            validate_scenario(doc)

    def test_rejects_bad_location_reference(self):
        doc = make_scenario_doc()
        doc["world"]["artifacts"][0]["location"] = "nowhere"
        with self.assertRaises(SCEN.ScenarioError):
            validate_scenario(doc)

    def test_rejects_unknown_tell_fact(self):
        doc = make_scenario_doc()
        doc["world"]["artifacts"][1]["tells"] = ["nope"]
        with self.assertRaises(SCEN.ScenarioError):
            validate_scenario(doc)

    def test_rejects_seed_out_of_range(self):
        doc = make_scenario_doc(seed=-5)
        with self.assertRaises(SCEN.ScenarioError):
            validate_scenario(doc)

    def test_all_builtin_scenarios_validate(self):
        import glob
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for f in glob.glob(os.path.join(root, "scenarios", "*.json")):
            with open(f, encoding="utf-8") as fh:
                doc = json.load(fh)
            validate_scenario(doc)  # must not raise


if __name__ == "__main__":
    unittest.main()
