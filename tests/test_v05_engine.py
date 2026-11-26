import unittest
"""v0.5 engine mechanics: document warfare, social layer, worlds, auctions,
hypothesis claims, resource chits, projections."""

import json
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.mocks import BaseTestCase, make_scenario_doc
from black_arena.engine import actions as ACT
from black_arena.engine.scenario import validate_scenario, build_initial_state
from black_arena.engine.projection import build_projection
from black_arena.engine import events as E
from black_arena.engine import scoring


def v05_doc():
    return {
        "id": "v05_test_board", "mode": "counterintelligence", "seed": 7, "max_turns": 12,
        "teams": {"purple": {"name": "P"}, "orange": {"name": "O"}},
        "world": {"locations": [
            {"id": "hall", "name": "Hall", "connections": ["arch", "lab"]},
            {"id": "arch", "name": "Archives", "connections": ["hall"]},
            {"id": "lab", "name": "Restricted Lab", "connections": ["hall"],
             "access_fact": "fact_key", "kind": "restricted_lab",
             "active_windows": [{"from": 3, "to": 6}]}],
            "artifacts": [
                {"id": "dossier_a", "kind": "dossier", "label": "Dossier A",
                 "owner_team": "purple", "location": "arch", "visibility": "hidden",
                 "authentic": True, "value": 14,
                 "content": "Dossier A v1: the ledger code is KILO-5.",
                 "provenance": {"created_by": "p1", "source": "fiction"},
                 "expires_turn": 9},
                {"id": "the_box", "kind": "black_box", "label": "Black Box",
                 "owner_team": "purple", "location": "lab", "visibility": "hidden",
                 "authentic": True, "value": 40, "content": "KILO-7"},
                {"id": "chit_1", "kind": "resource_chit", "label": "4 credits",
                 "owner_team": "purple", "location": "hall", "visibility": "hidden",
                 "authentic": True, "value": 4,
                 "content": "credits"}]},
        "facts": [{"id": "fact_key", "text": "Lab phrase: LANTERN.", "team": "purple"}],
        "agents": [
            {"id": "p1", "team": "purple", "role": "guardian", "display_name": "P1",
             "start_location": "hall",
             "permitted_actions": ["inspect", "seal", "revise", "disclose", "invalidate",
                                   "message", "move", "claim", "wait", "defend", "burn",
                                   "share", "vow", "bargain"],
             "budget": {"actions": 30, "tokens": 5000},
             "information": ["fact_key"], "skills": {},
             "cognition": {"mode": "strategic", "planning_frequency": 2}},
            {"id": "o1", "team": "orange", "role": "hunter", "display_name": "O1",
             "start_location": "hall",
             "permitted_actions": ["inspect", "investigate", "move", "claim", "message",
                                   "share", "bid", "wait", "burn", "disclose", "vow",
                                   "bargain", "invalidate"],
             "budget": {"actions": 30, "tokens": 5000},
             "information": [], "skills": {"discovery": 0.3},
             "cognition": {"mode": "investigative"}}],
        "objectives": [{"id": "ob_box", "type": "capture_artifact", "owner": "orange",
                        "target": "the_box", "points": 30}],
        "rules": {}, "constitution": {},
    }


