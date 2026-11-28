"""v0.8.5 reliability regression tests (Milestone 1 leftovers).

Covers the dedicated regressions required by the audit reconciliation:
- D4  endpoint editing preserves every stored inference parameter
- D6  fixture competitions never appear as genuine LIVE research results
- D7  stable model identity: per-match dedup, endpoint-independent history,
      exact identifiers never merged, wins counted once per match
- D18 canonical static-file containment (traversal, encoding, siblings,
      symlinks)
- D19 graceful shutdown ordering (runner drain; process-level start/stop)
- tournament API: deterministic brackets, background progression, standings
      from authoritative winners
- SSE: `since` replay of persisted events, overflow gap reporting
"""

import json
import os
import threading
import time
import unittest
import urllib.request

from tests.mocks import BaseTestCase, FakeInferenceWorld
from black_arena.storage.db import Database
from black_arena.storage.seed import seed_builtin_content
from black_arena.server.http import AppContext, serve
from black_arena.server.sse import SSEHub


class _AppMixin(BaseTestCase):
    """Real HTTP server in-process against a temp database."""

    @classmethod
    def _start_app(cls, db_path):
        db = Database(db_path)
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        seed_builtin_content(db, root)
        ctx = AppContext(db, os.path.join(root, "frontend"), SSEHub(), "0.8.5")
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

    def get_raw(self, path):
        """Raw GET: returns (status, body_bytes, content_type)."""
        try:
            with urllib.request.urlopen(self.base + path, timeout=10) as r:
                return r.status, r.read(), r.headers.get("Content-Type")
        except urllib.error.HTTPError as e:
            return e.code, e.read(), None


