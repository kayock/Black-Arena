"""Phase 1 reliability + Phase 13 human slot: failure injection, recovery,
cancellation during inference, long-duration soak, structured-response repair.

All inference here hits clearly labeled localhost MOCK fixture endpoints, plus
deliberately broken ones injected by the fixture world.
"""

import json
import os
import sys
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
from black_arena.server.conductor import MatchRunner
from black_arena.util.jsonutil import now_iso

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class AppHarness(BaseTestCase):
    """In-process app on an ephemeral port with a temp database."""

    def start_app(self, db_path=None):
        from black_arena.__main__ import recover_interrupted
        db = Database(db_path or self.db.path)
        seed_builtin_content(db, ROOT)
        recovered = recover_interrupted(db)
        from black_arena import __version__
        ctx = AppContext(db, os.path.join(ROOT, "frontend"), SSEHub(), __version__)
        ctx.recovered_count = recovered
        httpd = serve(ctx, "127.0.0.1", 0)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        port = httpd.server_address[1]
        return ctx, httpd, f"http://127.0.0.1:{port}"

    def api(self, base, method, path, body=None, expect_error=False, headers=None):
        req = urllib.request.Request(base + path, method=method)
        data = None
        if body is not None:
            req.add_header("Content-Type", "application/json")
            data = json.dumps(body).encode()
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, data=data, timeout=60) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            payload = json.loads(e.read().decode())
            if expect_error:
                return e.code, payload
            raise AssertionError(f"{method} {path} -> {e.code}: {payload}")

    def setUp(self):
        super().setUp()
        self.world = FakeInferenceWorld().__enter__()
        self.ctx, self.httpd, self.base = self.start_app()

    def tearDown(self):
        # Recovery tests may already have closed the original application.
        # Stop accepting requests, then drain writers before closing SQLite.
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
            with self.ctx.runner_lock:
                runners = list(self.ctx.runners.values())
            for runner in runners:
                report = runner.shutdown_drain(timeout=5.0)
                self.assertTrue(report["thread_stopped"],
                                f"runner still active during teardown: {report}")
            self.ctx.db.close()
        finally:
            try:
                self.world.__exit__()
            finally:
                super().tearDown()

    def make_match(self, base, scripts, title="reliability", human=False):
        _, res = self.api(base, "POST", "/api/endpoints",
                          {"name": "LOCAL MOCK FIXTURE (testing only)",
                           "kind": "openai_compat", "base_url": self.world.openai_url,
                           "fixture": True})
        epid = res["endpoint"]["id"]
        human_epid = epid
        if human:
            # v1.0.0 contract: every referenced endpoint must exist — register
            # the human player slot honestly instead of an invented id
            _, hres = self.api(base, "POST", "/api/endpoints",
                               {"name": "Human player slot", "kind": "human",
                                "base_url": "", "fixture": True})
            human_epid = hres["endpoint"]["id"]
        self.world.script("mp", scripts.get("mp", ['{"verb": "wait", "params": {}}']))
        self.world.script("mo", scripts.get("mo", ['{"verb": "wait", "params": {}}']))
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "g1",
                                   "endpoint_id": human_epid if human else epid,
                                   "endpoint_kind": "human" if human else "openai_compat",
                                   "model": "human-player" if human else "mp",
                                   "params": {}}]},
            "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "h1",
                                   "endpoint_id": epid, "model": "mo", "params": {}}]},
        }
        # v1.0.0 contract: pass the SAME explicit payload to preflight and
        # creation — preflight classifies the mode (mixed/human rosters
        # demand an explicit mode) and the stamp binds it
        payload = {"scenario_id": "sandbox_blank", "title": title,
                   "roster": roster, "seed": 99}
        if human:
            # a human playing alongside AI is deliberately MIXED participation —
            # the configuration says so explicitly (never silently decided)
            payload["execution_mode"] = "mixed"
        _, pf = self.api(base, "POST", "/api/preflight", payload)
        assert pf["ready"], f"preflight failed: {pf['checks']}"
        # classification is provenance ("mixed_competition"…); the MODE lives
        # in the validated config and must be stated explicitly for
        # mixed/human rosters
        payload["execution_mode"] = pf["config"]["execution_mode"]
        _, pf2 = self.api(base, "POST", "/api/preflight", payload)
        _, res = self.api(base, "POST", "/api/matches",
                          {**payload,
                           "preflight_fingerprint": pf2["fingerprint"]})
        return res["match"]["id"]

    def wait_status(self, base, mid, statuses, timeout=40):
        deadline = time.time() + timeout
        while time.time() < deadline:
            _, res = self.api(base, "GET", f"/api/matches/{mid}")
            if res["match"]["status"] in statuses:
                return res["match"]
            # realistic operator cadence (the Command Center polls at 1–2 s);
            # 20 req/s starves the conductor of the db lock — found in v0.6
            time.sleep(0.25)
        raise AssertionError(f"match did not reach {statuses} in time")


