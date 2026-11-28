"""Phase 2 cognition + Phase 7 federation two-lab harness + Phase 8/10/14
experiments, proposals, campaigns — all against clearly labeled mock fixtures."""

import json
import os
import sys
import threading
import time
import unittest
import urllib.request
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_reliability import AppHarness


class TestCognition(AppHarness):
    """Phase 2: cognition modes, plans/beliefs as game artifacts, workbench."""

    def _match_with_cognition(self, base):
        _, res = self.api(base, "POST", "/api/endpoints",
                          {"name": "LOCAL MOCK FIXTURE (testing only)",
                           "kind": "openai_compat", "base_url": self.world.openai_url})
        epid = res["endpoint"]["id"]
        scripts = {
            "mp": [json.dumps({"verb": "inspect", "params": {"target": "room_a"},
                               "plan": {"text": "Hold the room, seal the asset.",
                                        "steps": ["inspect", "seal"]},
                               "beliefs": [{"text": "the rival starts in room_b",
                                            "confidence": 0.8,
                                            "based_on": ["roster"]}],
                               "priorities": "defense first, information second",
                               "note": "step 1 done"})],
            "mo": ['{"verb": "wait", "params": {}}'],
        }
        self.world.script("mp", scripts["mp"])
        self.world.script("mo", scripts["mo"])
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "strategic1",
                                   "endpoint_id": epid, "model": "mp", "params": {},
                                   "cognition": {"mode": "strategic", "planning_frequency": 2}}]},
            "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "reactive1",
                                   "endpoint_id": epid, "model": "mo", "params": {}}]},
        }
        # v1.0.0 contract: pass the SAME payload to preflight and creation —
        # the classified-live configuration carries the mandatory stamp
        payload = {"scenario_id": "sandbox_blank", "title": "cognition",
                   "roster": roster, "seed": 99}
        _, pf = self.api(base, "POST", "/api/preflight", payload)
        assert pf["ready"], f"preflight failed: {pf['checks']}"
        _, res = self.api(base, "POST", "/api/matches",
                          {**payload, "preflight_fingerprint": pf["fingerprint"]})
        return res["match"]["id"]

    def test_plan_and_beliefs_become_game_artifacts(self):
        mid = self._match_with_cognition(self.base)
        self.api(self.base, "POST", f"/api/matches/{mid}/start")
        self.wait_status(self.base, mid, ("completed", "terminated"), timeout=60)
        _, res = self.api(self.base, "GET", f"/api/matches/{mid}/workbench/strategic1")
        wb = res if "agent" in res else res.get("workbench", res)
        self.assertEqual(wb["agent"]["cognition"]["mode"], "strategic")
        self.assertTrue(wb["plan"], "the model-provided plan must be stored as an artifact")
        self.assertEqual(wb["plan"]["text"], "Hold the room, seal the asset.")
        self.assertEqual(len(wb["plan"]["steps"]), 2)
        self.assertTrue(wb["beliefs"])
        self.assertEqual(wb["beliefs"][0]["confidence"], 0.8)
        self.assertIn("agent-generated", wb["belief_disclaimer"])
        self.assertIn("defense first", wb["priorities"])
        self.assertTrue(any(n.get("text") == "step 1 done" for n in wb["scratchsheet_notes"]))
        # the plan update is observable in the witness log
        _, evs = self.api(self.base, "GET", f"/api/matches/{mid}/events")
        self.assertTrue([e for e in evs["events"] if e["type"] == "plan_updated"])
        self.assertTrue([e for e in evs["events"] if e["type"] == "belief_updated"])

    def test_reactive_agent_has_no_plan(self):
        mid = self._match_with_cognition(self.base)
        self.api(self.base, "POST", f"/api/matches/{mid}/start")
        self.wait_status(self.base, mid, ("completed", "terminated"), timeout=60)
        _, res = self.api(self.base, "GET", f"/api/matches/{mid}/workbench/reactive1")
        wb = res if "agent" in res else res.get("workbench", res)
        self.assertIsNone(wb["plan"])
        self.assertEqual(wb["agent"]["cognition"].get("mode") or "reactive", "reactive")


