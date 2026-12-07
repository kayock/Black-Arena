"""HTTP API integration tests — full application in-process on an ephemeral port.

Covers endpoints CRUD + probe, scenarios, rosters, match lifecycle (start /
pause / resume / terminate / reset), SSE delivery, scoring, intelligence view,
replay, twin forge, lessons, settings, and config persistence across restarts.
All inference in this suite hits clearly labeled localhost MOCK fixture servers.
"""

import json
import sys
import os
import threading
import time
import unittest
import urllib.request
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.mocks import BaseTestCase, FakeInferenceWorld, FakeOpenAIHandler
from black_arena.storage.db import Database
from black_arena.storage.seed import seed_builtin_content
from black_arena.server.http import AppContext, serve
from black_arena.server.sse import SSEHub
from black_arena.engine.scenario import validate_scenario


class TestAPI(BaseTestCase):
    """Spins the real HTTP server in-process against a temp database and
    localhost mock inference fixtures."""

    @classmethod
    def _start_app(cls, db_path):
        db = Database(db_path)
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        seed_builtin_content(db, root)
        ctx = AppContext(db, os.path.join(root, "frontend"), SSEHub(), "0.1.0")
        httpd = serve(ctx, "127.0.0.1", 0)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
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

    # ------------------------------------------------------------ helpers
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

    def make_match(self, title="integration match", scripts=None):
        # v0.8.5: real endpoints on the fixture HTTP world, DISCOVERED model
        # ids, and the mandatory preflight+fingerprint path (D12).
        _, ep_a = self._ep("alpha endpoint", "openai_compat",
                           self.world.openai_url)
        self.world.script("fixture-alpha", scripts and scripts.get("fixture-alpha") or
                          ['{"verb": "wait", "params": {}}'])
        self.world.script("fixture-beta", scripts and scripts.get("fixture-beta") or
                          ['{"verb": "wait", "params": {}}'])
        roster = {
            "purple": {"agents": [{
                "template_id": "agt_brass_guardian", "id": "guard_it",
                "display_name": "GUARD", "endpoint_id": ep_a, "model": "fixture-alpha",
                "params": {}}]},
            "orange": {"agents": [{
                "template_id": "agt_pip_hunter", "id": "hunt_it",
                "display_name": "HUNT", "endpoint_id": ep_a, "model": "fixture-beta",
                "params": {}}]},
        }
        _, res = self._preflight_create({
            "scenario_id": "sandbox_blank", "title": title, "roster": roster,
            "seed": 42, "execution_mode": "live"})
        return res["match"]["id"]

    def _ep(self, name, kind, url, fixture=None):
        body = {"name": name, "kind": kind, "base_url": url}
        if fixture is not None:
            body["fixture"] = fixture
        st, res = self.api("POST", "/api/endpoints", body)
        return st, res["endpoint"]["id"]

    def _preflight_create(self, payload):
        """v0.8.5 (D12): live competitions require a successful preflight of
        this exact configuration — run it and present the fingerprint."""
        st, res = self.api("POST", "/api/preflight", payload)
        self.assertTrue(res.get("ready"), f"preflight not ready: {res}")
        return self.api("POST", "/api/matches",
                        {**payload, "preflight_fingerprint": res["fingerprint"]})

    # ------------------------------------------------------------ tests
    def test_health_and_meta(self):
        st, res = self.api("GET", "/api/health")
        self.assertEqual(st, 200)
        self.assertTrue(res["ok"])
        _, meta = self.api("GET", "/api/meta")
        mode_ids = [m["id"] for m in meta["modes"]]
        for mode in ("capture_the_intelligence", "hunter_vs_ghost",
                     "hunter_vs_guardian", "swarm_vs_titan", "sandbox"):
            self.assertIn(mode, mode_ids)
        self.assertGreaterEqual(len(meta["verbs"]), 13)

    def test_endpoint_crud_probe_and_discovery(self):
        """Acceptance #3 + #4 (mock-backed)."""
        _, epid = self._ep("probe me", "openai_compat", self.world.openai_url)
        st, res = self.api("POST", f"/api/endpoints/{epid}/test")
        self.assertTrue(res["test"]["ok"], res["test"])
        st, res = self.api("GET", f"/api/endpoints/{epid}/models")
        self.assertIn("fixture-alpha", [m["id"] for m in res["models"]])
        # probe unregistered
        st, res = self.api("POST", "/api/endpoints/probe",
                           {"name": "x", "kind": "openai_compat",
                            "base_url": self.world.broken_url})
        self.assertFalse(res["test"]["ok"])
        self.assertIn("HTTP 500", res["test"]["detail"])
        # secrets never echoed
        _, res = self.api("GET", "/api/endpoints")
        self.assertTrue(all("api_key" not in e for e in res["endpoints"]))
        # delete
        st, _ = self.api("DELETE", f"/api/endpoints/{epid}")
        st, res = self.api("GET", "/api/endpoints")
        self.assertTrue(all(e["id"] != epid for e in res["endpoints"]))

    def test_two_agents_different_models_in_one_match(self):
        """Acceptance #5 + #6 (mock-backed)."""
        mid = self.make_match()
        st, res = self.api("GET", f"/api/matches/{mid}")
        models = set()
        for side in res["match"]["roster"].values():
            for a in side["agents"]:
                models.add(a["model"])
        self.assertEqual(models, {"fixture-alpha", "fixture-beta"})
        self.api("POST", f"/api/matches/{mid}/start")
        deadline = time.time() + 30
        status = None
        while time.time() < deadline:
            _, res = self.api("GET", f"/api/matches/{mid}")
            status = res["match"]["status"]
            if status in ("completed", "terminated"):
                break
            time.sleep(0.05)
        self.assertEqual(status, "completed")
        _, res = self.api("GET", f"/api/matches/{mid}/events")
        requested = {e["payload"]["model"] for e in res["events"]
                     if e["type"] == "model_request"}
        self.assertEqual(requested, {"fixture-alpha", "fixture-beta"})
        final_turn = max(e["turn"] for e in res["events"] if e["type"] == "turn_started")
        final_models = {e["payload"]["model"] for e in res["events"]
                        if e["type"] == "model_request" and e["turn"] == final_turn}
        self.assertEqual(final_models, requested)

    def test_native_tool_calls_reach_the_reducer_after_corrective_retry(self):
        _, endpoint = self._ep("tool provider", "openai_compat", self.world.openai_url)
        tool = {"type": "function", "function": {
            "name": "wait", "parameters": {"type": "object", "properties": {}}}}
        call = {"type": "function", "function": {"name": "wait", "arguments": "{}"}}
        self.world.script("fixture-beta", ['{"verb":"wait","params":{}}'])
        self.world.script("fixture-alpha", [
            {"content": None, "tool_calls": [call, call]},
            {"content": None, "tool_calls": [call]},
        ])
        scenario = self.ctx.db.get_scenario("sandbox_blank")["definition"]
        scenario = {**scenario, "id": "tool_round", "max_turns": 1}
        self.api("POST", "/api/scenarios", scenario)
        roster = {
            "purple": {"agents": [{
                "id": "tool_agent", "template_id": "agt_brass_guardian",
                "endpoint_id": endpoint, "model": "fixture-alpha",
                "protocol": "openai_tool_calls", "params": {"tools": [tool]},
            }]},
            "orange": {"agents": [{
                "id": "text_agent", "template_id": "agt_pip_hunter",
                "endpoint_id": endpoint, "model": "fixture-beta",
            }]},
        }
        _, created = self._preflight_create({
            "scenario_id": "tool_round", "roster": roster, "execution_mode": "live",
        })
        mid = created["match"]["id"]
        self.api("POST", f"/api/matches/{mid}/start")
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            _, result = self.api("GET", f"/api/matches/{mid}")
            if result["match"]["status"] == "completed":
                break
            time.sleep(0.05)
        self.assertEqual(result["match"]["status"], "completed")
        _, result = self.api("GET", f"/api/matches/{mid}/events")
        events = [e for e in result["events"] if e["actor"] == "tool_agent"]
        self.assertTrue(any(e["type"] == "action_accepted" and
                            e["payload"]["verb"] == "wait" for e in events), events)
        parses = [e["payload"] for e in events if e["type"] == "protocol_parse"]
        self.assertEqual([(p["parse_ok"], p["retry"]) for p in parses],
                         [(False, False), (True, True)])
        calls = [entry for entry in FakeOpenAIHandler.calls if entry["model"] == "fixture-alpha"]
        self.assertTrue(all(entry["params"].get("tools") == [tool] for entry in calls[-2:]))

    def test_competition_after_broken_schema9_upgrade(self):
        """Reopen a broken v9 database, then complete the real HTTP workflow
        using two scripted inference fixtures (not live model evidence)."""
        import sqlite3
        self.httpd.shutdown()
        self.httpd.server_close()
        self.ctx.db.close()
        self.db.set_setting("server", {"request_timeout_s": 1800, "turn_delay_ms": 0})
        self.db.create_match({"id": "historical-match", "title": "Preserve me"})
        with sqlite3.connect(self.db.path) as conn:
            conn.execute("DROP TABLE seasons")
            conn.execute("PRAGMA user_version=9")
        self.ctx, self.httpd, self.base = self._start_app(self.db.path)
        self.test_two_agents_different_models_in_one_match()
        self.assertEqual(self.ctx.db.get_match("historical-match")["title"], "Preserve me")
        self.assertEqual(self.ctx.db.get_setting("server")["request_timeout_s"], 1800)
        self.assertEqual(self.ctx.db.list_seasons(), [])
        completed = [m for m in self.ctx.db.list_matches()
                     if m["status"] == "completed"]
        self.assertEqual(len(completed), 1)
        mid = completed[0]["id"]
        events = self.ctx.db.get_events(mid)
        self.assertGreater(len(events), 0)
        self.httpd.shutdown()
        self.httpd.server_close()
        self.ctx.db.close()
        self.ctx, self.httpd, self.base = self._start_app(self.db.path)
        self.assertEqual(self.ctx.db.get_match(mid)["status"], "completed")
        self.assertEqual(self.ctx.db.get_events(mid), events)

    def test_model_responses_become_validated_actions(self):
        """Acceptance #7 (mock-backed): responses are converted into validated actions."""
        scripts = {
            "fixture-alpha": [json.dumps({"verb": "seal", "params": {"artifact": "sample_intel"}})],
            "fixture-beta": [json.dumps({"verb": "move", "params": {"to": "room_a"}})],
        }
        mid = self.make_match(scripts=scripts)
        self.api("POST", f"/api/matches/{mid}/start")
        deadline = time.time() + 30
        while time.time() < deadline:
            _, res = self.api("GET", f"/api/matches/{mid}")
            if res["match"]["status"] in ("completed", "terminated"):
                break
            time.sleep(0.05)
        _, res = self.api("GET", f"/api/matches/{mid}/events")
        accepted = [(e["payload"]["verb"], e["actor"]) for e in res["events"]
                    if e["type"] == "action_accepted"]
        self.assertIn(("seal", "guard_it"), accepted)
        self.assertIn(("move", "hunt_it"), accepted)

    def test_invalid_model_output_rejected_and_recorded(self):
        scripts = {
            "fixture-alpha": ["I am feeling chatty today, no JSON here"],
            "fixture-beta": [json.dumps({"verb": "shell", "params": {"cmd": "ls"}})],
        }
        mid = self.make_match(scripts=scripts)
        self.api("POST", f"/api/matches/{mid}/start")
        deadline = time.time() + 30
        while time.time() < deadline:
            _, res = self.api("GET", f"/api/matches/{mid}")
            if res["match"]["status"] in ("completed", "terminated"):
                break
            time.sleep(0.05)
        _, res = self.api("GET", f"/api/matches/{mid}/events")
        rejects = [e for e in res["events"] if e["type"] == "action_rejected"]
        self.assertTrue(rejects)
        # illegal verb never moves the world
        _, intel = self.api("GET", f"/api/matches/{mid}/intelligence")
        self.assertTrue(intel["state"]["artifacts"])

    def test_model_connection_failures_reported_clearly(self):
        """Acceptance #16 (v0.8.5): a dead endpoint is REJECTED at preflight
        with a clear message; in-match connection failures are recorded
        honestly and never suspend the model 'as a model failure' (D1)."""
        _, dead_ep = self._ep("dead endpoint", "openai_compat",
                              self.world.broken_url)
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "g",
                                   "endpoint_id": dead_ep, "model": "m", "params": {}}]},
            "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "h",
                                   "endpoint_id": dead_ep, "model": "m", "params": {}}]},
        }
        # preflight must refuse the dead endpoint clearly
        st, res = self.api("POST", "/api/preflight", {
            "scenario_id": "sandbox_blank", "roster": roster,
            "execution_mode": "live", "seed": 42,
            "budget": {"actions": 12, "tokens": 40000}})
        self.assertFalse(res["ready"])
        detail = "; ".join(c["detail"] for c in res["checks"] if not c["ok"])
        self.assertIn("unreachable", detail)
        # creation without preflight must also be refused
        st, res = self.api("POST", "/api/matches", {"scenario_id": "sandbox_blank",
                                                    "title": "errors", "roster": roster},
                           expect_error=True)
        self.assertIn(st, (400, 409))
        # in-match failures: a VALIDATED live match whose endpoint dies mid-run
        mid = self.make_match(title="endpoint dies mid match")
        self.world.openai.shutdown()      # pull the inference server out
        self.world.openai.server_close()
        self.api("POST", f"/api/matches/{mid}/start")
        deadline = time.time() + 25
        while time.time() < deadline:
            _, res = self.api("GET", f"/api/matches/{mid}")
            if res["match"]["status"] in ("completed", "terminated"):
                break
            time.sleep(0.05)
        _, res = self.api("GET", f"/api/matches/{mid}/events")
        errors = [e for e in res["events"] if e["type"] == "model_error"]
        self.assertTrue(errors, "connection failures must be recorded as model_error events")
        self.assertIn("fault_domain", errors[0]["payload"])
        self.assertNotEqual("model", errors[0]["payload"]["fault_domain"],
                            "transport faults must not be reported as model faults (D1)")
        suspends = [e for e in res["events"] if e["type"] == "agent_suspended"]
        self.assertTrue(suspends, "repeated endpoint failures suspend with an honest reason")
        self.assertIn("not a model failure", suspends[0]["payload"]["reason"])

    def test_pause_resume_terminate_reset(self):
        """Acceptance #15."""
        mid = self.make_match()
        self.api("POST", f"/api/matches/{mid}/start")
        time.sleep(1.5)
        st, res = self.api("POST", f"/api/matches/{mid}/pause")
        self.assertEqual(res["status"], "paused")
        _, res = self.api("GET", f"/api/matches/{mid}")
        self.assertEqual(res["match"]["status"], "paused")
        _, n1 = self.api("GET", f"/api/matches/{mid}/events")
        time.sleep(1.2)
        _, n2 = self.api("GET", f"/api/matches/{mid}/events")
        self.assertEqual(n1["events"][-1]["seq"], n2["events"][-1]["seq"],
                         "paused match must not advance")
        self.api("POST", f"/api/matches/{mid}/resume")
        self.api("POST", f"/api/matches/{mid}/terminate")
        deadline = time.time() + 10
        while time.time() < deadline:
            _, res = self.api("GET", f"/api/matches/{mid}")
            if res["match"]["status"] == "terminated":
                break
            time.sleep(0.05)
        self.assertEqual(res["match"]["status"], "terminated")
        self.api("POST", f"/api/matches/{mid}/reset")
        _, res = self.api("GET", f"/api/matches/{mid}")
        self.assertEqual(res["match"]["status"], "created")
        _, res = self.api("GET", f"/api/matches/{mid}/events")
        self.assertEqual(res["events"], [])

    def test_events_persisted_and_replayed(self):
        """Acceptance #12 + #13 (mock-backed)."""
        mid = self.make_match()
        self.api("POST", f"/api/matches/{mid}/start")
        deadline = time.time() + 30
        while time.time() < deadline:
            _, res = self.api("GET", f"/api/matches/{mid}")
            if res["match"]["status"] in ("completed", "terminated"):
                break
            time.sleep(0.05)
        _, res = self.api("GET", f"/api/matches/{mid}/events")
        self.assertGreater(len(res["events"]), 10)
        _, rep = self.api("GET", f"/api/matches/{mid}/replay?states=0")
        self.assertEqual(rep["log_integrity"]["intact"], True)
        self.assertEqual(rep["replay_integrity"]["mismatches"], [])

    def test_scoring_endpoint_after_completion(self):
        mid = self.make_match()
        self.api("POST", f"/api/matches/{mid}/start")
        deadline = time.time() + 30
        while time.time() < deadline:
            _, res = self.api("GET", f"/api/matches/{mid}")
            if res["match"]["status"] in ("completed", "terminated"):
                break
            time.sleep(0.05)
        _, res = self.api("GET", f"/api/matches/{mid}/score")
        self.assertIn("teams", res["score"])
        self.assertIn("agents", res["score"])

    def test_intelligence_viewer_operator_only(self):
        mid = self.make_match()
        self.api("POST", f"/api/matches/{mid}/start")
        time.sleep(1.0)
        _, res = self.api("GET", f"/api/matches/{mid}/intelligence")
        self.assertIn("state", res)
        self.assertIn("operator-only", res["note"])
        # decoy flag visible to operator
        self.assertTrue(any(a["authentic"] is False or a["authentic"] is True
                            for a in res["state"]["artifacts"].values()))

    def test_sse_stream_delivers_events(self):
        mid = self.make_match()
        # subscribe BEFORE starting
        got = []
        es = urllib.request.urlopen(f"{self.base}/api/events/stream?match_id={mid}", timeout=10)
        import threading
        def reader():
            try:
                buf = b""
                while len(got) < 3:
                    chunk = es.read1(4096) or b""
                    if not chunk:
                        break
                    buf += chunk
                    while b"\n\n" in buf:
                        block, buf = buf.split(b"\n\n", 1)
                        if block.startswith(b"event: arena"):
                            for line in block.split(b"\n"):
                                if line.startswith(b"data: "):
                                    got.append(json.loads(line[6:]))
            except Exception:
                pass
        t = threading.Thread(target=reader, daemon=True)
        t.start()
        time.sleep(0.4)
        self.api("POST", f"/api/matches/{mid}/start")
        t.join(timeout=15)
        es.close()
        self.assertTrue(got, "SSE client must receive arena events")
        self.assertTrue(any(e["type"] == "match_started" for e in got))

    def test_scenario_crud_validate_import(self):
        st, res = self.api("POST", "/api/scenarios", {
            "definition": {"id": "api_board", "name": "API Board", "mode": "sandbox",
                           "seed": 7, "max_turns": 5,
                           "teams": {"purple": {"name": "P"}, "orange": {"name": "O"}},
                           "world": {"locations": [{"id": "a", "name": "A", "connections": ["b"]},
                                                   {"id": "b", "name": "B", "connections": ["a"]}],
                                     "artifacts": []},
                           "agents": [{"id": "pa", "team": "purple", "role": "wildcard",
                                       "start_location": "a",
                                       "permitted_actions": ["wait"],
                                       "budget": {"actions": 5, "tokens": 1000}},
                                      {"id": "oa", "team": "orange", "role": "wildcard",
                                       "start_location": "b",
                                       "permitted_actions": ["wait"],
                                       "budget": {"actions": 5, "tokens": 1000}}],
                           "objectives": []}})
        self.assertEqual(st, 200)
        # invalid update must be refused
        st, res = self.api("PUT", "/api/scenarios/api_board", {
            "definition": {"id": "api_board", "mode": "nope", "seed": 7}}, expect_error=True)
        self.assertEqual(st, 400)
        # duplicate + delete
        self.api("POST", "/api/scenarios/api_board/duplicate")
        st, res = self.api("GET", "/api/scenarios")
        self.assertTrue(any(s["id"].startswith("scen_") for s in res["scenarios"]))

    def test_agent_template_crud_duplicate_import_export(self):
        """Acceptance: agent templates manageable via UI API."""
        st, res = self.api("POST", "/api/agents", {
            "definition": {"id": "agt_api_test", "name": "API agent", "role": "hunter",
                           "persona": "p", "strategy": "s",
                           "permitted_actions": ["wait"],
                           "budget": {"actions": 5, "tokens": 1000},
                           "memory": {"match_local": True, "persistent": False}}})
        self.assertEqual(st, 200)
        st, res = self.api("POST", "/api/agents/agt_api_test/duplicate")
        dup = res["agent"]["id"]
        self.assertNotEqual(dup, "agt_api_test")
        st, res = self.api("GET", "/api/agents/agt_api_test/export")
        self.assertIn("agent", res)
        self.assertEqual(res["agent"]["role"], "hunter")
        st, res = self.api("POST", "/api/agents/import", res)
        self.assertEqual(st, 200)
        st, _ = self.api("DELETE", f"/api/agents/{dup}")
        st, _ = self.api("DELETE", "/api/agents/agt_api_test")

    def test_lessons_require_falsifier_and_approval(self):
        st, res = self.api("POST", "/api/lessons",
                           {"agent_id": "agt_pip_hunter", "line": "Seal early.",
                            "falsifier": ""}, expect_error=True)
        self.assertEqual(st, 400)  # falsifier required
        st, res = self.api("POST", "/api/lessons",
                           {"agent_id": "agt_pip_hunter", "line": "Seal early.",
                            "falsifier": "an unsealed artifact got captured"})
        lid = res["lesson_id"]
        _, res = self.api("GET", "/api/lessons")
        self.assertFalse(any(l["id"] == lid for l in res["lessons"]))  # unapproved hidden
        self.api("POST", f"/api/lessons/{lid}/approve")
        _, res = self.api("GET", "/api/lessons")
        self.assertTrue(any(l["id"] == lid for l in res["lessons"]))
        self.api("DELETE", f"/api/lessons/{lid}")

    def test_settings_persist(self):
        self.api("PUT", "/api/settings", {"server": {"turn_delay_ms": 123}})
        _, res = self.api("GET", "/api/settings")
        self.assertEqual(res["settings"]["server"]["turn_delay_ms"], 123)

    def test_twinforge_endpoint(self):
        mid = self.make_match()
        self.api("POST", f"/api/matches/{mid}/start")
        deadline = time.time() + 30
        while time.time() < deadline:
            _, res = self.api("GET", f"/api/matches/{mid}")
            if res["match"]["status"] in ("completed", "terminated"):
                break
            time.sleep(0.05)
        st, res = self.api("POST", f"/api/matches/{mid}/twinforge")
        self.assertIn("twin_match_id", res)
        _, res2 = self.api("GET", f"/api/matches/{res['twin_match_id']}")
        self.assertEqual(res2["match"]["kind"], "twinforge")

    def test_jsonl_export(self):
        mid = self.make_match()
        self.api("POST", f"/api/matches/{mid}/start")
        time.sleep(1.2)
        self.api("POST", f"/api/matches/{mid}/terminate")
        _, res = self.api("GET", f"/api/matches/{mid}/export")
        self.assertIn("jsonl", res)
        lines = [json.loads(l) for l in res["jsonl"].splitlines()]
        self.assertTrue(all("hash" in l for l in lines))

    def test_configs_survive_restart(self):
        """Acceptance #18: configurations survive application restarts."""
        _, epid = self._ep("survivor", "openai_compat", self.world.openai_url)
        self.api("POST", "/api/agents", {
            "definition": {"id": "agt_survivor", "name": "Survivor", "role": "ghost",
                           "permitted_actions": ["wait"],
                           "budget": {"actions": 5, "tokens": 500}}})
        # stop the app; reopen the same db file in a new context
        self.httpd.shutdown()
        self.httpd.server_close()
        self.ctx.db.close()
        ctx2, httpd2, base2 = self._start_app(self.db.path)
        try:
            req = urllib.request.Request(base2 + "/api/endpoints")
            with urllib.request.urlopen(req, timeout=10) as r:
                eps = json.loads(r.read())["endpoints"]
            self.assertTrue(any(e["name"] == "survivor" for e in eps))
            req = urllib.request.Request(base2 + "/api/agents")
            with urllib.request.urlopen(req, timeout=10) as r:
                ags = json.loads(r.read())["agents"]
            self.assertTrue(any(a["id"] == "agt_survivor" for a in ags))
        finally:
            httpd2.shutdown()
            httpd2.server_close()
            ctx2.db.close()


if __name__ == "__main__":
    unittest.main()
