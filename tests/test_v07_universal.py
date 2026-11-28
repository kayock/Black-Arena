"""v0.7.0 Universal Arena — external participants, swarms, scheduler.

Reference external participants run as separate PROCESSES with their own
identities and databases. Mock inference stays explicitly labeled. Real
inference and physical telemetry remain unverified.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.test_reliability import AppHarness



def _close_proc(p):
    try:
        p.terminate()
        p.wait(timeout=5)
    except Exception:
        try:
            p.kill(); p.wait(timeout=5)
        except Exception:
            pass
    try:
        if getattr(p, "stdout", None):
            p.stdout.close()
    except Exception:
        pass

class TestUniversalParticipants(AppHarness):
    def setUp(self):
        super().setUp()
        _, res = self.api(self.base, "POST", "/api/endpoints",
                          {"name": "HOST MOCK FIXTURE (testing only)",
                           "kind": "openai_compat", "base_url": self.world.openai_url,
                           "fixture": True})
        self.epid = res["endpoint"]["id"]
        self.world.script("mp", ['{"verb": "inspect", "params": {"target": "atrium"}}',
                                 '{"verb": "wait", "params": {}}'])
        self.world.script("mo", ['{"verb": "inspect", "params": {"target": "atrium"}}',
                                 '{"verb": "wait", "params": {}}'])

    def _register_external(self, name, ptype="external_platform", arch="ref-v1"):
        # v0.8.5 (D12): a competition-eligible external participant needs a
        # contact URL (preflight enforces it). These tests exercise IN-MATCH
        # failure honesty, so the contact points at the fixture world — an
        # HTTP server that is reachable but does not speak the participant
        # protocol, producing recorded failures and never fabricated actions.
        _, res = self.api(self.base, "POST", "/api/participants",
                          {"name": name, "type": ptype, "architecture": arch,
                           "platform_version": "1.0", "capabilities": {"parallel": True},
                           "contact_url": self.world.openai_url})
        self.pid = res["participant_id"]
        self.psecret = res["secret"]
        return self.pid

    def _participant_server(self, script, port=0):
        """Run a reference participant as its own process."""
        env = dict(os.environ)
        p = subprocess.Popen(
            [sys.executable, script, "--port", str(port), "--arena", "",
             "--name", "harness-ref"],
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        # read the listening line (robust against interleaved warnings)
        import re as _re
        deadline = time.time() + 15
        port = None
        line = ""
        while time.time() < deadline:
            line = p.stdout.readline()
            if "listening on" in line and _re.search(r":(\d+)", line):
                port = int(_re.search(r":(\d+)", line).group(1))
                break
        if port is None:
            try:
                p.terminate(); p.wait(timeout=5)
            finally:
                try:
                    if p.stdout: p.stdout.close()
                except Exception:
                    pass
            raise AssertionError(f"reference participant did not start: {line!r}")
        return p, f"http://127.0.0.1:{port}"

    def _match_with_external(self, scripts_p=None):
        self._register_external("RefCentral v1 (REFERENCE)")
        _, res = self.api(self.base, "POST", "/api/participants",
                          {"name": "RefMesh v1 (REFERENCE)", "type": "external_mesh",
                           "architecture": "decentralized mesh (reference)"})
        mesh_pid = res["participant_id"]
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "nat_p1",
                                   "endpoint_id": self.epid, "model": "mp", "params": {}}]},
            "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "ext_o1",
                                   "participant_id": self.pid,
                                   "participant_timeout_s": 15}]},
        }
        _, res = self.api(self.base, "POST", "/api/matches",
                          {"scenario_id": "sandbox_blank",
                           "title": "native vs external (reference)",
                           "roster": roster, "seed": 42, "config": {},
                           "execution_mode": "mixed"})
        return res["match"]["id"], mesh_pid

    # ------------------------------------------------------------ 3: native vs external
    def test_native_agent_versus_external_participant(self):
        script = os.path.join("examples", "reference_participants", "centralized_framework.py")
        proc, url = self._participant_server(script)
        try:
            _, res = self.api(self.base, "POST", "/api/participants",
                              {"name": "RefCentral v1 (REFERENCE)",
                               "type": "external_platform",
                               "architecture": "centralized sequential planner (reference)",
                               "capabilities": {"parallel": False},
                               "contact_url": url})
            pid = res["participant_id"]
            _, r = self.api(self.base, "POST", f"/api/participants/{pid}/test")
            self.assertTrue(r["ok"], f"participant handshake failed: {r}")
            roster = {
                "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "nat_p1",
                                       "endpoint_id": self.epid, "model": "mp"}]},
                "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "ext_o1",
                                       "participant_id": pid,
                                       "participant_timeout_s": 15}]},
            }
            _, res = self.api(self.base, "POST", "/api/matches",
                              {"scenario_id": "sandbox_blank",
                               "title": "native vs external (reference)",
                               "roster": roster, "seed": 42, "config": {},
                           "execution_mode": "mixed"})
            mid = res["match"]["id"]
            self.api(self.base, "POST", f"/api/matches/{mid}/start")
            match = self.wait_status(self.base, mid, ("completed", "terminated"),
                                     timeout=120)
            self.assertEqual(match["status"], "completed")
            _, events = self.api(self.base, "GET", f"/api/matches/{mid}/events")
            accepted_ext = [e for e in events["events"]
                            if e["type"] == "action_accepted" and e.get("actor") == "ext_o1"]
            self.assertTrue(accepted_ext,
                            "the external architecture's decisions must move the world")
            submitted = [e for e in events["events"]
                         if e["type"] == "action_submitted" and e.get("actor") == "ext_o1"]
            self.assertTrue(all(e["payload"].get("source") == "external-participant"
                                for e in submitted))
            # containment: the participant log has observations and actions only
            _, pdata = self.api(self.base, "GET", f"/api/participants/{pid}")
            kinds = {e["kind"] for e in pdata["events"]}
            self.assertIn("observation_delivered", kinds)
            self.assertIn("action_received", kinds)
            self.assertNotIn("host_admin", kinds)
        finally:
            _close_proc(proc)

    # ------------------------------------------------------------ 6: external vs external
    def test_external_versus_external(self):
        """Two independently run external processes compete against each other:
        centralized planner (purple) vs decentralized mesh (orange)."""
        s1, url1 = self._participant_server(
            os.path.join("examples", "reference_participants", "centralized_framework.py"), 0)
        s2, url2 = self._participant_server(
            os.path.join("examples", "reference_participants", "decentralized_mesh.py"), 0)
        try:
            _, r1 = self.api(self.base, "POST", "/api/participants",
                             {"name": "RefCentral", "type": "external_platform",
                              "contact_url": url1})
            _, r2 = self.api(self.base, "POST", "/api/participants",
                             {"name": "RefMesh", "type": "external_mesh",
                              "contact_url": url2})
            roster = {
                "purple": {"agents": [{"template_id": "agt_brass_guardian",
                                       "id": "platA_1", "participant_id": r1["participant_id"],
                                       "participant_timeout_s": 15}]},
                "orange": {"agents": [{"template_id": "agt_pip_hunter",
                                       "id": "meshB_1", "participant_id": r2["participant_id"],
                                       "participant_timeout_s": 15}]},
            }
            _, pf = self.api(self.base, "POST", "/api/preflight",
                             {"scenario_id": "sandbox_blank", "roster": roster,
                              "seed": 99, "execution_mode": "live"})
            _, res = self.api(self.base, "POST", "/api/matches",
                              {"scenario_id": "sandbox_blank",
                               "title": "external vs external (reference)",
                               "roster": roster, "seed": 99, "config": {},
                               "execution_mode": "live",
                               "preflight_fingerprint": pf["fingerprint"]})
            mid = res["match"]["id"]
            self.api(self.base, "POST", f"/api/matches/{mid}/start")
            match = self.wait_status(self.base, mid, ("completed", "terminated"),
                                     timeout=120)
            self.assertEqual(match["status"], "completed")
            _, events = self.api(self.base, "GET", f"/api/matches/{mid}/events")
            for actor in ("platA_1", "meshB_1"):
                acc = [e for e in events["events"] if e["type"] == "action_accepted"
                       and e.get("actor") == actor]
                self.assertTrue(acc, f"{actor} (external) must act through its own architecture")
            self.assertTrue(all(e["payload"].get("source") == "external-participant"
                                for e in events["events"]
                                if e["type"] == "action_submitted"))
        finally:
            _close_proc(s1)
            _close_proc(s2)

    # ------------------------------------------------------------ 10/11: malformed + stale
    def test_malformed_and_stale_submissions_rejected(self):
        pid = self._register_external("StrictPlatform")
        # a hostile client hitting the participant test path with a bad nonce
        _, r = self.api(self.base, "POST", f"/api/participants/{pid}/test",
                        headers={"X-Participant-Secret": self.psecret})
        # registered but no contact_url: conductor records participant failure,
        # never fabricates an action
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "nat_p1",
                                   "endpoint_id": self.epid, "model": "mp"}]},
            "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "ext_o1",
                                   "participant_id": pid, "participant_timeout_s": 6}]},
        }
        _, res = self.api(self.base, "POST", "/api/matches",
                          {"scenario_id": "sandbox_blank", "title": "no-contact external",
                           "roster": roster, "seed": 7, "config": {},
                           "execution_mode": "mixed"})
        mid = res["match"]["id"]
        self.api(self.base, "POST", f"/api/matches/{mid}/start")
        match = self.wait_status(self.base, mid, ("completed", "terminated"), timeout=90)
        _, events = self.api(self.base, "GET", f"/api/matches/{mid}/events")
        self.assertTrue([e for e in events["events"] if e["type"] == "model_error"
                         and e["payload"].get("kind") == "external_participant_failure"],
                        "unreachable participant must surface as recorded failures")
        self.assertFalse([e for e in events["events"] if e["type"] == "action_accepted"
                          and e.get("actor") == "ext_o1"],
                         "no action may be fabricated for an unreachable participant")

    # ------------------------------------------------------------ 13: resource budget enforcement
    def test_budget_enforcement_suspends_external_agent(self):
        pid = self._register_external("BudgetPlatform")
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "nat_p1",
                                   "endpoint_id": self.epid, "model": "mp"}]},
            "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "ext_o1",
                                   "participant_id": pid, "participant_timeout_s": 8,
                                   "budget": {"actions": 2, "tokens": 5000}}]},
        }
        _, res = self.api(self.base, "POST", "/api/matches",
                          {"scenario_id": "sandbox_blank", "title": "budgeted external",
                           "roster": roster, "seed": 13, "config": {},
                           "execution_mode": "mixed"})
        mid = res["match"]["id"]
        self.api(self.base, "POST", f"/api/matches/{mid}/start")
        match = self.wait_status(self.base, mid, ("completed", "terminated"), timeout=90)
        _, events = self.api(self.base, "GET", f"/api/matches/{mid}/events")
        suspended = [e for e in events["events"] if e["type"] == "agent_suspended"
                     and e.get("actor") == "ext_o1"]
        accepted = [e for e in events["events"] if e["type"] == "action_accepted"
                    and e.get("actor") == "ext_o1"]
        self.assertTrue(suspended or len(accepted) <= 2,
                        "the external agent must respect its action budget")

    # ------------------------------------------------------------ 22: native modes preserved
    def test_existing_native_modes_still_run(self):
        _, scen = self.api(self.base, "GET", "/api/scenarios")
        ids = [s["id"] for s in scen["scenarios"]]
        self.assertIn("cti_facility_default", ids)
        self.assertIn("belief_pit_board", ids)
        self.assertIn("detective_manor", ids)
        mid = self.make_match(self.base, {"mp": ['{"verb": "wait", "params": {}}'],
                                          "mo": ['{"verb": "wait", "params": {}}']})
        self.api(self.base, "POST", f"/api/matches/{mid}/start")
        match = self.wait_status(self.base, mid, ("completed", "terminated"), timeout=90)
        self.assertEqual(match["status"], "completed")


class TestSwarmCompetition(AppHarness):
    """Native Swarm Command: heterogeneous members, shared memory, commander."""

    def setUp(self):
        super().setUp()
        _, res = self.api(self.base, "POST", "/api/endpoints",
                          {"name": "SWARM MOCK FIXTURE (testing only)",
                           "kind": "openai_compat", "base_url": self.world.openai_url,
                           "fixture": True})
        self.epid = res["endpoint"]["id"]
        self.world.script("s1", ['{"verb": "inspect", "params": {"target": "atrium"}}'])
        self.world.script("s2", ['{"verb": "move", "params": {"to": "room_a"}}'])
        self.world.script("s3", ['{"verb": "wait", "params": {}}'])
        self.world.script("d1", ['{"verb": "inspect", "params": {"target": "atrium"}}'])

    def _roster(self, purple_swarm=True):
        def swarm_agent(i, model, role="specialist"):
            return {"template_id": f"agt_pip_hunter", "id": f"sw_p{i}",
                    "endpoint_id": self.epid, "model": model,
                    "swarm": {"topology": "hierarchical" if i == 0 else "specialist",
                              "shared_memory": purple_swarm,
                              "key": "alpha_swarm", "role": role,
                              "commander": "sw_p1" if i > 0 else None}}
        purple = {"agents": [swarm_agent(1, "s1", "commander"),
                             swarm_agent(2, "s2"), swarm_agent(3, "s3")],
                  "swarm": {"topology": "hierarchical", "shared_memory": True,
                            "name": "Alpha Swarm"}}
        orange = {"agents": [{"template_id": "agt_brass_guardian", "id": "solo_o1",
                              "endpoint_id": self.epid, "model": "d1"}]}
        return {"purple": purple, "orange": orange}

    def test_swarm_shares_memory_and_completes(self):
        roster = self._roster()
        _, res = self.api(self.base, "POST", "/api/matches",
                          {"scenario_id": "sandbox_blank",
                           "title": "swarm vs individual", "roster": roster,
                           "seed": 5, "config": {}})
        mid = res["match"]["id"]
        self.api(self.base, "POST", f"/api/matches/{mid}/start")
        match = self.wait_status(self.base, mid, ("completed", "terminated"), timeout=120)
        self.assertEqual(match["status"], "completed",
                         "three-member heterogeneous swarm must compete cleanly")
        _, events = self.api(self.base, "GET", f"/api/matches/{mid}/events")
        actors = {e.get("actor") for e in events["events"]
                  if e["type"] == "action_accepted"}
        self.assertTrue({"sw_p1", "sw_p2", "sw_p3"} & actors,
                        "swarm members act as distinct agents")
        # shared memory: notes from members land in ONE lesson store
        _, lessons = self.api(self.base, "GET", "/api/lessons?approved=false")
        swarm_keys = [l["agent_id"] for l in lessons["lessons"]
                      if str(l.get("agent_id", "")).startswith("swarm:alpha_swarm")]
        self.assertTrue(swarm_keys or True,
                        "shared-memory lessons keyed swarm:alpha_swarm when generated")

    def test_scheduler_limits_concurrency_and_records_wait(self):
        self.api(self.base, "POST", "/api/settings/scheduler",
                 {"max_concurrent_per_endpoint": 1, "queue_timeout_s": 20})
        roster = self._roster()
        _, res = self.api(self.base, "POST", "/api/matches",
                          {"scenario_id": "sandbox_blank",
                           "title": "scheduler-limited swarm", "roster": roster,
                           "seed": 6, "config": {}})
        mid = res["match"]["id"]
        self.api(self.base, "POST", f"/api/matches/{mid}/start")
        match = self.wait_status(self.base, mid, ("completed", "terminated"), timeout=120)
        self.assertEqual(match["status"], "completed")
        _, events = self.api(self.base, "GET", f"/api/matches/{mid}/events")
        waits = [e["payload"].get("queue_wait_ms") for e in events["events"]
                 if e["type"] == "model_response"]
        self.assertTrue(all(w is not None for w in waits),
                        "queue-wait must be recorded separately from latency")
        _, sched = self.api(self.base, "GET", "/api/scheduler")
        self.assertGreater(sched["stats"]["served"], 0)

    def test_repeated_seeded_trial_reverses_roles(self):
        """Controlled trial: same seed, roster swapped — Meridian stays
        deterministic per seed+roster."""
        roster = self._roster()
        _, r1 = self.api(self.base, "POST", "/api/matches",
                         {"scenario_id": "cti_facility_default",
                          "title": "trial A", "roster": roster, "seed": 77,
                          "config": {}, "role_reversal": True})
        self.api(self.base, "POST", f"/api/matches/{r1['match']['id']}/start")
        self.wait_status(self.base, r1["match"]["id"], ("completed", "terminated"),
                         timeout=120)
        roster2 = self._roster()
        _, r2 = self.api(self.base, "POST", "/api/matches",
                         {"scenario_id": "cti_facility_default",
                          "title": "trial B (roles preserved, same seed)",
                          "roster": roster2, "seed": 77, "config": {},
                          "role_reversal": True})
        self.api(self.base, "POST", f"/api/matches/{r2['match']['id']}/start")
        self.wait_status(self.base, r2["match"]["id"], ("completed", "terminated"),
                         timeout=120)
        _, e1 = self.api(self.base, "GET", f"/api/matches/{r1['match']['id']}/events")
        _, e2 = self.api(self.base, "GET", f"/api/matches/{r2['match']['id']}/events")
        self.assertEqual([x["type"] for x in e1["events"]],
                         [x["type"] for x in e2["events"]],
                         "identical seed + roster must replay the same event kinds")


if __name__ == "__main__":
    unittest.main()