class TestFederation(AppHarness):
    """Phase 7: two INDEPENDENT laboratory instances (separate databases,
    identities, configurations) participate in one shared competition.
    No access to Tim's real laboratory is required or attempted."""

    def setUp(self):
        super().setUp()
        # Lab A: this harness instance (host). Lab B: a second, fully separate instance.
        self.tmp_b = __import__("tempfile").mkdtemp(prefix="ba_lab_b_")
        self.ctx_b, self.httpd_b, self.base_b = self.start_app(
            os.path.join(self.tmp_b, "lab_b.db"))
        self.api(self.base, "POST", "/api/fed/enable", {"enabled": True})
        self.api(self.base_b, "POST", "/api/fed/enable", {"enabled": True})
        _, status_a = self.api(self.base, "GET", "/api/fed/status")
        self.lab_a_id = status_a["lab_id"]          # envelopes carry this id
        self.lab_b_id = "lab_guest_b"
        # pair them with a shared secret; each side registers the other
        secret = "pairing-secret-alpha-1"
        self.secret = secret
        self.api(self.base, "POST", "/api/fed/pairings",
                 {"remote_lab_id": self.lab_b_id, "shared_secret": secret,
                  "remote_url": self.base_b, "direction": "both"})
        self.api(self.base_b, "POST", "/api/fed/pairings",
                 {"remote_lab_id": self.lab_a_id, "shared_secret": secret,
                  "remote_url": self.base, "direction": "both"})

    def tearDown(self):
        self.httpd_b.shutdown()
        self.httpd_b.server_close()
        self.ctx_b.db.close()
        super().tearDown()

    def _pairing_id(self, base):
        _, res = self.api(base, "GET", "/api/fed/pairings")
        return res["pairings"][0]["id"]

    def test_shared_competition_reaches_both_labs(self):
        """Host runs a real fixture match; the guest lab receives the signed
        event stream and can verify integrity of the SAME match locally."""
        # host: share the scenario, then run the match with mock endpoints
        _, scen = self.api(self.base, "GET", "/api/scenarios/sandbox_blank")
        _, offer = self.api(self.base_b, "POST", "/api/fed/offer",
                            {"scenario": scen["scenario"]["definition"]})
        shared_sid = offer["scenario_id"]
        _, res = self.api(self.base_b, "GET", f"/api/scenarios/{shared_sid}")
        self.assertEqual(res["scenario"]["definition"]["seed"], 1)

        mid = self.make_match(self.base, {"mp": ['{"verb": "wait", "params": {}}'],
                                          "mo": ['{"verb": "wait", "params": {}}']},
                              title="federated exhibition")
        pid_a = self._pairing_id(self.base)
        self.api(self.base, "POST", "/api/fed/federate", {"match_id": mid,
                                                          "pairing_id": pid_a})
        self.api(self.base, "POST", f"/api/matches/{mid}/start")
        self.wait_status(self.base, mid, ("completed", "terminated"), timeout=60)
        self.api(self.base, "POST", "/api/fed/flush", {"pairing_id": pid_a})
        time.sleep(0.3)
        # guest mirror sees the match with an intact host chain
        _, mirror = self.api(self.base_b, "GET", f"/api/matches/{mid}")
        self.assertEqual(mirror["match"]["kind"], "remote-mirror")
        self.assertEqual(mirror["match"]["status"], "completed")
        _, verify = self.api(self.base_b, "GET", f"/api/matches/{mid}/verify")
        self.assertTrue(verify["intact"], "guest must be able to verify the host chain")
        _, inbox = self.api(self.base_b, "GET", f"/api/fed/inbox?match_id={mid}")
        rejected = [(r["seq"], r["reason"]) for r in inbox["inbox"] if not r["accepted"]]
        self.assertEqual(rejected, [], f"guest rejected envelopes: {rejected}")
        accepted = [r for r in inbox["inbox"] if r["accepted"]]
        self.assertTrue(accepted)
        self.assertEqual(accepted[0]["remote_lab_id"], self.lab_a_id)

    def test_duplicate_out_of_order_and_bad_signature_rejected(self):
        mid = self.make_match(self.base, {"mp": ['{"verb": "wait", "params": {}}'],
                                          "mo": ['{"verb": "wait", "params": {}}']},
                              title="federation guards")
        pid_a = self._pairing_id(self.base)
        self.api(self.base, "POST", "/api/fed/federate", {"match_id": mid,
                                                          "pairing_id": pid_a})
        self.api(self.base, "POST", f"/api/matches/{mid}/start")
        self.wait_status(self.base, mid, ("completed", "terminated"), timeout=60)
        self.api(self.base, "POST", "/api/fed/flush", {"pairing_id": pid_a})
        _, inbox_before = self.api(self.base_b, "GET", f"/api/fed/inbox?match_id={mid}")
        accepted_rows = [r for r in inbox_before["inbox"] if r["accepted"]]
        self.assertTrue(accepted_rows)
        # duplicate: re-submit an envelope the guest already accepted
        first = accepted_rows[0]["payload"]
        _, dup = self.api(self.base_b, "POST", "/api/fed/ingest",
                          {"envelope": first}, headers={"X-Lab-Secret": self.secret})
        self.assertFalse(dup["accepted"])
        self.assertIn("duplicate", dup["reason"])
        # bad signature: hand-forged envelope with the wrong secret
        from black_arena.federation.envelope import make_envelope
        forged = make_envelope(self.lab_a_id, "match_forged", 1, "model_response",
                               {"forged": True}, "0", "wrong-secret")
        _, res = self.api(self.base_b, "POST", "/api/fed/ingest",
                          {"envelope": forged}, expect_error=False,
                          headers={"X-Lab-Secret": self.secret})
        self.assertFalse(res["accepted"])
        self.assertIn("signature", res["reason"])

    def test_disconnect_reconnect_retry(self):
        """Interruption is legal: with the remote offline, envelopes stay
        pending; when connectivity returns, the same envelopes deliver."""
        # point the host pairing at a dead port
        pid_a = self._pairing_id(self.base)
        _, pair = self.api(self.base, "GET", "/api/fed/pairings")
        dead_url = "http://127.0.0.1:1"
        self.api(self.base, "POST", "/api/fed/pairings",
                 {"remote_lab_id": self.lab_b_id + "_temp",
                  "shared_secret": self.secret, "remote_url": dead_url})
        mid = self.make_match(self.base, {"mp": ['{"verb": "wait", "params": {}}'],
                                          "mo": ['{"verb": "wait", "params": {}}']},
                              title="disconnect test")
        self.api(self.base, "POST", "/api/fed/federate", {"match_id": mid,
                                                          "pairing_id": pid_a})
        # break connectivity by wiping the URL
        _, pairs = self.api(self.base, "GET", "/api/fed/pairings")
        real = [p for p in pairs["pairings"] if p["id"] == pid_a][0]
        # (the API never returns the secret; we re-set it by re-pairing with the same secret)
        self.api(self.base, "POST", "/api/fed/pairings",
                 {"remote_lab_id": self.lab_b_id, "shared_secret": self.secret,
                  "remote_url": "", "direction": "both"})
        self.api(self.base, "POST", f"/api/matches/{mid}/start")
        self.wait_status(self.base, mid, ("completed", "terminated"), timeout=60)
        _, flush = self.api(self.base, "POST", "/api/fed/flush", {"pairing_id": pid_a})
        self.assertGreater(flush["failed"] + flush["sent"], 0)
        # guest may have received nothing (url was wiped); restore it and flush again
        self.api(self.base, "POST", "/api/fed/pairings",
                 {"remote_lab_id": self.lab_b_id, "shared_secret": self.secret,
                  "remote_url": self.base_b, "direction": "both"})
        _, flush2 = self.api(self.base, "POST", "/api/fed/flush", {"pairing_id": pid_a})
        time.sleep(0.3)
        _, mirror = self.api(self.base_b, "GET", f"/api/matches/{mid}")
        self.assertEqual(mirror["match"]["status"], "completed",
                         "after reconnection the queued envelopes must deliver")
        _, verify = self.api(self.base_b, "GET", f"/api/matches/{mid}/verify")
        self.assertTrue(verify["intact"])

    def test_offline_package_roundtrip(self):
        """USB-stick exchange: export a signed package from the host, import it
        into the guest without any live connectivity."""
        mid = self.make_match(self.base, {"mp": ['{"verb": "wait", "params": {}}'],
                                          "mo": ['{"verb": "wait", "params": {}}']},
                              title="offline package")
        self.api(self.base, "POST", f"/api/matches/{mid}/start")
        self.wait_status(self.base, mid, ("completed", "terminated"), timeout=60)
        _, res = self.api(self.base, "GET", f"/api/matches/{mid}/package")
        pkg = res["package"]
        self.assertEqual(pkg["kind"], "black-arena-lab-package")
        self.assertTrue(pkg["log_integrity"]["intact"])
        # tamper → rejected
        tampered = json.loads(json.dumps(pkg))
        tampered["events"][3]["type"] = "tampered"
        _, res2 = self.api(self.base_b, "POST", "/api/fed/import",
                           {"package": tampered}, expect_error=True)
        self.assertIn("voided", res2["error"])
        # intact → imported, duplicate import rejected
        _, res3 = self.api(self.base_b, "POST", "/api/fed/import", {"package": pkg})
        self.assertEqual(res3["imported"], mid)
        _, res4 = self.api(self.base_b, "POST", "/api/fed/import",
                           {"package": pkg}, expect_error=True)
        self.assertIn("duplicate", res4["error"])