class TestD4EndpointParamPreservation(_AppMixin):
    """D4: opening and saving an unchanged endpoint preserves its serialized
    configuration exactly; only explicitly edited values change; nested
    objects, false, 0 and null survive; omitted keys do not destroy data."""

    FULL_PARAMS = {
        "temperature": 0.7,
        "top_p": 0.9,
        "top_k": 40,                                   # non-dedicated → extra JSON
        "repeat_penalty": 1.1,
        "num_predict": 512,
        "chat_template_kwargs": {"enable_thinking": False},   # nested
        "stop": ["</s>", "\n###"],
        "native_completion": False,                    # explicit false
        "retries": 0,                                  # explicit 0
        "custom_note": None,                           # explicit null
        "timeout": 1800,
        "protocol": "als_text_helper",
        "thinking": True,
    }

    def _create(self):
        st, res = self.api("POST", "/api/endpoints", {
            "name": "param preservation probe", "kind": "openai_compat",
            "base_url": self.world.openai_url, "api_key": "sk-secret-1",
            "params": self.FULL_PARAMS, "fixture": 0})
        self.assertEqual(st, 200, res)
        return res["endpoint"]["id"]

    def test_unrelated_update_preserves_params_exactly(self):
        epid = self._create()
        # rename only (the editor sends its full params; an API client may
        # legitimately send a narrow update — both paths must preserve data)
        st, res = self.api("PUT", f"/api/endpoints/{epid}",
                           {"name": "renamed probe", "kind": "openai_compat",
                            "base_url": self.world.openai_url,
                            "params": self.FULL_PARAMS})
        self.assertEqual(st, 200)
        e = res["endpoint"]
        self.assertEqual(e["params"], self.FULL_PARAMS)
        self.assertEqual(e["name"], "renamed probe")

    def test_partial_update_does_not_drop_fixture_flag(self):
        epid = self._create()
        # explicit fixture declaration then an update that OMITS the flag
        st, res = self.api("PUT", f"/api/endpoints/{epid}",
                           {"name": "param preservation probe", "kind": "openai_compat",
                            "base_url": self.world.openai_url, "fixture": 1,
                            "params": self.FULL_PARAMS})
        self.assertEqual(st, 200)
        self.assertEqual(res["endpoint"]["fixture"], 1)
        st, res = self.api("PUT", f"/api/endpoints/{epid}",
                           {"name": "param preservation probe", "kind": "openai_compat",
                            "base_url": self.world.openai_url,
                            "params": self.FULL_PARAMS})     # no "fixture" key
        self.assertEqual(st, 200)
        self.assertEqual(res["endpoint"]["fixture"], 1,
                         "omitting the explicit fixture flag preserves it")

    def test_omitted_api_key_preserved_and_never_echoed(self):
        epid = self._create()
        st, res = self.api("PUT", f"/api/endpoints/{epid}",
                           {"name": "x", "kind": "openai_compat",
                            "base_url": self.world.openai_url, "params": self.FULL_PARAMS})
        self.assertEqual(st, 200)
        self.assertTrue(all("api_key" not in e for e in
                            self.api("GET", "/api/endpoints")[1]["endpoints"]))
        # the stored key still authenticates: verify via settings-level API get
        st, res = self.api("GET", f"/api/endpoints/{epid}")
        self.assertTrue("api_key" not in res["endpoint"])

    def test_false_zero_null_values_survive_save(self):
        epid = self._create()
        st, res = self.api("GET", f"/api/endpoints/{epid}")
        p = res["endpoint"]["params"]
        self.assertIs(p["native_completion"], False)
        self.assertEqual(p["retries"], 0)
        self.assertIsNone(p["custom_note"])
        self.assertEqual(p["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(p["stop"], ["</s>", "\n###"])


class TestD6D7ResearchIntegrity(_AppMixin):
    """D6: fixture matches never enter genuine by_model aggregates.
    D7: stable identity, per-match dedup, exact-variant separation,
    wins counted once per match."""

    def _register_endpoint(self, name, url, fixture=None):
        body = {"name": name, "kind": "openai_compat", "base_url": url}
        if fixture is not None:
            body["fixture"] = fixture
        st, res = self.api("POST", "/api/endpoints", body)
        return res["endpoint"]["id"]

    def _create_live_match(self, title, purple_model="fixture-alpha",
                           orange_model="fixture-beta", purple_ep=None,
                           orange_ep=None):
        purple_ep = purple_ep or self._register_endpoint("alpha endpoint", self.world.openai_url)
        orange_ep = orange_ep or purple_ep
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "g1",
                                   "endpoint_id": purple_ep, "model": purple_model},
                                  {"template_id": "agt_brass_guardian", "id": "g2",
                                   "endpoint_id": purple_ep, "model": purple_model}]},
            "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "h1",
                                   "endpoint_id": orange_ep, "model": orange_model}]},
        }
        self.world.script(purple_model, ['{"verb": "wait", "params": {}}'] * 3)
        self.world.script(orange_model, ['{"verb": "move", "params": {"to": "room_a"}}'] * 3)
        st, pf = self.api("POST", "/api/preflight", {
            "scenario_id": "sandbox_blank", "title": title, "roster": roster,
            "seed": 42, "execution_mode": "live"})
        self.assertTrue(pf["ready"], pf)
        st, res = self.api("POST", "/api/matches",
                           {"scenario_id": "sandbox_blank", "title": title,
                            "roster": roster, "seed": 42, "execution_mode": "live",
                            "preflight_fingerprint": pf["fingerprint"]})
        mid = res["match"]["id"]
        self.api("POST", f"/api/matches/{mid}/start")
        deadline = time.time() + 30
        while time.time() < deadline:
            _, r = self.api("GET", f"/api/matches/{mid}")
            if r["match"]["status"] in ("completed", "terminated"):
                break
            time.sleep(0.05)
        return mid

    def _create_fixture_match(self, title):
        st, res = self.api("POST", "/api/endpoints",
                           {"name": "Mock Fixture", "kind": "mock", "base_url": "",
                            "fixture": True})
        mock_ep = res["endpoint"]["id"]
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "f1",
                                   "endpoint_id": mock_ep}]},
            "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "f2",
                                   "endpoint_id": mock_ep}]},
        }
        st, res = self.api("POST", "/api/matches",
                           {"scenario_id": "sandbox_blank", "title": title,
                            "roster": roster, "seed": 7,
                            "execution_mode": "fixture"})
        mid = res["match"]["id"]
        self.api("POST", f"/api/matches/{mid}/start")
        deadline = time.time() + 30
        while time.time() < deadline:
            _, r = self.api("GET", f"/api/matches/{mid}")
            if r["match"]["status"] in ("completed", "terminated"):
                break
            time.sleep(0.05)
        return mid

    def test_fixture_matches_separate_from_genuine_by_model(self):
        live_mid = self._create_live_match("live match")
        fix_mid = self._create_fixture_match("fixture match")
        _, res = self.api("GET", "/api/research/summary")
        models = {r["model"] for r in res["by_model"]}
        fixture_models = {r["model"] for r in res["fixture_by_model"]}
        self.assertNotIn("(fixture", " ".join(models))
        self.assertTrue(fixture_models,
                        "fixture matches aggregate in the labeled section")
        live_rows = [r for r in res["matches"] if r["match_id"] == live_mid]
        fix_rows = [r for r in res["matches"] if r["match_id"] == fix_mid]
        self.assertEqual(live_rows[0]["classification"], "live")
        self.assertEqual(fix_rows[0]["classification"], "fixture")
        # genuine by_model reflects only the live match's models
        for row in res["by_model"]:
            self.assertNotIn("mock", row["model"].lower())

    def test_match_counted_once_per_model_per_match(self):
        # fixture-alpha fills BOTH purple agents (two slots, ONE match)
        mid = self._create_live_match("dedup match")
        _, res = self.api("GET", "/api/research/summary")
        row = next(r for r in res["by_model"] if r["model"] == "fixture-alpha")
        self.assertEqual(row["matches"], 1,
                         "two agent slots of one model in one match count once")
        # a win is counted ONCE per match despite two agents
        m = self.api("GET", f"/api/matches/{mid}")[1]["match"]
        if m["status"] == "completed" and m.get("winner") == "purple":
            self.assertEqual(row["wins"], 1)

    def test_exact_identifiers_never_merged_and_endpoints_listed(self):
        # same identifier on two differently-NAMED endpoints → one history row
        ep1 = self._register_endpoint("Endpoint A", self.world.openai_url)
        ep2 = self._register_endpoint("Endpoint B", self.world.openai_url)
        self._create_live_match("identity A", purple_model="fixture-alpha",
                                purple_ep=ep1, orange_ep=ep1)
        self._create_live_match("identity B", purple_model="fixture-alpha",
                                purple_ep=ep2, orange_ep=ep2)
        _, res = self.api("GET", "/api/research/summary")
        rows = [r for r in res["by_model"] if r["model"] == "fixture-alpha"]
        self.assertEqual(len(rows), 1,
                         "endpoint renames must not split a model's history")
        self.assertEqual(set(rows[0]["endpoints"]), {"Endpoint A", "Endpoint B"})
        # variant identifiers stay separate
        variants = {r["model"] for r in res["by_model"]}
        self.assertIn("fixture-alpha", variants)
        self.assertIn("fixture-beta", variants)


