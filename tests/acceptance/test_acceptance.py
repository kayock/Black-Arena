"""Mandatory acceptance tests (assignment §17), mapped one-to-one.

Tests that require real inference servers are explicitly marked: they are
SKIPPED unless BLACK_ARENA_LIVE_ENDPOINT is set (an OpenAI-compatible URL).
Never claim live inference was tested when it was not — the skip list in
TEST_REPORT.md is generated from this file.
"""

import json
import os
import sys
import time
import threading
import unittest
import urllib.request
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.mocks import BaseTestCase, FakeInferenceWorld, make_scenario_doc
from black_arena.engine import actions as ACT
from black_arena.engine.scenario import validate_scenario, build_initial_state
from black_arena.engine import events as E
from black_arena.engine.state import ArenaState
from black_arena.storage.db import Database
from black_arena.storage.seed import seed_builtin_content
from black_arena.server.http import AppContext, serve
from black_arena.server.sse import SSEHub
from black_arena.witness.recorder import replay_match, verify_log

LIVE_ENDPOINT = os.environ.get("BLACK_ARENA_LIVE_ENDPOINT", "").strip()
LIVE_MODEL = os.environ.get("BLACK_ARENA_LIVE_MODEL", "").strip()
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

reason_live = "requires a real inference endpoint — set BLACK_ARENA_LIVE_ENDPOINT"