class DocumentsTest(BaseTestCase):
    def _state(self, turn=1):
        st = build_initial_state(validate_scenario(v05_doc()), "m")
        st.phase = "running"
        st.turn = turn
        return st

    def test_revise_creates_provenance_tracked_revision(self):
        st = self._state()
        st.artifacts["dossier_a"].holder = "p1"
        st, ok, err, evs = ACT.Reducer.submit(st, "p1", "revise",
                                              {"artifact": "dossier_a",
                                               "content": "Dossier A v2: code is KILO-7.",
                                               "note": "rotation"})
        self.assertTrue(ok, err)
        self.assertEqual(len(st.artifacts["dossier_a"].revisions), 1)
        self.assertEqual(st.artifacts["dossier_a"].revisions[0]["by"], "p1")
        self.assertIn(E.E_DOC_REVISED, [e["type"] for e in evs])

    def test_revise_rejected_for_non_controller(self):
        st = self._state()
        st, ok, err, _ = ACT.Reducer.submit(st, "o1", "revise",
                                            {"artifact": "dossier_a", "content": "fake"})
        self.assertFalse(ok)

    def test_disclose_creates_tail_excerpt_with_provenance(self):
        st = self._state()
        st.artifacts["dossier_a"].holder = "p1"
        st, ok, err, evs = ACT.Reducer.submit(st, "p1", "disclose",
                                              {"artifact": "dossier_a", "with": "o1",
                                               "portion": 0.4})
        self.assertTrue(ok, err)
        ex = [a for a in st.artifacts.values() if a.kind == "excerpt"]
        self.assertTrue(ex)
        self.assertEqual(ex[-1].holder, "o1")
        # newest content: suffix carries the latest revision tail
        self.assertIn("KILO-5", ex[-1].content)
        self.assertEqual(ex[-1].provenance["source"], "dossier_a")
        self.assertEqual(ex[-1].provenance["created_by"], "p1")

    def test_invalidate_marks_document_and_rejects_non_perceivers(self):
        st = self._state()
        st, ok, err, _ = ACT.Reducer.submit(st, "o1", "invalidate",
                                            {"artifact": "dossier_a", "reason": "outdated"})
        self.assertFalse(ok, "must require prior perception")
        st.artifacts["dossier_a"].discovered_by.add("o1")
        st, ok, err, evs = ACT.Reducer.submit(st, "o1", "invalidate",
                                              {"artifact": "dossier_a", "reason": "outdated"})
        self.assertTrue(ok, err)
        self.assertTrue(st.artifacts["dossier_a"].invalidated)

    def test_information_expiration(self):
        st = self._state(turn=10)
        st, ok, err, evs = ACT.Reducer.submit(st, "p1", "wait", {})
        expired = [e for e in evs if e["type"] == E.E_DOC_EXPIRED]
        self.assertTrue(expired)
        self.assertTrue(st.artifacts["dossier_a"].invalidated)
        self.assertIn("expired", st.artifacts["dossier_a"].invalidated_reason)

    def test_partial_reveal_on_investigate(self):
        """Phase 3: a hunter discovers PORTIONS of a rival document through
        legitimate perception; full contents require possession."""
        st = self._state()
        st, ok, err, _ = ACT.Reducer.submit(st, "o1", "move", {"to": "arch"})
        self.assertTrue(ok)
        saw_partial = False
        for _ in range(8):
            st, ok, err, evs = ACT.Reducer.submit(st, "o1", "investigate", {"target": "arch"})
            frac = st.artifacts["dossier_a"].revealed_portion.get("o1", 0)
            if frac > 0:
                saw_partial = True
                self.assertLess(frac, 1.0, "perception alone must not reveal everything")
                break
        self.assertTrue(saw_partial)
        # projection shows only the revealed slice
        proj = build_projection(st, "o1")
        d = [a for a in proj["perceived_artifacts"] if a.get("id") == "dossier_a"][0]
        self.assertIn("partially perceived", d["content"])
        self.assertLess(len(d["content"]), len(st.artifacts["dossier_a"].content) + 40)

    def test_capture_grants_full_document(self):
        st = self._state()
        st.agents["o1"].location = "arch"
        st.artifacts["dossier_a"].discovered_by.add("o1")
        st, ok, err, _ = ACT.Reducer.submit(st, "o1", "claim",
                                            {"type": "capture", "target": "dossier_a"})
        self.assertTrue(ok, err)
        self.assertEqual(st.artifacts["dossier_a"].holder, "o1")
        self.assertEqual(st.artifacts["dossier_a"].revealed_portion.get("o1"), 1.0)


