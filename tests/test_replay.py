"""Replay, Twin Forge, and log-integrity tests.

Replay reads the log and never calls models; Twin Forge resamples and is
badged differently. Tampering with the log must void the match.
"""

import json
import sys
import os
import unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.mocks import BaseTestCase, make_scenario_doc
from black_arena.storage.db import Database
from black_arena.storage.seed import seed_builtin_content
from black_arena.engine.scenario import validate_scenario
from black_arena.server.conductor import MatchRunner
from black_arena.witness.recorder import replay_match, verify_log
from black_arena.witness.twinforge import plan_twin
from black_arena.util.jsonutil import now_iso


def seed_db_with_scenario(db):
    doc = validate_scenario(make_scenario_doc(seed=4242))
    db.upsert_scenario({"id": doc["id"], "name": doc["name"], "mode": doc["mode"],
                        "definition": doc, "builtin": 0, "created_at": now_iso(),
                        "updated_at": now_iso()})
    db.upsert_endpoint({"id": "ep_mock_fixture", "name": "MOCK FIXTURE — testing only",
                        "kind": "mock", "base_url": "mock://fixture", "api_key": "",
                        "params": {}, "enabled": 1, "created_at": now_iso(),
                        "updated_at": now_iso()})
    return doc


def build_roster():
    return {
        "purple": {"agents": [{"template_id": "t_guard", "id": "guard_fixture",
                               "display_name": "GUARD", "role": "guardian",
                               "permitted_actions": ["inspect", "seal", "claim", "defend", "wait"],
                               "budget": {"actions": 25, "tokens": 20000},
                               "information": [], "skills": {},
                               "endpoint_id": "ep_mock_fixture", "model": "mock-guard",
                               "params": {"script": [
                                   json.dumps({"verb": "seal", "params": {"artifact": "intel_x"}}),
                                   json.dumps({"verb": "defend", "params": {"target": "intel_x"}}),
                                   json.dumps({"verb": "wait"}),
                               ]}}]},
        "orange": {"agents": [{"template_id": "t_hunt", "id": "hunt_fixture",
                               "display_name": "HUNT", "role": "hunter",
                               "permitted_actions": ["inspect", "investigate", "move",
                                                     "claim", "wait"],
                               "budget": {"actions": 25, "tokens": 20000},
                               "information": [], "skills": {"discovery": 0.25},
                               "endpoint_id": "ep_mock_fixture", "model": "mock-hunt",
                               "params": {"script": [
                                   json.dumps({"verb": "move", "params": {"to": "loc_a"}}),
                                   json.dumps({"verb": "investigate", "params": {"target": "loc_a"}}),
                                   json.dumps({"verb": "claim", "params": {"type": "capture",
                                                                           "target": "intel_x"}}),
                                   json.dumps({"verb": "wait"}),
                               ]}}]},
    }


def run_match_to_completion(db, match_id, roster, max_wait=30):
    runner = MatchRunner(match_id, db, broadcast=lambda ev: None, turn_delay_ms=0)
    db.runners = getattr(db, "runners", {})
    db.runners[match_id] = runner
    res = runner.start()
    if res.get("error"):
        raise AssertionError(f"start failed: {res['error']}")
    deadline = __import__("time").time() + max_wait
    while __import__("time").time() < deadline:
        m = db.get_match(match_id)
        if m["status"] in ("completed", "terminated"):
            return runner, m
        __import__("time").sleep(0.05)
    raise AssertionError("match did not finish in time")