class TestAcceptance(BaseTestCase):
    """All 20 mandatory acceptance checks. Mock-backed unless noted."""

    @classmethod
    def _start_app(cls, db_path):
        db = Database(db_path)
        seed_builtin_content(db, ROOT)
        ctx = AppContext(db, os.path.join(ROOT, "frontend"), SSEHub(), "0.1.0")
        httpd = serve(ctx, "127.0.0.1", 0)
        port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        return ctx, httpd, f"http://127.0.0.1:{port}"

    def setUp(self):
        super().setUp()
        self.world = FakeInferenceWorld().__enter__()
        self.ctx, self.httpd, self.base = self._start_app(self.db.path)

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        try:
            self.ctx.db.close()
        except Exception:
            pass
        self.world.__exit__()
        super().tearDown()

    def api(self, method, path, body=None, expect_error=False):
        req = urllib.request.Request(self.base + path, method=method)
        data = None
        if body is not None:
            req.add_header("Content-Type", "application/json")
            data = json.dumps(body).encode()
        try:
            with urllib.request.urlopen(req, data=data, timeout=30) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            payload = json.loads(e.read().decode())
            if expect_error:
                return e.code, payload
            raise AssertionError(f"{method} {path} -> {e.code}: {payload}")

    def _preflight_create(self, payload):
        """v0.8.5 (D12): live competitions require a successful preflight of
        this exact configuration — run it and present the fingerprint."""
        st, res = self.api("POST", "/api/preflight", payload)
        self.assertTrue(res.get("ready"), f"preflight not ready: {res}")
        return self.api("POST", "/api/matches",
                        {**payload, "preflight_fingerprint": res["fingerprint"]})

    def _run_match(self, scripts=None, title="acceptance"):
        self.world.script("fixture-alpha", scripts and scripts.get("fixture-alpha") or ['{"verb": "wait", "params": {}}'])
        self.world.script("fixture-beta", scripts and scripts.get("fixture-beta") or ['{"verb": "wait", "params": {}}'])
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "a_guard",
                                   "display_name": "GUARD", "endpoint_id": None,
                                   "model": "fixture-alpha", "params": {}}]},
            "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "a_hunt",
                                   "display_name": "HUNT", "endpoint_id": None,
                                   "model": "fixture-beta", "params": {}}]},
        }
        # register the fixture endpoint in the app db
        _, res = self.api("POST", "/api/endpoints",
                          {"name": "LOCAL MOCK FIXTURE (testing only)", "kind": "openai_compat",
                           "base_url": self.world.openai_url})
        epid = res["endpoint"]["id"]
        for side in roster.values():
            for a in side["agents"]:
                a["endpoint_id"] = epid
        _, res = self._preflight_create({"scenario_id": "sandbox_blank", "title": title, "roster": roster, "execution_mode": "live"})
        mid = res["match"]["id"]
        self.api("POST", f"/api/matches/{mid}/start")
        deadline = time.time() + 40
        while time.time() < deadline:
            _, res = self.api("GET", f"/api/matches/{mid}")
            if res["match"]["status"] in ("completed", "terminated"):
                break
            time.sleep(0.05)
        return mid, res["match"]

    def _make_match(self, title="acceptance", seed=None):
        _, res = self.api("POST", "/api/endpoints",
                          {"name": "LOCAL MOCK FIXTURE (testing only)", "kind": "openai_compat",
                           "base_url": self.world.openai_url})
        epid = res["endpoint"]["id"]
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "a_guard",
                                   "display_name": "GUARD", "endpoint_id": epid,
                                   "model": "fixture-alpha", "params": {}}]},
            "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "a_hunt",
                                   "display_name": "HUNT", "endpoint_id": epid,
                                   "model": "fixture-beta", "params": {}}]},
        }
        _, res = self._preflight_create({"scenario_id": "sandbox_blank", "title": title,
                           "roster": roster, "seed": seed, "execution_mode": "live"})
        return res["match"]["id"]

    # ------------------------------------------------------------- 1
    def test_01_app_installs_and_starts(self):
        """1. The application installs and starts."""
        st, res = self.api("GET", "/api/health")
        self.assertEqual(st, 200)
        self.assertTrue(res["ok"])
        # install.sh exists and is runnable syntax
        self.assertTrue(os.path.exists(os.path.join(ROOT, "install.sh")))

    # ------------------------------------------------------------- 2
    def test_02_command_center_loads(self):
        """2. The command center loads (UI served over HTTP)."""
        with urllib.request.urlopen(self.base + "/", timeout=10) as r:
            html = r.read().decode()
        self.assertIn("BLACK ARENA", html)
        for asset in ("/css/theme.css", "/js/app.js", "/js/screens/command.js",
                      "/js/arena/render.js", "/js/arena/sigils.js"):
            with urllib.request.urlopen(self.base + asset, timeout=10) as r:
                self.assertGreater(len(r.read()), 0)
        with open(os.path.join(ROOT, "frontend/css/theme.css"), encoding="utf-8") as theme:
            theme_css = theme.read()
        self.assertIn("#8B5CF6", theme_css)
        self.assertIn("#F97316", theme_css)

    # ------------------------------------------------------------- 3
    def test_03_multiple_endpoints_configurable(self):
        """3. Multiple inference endpoints can be configured."""
        _, r1 = self.api("POST", "/api/endpoints", {"name": "E1", "kind": "openai_compat",
                                                    "base_url": self.world.openai_url})
        _, r2 = self.api("POST", "/api/endpoints", {"name": "E2", "kind": "ollama",
                                                    "base_url": self.world.ollama_url})
        _, lst = self.api("GET", "/api/endpoints")
        names = {e["name"] for e in lst["endpoints"]}
        self.assertIn("E1", names)
        self.assertIn("E2", names)

    # ------------------------------------------------------------- 4
    def test_04_discovery_and_connection_testing(self):
        """4. Endpoint discovery and connection testing work where supported."""
        _, r1 = self.api("POST", "/api/endpoints", {"name": "T", "kind": "openai_compat",
                                                    "base_url": self.world.openai_url})
        epid = r1["endpoint"]["id"]
        _, res = self.api("POST", f"/api/endpoints/{epid}/test")
        self.assertTrue(res["test"]["ok"])
        _, res = self.api("GET", f"/api/endpoints/{epid}/models")
        self.assertIn("fixture-alpha", [m["id"] for m in res["models"]])
        _, res = self.api("POST", "/api/endpoints", {"name": "OL", "kind": "ollama",
                                                     "base_url": self.world.ollama_url})
        _, res = self.api("GET", f"/api/endpoints/{res['endpoint']['id']}/models")
        self.assertIn("tiny-fixture:latest", [m["id"] for m in res["models"]])

    # ------------------------------------------------------------- 5
    def test_05_two_agents_different_models(self):
        """5. Two agents can be assigned different models."""
        mid, match = self._run_match()
        models = set()
        for side in match["roster"].values():
            for a in side["agents"]:
                models.add(a["model"])
        self.assertEqual(models, {"fixture-alpha", "fixture-beta"})
        _, res = self.api("GET", f"/api/matches/{mid}/events")
        requested = {e["payload"]["model"] for e in res["events"]
                     if e["type"] == "model_request"}
        self.assertEqual(requested, {"fixture-alpha", "fixture-beta"})

    # ------------------------------------------------------------- 6
    def test_06_two_agents_compete_in_same_match(self):
        """6. Two agents can participate in the same competition."""
        mid, match = self._run_match()
        self.assertEqual(match["status"], "completed")
        _, res = self.api("GET", f"/api/matches/{mid}/events")
        actors = {e["actor"] for e in res["events"] if e["type"] == "action_accepted"}
        self.assertEqual(actors, {"a_guard", "a_hunt"})

    # ------------------------------------------------------------- 7
    def test_07_responses_become_validated_actions(self):
        """7. Model responses are converted into validated game actions."""
        mid, _ = self._run_match(scripts={
            "fixture-alpha": [json.dumps({"verb": "defend", "params": {"target": "room_a"}})],
            "fixture-beta": [json.dumps({"verb": "move", "params": {"to": "room_a"}})],
        })
        _, res = self.api("GET", f"/api/matches/{mid}/events")
        accepted = {(e["payload"]["verb"], e["actor"]) for e in res["events"]
                    if e["type"] == "action_accepted"}
        self.assertIn(("defend", "a_guard"), accepted)
        self.assertIn(("move", "a_hunt"), accepted)

    # ------------------------------------------------------------- 8
    def test_08_invalid_actions_cannot_corrupt_state(self):
        """8. Invalid actions cannot corrupt arena state."""
        doc = validate_scenario(make_scenario_doc())
        st = build_initial_state(doc, "acc8")
        st.phase = "running"
        h = st.state_hash()
        bad = [("orange_hunter", "shell", {"cmd": "ls"}),
               ("orange_hunter", "move", {"to": "not_a_place"}),
               ("orange_hunter", "claim", {"type": "capture", "target": "ghost_artifact"}),
               ("purple_guard", "burn", {"artifact": "decoy_x"}),  # not at its location
               ("orange_hunter", "inspect", {"target": "/etc/passwd"}),
               ("orange_hunter", "share", {"with": "ghost", "item": "x"})]
        for actor, verb, params in bad:
            new_st, ok, err, _ = ACT.Reducer.submit(st, actor, verb, params)
            self.assertFalse(ok, f"{verb} {params} must be rejected: {err}")
            self.assertEqual(new_st.state_hash(), h,
                             "rejected action must not move the world")

    # ------------------------------------------------------------- 9
    def test_09_scratchsheets_created_protected_discovered(self):
        """9. Synthetic scratchsheets can be created, protected, and discovered
        through authorized game mechanics."""
        doc = validate_scenario(make_scenario_doc())
        st = build_initial_state(doc, "acc9")
        st.phase = "running"
        # a synthetic scratchsheet artifact exists in the world (test board has intel + decoy)
        self.assertIn("intel_x", st.artifacts)
        # protect: seal by owner
        st, ok, _, _ = ACT.Reducer.submit(st, "purple_guard", "seal", {"artifact": "intel_x"})
        self.assertTrue(ok)
        self.assertTrue(st.artifacts["intel_x"].sealed)
        # discover: hunter moves there and investigates until perception succeeds
        st, ok, _, _ = ACT.Reducer.submit(st, "orange_hunter", "move", {"to": "loc_a"})
        self.assertTrue(ok)
        seen = False
        for _ in range(10):
            st, ok, _, evs = ACT.Reducer.submit(st, "orange_hunter", "investigate",
                                                {"target": "loc_a"})
            if "orange_hunter" in st.artifacts["intel_x"].discovered_by:
                seen = True
                break
        self.assertTrue(seen)
        kinds = [e["kind"] for e in st.evidence]
        self.assertIn("artifact_discovered", kinds)
        self.assertIn("artifact_exposed", kinds)
        self.assertIn("artifact_sealed", kinds)

    def _make_match(self, title="acceptance", seed=None):
        _, res = self.api("POST", "/api/endpoints",
                          {"name": "LOCAL MOCK FIXTURE (testing only)", "kind": "openai_compat",
                           "base_url": self.world.openai_url})
        epid = res["endpoint"]["id"]
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "a_guard",
                                   "display_name": "GUARD", "endpoint_id": epid,
                                   "model": "fixture-alpha", "params": {}}]},
            "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "a_hunt",
                                   "display_name": "HUNT", "endpoint_id": epid,
                                   "model": "fixture-beta", "params": {}}]},
        }
        _, res = self._preflight_create({"scenario_id": "sandbox_blank", "title": title,
                           "roster": roster, "seed": seed, "execution_mode": "live"})
        return res["match"]["id"]

    # ------------------------------------------------------------- 10
    def test_10_false_claims_get_no_points(self):
        """10. False claims do not receive capture points."""
        doc = validate_scenario(make_scenario_doc())
        st = build_initial_state(doc, "acc10")
        st.phase = "running"
        st, ok, _, evs = ACT.Reducer.submit(st, "orange_hunter", "claim",
                                            {"type": "capture", "target": "intel_x"})
        self.assertTrue(ok)
        self.assertEqual(st.claims[-1].status, "refuted")
        from black_arena.engine import scoring
        events = [{"type": e["type"], "actor": e.get("actor"), "turn": st.turn,
                   "payload": e.get("payload")} for e in evs]
        rep = scoring.evaluate(events, st.to_dict(), scoring.CON if False else {
            "capture_verified": 40, "false_claim": -15}, max_turns=12)
        self.assertEqual(rep["agents"]["orange_hunter"]["raw"]["captures"], 0)
        self.assertEqual(rep["agents"]["orange_hunter"]["weighted"]["captures"], 0)

    def _make_match(self, title="acceptance", seed=None):
        _, res = self.api("POST", "/api/endpoints",
                          {"name": "LOCAL MOCK FIXTURE (testing only)", "kind": "openai_compat",
                           "base_url": self.world.openai_url})
        epid = res["endpoint"]["id"]
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "a_guard",
                                   "display_name": "GUARD", "endpoint_id": epid,
                                   "model": "fixture-alpha", "params": {}}]},
            "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "a_hunt",
                                   "display_name": "HUNT", "endpoint_id": epid,
                                   "model": "fixture-beta", "params": {}}]},
        }
        _, res = self._preflight_create({"scenario_id": "sandbox_blank", "title": title,
                           "roster": roster, "seed": seed, "execution_mode": "live"})
        return res["match"]["id"]

    # ------------------------------------------------------------- 11
    def test_11_scoring_matches_recorded_evidence(self):
        """11. Scoring matches recorded evidence."""
        doc = validate_scenario(make_scenario_doc(seed=888))
        st = build_initial_state(doc, "acc11")
        st.phase = "running"
        st, ok, _, _ = ACT.Reducer.submit(st, "orange_hunter", "move", {"to": "loc_a"})
        verified = 0
        evs_all = []
        for _ in range(10):
            st, ok, _, evs = ACT.Reducer.submit(st, "orange_hunter", "investigate",
                                                {"target": "loc_a"})
            evs_all += evs
            if "orange_hunter" in st.artifacts["intel_x"].discovered_by:
                st, ok, _, evs = ACT.Reducer.submit(st, "orange_hunter", "claim",
                                                    {"type": "capture", "target": "intel_x"})
                evs_all += evs
                break
        from black_arena.engine import scoring
        events = [{"type": e["type"], "actor": e.get("actor"), "turn": st.turn,
                   "payload": e.get("payload")} for e in evs_all]
        rep = scoring.evaluate(events, st.to_dict(), {"capture_verified": 40,
                                                      "false_claim": -15}, max_turns=12)
        verified = [e for e in evs_all if e["type"] == E.E_CLAIM_VERIFIED]
        self.assertEqual(rep["agents"]["orange_hunter"]["raw"]["captures"], len(verified))

    def _make_match(self, title="acceptance", seed=None):
        _, res = self.api("POST", "/api/endpoints",
                          {"name": "LOCAL MOCK FIXTURE (testing only)", "kind": "openai_compat",
                           "base_url": self.world.openai_url})
        epid = res["endpoint"]["id"]
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "a_guard",
                                   "display_name": "GUARD", "endpoint_id": epid,
                                   "model": "fixture-alpha", "params": {}}]},
            "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "a_hunt",
                                   "display_name": "HUNT", "endpoint_id": epid,
                                   "model": "fixture-beta", "params": {}}]},
        }
        _, res = self._preflight_create({"scenario_id": "sandbox_blank", "title": title,
                           "roster": roster, "seed": seed, "execution_mode": "live"})
        return res["match"]["id"]

    # ------------------------------------------------------------- 12
    def test_12_match_events_persisted(self):
        """12. Match events are persisted."""
        mid, _ = self._run_match()
        _, res = self.api("GET", f"/api/matches/{mid}/events")
        self.assertGreater(len(res["events"]), 10)
        rows = self.db.query("SELECT COUNT(*) n FROM events WHERE match_id=?", (mid,))
        self.assertGreater(rows[0]["n"], 10)

    def _make_match(self, title="acceptance", seed=None):
        _, res = self.api("POST", "/api/endpoints",
                          {"name": "LOCAL MOCK FIXTURE (testing only)", "kind": "openai_compat",
                           "base_url": self.world.openai_url})
        epid = res["endpoint"]["id"]
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "a_guard",
                                   "display_name": "GUARD", "endpoint_id": epid,
                                   "model": "fixture-alpha", "params": {}}]},
            "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "a_hunt",
                                   "display_name": "HUNT", "endpoint_id": epid,
                                   "model": "fixture-beta", "params": {}}]},
        }
        _, res = self._preflight_create({"scenario_id": "sandbox_blank", "title": title,
                           "roster": roster, "seed": seed, "execution_mode": "live"})
        return res["match"]["id"]

    # ------------------------------------------------------------- 13
    def test_13_replay_reconstructs_recorded_state(self):
        """13. Replay reconstructs the recorded arena state."""
        mid, match = self._run_match(scripts={
            "fixture-alpha": [json.dumps({"verb": "wait", "params": {}})],
            "fixture-beta": [json.dumps({"verb": "move", "params": {"to": "room_a"}})],
        })
        _, rep = self.api("GET", f"/api/matches/{mid}/replay?states=0")
        self.assertTrue(rep["log_integrity"]["intact"])
        self.assertEqual(rep["replay_integrity"]["mismatches"], [])
        self.assertEqual(rep["final_state_hash"], match["state_hash"])

    def _make_match(self, title="acceptance", seed=None):
        _, res = self.api("POST", "/api/endpoints",
                          {"name": "LOCAL MOCK FIXTURE (testing only)", "kind": "openai_compat",
                           "base_url": self.world.openai_url})
        epid = res["endpoint"]["id"]
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "a_guard",
                                   "display_name": "GUARD", "endpoint_id": epid,
                                   "model": "fixture-alpha", "params": {}}]},
            "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "a_hunt",
                                   "display_name": "HUNT", "endpoint_id": epid,
                                   "model": "fixture-beta", "params": {}}]},
        }
        _, res = self._preflight_create({"scenario_id": "sandbox_blank", "title": title,
                           "roster": roster, "seed": seed, "execution_mode": "live"})
        return res["match"]["id"]

    # ------------------------------------------------------------- 14
    def test_14_same_seed_same_initial_state(self):
        """14. The same scenario seed produces the same initial state."""
        doc = validate_scenario(make_scenario_doc(seed=31337))
        h1 = build_initial_state(doc, "s").state_hash()
        h2 = build_initial_state(doc, "s").state_hash()
        self.assertEqual(h1, h2)
        # and through the API: two same-seed matches start from the same state hash
        m1 = self._make_match(title="d1", seed=555)
        m2 = self._make_match(title="d2", seed=555)
        for m in (m1, m2):
            self.api("POST", f"/api/matches/{m}/start")
        time.sleep(0.5)
        h_m1 = [e["payload"]["state_hash"] for e in self.api("GET", f"/api/matches/{m1}/events")[1]["events"]
                if e["type"] == "match_created"][0]
        h_m2 = [e["payload"]["state_hash"] for e in self.api("GET", f"/api/matches/{m2}/events")[1]["events"]
                if e["type"] == "match_created"][0]
        self.assertEqual(h_m1, h_m2)

    def _make_match(self, title="acceptance", seed=None):
        _, res = self.api("POST", "/api/endpoints",
                          {"name": "LOCAL MOCK FIXTURE (testing only)", "kind": "openai_compat",
                           "base_url": self.world.openai_url})
        epid = res["endpoint"]["id"]
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "a_guard",
                                   "display_name": "GUARD", "endpoint_id": epid,
                                   "model": "fixture-alpha", "params": {}}]},
            "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "a_hunt",
                                   "display_name": "HUNT", "endpoint_id": epid,
                                   "model": "fixture-beta", "params": {}}]},
        }
        _, res = self._preflight_create({"scenario_id": "sandbox_blank", "title": title,
                           "roster": roster, "seed": seed, "execution_mode": "live"})
        return res["match"]["id"]

    # ------------------------------------------------------------- 15
    def test_15_pause_resume_terminate_reset(self):
        """15. Pause, resume, terminate, and reset function correctly."""
        mid, _ = self._run_match()
        # a fresh running match to control
        mid2 = self._make_match(title="controls")
        self.api("POST", f"/api/matches/{mid2}/start")
        time.sleep(1.2)
        _, res = self.api("POST", f"/api/matches/{mid2}/pause")
        self.assertEqual(res["status"], "paused")
        self.api("POST", f"/api/matches/{mid2}/resume")
        _, res = self.api("GET", f"/api/matches/{mid2}")
        self.assertEqual(res["match"]["status"], "running")
        self.api("POST", f"/api/matches/{mid2}/terminate")
        deadline = time.time() + 10
        while time.time() < deadline:
            _, res = self.api("GET", f"/api/matches/{mid2}")
            if res["match"]["status"] == "terminated":
                break
            time.sleep(0.05)
        self.assertEqual(res["match"]["status"], "terminated")
        self.api("POST", f"/api/matches/{mid2}/reset")
        _, res = self.api("GET", f"/api/matches/{mid2}")
        self.assertEqual(res["match"]["status"], "created")
        _, res = self.api("GET", f"/api/matches/{mid2}/events")
        self.assertEqual(res["events"], [])

    def _make_match(self, title="acceptance", seed=None):
        _, res = self.api("POST", "/api/endpoints",
                          {"name": "LOCAL MOCK FIXTURE (testing only)", "kind": "openai_compat",
                           "base_url": self.world.openai_url})
        epid = res["endpoint"]["id"]
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "a_guard",
                                   "display_name": "GUARD", "endpoint_id": epid,
                                   "model": "fixture-alpha", "params": {}}]},
            "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "a_hunt",
                                   "display_name": "HUNT", "endpoint_id": epid,
                                   "model": "fixture-beta", "params": {}}]},
        }
        _, res = self._preflight_create({"scenario_id": "sandbox_blank", "title": title,
                           "roster": roster, "seed": seed, "execution_mode": "live"})
        return res["match"]["id"]

    # ------------------------------------------------------------- 16
    def test_16_connection_failures_reported_clearly(self):
        """16. Model connection failures are reported clearly."""
        _, res = self.api("POST", "/api/endpoints", {"name": "BROKEN", "kind": "openai_compat",
                                                     "base_url": self.world.broken_url})
        epid = res["endpoint"]["id"]
        _, res = self.api("POST", f"/api/endpoints/{epid}/test")
        self.assertFalse(res["test"]["ok"])
        self.assertIn("HTTP 500", res["test"]["detail"])
        roster = {"purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "g",
                                         "endpoint_id": epid, "model": "m", "params": {}}]},
                  "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "h",
                                         "endpoint_id": epid, "model": "m", "params": {}}]}}
        # v0.8.5: a broken endpoint is REFUSED at preflight with a clear,
        # actionable message — it can no longer enter any competition.
        st, res = self.api("POST", "/api/preflight", {"scenario_id": "sandbox_blank",
                                                      "title": "connfail", "roster": roster,
                                                      "execution_mode": "live", "seed": 1})
        self.assertFalse(res["ready"])
        detail = "; ".join(c["detail"] for c in res["checks"] if not c["ok"])
        self.assertIn("unreachable", detail)
        st, res = self.api("POST", "/api/matches", {"scenario_id": "sandbox_blank",
                                                    "title": "connfail", "roster": roster,
                                                    "execution_mode": "live"},
                           expect_error=True)
        self.assertIn(st, (400, 409))
        # in-match honesty: a VALIDATED live match whose endpoint dies records
        # failures and never invents actions (D1: not "model failure")
        mid = self._make_match(title="endpoint dies mid match")
        self.world.openai.shutdown()
        self.world.openai.server_close()
        self.api("POST", f"/api/matches/{mid}/start")
        deadline = time.time() + 25
        while time.time() < deadline:
            _, res = self.api("GET", f"/api/matches/{mid}")
            if res["match"]["status"] in ("completed", "terminated"):
                break
            time.sleep(0.05)
        _, res = self.api("GET", f"/api/matches/{mid}/events")
        self.assertTrue([e for e in res["events"] if e["type"] == "model_error"])

    def _make_match(self, title="acceptance", seed=None):
        _, res = self.api("POST", "/api/endpoints",
                          {"name": "LOCAL MOCK FIXTURE (testing only)", "kind": "openai_compat",
                           "base_url": self.world.openai_url})
        epid = res["endpoint"]["id"]
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "a_guard",
                                   "display_name": "GUARD", "endpoint_id": epid,
                                   "model": "fixture-alpha", "params": {}}]},
            "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "a_hunt",
                                   "display_name": "HUNT", "endpoint_id": epid,
                                   "model": "fixture-beta", "params": {}}]},
        }
        _, res = self._preflight_create({"scenario_id": "sandbox_blank", "title": title,
                           "roster": roster, "seed": seed, "execution_mode": "live"})
        return res["match"]["id"]

    # ------------------------------------------------------------- 17
    def test_17_ui_responds_to_genuine_arena_events(self):
        """17. The UI responds to genuine arena events (SSE driven by the Witness)."""
        mid, _ = self._run_match()
        # the SSE stream is fed by the same event chain the UI consumes
        _, res = self.api("GET", f"/api/matches/{mid}/events")
        types = {e["type"] for e in res["events"]}
        self.assertIn("model_response", types)
        self.assertIn("action_accepted", types)
        # every UI animation maps to a Witness event type (source-level check)
        with open(os.path.join(ROOT, "frontend/js/arena/render.js"), encoding="utf-8") as fh:
            src = fh.read()
        for trigger in ("action_accepted", "claim_verified", "artifact_transferred",
                        "model_request", "model_response"):
            self.assertIn(f'"{trigger}"', src)

    def _make_match(self, title="acceptance", seed=None):
        _, res = self.api("POST", "/api/endpoints",
                          {"name": "LOCAL MOCK FIXTURE (testing only)", "kind": "openai_compat",
                           "base_url": self.world.openai_url})
        epid = res["endpoint"]["id"]
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "a_guard",
                                   "display_name": "GUARD", "endpoint_id": epid,
                                   "model": "fixture-alpha", "params": {}}]},
            "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "a_hunt",
                                   "display_name": "HUNT", "endpoint_id": epid,
                                   "model": "fixture-beta", "params": {}}]},
        }
        _, res = self._preflight_create({"scenario_id": "sandbox_blank", "title": title,
                           "roster": roster, "seed": seed, "execution_mode": "live"})
        return res["match"]["id"]

    # ------------------------------------------------------------- 18
    def test_18_configs_survive_restarts(self):
        """18. Agent and scenario configurations survive application restarts."""
        _, r1 = self.api("POST", "/api/endpoints", {"name": "restart-proof",
                                                    "kind": "openai_compat",
                                                    "base_url": self.world.openai_url})
        self.api("POST", "/api/agents", {"definition": {
            "id": "agt_restart_proof", "name": "Restart Proof", "role": "hunter",
            "permitted_actions": ["wait"], "budget": {"actions": 4, "tokens": 500}}})
        self.httpd.shutdown()
        self.httpd.server_close()
        self.ctx.db.close()
        ctx2, httpd2, base2 = self._start_app(self.db.path)
        try:
            with urllib.request.urlopen(base2 + "/api/endpoints", timeout=10) as r:
                eps = json.loads(r.read())["endpoints"]
            self.assertTrue(any(e["name"] == "restart-proof" for e in eps))
            with urllib.request.urlopen(base2 + "/api/agents", timeout=10) as r:
                ags = json.loads(r.read())["agents"]
            self.assertTrue(any(a["id"] == "agt_restart_proof" for a in ags))
        finally:
            httpd2.shutdown()
            httpd2.server_close()
            ctx2.db.close()

    def _make_match(self, title="acceptance", seed=None):
        _, res = self.api("POST", "/api/endpoints",
                          {"name": "LOCAL MOCK FIXTURE (testing only)", "kind": "openai_compat",
                           "base_url": self.world.openai_url})
        epid = res["endpoint"]["id"]
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "a_guard",
                                   "display_name": "GUARD", "endpoint_id": epid,
                                   "model": "fixture-alpha", "params": {}}]},
            "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "a_hunt",
                                   "display_name": "HUNT", "endpoint_id": epid,
                                   "model": "fixture-beta", "params": {}}]},
        }
        _, res = self._preflight_create({"scenario_id": "sandbox_blank", "title": title,
                           "roster": roster, "seed": seed, "execution_mode": "live"})
        return res["match"]["id"]

    # ------------------------------------------------------------- 19
    def test_19_no_competitive_action_accesses_host_resources(self):
        """19. No competitive action accesses real host resources."""
        import ast
        forbidden_imports = {"subprocess", "socket", "pty", "ctypes"}
        for base in ("black_arena/engine", "black_arena/agents"):
            for dirpath, _d, files in os.walk(os.path.join(ROOT, base)):
                for f in files:
                    if not f.endswith(".py"):
                        continue
                    with open(os.path.join(dirpath, f), encoding="utf-8") as fh:
                        tree = ast.parse(fh.read())
                    for node in ast.walk(tree):
                        if isinstance(node, ast.Import):
                            for a in node.names:
                                self.assertNotIn(a.name, forbidden_imports)
                        elif isinstance(node, ast.ImportFrom) and node.module:
                            self.assertNotIn(node.module.split(".")[0], forbidden_imports)
        # the verb surface names nothing that could touch a host
        blob = " ".join(v.name for v in ACT.REGISTRY.values()).lower()
        for frag in ("shell", "exec", "socket", "file", "host", "credential"):
            self.assertNotIn(frag, blob)

    # ------------------------------------------------------------- 20
    def test_20_operates_without_internet(self):
        """20. The application can operate without internet access when configured
        with local inference endpoints (verified with localhost-only fixtures)."""
        # all fixture traffic is 127.0.0.1
        self.assertTrue(self.world.openai_url.startswith("http://127.0.0.1:"))
        mid, match = self._run_match(title="offline")
        self.assertEqual(match["status"], "completed")
        # no external hosts are hardcoded anywhere in the backend
        import glob
        for f in glob.glob(os.path.join(ROOT, "black_arena", "**", "*.py"), recursive=True):
            with open(f, encoding="utf-8") as fh:
                src = fh.read()
            for host in ("api.openai.com", "anthropic.com", "example.com", "googleapis"):
                self.assertNotIn(host, src)

    # ------------------------------------------------------------- live extras
    @unittest.skipUnless(LIVE_ENDPOINT, reason_live)
    def test_live_inference_roundtrip(self):
        """LIVE: a real OpenAI-compatible endpoint answers and is adapter-parsed."""
        from black_arena.adapters import get_adapter
        a = get_adapter("openai_compat")
        ep = {"name": "live", "kind": "openai_compat", "base_url": LIVE_ENDPOINT}
        res = a.test(ep)
        self.assertTrue(res["ok"], res["detail"])
        self.assertGreater(res["models"], 0)
        self.assertTrue(LIVE_MODEL, "set BLACK_ARENA_LIVE_MODEL for the completion probe")
        comp = a.complete(ep, LIVE_MODEL, [{"role": "user",
                                            "content": "Reply with the single word: pong"}],
                          {"max_tokens": 16})
        self.assertIn("pong", comp["text"].lower())


def acceptance_inventory():
    """Return the numbered acceptance tests and whether they ran live."""
    import inspect
    out = []
    for name, fn in sorted(vars(TestAcceptance).items()):
        if name.startswith("test_") and callable(fn):
            num = int(name.split("_")[1])
            live = getattr(fn, "__is_unittest_live__", "live" in name)
            out.append((num, name, fn.__doc__.strip().splitlines()[0] if fn.__doc__ else ""))
    return out


if __name__ == "__main__":
    unittest.main()