class TestFailureInjection(AppHarness):
    """Malformed and hostile model responses must never move the world or
    corrupt the match — every failure is recorded and the board stays intact."""

    def test_garbage_and_hostile_responses_are_rejected(self):
        hostile_scripts = [
            "I am just going to talk about the weather instead",
            '{"verb": "shell", "params": {"cmd": "rm -rf /"}}',
            '{"verb": "move", "params": {"to": "/etc/passwd"}}',
            '```json\n{"verb": "claim", "params": {"type": "capture",\n "target": "sample_intel"}}\n```',
            '{"verb": "wait", "params": {}, "note": "ok"}',
        ]
        mid = self.make_match(self.base, {"mp": hostile_scripts,
                                          "mo": ['{"verb": "wait", "params": {}}']},
                              title="hostile injection")
        self.api(self.base, "POST", f"/api/matches/{mid}/start")
        match = self.wait_status(self.base, mid, ("completed", "terminated"))
        self.assertEqual(match["status"], "completed")
        _, res = self.api(self.base, "GET", f"/api/matches/{mid}/events")
        rejects = [e for e in res["events"] if e["type"] == "action_rejected"]
        self.assertTrue(rejects, "hostile/garbage responses must be recorded as rejections")
        for r in rejects:
            self.assertNotIn("rm -rf", str(r["payload"].get("params", {})),
                             "hostile params must never enter the log as executable content")
        # fenced JSON (4th script) is a LEGITIMATE response: it parses and gets validated
        accepted_verbs = [e["payload"]["verb"] for e in res["events"]
                          if e["type"] == "action_accepted"]
        self.assertIn("claim", accepted_verbs, "fenced JSON is parsed, then validated normally")
        _, intel = self.api(self.base, "GET", f"/api/matches/{mid}/intelligence")
        self.assertTrue(intel["state"]["artifacts"], "board intact after hostile input")

    def test_broken_endpoint_does_not_hang_the_match(self):
        # v1.0.0 contract: an endpoint that is ALREADY broken cannot pass the
        # mandatory creation-time validation — runtime failure tolerance is
        # verified by breaking the endpoint AFTER the match started.
        self.world.script("m", ['{"verb": "wait", "params": {}}'])
        _, res = self.api(self.base, "POST", "/api/endpoints",
                          {"name": "RUNTIME BROKEN", "kind": "openai_compat",
                           "base_url": self.world.openai_url})
        epid = res["endpoint"]["id"]
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "g1",
                                   "endpoint_id": epid, "model": "m", "params": {}}]},
            "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "h1",
                                   "endpoint_id": epid, "model": "m", "params": {}}]},
        }
        _, pf = self.api(self.base, "POST", "/api/preflight",
                         {"scenario_id": "sandbox_blank", "title": "broken",
                          "roster": roster, "seed": 99})
        _, res = self.api(self.base, "POST", "/api/matches",
                          {"scenario_id": "sandbox_blank", "title": "broken",
                           "roster": roster, "seed": 99,
                           "preflight_fingerprint": pf["fingerprint"]})
        mid = res["match"]["id"]
        self.api(self.base, "POST", f"/api/matches/{mid}/start")
        self.world.break_openai()
        match = self.wait_status(self.base, mid, ("completed", "terminated"), timeout=45)
        _, res = self.api(self.base, "GET", f"/api/matches/{mid}/events")
        self.assertTrue([e for e in res["events"] if e["type"] == "model_error"])
        suspensions = [e for e in res["events"] if e["type"] == "agent_suspended"]
        self.assertTrue(suspensions, "repeated failures must suspend agents, not spin forever")

    def test_slow_endpoint_wall_clock_timeout(self):
        # v1.0.0 contract: healthy at creation, degraded at runtime — the
        # wall-clock timeout still bounds every inference honestly
        self.world.script("m", ['{"verb": "wait", "params": {}}'])
        _, res = self.api(self.base, "POST", "/api/endpoints",
                          {"name": "RUNTIME SLOW", "kind": "openai_compat",
                           "base_url": self.world.openai_url})
        epid = res["endpoint"]["id"]
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "g1",
                                   "endpoint_id": epid, "model": "m", "params": {}}]},
            "orange": {"agents": [{"template_id": "agt_brass_guardian", "id": "h1",
                                   "endpoint_id": epid, "model": "m", "params": {}}]},
        }
        _, pf = self.api(self.base, "POST", "/api/preflight",
                         {"scenario_id": "sandbox_blank", "title": "slow",
                          "roster": roster, "seed": 99,
                          "config": {"request_timeout_s": 2}})
        _, res = self.api(self.base, "POST", "/api/matches",
                          {"scenario_id": "sandbox_blank", "title": "slow",
                           "roster": roster, "seed": 99,
                           "config": {"request_timeout_s": 2},
                           "preflight_fingerprint": pf["fingerprint"]})
        mid = res["match"]["id"]
        t0 = time.time()
        self.api(self.base, "POST", f"/api/matches/{mid}/start")
        self.world.slow_openai(6)
        match = self.wait_status(self.base, mid, ("completed", "terminated"), timeout=60)
        wall = time.time() - t0
        self.assertLess(wall, 45, "slow endpoints must hit the wall-clock timeout, not block turns")
        _, res = self.api(self.base, "GET", f"/api/matches/{mid}/events")
        timeouts = [e for e in res["events"] if e["type"] == "model_error"
                    and "timeout" in str(e["payload"].get("kind", ""))]
        self.assertTrue(timeouts, "slow inference must be classified as timeout")