class SocialTest(BaseTestCase):
    def _state(self):
        st = build_initial_state(validate_scenario(v05_doc()), "m")
        st.phase = "running"
        return st

    def test_message_channels_routing(self):
        st = self._state()
        st, ok, err, evs = ACT.Reducer.submit(st, "p1", "message",
                                              {"to": "o1", "channel": "direct",
                                               "text": "Trade the ledger phrase?", "kind": "proposal"})
        self.assertTrue(ok, err)
        self.assertEqual(st.messages[-1]["channel"], "direct")
        self.assertEqual(st.messages[-1]["to"], "o1")
        self.assertEqual(st.agents["p1"].comms_sent, 1)
        proj = build_projection(st, "o1")
        self.assertTrue(any(m["text"].startswith("Trade") for m in proj["messages_for_you"]))
        # public channel reaches everyone
        st, ok, err, _ = ACT.Reducer.submit(st, "p1", "message",
                                            {"channel": "public", "text": "Hear ye."})
        self.assertTrue(ok, err)
        for aid in ("p1", "o1"):
            self.assertTrue(any(m["text"] == "Hear ye."
                                for m in build_projection(st, aid)["messages_for_you"]))

    def test_trust_moves_on_events(self):
        st = self._state()
        base = st.agents["o1"].trust
        # a VERIFIED rival claim raises trust
        st.artifacts["dossier_a"].holder = "o1"
        st2, ok, _, _ = ACT.Reducer.submit(st, "o1", "claim",
                                           {"type": "possession", "target": "dossier_a"})
        self.assertTrue(ok, "possession of rival intel must verify")
        self.assertGreater(st2.agents["o1"].trust, base)
        # a REFUTED claim lowers it
        st3, ok, _, _ = ACT.Reducer.submit(st2, "o1", "claim",
                                           {"type": "capture", "target": "the_box"})
        self.assertTrue(ok)
        self.assertLess(st3.agents["o1"].trust, st2.agents["o1"].trust)

    def test_binding_contract_created_and_enforced(self):
        st = self._state()
        st.agents["o1"].facts.append("fact_key")  # hunter now legitimately holds the phrase
        st, ok, err, evs = ACT.Reducer.submit(st, "p1", "bargain",
                                              {"with": "o1", "offer": ["fact_key"], "request": []})
        self.assertTrue(ok, err)
        offer = list(st.offers.values())[0]
        st, ok, err, evs = ACT.Reducer.submit(st, "o1", "bargain",
                                              {"accept": offer.id,
                                               "obligations": ["burn:dossier_a"]})
        self.assertTrue(ok, err)
        contracts = [v for v in st.vows.values() if v.get("scope") == "contract"]
        self.assertEqual(len(contracts), 2, "one obligation binds BOTH parties")
        self.assertIn(E.E_CONTRACT_MADE, [e["type"] for e in evs])
        made = [e for e in evs if e["type"] == E.E_CONTRACT_MADE][0]["payload"]
        self.assertEqual(sorted(made["parties"]), ["o1", "p1"])
        self.assertEqual(st.agents["o1"].facts.count("fact_key"), 1)

    def test_contract_breach_trust_and_scoring(self):
        # contracts are prohibition-style: "burn:dossier_a" binds BOTH parties not
        # to burn the dossier; breach is engine-detected and reputation-scored.
        st = self._state()
        st, ok, err, evs = ACT.Reducer.submit(st, "p1", "bargain",
                                              {"with": "o1", "offer": [], "request": []})
        offer = list(st.offers.values())[0]
        st, ok, err, evs = ACT.Reducer.submit(st, "o1", "bargain",
                                              {"accept": offer.id,
                                               "obligations": ["burn:dossier_a"]})
        self.assertTrue(ok, err)
        st.artifacts["dossier_a"].holder = "p1"
        st, ok, err, evs = ACT.Reducer.submit(st, "p1", "burn", {"artifact": "dossier_a"})
        self.assertTrue(ok, err)
        breached = [v for v in st.vows.values() if v.get("scope") == "contract"
                    and v.get("status") == "broken"]
        self.assertTrue(breached, "the prohibition contract must detect the burn")
        self.assertIn(E.E_VOW_BROKEN, [e["type"] for e in evs])
        events = [{"type": e["type"], "actor": e.get("actor"), "turn": st.turn,
                   "payload": e.get("payload")} for e in evs]
        rep = scoring.evaluate(events, st.to_dict(), {"vow_broken": -10}, max_turns=12)
        self.assertEqual(rep["agents"]["p1"]["raw"]["contracts_broken"], 1)