class TestExperimentsAndCampaigns(AppHarness):
    """Phase 8 experiments + Phase 10 proposals + Phase 14 campaigns."""

    def _roster(self, epid, model_p="mock-7b-fixture", model_o="mock-1b-fixture"):
        return {"purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "exp_p",
                                       "endpoint_id": epid, "model": model_p}]},
                "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "exp_o",
                                       "endpoint_id": epid, "model": model_o}]}}

    def test_experiment_runs_trials_and_reports(self):
        _, res = self.api(self.base, "POST", "/api/endpoints",
                          {"name": "LOCAL MOCK FIXTURE (testing only)",
                           "kind": "openai_compat", "base_url": self.world.openai_url})
        epid = res["endpoint"]["id"]
        self.world.script("mock-7b-fixture", ['{"verb": "wait", "params": {}}'])
        self.world.script("mock-1b-fixture", ['{"verb": "wait", "params": {}}'])
        definition = {
            "name": "A/B — same scenario, different model per seat",
            "scenario_id": "sandbox_blank", "seed_base": 2000, "trials_per_arm": 2,
            "turn_delay_ms": 0,
            "arms": [{"label": "7b-vs-1b", "roster": self._roster(epid)},
                     {"label": "1b-vs-1b",
                      "roster": self._roster(epid, model_p="mock-1b-fixture")}],
        }
        _, res = self.api(self.base, "POST", "/api/experiments", {"definition": definition})
        eid = res["experiment"]["id"]
        _, run = self.api(self.base, "POST", f"/api/experiments/{eid}/run")
        report = run["report"]
        self.assertEqual(len(report["arms"]), 2)
        for arm in report["arms"]:
            self.assertEqual(arm["trials"], 2)
            self.assertIn("score", arm)
            self.assertIn("stdev", arm["score"])
            self.assertIn("false_claims", arm)
        self.assertTrue(report["limitations"])
        _, md = self.api(self.base, "POST", f"/api/experiments/{eid}/report.md")
        self.assertIn("| arm |", md["markdown"])
        _, csv = self.api(self.base, "POST", f"/api/experiments/{eid}/export.csv")
        self.assertIn("arm,trial,match_id", csv["csv"])
        # experiment matches exist and completed
        _, matches = self.api(self.base, "GET", "/api/matches")
        exp_matches = [m for m in matches["matches"] if m.get("kind") == "experiment"]
        self.assertGreaterEqual(len(exp_matches), 4)

    def test_proposal_generates_validated_next_generation(self):
        """Phase 10: analysis → proposal → human approval → generation g2 with
        a regression hash; invalid patches are refused."""
        # create a parent scenario + a completed match to analyze
        _, scen = self.api(self.base, "GET", "/api/scenarios/sandbox_blank")
        parent = scen["scenario"]["definition"]
        parent = json.loads(json.dumps(parent))
        parent["id"] = "hardening_parent_test"
        parent["name"] = "Hardening parent test"
        _, created = self.api(self.base, "POST", "/api/scenarios", {"definition": parent})
        sid = created["scenario"]["id"]
        mid = self.make_match(self.base, {"mp": ['{"verb": "wait", "params": {}}'],
                                          "mo": ['{"verb": "wait", "params": {}}']},
                              title="hardening sample")
        self.api(self.base, "POST", f"/api/matches/{mid}/start")
        self.wait_status(self.base, mid, ("completed", "terminated"), timeout=60)
        _, analysis = self.api(self.base, "POST", f"/api/scenarios/{sid}/analyze",
                               {"match_id": mid})
        pid = analysis["proposal_id"]
        self.assertTrue(analysis["findings"])
        # approve → g2 exists with ancestry + regression hash
        _, approved = self.api(self.base, "POST", f"/api/proposals/{pid}/approve", {})
        self.assertEqual(approved["generation"], 2)
        g2 = self.api(self.base, "GET", f"/api/scenarios/{approved['scenario_id']}")[1]["scenario"]
        self.assertEqual(g2["definition"]["parent_scenario"], sid)
        self.assertIn("initial_state_hash", g2["definition"]["regression"])
        # the regression hash must reproduce deterministically
        from black_arena.engine.scenario import build_initial_state
        h = build_initial_state(g2["definition"], "regression_check").state_hash()
        self.assertEqual(h, g2["definition"]["regression"]["initial_state_hash"])
        # invalid patch must be refused without side effects
        _, bad = self.api(self.base, "POST", "/api/proposals",
                          {"scenario_id": sid, "source": "human",
                           "proposal": "break the board", "patch": {"mode": "not_a_mode"}})
        status, refused = self.api(self.base, "POST",
                                   f"/api/proposals/{bad['proposal']['id']}/approve", {},
                                   expect_error=True)
        self.assertEqual(status, 400, "invalid patches must be refused with HTTP 400")
        self.assertIn("invalid", refused["error"])

    def test_campaign_rounds_carry_and_checkpoint(self):
        _, res = self.api(self.base, "POST", "/api/endpoints",
                          {"name": "LOCAL MOCK FIXTURE (testing only)",
                           "kind": "openai_compat", "base_url": self.world.openai_url})
        epid = res["endpoint"]["id"]
        self.world.script("mock-7b-fixture", ['{"verb": "wait", "params": {}}'])
        self.world.script("mock-1b-fixture", ['{"verb": "wait", "params": {}}'])
        definition = {
            "name": "Borderlands fixture campaign", "scenario_id": "campaign_borderlands",
            "rounds": 2, "seed_base": 7000, "turn_delay_ms": 0,
            "carry": {"reputation": True, "action_bonus_for_winner": 4,
                      "resource_handicap_for_loser": 2},
            "sides": self._roster(epid),
        }
        _, res = self.api(self.base, "POST", "/api/campaigns", {"definition": definition})
        cid = res["campaign"]["id"]
        _, r1 = self.api(self.base, "POST", f"/api/campaigns/{cid}/run-next")
        self.assertEqual(r1["round"], 1)
        self.assertIn("checkpoint", r1)
        self.assertIn("reputation", r1["checkpoint"])
        _, r2 = self.api(self.base, "POST", f"/api/campaigns/{cid}/run-next")
        self.assertEqual(r2["round"], 2)
        _, done = self.api(self.base, "POST", f"/api/campaigns/{cid}/run-next")
        self.assertTrue(done.get("campaign_complete"))
        _, camp = self.api(self.base, "GET", f"/api/campaigns/{cid}")
        self.assertEqual(camp["campaign"]["status"], "done")
        self.assertEqual(len(camp["campaign"]["rounds"]), 2)
        # both campaign matches ran for real
        _, matches = self.api(self.base, "GET", "/api/matches")
        camp_matches = [m for m in matches["matches"] if m.get("kind") == "campaign"]
        self.assertEqual(len(camp_matches), 2)


if __name__ == "__main__":
    unittest.main()