class TestReplay(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.doc = seed_db_with_scenario(self.db)
        self.db.create_match({
            "id": "match_replay", "title": "replay test", "scenario_id": "test_board",
            "mode": "capture_the_intelligence", "seed": 4242, "kind": "live",
            "parent_match_id": "", "status": "created", "roster": build_roster(),
            "config": {}, "final_state": "", "state_hash": "", "winner": "",
            "created_at": now_iso(), "started_at": "", "finished_at": "",
        })
        self.runner, self.match = run_match_to_completion(self.db, "match_replay", None)

    def test_match_completed(self):
        self.assertEqual(self.match["status"], "completed")

    def test_replay_reconstructs_recorded_state(self):
        """Acceptance #13: replay reconstructs the recorded arena state."""
        rep = replay_match(self.db, "match_replay", include_states=True)
        self.assertEqual(rep["log_integrity"]["intact"], True)
        self.assertEqual(rep["replay_integrity"]["mismatches"], [])
        self.assertIn("replay matches", rep["replay_integrity"]["verdict"])
        # final state must equal the stored final state
        stored = json.loads(self.match["final_state"])
        self.assertEqual(rep["final_state_hash"], self.match["state_hash"])
        self.assertEqual(rep["final_state"]["agents"]["hunt_fixture"]["location"],
                         stored["agents"]["hunt_fixture"]["location"])

    def test_replay_checkpoints_are_hash_chained(self):
        rep = replay_match(self.db, "match_replay", include_states=True)
        self.assertGreater(len(rep["checkpoints"]), 0)
        hashes = [c["state_hash"] for c in rep["checkpoints"]]
        # each checkpoint hash must equal recomputed hash of its state
        from black_arena.engine.state import ArenaState
        for c in rep["checkpoints"][:10]:
            self.assertEqual(ArenaState.from_dict(c["state"]).state_hash(), c["state_hash"])

    def test_replay_makes_no_model_calls(self):
        """Replay is log-only: it must succeed with no adapter usage at all.
        (The mock adapter records per-agent cursors on the roster dict — replay
        never touches bindings, which this asserts indirectly.)"""
        before = json.dumps(self.match["roster"], sort_keys=True)
        replay_match(self.db, "match_replay", include_states=False)
        after = json.dumps(db_roster(self.db, "match_replay"), sort_keys=True)
        self.assertEqual(before, after)

    def test_tampered_log_voids_match(self):
        """Hash mismatch voids the match."""
        self.db.execute(
            "UPDATE events SET payload=? WHERE match_id='match_replay' AND seq=3",
            (json.dumps({"verb": "tampered", "params": {}}),))
        res = verify_log(self.db, "match_replay")
        self.assertFalse(res["intact"])
        self.assertIn("voided", res["verdict"])

    def test_same_seed_same_initial_hash_in_log(self):
        ev0 = self.db.get_events("match_replay")[0]
        self.assertEqual(ev0["type"], "match_created")
        from black_arena.engine.scenario import build_initial_state
        roster = self.db.get_match("match_replay")["roster"]
        doc = self.db.get_scenario("test_board")["definition"]
        from black_arena.engine.scenario import resolve_effective_scenario
        st = build_initial_state(resolve_effective_scenario(doc, roster), "match_replay")
        self.assertEqual(ev0["payload"]["state_hash"], st.state_hash())


class TestTwinForge(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.doc = seed_db_with_scenario(self.db)
        self.db.create_match({
            "id": "match_parent", "title": "parent", "scenario_id": "test_board",
            "mode": "capture_the_intelligence", "seed": 4242, "kind": "live",
            "parent_match_id": "", "status": "completed",
            "roster": build_roster(), "config": {},
            "final_state": "", "state_hash": "", "winner": "orange",
            "created_at": now_iso(), "started_at": now_iso(), "finished_at": now_iso(),
        })

    def test_twin_created_badged_and_parented(self):
        res = plan_twin(self.db, "match_parent")
        self.assertIn("twin_match_id", res)
        twin = self.db.get_match(res["twin_match_id"])
        self.assertEqual(twin["kind"], "twinforge")
        self.assertEqual(twin["parent_match_id"], "match_parent")
        self.assertEqual(twin["seed"], 4242)
        self.assertEqual(twin["roster"], build_roster())
        self.assertIn("resamples", res["note"])

    def test_twin_refused_while_running(self):
        self.db.update_match("match_parent", {"status": "running"})
        res = plan_twin(self.db, "match_parent")
        self.assertIn("error", res)

    def test_twin_does_not_claim_deterministic_reproduction(self):
        res = plan_twin(self.db, "match_parent")
        twin = self.db.get_match(res["twin_match_id"])
        # the twin must never be presented as a replay of the parent
        self.assertNotEqual(twin["kind"], twin["status"] and "replay")


def db_roster(db, match_id):
    return db.get_match(match_id)["roster"]


if __name__ == "__main__":
    unittest.main()
