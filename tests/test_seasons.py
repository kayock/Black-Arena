"""M5 (v1.0.0) seasons regression tests.

Seasons are organizational only: they never touch validation, scoring or
winner determination. These tests pin the contract:
- creation/list/close via the API; deletion refused once competitions exist
- new competitions (matches, rematches, tournaments) join the ACTIVE season
  automatically — stamped on the row, outside the validated config
- per-season standings derive from the authoritative record: completed,
  NON-FIXTURE competitions only; stable model identity; one match counts
  once per model per competition; wins from match.winner, never score sums
- closing a season preserves its standings; later competitions don't join
"""

import json
import time
import unittest
import urllib.request

from tests.mocks import BaseTestCase, FakeInferenceWorld
from black_arena.storage.db import Database
from black_arena.storage.seed import seed_builtin_content
from black_arena.server.http import AppContext, serve
from black_arena.server.sse import SSEHub


class TestSeasons(BaseTestCase):
    """Seasons through the real HTTP server against a temp database."""

    @classmethod
    def _start_app(cls, db_path):
        db = Database(db_path)
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        seed_builtin_content(db, root)
        ctx = AppContext(db, os.path.join(root, "frontend"), SSEHub(), "1.0.0")
        httpd = serve(ctx, "127.0.0.1", 0)
        port = httpd.server_address[1]
        import threading
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        return ctx, httpd, f"http://127.0.0.1:{port}"

    def setUp(self):
        super().setUp()
        import os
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

    # ------------------------------------------------------------ helpers
    def _season(self, name="Test Season"):
        st, res = self.api("POST", "/api/seasons", {"name": name})
        self.assertEqual(st, 200, res)
        sid = res["season"]["id"]
        self.api("PUT", "/api/settings", {"current_season": sid})
        return sid

    def _mock_roster(self, name, agent_ids):
        st, res = self.api("POST", "/api/endpoints",
                           {"name": "Mock Fixture", "kind": "mock", "base_url": "",
                            "fixture": True})
        epid = res["endpoint"]["id"]
        st, res = self.api("POST", "/api/rosters", {
            "name": name, "team": "purple",
            "definition": {"agents": [
                {"template_id": "agt_pip_hunter", "id": i, "endpoint_id": epid}
                for i in agent_ids]}})
        return res["roster"]["id"]

    def _fixture_match(self, title="season fixture"):
        p = self._mock_roster("P", ["p1"])
        o = self._mock_roster("O", ["o1"])
        st, res = self.api("POST", "/api/matches", {
            "scenario_id": "sandbox_blank", "title": title,
            "roster": {"purple": {"roster_id": p}, "orange": {"roster_id": o}},
            "seed": 11, "execution_mode": "fixture"})
        mid = res["match"]["id"]
        self.api("POST", f"/api/matches/{mid}/start")
        deadline = time.time() + 30
        while time.time() < deadline:
            _, r = self.api("GET", f"/api/matches/{mid}")
            if r["match"]["status"] in ("completed", "terminated"):
                break
            time.sleep(0.05)
        return mid

    def _live_match(self, title, purple_model="fixture-alpha", orange_model="fixture-beta"):
        st, ep = self.api("POST", "/api/endpoints",
                          {"name": "live probe", "kind": "openai_compat",
                           "base_url": self.world.openai_url})
        pr, ore = ep["endpoint"]["id"], ep["endpoint"]["id"]
        st, rp = self.api("POST", "/api/rosters", {
            "name": "LP", "team": "purple",
            "definition": {"agents": [
                {"template_id": "agt_brass_guardian", "id": "lg1",
                 "endpoint_id": pr, "model": purple_model},
                {"template_id": "agt_brass_guardian", "id": "lg2",
                 "endpoint_id": pr, "model": purple_model}]}})
        st, ro = self.api("POST", "/api/rosters", {
            "name": "LO", "team": "orange",
            "definition": {"agents": [
                {"template_id": "agt_pip_hunter", "id": "lo1",
                 "endpoint_id": ore, "model": orange_model}]}})
        self.world.script(purple_model, ['{"verb": "wait", "params": {}}'] * 3)
        self.world.script(orange_model, ['{"verb": "move", "params": {"to": "room_a"}}'] * 3)
        payload = {"scenario_id": "sandbox_blank", "title": title,
                   "roster": {"purple": {"roster_id": rp["roster"]["id"]},
                              "orange": {"roster_id": ro["roster"]["id"]}},
                   "seed": 42, "execution_mode": "live"}
        st, pf = self.api("POST", "/api/preflight", payload)
        self.assertTrue(pf["ready"], pf)
        st, res = self.api("POST", "/api/matches",
                           {**payload, "preflight_fingerprint": pf["fingerprint"]})
        mid = res["match"]["id"]
        self.api("POST", f"/api/matches/{mid}/start")
        deadline = time.time() + 30
        while time.time() < deadline:
            _, r = self.api("GET", f"/api/matches/{mid}")
            if r["match"]["status"] in ("completed", "terminated"):
                break
            time.sleep(0.05)
        return mid

    # ------------------------------------------------------------ tests
    def test_season_lifecycle(self):
        sid = self._season("Lifecycle")
        st, res = self.api("GET", "/api/seasons")
        row = next(s for s in res["seasons"] if s["id"] == sid)
        self.assertEqual(res["current"], sid)
        self.assertIsNone(row.get("ends_at") or None or (row["ends_at"] or None))
        st, res = self.api("POST", f"/api/seasons/{sid}/close")
        self.assertEqual(st, 200)
        self.assertTrue(res["season"]["ends_at"])
        # idempotent close
        st, res2 = self.api("POST", f"/api/seasons/{sid}/close")
        self.assertEqual(res2["season"]["ends_at"], res["season"]["ends_at"])

    def test_new_competitions_join_active_season(self):
        sid = self._season("Stamping")
        mid = self._fixture_match()
        _, r = self.api("GET", f"/api/matches/{mid}")
        self.assertEqual(r["match"]["season_id"], sid)
        # rematch inherits the season and the current season stays stable
        st, rem = self.api("POST", f"/api/matches/{mid}/rematch")
        self.assertEqual(rem["match"]["season_id"], sid)

    def test_tournament_joins_active_season(self):
        sid = self._season("Tournament Season")
        ids = [self._mock_roster("T1", ["t1a"]), self._mock_roster("T2", ["t2a"])]
        st, res = self.api("POST", "/api/tournaments", {
            "name": "Season Tourney", "scenario_id": "sandbox_blank",
            "format": "round_robin", "competitors": ids,
            "config": {"seed": 5, "budget": {"actions": 3, "tokens": 4000}}})
        self.assertEqual(st, 200)
        _, res2 = self.api("GET", f"/api/tournaments/{res['tournament']['id']}")
        self.assertEqual(res2["tournament"]["season_id"], sid)

    def test_standings_derived_and_fixture_free(self):
        sid = self._season("Standings")
        # a fixture match: must NEVER enter the standings
        self._fixture_match("fixture excluded")
        # live matches: alpha fills BOTH purple agents (dedup) and wins twice
        m1 = self._live_match("live 1")
        m2 = self._live_match("live 2")
        _, res = self.api("GET", f"/api/seasons/{sid}/standings")
        rows = {r["model"]: r for r in res["standings"]}
        self.assertNotIn("", rows)
        self.assertNotIn("mock", " ".join(rows).lower())
        self.assertIn("fixture-alpha", rows)
        self.assertIn("fixture-beta", rows)
        a = rows["fixture-alpha"]
        self.assertEqual(a["matches"], 2, "two agent slots of one model in one match count once")
        self.assertEqual(a["wins"], 2)
        self.assertEqual(a["points"], 6)
        # career view filtered to the season lists the same identities
        self.assertEqual({c["model"] for c in res["careers"]},
                         {"fixture-alpha", "fixture-beta"})

    def test_closed_season_keeps_standings_isolated(self):
        sid = self._season("Closed")
        self._live_match("closed season match")
        self.api("POST", f"/api/seasons/{sid}/close")
        # a NEW season becomes active; the next match must NOT join the closed one
        sid2 = self._season("After")
        self._live_match("later match")
        _, res = self.api("GET", f"/api/seasons/{sid}/standings")
        # one competition (2 models, alpha counted once despite two agents)
        self.assertEqual([r["matches"] for r in res["standings"]], [1, 1],
                         "closed season keeps exactly its own competition")
        _, res2 = self.api("GET", f"/api/seasons/{sid2}/standings")
        self.assertEqual([r["matches"] for r in res2["standings"]], [1, 1],
                         "the later competition belongs to the new season only")

    def test_deletion_refused_with_recorded_competitions(self):
        sid = self._season("DeleteGuard")
        self._fixture_match()
        st, res = self.api("DELETE", f"/api/seasons/{sid}", expect_error=True)
        self.assertEqual(st, 400)
        # an empty season CAN be deleted
        sid2 = self._season("Empty")
        st, res = self.api("DELETE", f"/api/seasons/{sid2}")
        self.assertEqual(st, 200)
        _, res2 = self.api("GET", "/api/seasons")
        self.assertNotIn(sid2, [s["id"] for s in res2["seasons"]])

    def test_existing_unseasoned_data_untouched(self):
        # a match created with NO active season stays unseasoned and the
        # all-time career still sees it (M5 must not rewrite history)
        mid = self._fixture_match()
        _, r = self.api("GET", f"/api/matches/{mid}")
        self.assertEqual(r["match"]["season_id"], "")
        sid = self._season("Later")
        _, res = self.api("GET", f"/api/seasons/{sid}/standings")
        self.assertEqual(res["standings"], [])


import os  # noqa: E402  (used by _start_app)


if __name__ == "__main__":
    unittest.main()