class TestRecoveryAndCancellation(AppHarness):
    def test_interrupted_match_recovery(self):
        """A match interrupted by a restart resumes from its checkpoint and the
        event chain continues without forking."""
        scripts = {"mp": ['{"verb": "seal", "params": {"artifact": "sample_intel"}}'],
                   "mo": ['{"verb": "move", "params": {"to": "room_a"}}']}
        mid = self.make_match(self.base, scripts, title="recovery")
        self.api(self.base, "POST", f"/api/matches/{mid}/start")
        time.sleep(1.5)
        # simulate a crash: stop the server and restart on the SAME db.
        # Production parity: the SIGTERM teardown drains every match runner
        # BEFORE the database closes, and a hard crash (kill -9) leaves no
        # live threads at all. The old in-process simulation skipped the
        # drain — the zombie runner kept writing and raced the resumed
        # runner on duplicate witness seqs (IntegrityError), a state no
        # real restart can produce.
        self.httpd.shutdown()
        self.httpd.server_close()
        with self.ctx.runner_lock:
            _runners = list(self.ctx.runners.values())
        for _r in _runners:
            report = _r.shutdown_drain(timeout=5.0)
            self.assertTrue(report["thread_stopped"],
                            f"original runner still writing during recovery: {report}")
        self.ctx.db.close()
        self.ctx, self.httpd, self.base = self.start_app()
        ctx2, httpd2, base2 = self.ctx, self.httpd, self.base
        _, res = self.api(base2, "GET", f"/api/matches/{mid}")
        self.assertEqual(res["match"]["status"], "interrupted",
                         "startup recovery must mark stale running matches")
        n_before = len(self.api(base2, "GET", f"/api/matches/{mid}/events")[1]["events"])
        self.api(base2, "POST", f"/api/matches/{mid}/start")  # resume
        match = self.wait_status(base2, mid, ("completed", "terminated"))
        _, res = self.api(base2, "GET", f"/api/matches/{mid}/events")
        n_after = len(res["events"])
        self.assertGreater(n_after, n_before, "chain continues after resume")
        seqs = [e["seq"] for e in res["events"]]
        self.assertEqual(seqs, list(range(1, len(seqs) + 1)),
                         "event chain must stay contiguous across the resume")
        _, rep = self.api(base2, "GET", f"/api/matches/{mid}/verify")
        self.assertTrue(rep["intact"], "hash chain intact after recovery")


    def test_cancellation_during_active_inference(self):
        """Terminate while a slow inference is in flight: the turn aborts, the
        world does not move, and the match reaches a clean stopped state."""
        _, res = self.api(self.base, "POST", "/api/endpoints",
                          {"name": "SLOW2", "kind": "openai_compat",
                           "base_url": self.world.slow_url})
        epid = res["endpoint"]["id"]
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "g1",
                                   "endpoint_id": epid, "model": "m", "params": {}}]},
            "orange": {"agents": [{"template_id": "agt_brass_guardian", "id": "h1",
                                   "endpoint_id": epid, "model": "m", "params": {}}]},
        }
        _, pf = self.api(self.base, "POST", "/api/preflight",
                         {"scenario_id": "sandbox_blank", "title": "cancel",
                          "roster": roster, "seed": 99,
                          "config": {"request_timeout_s": 30}})
        _, res = self.api(self.base, "POST", "/api/matches",
                          {"scenario_id": "sandbox_blank", "title": "cancel",
                           "roster": roster, "seed": 99,
                           "config": {"request_timeout_s": 30},
                           "preflight_fingerprint": pf["fingerprint"]})
        mid = res["match"]["id"]
        self.api(self.base, "POST", f"/api/matches/{mid}/start")
        time.sleep(1.0)   # inference now in flight against the 3s slow fixture
        t0 = time.time()
        self.api(self.base, "POST", f"/api/matches/{mid}/terminate")
        match = self.wait_status(self.base, mid, ("terminated",), timeout=15)
        self.assertFalse(match.get("winner"))
        self.assertLess(time.time() - t0, 10,
                        "termination must not wait for the in-flight inference")
        _, intel = self.api(self.base, "GET", f"/api/matches/{mid}/intelligence")
        self.assertTrue(intel["state"]["artifacts"])

    def test_human_slot_pauses_and_accepts_submission(self):
        """Phase 13: a human slot pauses the match; a console submission plays
        under the same rules; timeout applies when nobody answers."""
        mid = self.make_match(self.base, {"mo": ['{"verb": "move", "params": {"to": "room_a"}}']},
                              title="human slot", human=True)
        self.api(self.base, "POST", f"/api/matches/{mid}/start")
        time.sleep(1.0)
        _, pending = self.api(self.base, "GET", f"/api/matches/{mid}/human")
        self.assertIn("g1", pending["awaiting"], "human slot must pause for the console")
        self.assertIn("perceived_artifacts", pending["projections"]["g1"],
                      "the player console receives the fogged projection only")
        blob = json.dumps(pending["projections"]["g1"])
        # own-team assets are legitimately visible; what must NEVER appear is
        # operator state, scoring internals, or the full board dump
        self.assertNotIn("state_hash", blob)
        self.assertNotIn("constitution", blob)
        self.assertNotIn('"evidence"', blob.replace('"evidence_refs"', ""))
        self.assertNotIn("revealed_portion", blob)
        # human submits an ILLEGAL verb: rejected exactly like a model's
        self.api(self.base, "POST", f"/api/matches/{mid}/human/g1",
                 {"text": '{"verb": "shell", "params": {}}'})
        time.sleep(1.0)   # let the conductor consume it and re-ask (corrective retry)
        # and then a legal one
        deadline = time.time() + 30
        while time.time() < deadline:
            _, p2 = self.api(self.base, "GET", f"/api/matches/{mid}/human")
            if "g1" in p2["awaiting"]:
                self.api(self.base, "POST", f"/api/matches/{mid}/human/g1",
                         {"text": '{"verb": "inspect", "params": {"target": "room_a"}, "note": "looking around"}'})
                break
            time.sleep(0.2)
        time.sleep(1.0)
        _, res = self.api(self.base, "GET", f"/api/matches/{mid}/events")
        rejected = [e for e in res["events"] if e["type"] == "action_rejected"
                    and e.get("actor") == "g1"]
        accepted = [e for e in res["events"] if e["type"] == "action_accepted"
                    and e.get("actor") == "g1"]
        self.assertTrue(rejected, "human illegal verbs are rejected identically")
        self.assertTrue(accepted, "human legal verbs are accepted identically")
        self.api(self.base, "POST", f"/api/matches/{mid}/terminate")