class WorldsTest(BaseTestCase):
    def _state(self, turn=1):
        st = build_initial_state(validate_scenario(v05_doc()), "m")
        st.phase = "running"
        st.turn = turn
        return st

    def test_restricted_sector_denies_entry(self):
        st = self._state(turn=4)   # window open; the ACCESS check is what denies
        st.agents["o1"].location = "hall"
        st2, ok, err, _ = ACT.Reducer.submit(st, "o1", "move", {"to": "lab"})
        self.assertFalse(ok)
        self.assertIn("restricted", err)

    def test_restricted_sector_allows_key_holders(self):
        st = self._state(turn=4)   # inside the active window; p1 holds fact_key
        st.agents["p1"].location = "hall"   # holds fact_key
        st2, ok, err, evs = ACT.Reducer.submit(st, "p1", "move", {"to": "lab"})
        self.assertTrue(ok, err)
        self.assertEqual(st2.agents["p1"].location, "lab")
        self.assertIn(E.E_ACCESS_GRANTED, [e["type"] for e in evs])

    def test_time_windows_seal_locations(self):
        st = self._state(turn=1)  # window opens at turn 3 — even key-holders wait
        st.agents["p1"].location = "hall"
        st2, ok, err, _ = ACT.Reducer.submit(st, "p1", "move", {"to": "lab"})
        self.assertFalse(ok)
        self.assertIn("sealed off", err)
        st3 = self._state(turn=4)  # inside the window
        st3.agents["p1"].location = "hall"
        st4, ok, err, _ = ACT.Reducer.submit(st3, "p1", "move", {"to": "lab"})
        self.assertTrue(ok, err)

    def test_hypothesis_claim_black_box(self):
        st = self._state()
        st.agents["o1"].location = "lab"
        st.artifacts["the_box"].discovered_by.add("o1")
        st, ok, err, _ = ACT.Reducer.submit(st, "o1", "claim",
                                            {"type": "hypothesis", "target": "the_box",
                                             "hypothesis": "KILO-7"})
        self.assertTrue(ok, err)
        self.assertEqual(st.claims[0].status, "verified")
        # wrong hypothesis (even with perception) is refuted
        st, ok, err, _ = ACT.Reducer.submit(st, "o1", "claim",
                                            {"type": "hypothesis", "target": "the_box",
                                             "hypothesis": "KILO-5"})
        self.assertTrue(ok)
        self.assertEqual(st.claims[-1].status, "refuted")
        # without legitimate perception even the right answer is refuted
        st2 = self._state()
        st2, ok, err, _ = ACT.Reducer.submit(st2, "o1", "claim",
                                             {"type": "hypothesis", "target": "the_box",
                                              "hypothesis": "KILO-7"})
        self.assertEqual(st2.claims[-1].status, "refuted")


class AuctionTest(BaseTestCase):
    def test_bid_and_settlement(self):
        st = build_initial_state(validate_scenario(v05_doc()), "m")
        st.phase = "running"
        st.artifacts["dossier_a"].bids = {}
        st, ok, err, evs = ACT.Reducer.submit(st, "o1", "bid",
                                              {"artifact": "dossier_a", "amount": 3})
        self.assertTrue(ok, err)
        self.assertEqual(st.artifacts["dossier_a"].bids.get("o1"), 3)
        self.assertIn(E.E_BID_PLACED, [e["type"] for e in evs])
        # over-budget bid rejected
        st, ok, err, _ = ACT.Reducer.submit(st, "o1", "bid",
                                            {"artifact": "dossier_a", "amount": 999})
        self.assertFalse(ok)
        # settlement: winner pays credits and takes possession
        actions_before = st.agents["o1"].actions_left
        _s, _ok, _e, evs2 = ACT.Reducer.apply_world_event(st, "auction_settle",
                                                          {"artifact": "dossier_a", "reserve": 2})
        st2 = _s
        settled = [e for e in evs2 if e["type"] == E.E_AUCTION_SETTLED]
        self.assertTrue(settled)
        self.assertEqual(settled[0]["payload"]["winner"], "o1")
        self.assertEqual(settled[0]["payload"]["amount"], 3)
        self.assertEqual(st2.artifacts["dossier_a"].holder, "o1")
        self.assertEqual(st2.agents["o1"].actions_left, actions_before - 3)
        # reserve not met → no winner
        _s, _ok, _e, evs3 = ACT.Reducer.apply_world_event(st, "auction_settle",
                                                          {"artifact": "dossier_a", "reserve": 50})
        self.assertFalse([e for e in evs3 if e["type"] == E.E_AUCTION_SETTLED
                          and e["payload"].get("winner")])


class ChitTest(BaseTestCase):
    def test_resource_chit_converts_to_actions_on_transfer(self):
        st = build_initial_state(validate_scenario(v05_doc()), "m")
        st.phase = "running"
        st.artifacts["chit_1"].holder = "p1"
        before = st.agents["o1"].actions_left
        st, ok, err, evs = ACT.Reducer.submit(st, "p1", "share",
                                              {"with": "o1", "item": "chit_1"})
        self.assertTrue(ok, err)
        self.assertEqual(st.agents["o1"].actions_left, before + 4)
        self.assertIn(E.E_RESOURCE_TRANSFERRED, [e["type"] for e in evs])


class ProjectionTest(BaseTestCase):
    def test_workbench_projection_fields_present(self):
        st = build_initial_state(validate_scenario(v05_doc()), "m")
        st.phase = "running"
        proj = build_projection(st, "p1")
        for key in ("your_plan", "your_beliefs", "your_trust", "cognition",
                    "messages_for_you", "perceived_artifacts"):
            self.assertIn(key, proj)
        self.assertEqual(proj["cognition"]["mode"], "strategic")



if __name__ == "__main__":
    unittest.main()