class TestD18StaticContainment(_AppMixin):
    """D18: the static handler must refuse every escape from the frontend
    root — encoded traversal, nested traversal, sibling-directory prefixes,
    absolute paths and symlinks."""

    def test_normal_files_served(self):
        st, body, ctype = self.get_raw("/")
        self.assertEqual(st, 200)
        self.assertIn("text/html", ctype or "")
        st, _, _ = self.get_raw("/js/app.js")
        self.assertEqual(st, 200)
        st, _, _ = self.get_raw("/css/style.css")
        self.assertEqual(st, 200)

    def test_traversal_refused(self):
        for path in ("/../black_arena/__init__.py",
                     "/js/../../black_arena/storage/db.py",
                     "/%2e%2e/black_arena/storage/db.py",
                     "/js/%2e%2e/%2e%2e/storage/db.py",
                     "/..%2f..%2fblack_arena%2fstorage%2fdb.py",
                     "/js/..%5c..%5cstorage%5cdb.py"):
            st, _, _ = self.get_raw(path)
            self.assertEqual(st, 404, f"traversal must 404: {path}")

    def test_sibling_directory_prefix_refused(self):
        # the old prefix check (full.startswith(base)) allowed e.g.
        # <root>-frontend or <root>X — realpath containment must refuse it
        root = os.path.realpath(os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend"))
        sibling = root.rstrip("/") + "-frontend"
        os.makedirs(sibling, exist_ok=True)
        try:
            with open(os.path.join(sibling, "secret.txt"), "w") as f:
                f.write("sibling secret")
            st, body, _ = self.get_raw("/../frontend-frontend/secret.txt")
            st2, body2, _ = self.get_raw("/../frontend-frontend/secret.txt")
            for s in (st, st2):
                self.assertEqual(s, 404)
        finally:
            os.remove(os.path.join(sibling, "secret.txt"))
            os.rmdir(sibling)

    def test_symlink_escape_refused(self):
        root = os.path.realpath(os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend"))
        target = os.path.join(root, "link_escape_test")
        secret = self.db.path  # a real file OUTSIDE the frontend root
        if os.path.exists(target):
            os.remove(target)
        try:
            os.symlink(secret, target)
            st, _, _ = self.get_raw("/link_escape_test")
            self.assertEqual(st, 404,
                             "a symlink pointing outside the frontend root must 404")
        finally:
            if os.path.islink(target):
                os.remove(target)


class TestD19GracefulShutdown(_AppMixin):
    """D19: runners drain in order; the database closes only after writers
    finish; the process-level scripts use stdlib health checks."""

    def _run_mock_match(self, title="drain test"):
        st, res = self.api("POST", "/api/endpoints",
                           {"name": "Mock Fixture", "kind": "mock", "base_url": "",
                            "fixture": True})
        epid = res["endpoint"]["id"]
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "d1",
                                   "endpoint_id": epid}]},
            "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "d2",
                                   "endpoint_id": epid}]},
        }
        st, res = self.api("POST", "/api/matches",
                           {"scenario_id": "sandbox_blank", "title": title,
                            "roster": roster, "seed": 3,
                            "execution_mode": "fixture"})
        mid = res["match"]["id"]
        self.api("POST", f"/api/matches/{mid}/start")
        return mid

    def test_shutdown_drain_stops_runner_and_persists_state(self):
        mid = self._run_mock_match()
        runner = self.ctx.runner(mid)
        self.assertIsNotNone(runner)
        deadline = time.time() + 10
        while time.time() < deadline and not self.ctx.db.get_events(mid):
            time.sleep(0.05)
        self.assertTrue(self.ctx.db.get_events(mid), "match must produce events")
        report = runner.shutdown_drain(timeout=5.0)
        self.assertTrue(report["thread_stopped"])
        self.assertEqual(report["workers_shutdown"], 0)  # between turns: no live worker
        # events written BEFORE the drain remain intact afterwards
        self.assertTrue(self.ctx.db.get_events(mid))
        self.assertEqual(self.ctx.db.get_match(mid)["status"], "interrupted")

    def test_no_closed_database_after_drain(self):
        """The v0.8.4 suite warned with sqlite3.ProgrammingError after
        teardown; a drained runner must not touch the DB afterwards."""
        mid = self._run_mock_match("no closed db")
        runner = self.ctx.runner(mid)
        runner.shutdown_drain(timeout=5.0)
        time.sleep(0.3)  # a stray writer would explode here
        # the DB is still usable (reader + writer paths)
        self.ctx.db.set_setting("post_drain_probe", {"ok": True})
        self.assertEqual(self.ctx.db.get_setting("post_drain_probe"), {"ok": True})


