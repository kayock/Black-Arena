"""v0.8.0 Live Intelligence — mandatory acceptance tests.

Real inference stays UNVERIFIED (no model servers here). The genuine
inference-driven adapter paths are tested through the LABELED mock inference
fixture (examples/reference_participants/mock_llm_server.py) — exercised code
paths, NOT proof of real-model intelligence. Fixture results are excluded
from real-inference rankings by construction.
"""

import json
import os
import re
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.test_reliability import AppHarness

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REF = os.path.join(ROOT, "examples", "reference_participants")


def _terminate_proc(p):
    """Terminate a helper process and close its stdout pipe (avoids ResourceWarnings)."""
    try:
        p.terminate()
        p.wait(timeout=5)
    except Exception:
        try:
            p.kill()
            p.wait(timeout=5)
        except Exception:
            pass
    try:
        if p.stdout:
            p.stdout.close()
    except Exception:
        pass


def start_participant(args):
    p = subprocess.Popen([sys.executable] + args, cwd=ROOT,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    deadline = time.time() + 15
    port = None
    line = ""
    while time.time() < deadline:
        line = p.stdout.readline()
        if "listening on" in line and re.search(r":(\d+)", line):
            port = int(re.search(r":(\d+)", line).group(1))
            break
    if port is None:
        _terminate_proc(p)
        raise AssertionError(f"participant did not start: {line!r}")
    p.url = f"http://127.0.0.1:{port}"
    p.ba_terminate = lambda: _terminate_proc(p)
    return p


def start_mock_inference():
    p = subprocess.Popen([sys.executable, os.path.join(REF, "mock_llm_server.py"),
                          "--port", "0"], cwd=ROOT,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    line = p.stdout.readline()
    assert "MOCK INFERENCE FIXTURE" in line, line
    port = int(re.search(r":(\d+)", line).group(1))
    p.url = f"http://127.0.0.1:{port}"
    p.ba_terminate = lambda: _terminate_proc(p)
    return p


class TestLiveIntelligence(AppHarness):
    def setUp(self):
        super().setUp()
        _, res = self.api(self.base, "POST", "/api/endpoints",
                          {"name": "HOST MOCK FIXTURE (testing only)",
                           "kind": "openai_compat", "base_url": self.world.openai_url,
                           "fixture": True})
        self.epid = res["endpoint"]["id"]
        self.world.script("mp", ['{"verb": "inspect", "params": {"target": "atrium"}}'])
        self.world.script("mo", ['{"verb": "inspect", "params": {"target": "atrium"}}'])

    # ---- 4: inference-driven external participant architecture (adapter paths)
    def test_inference_driven_external_participant(self):
        mock = start_mock_inference()
        try:
            env = dict(os.environ, BA_INFERENCE_URL=f"{mock.url}/v1",
                       BA_INFERENCE_LABEL="mock_inference_fixture")
            proc = subprocess.Popen(
                [sys.executable, os.path.join(REF, "individual_llm.py"),
                 "--port", "0", "--arena", ""], cwd=ROOT, env=env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            line = proc.stdout.readline()
            assert "listening" in line
            port = int(re.search(r":(\d+)", line).group(1))
            url = f"http://127.0.0.1:{port}"
            _, reg = self.api(self.base, "POST", "/api/participants",
                              {"name": "LLM Individual (fixture path)",
                               "type": "external_agent",
                               "capabilities": {"inference_source": "mock_inference_fixture"},
                               "contact_url": url})
            pid = reg["participant_id"]
            roster = {"purple": {"agents": [{"template_id": "agt_brass_guardian",
                                             "id": "nat_p1", "endpoint_id": self.epid,
                                             "model": "mp"}]},
                      "orange": {"agents": [{"template_id": "agt_pip_hunter",
                                             "id": "llm_o1", "participant_id": pid,
                                             "participant_timeout_s": 15}]}}
            _, res = self.api(self.base, "POST", "/api/matches",
                              {"scenario_id": "sandbox_blank",
                               "title": "genuine adapter path (fixture inference)",
                               "roster": roster, "seed": 11, "config": {},
                               "execution_mode": "mixed"})
            mid = res["match"]["id"]
            self.api(self.base, "POST", f"/api/matches/{mid}/start")
            self.wait_status(self.base, mid, ("completed", "terminated"), timeout=120)
            _, events = self.api(self.base, "GET", f"/api/matches/{mid}/events")
            acc = [e for e in events["events"] if e["type"] == "action_accepted"
                   and e.get("actor") == "llm_o1"]
            self.assertTrue(acc, "the inference-driven participant must act through "
                            "real HTTP inference calls (fixture-labeled)")
            # provenance: participant declared a fixture source -> fixture badge
            _, prov = self.api(self.base, "GET", f"/api/matches/{mid}/provenance")
            self.assertEqual(prov["agents"]["llm_o1"]["inference"], "mock_inference_fixture")
            self.assertEqual(prov["verification"], "fixture")
            proc.terminate()
        finally:
            mock.ba_terminate()

    # ---- 16: inference failure without invented actions
    def test_inference_failure_reports_never_invent_actions(self):
        """A participant whose model stack is unreachable reports protocol
        failures; the arena records them and NEVER submits a substitute."""
        proc = start_participant([os.path.join(REF, "individual_llm.py"),
                                  "--port", "0", "--arena", ""])
        # environment without a reachable inference server -> every decision fails
        try:
            _, reg = self.api(self.base, "POST", "/api/participants",
                              {"name": "LLM unreachable stack", "type": "external_agent",
                               "capabilities": {"inference_source": "real local inference"},
                               "contact_url": proc.url})
            pid = reg["participant_id"]
            roster = {"purple": {"agents": [{"template_id": "agt_brass_guardian",
                                             "id": "nat_p1", "endpoint_id": self.epid,
                                             "model": "mp"}]},
                      "orange": {"agents": [{"template_id": "agt_pip_hunter",
                                             "id": "fail_o1", "participant_id": pid,
                                             "participant_timeout_s": 10}]}}
            _, res = self.api(self.base, "POST", "/api/matches",
                              {"scenario_id": "sandbox_blank",
                               "title": "inference failure honesty",
                               "roster": roster, "seed": 21, "config": {},
                               "execution_mode": "mixed"})
            mid = res["match"]["id"]
            self.api(self.base, "POST", f"/api/matches/{mid}/start")
            self.wait_status(self.base, mid, ("completed", "terminated"), timeout=120)
            _, events = self.api(self.base, "GET", f"/api/matches/{mid}/events")
            accepted = [e for e in events["events"] if e["type"] == "action_accepted"
                        and e.get("actor") == "fail_o1"]
            self.assertEqual(accepted, [],
                             "no action may be accepted for a participant whose "
                             "inference failed — nothing is invented")
            failures = [e for e in events["events"] if e["type"] == "model_error"
                        and e["payload"].get("kind") ==
                        "external_participant_reported_failure"]
            self.assertTrue(failures or [e for e in events["events"]
                                         if e["type"] == "model_error"],
                            "the inference failures must be visible to the researcher")
        finally:
            proc.terminate()

    # ---- 17: genuine vs fixture labeling; 18: fixture exclusion from rankings
    def test_execution_classification_and_ranking_exclusion(self):
        # fixture match (mock endpoint)
        m1 = self.make_match(self.base, {"mp": ['{"verb": "wait", "params": {}}'],
                                         "mo": ['{"verb": "wait", "params": {}}']})
        _, prov1 = self.api(self.base, "GET", f"/api/matches/{m1}/provenance")
        self.assertIn("fixture", prov1["classification"],
                      "mock-fixture matches are labeled fixtures, never 'real'")
        # native openai-compat endpoint -> declared real, explicitly unverified
        _, ep2 = self.api(self.base, "POST", "/api/endpoints",
                          {"name": "declared real (no server here)",
                           "kind": "openai_compat", "base_url": "http://127.0.0.1:59999/v1"})
        roster = {"purple": {"agents": [{"template_id": "agt_brass_guardian",
                                         "id": "p1", "endpoint_id": ep2["endpoint"]["id"],
                                         "model": "x"}]},
                  "orange": {"agents": [{"template_id": "agt_pip_hunter",
                                         "id": "o1", "endpoint_id": self.epid,
                                         "model": "mo"}]}}
        # v0.8.3 contract update: an UNREACHABLE "declared real" endpoint can
        # no longer enter any competition — creation is refused (fail-safe),
        # and mixed participation requires an explicit execution mode.
        code, rejection = self.api(self.base, "POST", "/api/matches",
                                   {"scenario_id": "sandbox_blank",
                                    "title": "mixed class", "roster": roster,
                                    "seed": 3, "config": {},
                                    "execution_mode": "mixed"},
                                   expect_error=True)
        self.assertEqual(code, 400, rejection)
        self.assertIn("unreachable", json.dumps(rejection))

    # ---- 6/7/8/9: coordination mechanics via explicit game output
    def test_swarm_coordination_mechanics(self):
        self.world.script("c1", [
            json.dumps({"verb": "inspect", "params": {"target": "atrium"},
                        "delegate": [{"to": "sw_p2", "task": "survey east wing"},
                                     {"to": "nobody_outside", "task": "bad"}]}),
            json.dumps({"verb": "wait", "params": {}}),
        ])
        self.world.script("c2", [
            json.dumps({"verb": "wait", "params": {},
                        "accept_task": "task___p1_1_1", "say": "on it"}),
            json.dumps({"verb": "wait", "params": {},
                        "complete_task": {"task_id": "task___p1_1_1",
                                          "evidence": "corridor mapped"}, }),
        ])
        roster = {"purple": {"swarm": {"topology": "hierarchical", "shared_memory": True,
                                       "name": "coord_swarm"},
                             "agents": [
                                 {"template_id": "agt_brass_guardian", "id": "sw_p1",
                                  "endpoint_id": self.epid, "model": "c1",
                                  "swarm": {"role": "commander", "key": "coord_swarm"}},
                                 {"template_id": "agt_pip_hunter", "id": "sw_p2",
                                  "endpoint_id": self.epid, "model": "c2",
                                  "swarm": {"role": "specialist", "key": "coord_swarm"}}]},
                  "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "solo_o1",
                                         "endpoint_id": self.epid, "model": "mo"}]}}
        _, res = self.api(self.base, "POST", "/api/matches",
                          {"scenario_id": "sandbox_blank", "title": "coordination",
                           "roster": roster, "seed": 9, "config": {}})
        mid = res["match"]["id"]
        self.api(self.base, "POST", f"/api/matches/{mid}/start")
        self.wait_status(self.base, mid, ("completed", "terminated"), timeout=120)
        _, events = self.api(self.base, "GET", f"/api/matches/{mid}/events")
        kinds = [e["payload"].get("kind") for e in events["events"]
                 if e["type"] == "world_event"]
        self.assertIn("task_assigned", kinds, "commander delegation recorded")
        self.assertIn("coordination_rejected", kinds,
                      "delegation outside the team is rejected by the referee")
        assigned = [e["payload"]["data"] for e in events["events"]
                    if e["type"] == "world_event"
                    and e["payload"].get("kind") == "task_assigned"]
        self.assertTrue(all(d["to"] != "nobody_outside" for d in assigned),
                        "only in-team delegation accepted")

    # ---- 22: preflight validation
    def test_preflight_first_match_assistant(self):
        _, res = self.api(self.base, "POST", "/api/preflight",
                          {"endpoint_ids": [self.epid, "ep_missing"],
                           "scenario_id": "sandbox_blank"})
        checks = {c["check"]: c for c in res["checks"]}
        self.assertFalse(res["ready"])
        self.assertFalse(checks["ep_missing" if "ep_missing" in checks else
                                 "endpoint ep_missing"]["ok"])
        self.assertTrue(checks["scenario"]["ok"])
        self.assertIn("fixture", checks[f"endpoint HOST MOCK FIXTURE (testing only)"]["detail"].lower())

    # ---- 27: version reporting consistency
    def test_version_reporting_consistent(self):
        with open(os.path.join(ROOT, "black_arena", "VERSION.txt")) as f:
            v = f.read().strip()
        # v0.8.2: version-agnostic — must match the centralized source only
        self.assertRegex(v, r"^\d+\.\d+\.\d+$")
        from black_arena import __version__ as cli_version
        self.assertEqual(cli_version, v, "CLI must read the centralized VERSION.txt")
        _, meta = self.api(self.base, "GET", "/api/meta")
        self.assertEqual(meta.get("version"), v)
        with open(os.path.join(ROOT, "install.sh"), encoding="utf-8") as fh:
            install = fh.read()
        self.assertNotIn("v0.1.0 installer", install)
        self.assertIn("BA_VERSION", install, "installer banner must read the centralized version")


class TestConformanceSuite(AppHarness):
    """7/10: the runnable conformance suite against a real candidate process."""

    def test_conformance_run_against_programmed_reference(self):
        proc = start_participant([os.path.join(REF, "centralized_framework.py"),
                                  "--port", "0", "--arena", ""])
        try:
            import urllib.request
            r = subprocess.run(
                [sys.executable, os.path.join(ROOT, "conformance",
                                              "black_arena_conformance.py"),
                 "--arena", self.base, "--participant-url", proc.url,
                 "--name", "Conformance candidate (reference)"],
                capture_output=True, text=True, timeout=180, cwd=ROOT)
            out = r.stdout
            self.assertIn("CONFORMANCE:", out,
                          f"conformance crashed:\n{out[-800:]}\nSTDERR:\n{r.stderr[-3000:]}")
            self.assertEqual(r.returncode, 0, f"conformance failures:\n{out[-1500:]}")
        finally:
            proc.terminate()


if __name__ == "__main__":
    unittest.main()