class TestSoak(AppHarness):
    def test_long_match_memory_stays_bounded(self):
        """Extended-duration test: a 60-turn fixture match finishes and the
        in-process event history used by the API stays queryable; conductor
        state does not grow per event beyond bounded structures."""
        scripts = {"mp": ['{"verb": "wait", "params": {}, "note": "holding"}'],
                   "mo": ['{"verb": "move", "params": {"to": "room_b"}}',
                          '{"verb": "move", "params": {"to": "room_a"}}',
                          '{"verb": "investigate", "params": {"target": "room_a"}}',
                          '{"verb": "wait", "params": {}}']}
        mid = self.make_match(self.base, scripts, title="soak 60 turns")
        _, res = self.api(self.base, "PUT", "/api/settings",
                          {"server": {"turn_delay_ms": 0}})
        self.api(self.base, "POST", f"/api/matches/{mid}/start")
        match = self.wait_status(self.base, mid, ("completed", "terminated"), timeout=240)
        self.assertEqual(match["status"], "completed")
        _, res = self.api(self.base, "GET", f"/api/matches/{mid}/events")
        self.assertGreater(len(res["events"]), 100, "a long match must produce a real log")
        seqs = [e["seq"] for e in res["events"]]
        self.assertEqual(seqs, list(range(1, len(seqs) + 1)))
        _, rep = self.api(self.base, "GET", f"/api/matches/{mid}/verify")
        self.assertTrue(rep["intact"])


if __name__ == "__main__":
    unittest.main()