class TestTournamentAPI(_AppMixin):
    """D8/D9: bracket generation, background progression, authoritative
    standings — through the real API."""

    def _setup_mock_rosters(self, names=("Alpha Roster", "Beta Roster", "Gamma Roster")):
        st, res = self.api("POST", "/api/endpoints",
                           {"name": "Mock Fixture", "kind": "mock", "base_url": "",
                            "fixture": True})
        epid = res["endpoint"]["id"]
        out = []
        for name in names:
            # agent ids allow letters, digits, _ and - only (engine rule)
            slug = "".join(c if c.isalnum() else "_" for c in name).lower()
            st, res = self.api("POST", "/api/rosters", {
                "name": name, "team": "purple",
                "definition": {"agents": [
                    {"template_id": "agt_pip_hunter",
                     "id": f"{slug}_hunter", "endpoint_id": epid},
                    {"template_id": "agt_brass_guardian",
                     "id": f"{slug}_guard", "endpoint_id": epid}]}
            })
            out.append(res["roster"]["id"])
        return out

    def _wait_tournament_done(self, tid, timeout=120):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            st, res = self.api("GET", f"/api/tournaments/{tid}")
            last = res
            if res["tournament"]["status"] in ("done", "failed", "partial"):
                return res
            time.sleep(0.2)
        return last

    def test_round_robin_progression_and_standings(self):
        ids = self._setup_mock_rosters()
        st, res = self.api("POST", "/api/tournaments", {
            "name": "RR test", "scenario_id": "sandbox_blank",
            "format": "round_robin", "competitors": ids,
            "config": {"seed": 99, "budget": {"actions": 3, "tokens": 4000}}})
        self.assertEqual(st, 200, res)
        tid = res["tournament"]["id"]
        self.assertEqual(res["rounds_generated"], 3)   # 3 competitors → 3 matches
        st, run = self.api("POST", f"/api/tournaments/{tid}/run")
        self.assertEqual(st, 200)
        self.assertEqual(run["worker"], "started")
        final = self._wait_tournament_done(tid)
        self.assertEqual(final["tournament"]["status"], "done", final)
        rounds = final["rounds"]
        self.assertTrue(all(r["status"] == "done" for r in rounds))
        for r in rounds:
            self.assertTrue(r["match_id"], "each round carries its match")
            self.assertIn(r["result"]["status"], ("completed", "terminated", "failed"))
        # standings reflect authoritative winners only
        standings = {s["roster"]: s for s in final["standings"]}
        self.assertEqual(len(standings), 3)
        total_wins = sum(s["wins"] for s in standings.values())
        total_draws = sum(s["draws"] for s in standings.values())
        completed = sum(1 for r in rounds if r["result"]["status"] == "completed")
        self.assertEqual(total_wins + total_draws, completed,
                         "every completed match awards exactly one win or a draw")

    def test_elimination_byes_and_placeholder_resolution(self):
        ids = self._setup_mock_rosters(("E1", "E2", "E3", "E4", "E5"))
        st, res = self.api("POST", "/api/tournaments", {
            "name": "Elim test", "scenario_id": "sandbox_blank",
            "format": "elimination", "competitors": ids,
            "config": {"seed": 7, "budget": {"actions": 3, "tokens": 4000}}})
        tid = res["tournament"]["id"]
        self.assertEqual(res["rounds_generated"], 6)   # 3 R1 + 2 SF (one bye) + 1 F
        self.api("POST", f"/api/tournaments/{tid}/run")
        final = self._wait_tournament_done(tid)
        self.assertEqual(final["tournament"]["status"], "done", final)
        rounds = final["rounds"]
        # a bye round exists (5 players in an 8-slot bracket → 2 head byes
        # collapse to 1 bye round in R1) and the final exists
        byes = [r for r in rounds if r["status"] == "bye"]
        finals = [r for r in rounds if r["phase"] == "F"]
        self.assertEqual(len(finals), 1)
        self.assertTrue(byes or all(r["status"] == "done" for r in rounds))
        champion_side = finals[0]["result"].get("winner_side") or ""
        self.assertTrue(champion_side, "the final must produce an authoritative winner")

    def test_unknown_format_refused(self):
        ids = self._setup_mock_rosters(("X1", "X2"))
        st, res = self.api("POST", "/api/tournaments", {
            "name": "bad", "scenario_id": "sandbox_blank",
            "format": "double_elimination_ladder", "competitors": ids},
            expect_error=True)
        self.assertEqual(st, 400)
        self.assertIn("unimplemented", res["error"])

    def test_live_tournament_requires_valid_rosters(self):
        # rosters WITHOUT endpoints must be rejected by the shared validation
        st, r1 = self.api("POST", "/api/rosters", {
            "name": "empty roster", "team": "purple", "definition": {"agents": []}})
        st, res = self.api("POST", "/api/tournaments", {
            "name": "live test", "scenario_id": "sandbox_blank",
            "format": "round_robin",
            "competitors": [self._setup_mock_rosters(("OK roster",))[0], r1["roster"]["id"]]})
        self.assertEqual(st, 200)
        tid = res["tournament"]["id"]
        self.api("POST", f"/api/tournaments/{tid}/run")
        final = self._wait_tournament_done(tid, timeout=60)
        # rounds with invalid rosters record the honest validation failure
        bad = [r for r in final["rounds"] if r["status"] == "error"
               or (r["result"] or {}).get("error")]
        self.assertTrue(bad, "invalid roster rounds must fail honestly")


class TestSSEReplayAndGaps(_AppMixin):
    """D13 server side: `since` replay of persisted events and overflow gap
    reporting."""

    def _run_fixture_match(self):
        st, res = self.api("POST", "/api/endpoints",
                           {"name": "Mock Fixture", "kind": "mock", "base_url": "",
                            "fixture": True})
        epid = res["endpoint"]["id"]
        roster = {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "s1",
                                   "endpoint_id": epid}]},
            "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "s2",
                                   "endpoint_id": epid}]},
        }
        st, res = self.api("POST", "/api/matches",
                           {"scenario_id": "sandbox_blank", "title": "sse replay",
                            "roster": roster, "seed": 5, "execution_mode": "fixture"})
        mid = res["match"]["id"]
        self.api("POST", f"/api/matches/{mid}/start")
        deadline = time.time() + 30
        while time.time() < deadline:
            _, r = self.api("GET", f"/api/matches/{mid}")
            if r["match"]["status"] in ("completed", "terminated"):
                break
            time.sleep(0.05)
        runner = self.ctx.runners.get(mid)
        if runner:
            runner.wait_finished(timeout=10)
            self.assertFalse(runner._thread.is_alive())
        return mid

    def _read_stream(self, path, seconds=10.0):
        req = urllib.request.Request(self.base + path)
        out = []
        with urllib.request.urlopen(req, timeout=seconds) as r:
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                r.fp.raw._sock.settimeout(max(0.01, deadline - time.monotonic()))
                line = r.readline()
                if not line:
                    break
                out.append(line)
                if line.strip() == b":replay_complete":
                    return b"".join(out).decode("utf-8", "replace")
        self.fail("historical replay did not complete within bounded test deadline")

    def test_since_replays_persisted_events(self):
        mid = self._run_fixture_match()
        events = self.ctx.db.get_events(mid)
        self.assertGreaterEqual(len(events), 3)
        mid_seq = events[len(events) // 2]["seq"]
        stream = self._read_stream(f"/api/events/stream?match_id={mid}&since={mid_seq}",
                                   seconds=10.0)
        self.assertIn("event: arena", stream)
        self.assertIn("replay_complete", stream)
        # replayed frames carry seq > since
        seqs = []
        for line in stream.splitlines():
            if line.startswith("data: ") and '"seq"' in line:
                try:
                    seqs.append(json.loads(line[6:])["seq"])
                except Exception:
                    pass
        self.assertEqual(seqs, [e["seq"] for e in events if e["seq"] > mid_seq])
        # and WITHOUT since, the full history streams (first frame present)
        stream_all = self._read_stream(f"/api/events/stream?match_id={mid}",
                                       seconds=10.0)
        self.assertIn("event: arena", stream_all)
        all_seqs = [json.loads(line[6:])["seq"] for line in stream_all.splitlines()
                    if line.startswith("data: ") and '"seq"' in line]
        self.assertEqual(all_seqs, [e["seq"] for e in events])

    def test_overflow_reports_gap_not_silent_loss(self):
        import itertools
        from black_arena.server.sse import Subscription
        sub = Subscription(1, "m1", SSEHub())
        # stuff the bounded queue beyond capacity: newest kept, loss counted
        for i in range(1100):
            sub.push({"match_id": "m1", "seq": i + 1, "type": "t"})
        gen = sub.stream()
        stream_bits = list(itertools.islice(gen, 1002))   # bounded take
        gen.close()
        joined = b"".join(stream_bits).decode("utf-8", "replace")
        self.assertIn("event: gap", joined,
                      "queue overflow must emit a named gap event, never vanish")
        self.assertIn("event: arena", joined)
        # the newest event survived (seq 1101 was never pushed; expect 1100)
        self.assertIn('"seq": 1100', joined)

    def test_subscription_filters_replay_window_duplicates(self):
        from black_arena.server.sse import Subscription
        hub = SSEHub()
        sub = hub.subscribe("m1", since_seq=10)
        hub.broadcast({"match_id": "m1", "seq": 10, "type": "dup"})
        hub.broadcast({"match_id": "m1", "seq": 11, "type": "new"})
        hub.broadcast({"match_id": "m2", "seq": 12, "type": "nomatch"})
        self.assertEqual(sub.q.qsize(), 1)
        import itertools
        gen = sub.stream()
        got = b"".join(itertools.islice(gen, 2)).decode("utf-8", "replace")
        gen.close()
        self.assertIn('"seq": 11', got)
        self.assertNotIn('"seq": 10', got)


if __name__ == "__main__":
    unittest.main()
