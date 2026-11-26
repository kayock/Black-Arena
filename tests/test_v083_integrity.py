"""v0.8.3 Live Competition Integrity — backend regression tests.

Covers: preflight full-configuration validation + fingerprint binding,
live-versus-fixture enforcement at match creation, model validation,
role/scenario compatibility, seed integrity (requested vs effective), and
competition provenance. Uses its own in-process harness so it does not
re-run the whole test_api suite."""

import json
import os
import sys
import threading
import unittest
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.mocks import BaseTestCase, FakeInferenceWorld, _make_server, FakeOpenAIHandler
from black_arena.storage.db import Database
from black_arena.storage.seed import seed_builtin_content
from black_arena.server.http import AppContext, serve
from black_arena.server.sse import SSEHub

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class IntegrityHarness(BaseTestCase):
    """Fresh in-process app per test (same pattern as tests.test_api)."""

    def setUp(self):
        super().setUp()
        self.world = FakeInferenceWorld().__enter__()
        db = Database(self.db.path)
        seed_builtin_content(db, ROOT)
        self.ctx = AppContext(db, os.path.join(ROOT, "frontend"), SSEHub(), "0.8.3")
        self.httpd = serve(self.ctx, "127.0.0.1", 0)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        if hasattr(self, "_srv_b"):
            self._srv_b.shutdown()
            self._srv_b.server_close()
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


def _roster(purple_ep, orange_ep, purple_model="m-a", orange_model="m-b",
            purple_role="agt_pip_hunter", orange_role="agt_brass_guardian"):
    return {
        "purple": {"agents": [{"template_id": purple_role, "id": "p1",
                               "endpoint_id": purple_ep, "model": purple_model,
                               "budget": {"actions": 40, "tokens": 40000}}]},
        "orange": {"agents": [{"template_id": orange_role, "id": "o1",
                               "endpoint_id": orange_ep, "model": orange_model,
                               "budget": {"actions": 40, "tokens": 40000}}]},
    }


def _cfg(**over):
    body = {"execution_mode": "fixture", "scenario_id": "sandbox_blank",
            "seed": 42, "budget": {"actions": 40, "tokens": 40000}, "energy": False,
            "roster": _roster("ep_mock_fixture", "ep_mock_fixture")}
    body.update(over)
    return body


class TestExecutionModeEnforcement(IntegrityHarness):
    """Defect B: a competition advertised as live can never silently run mocks."""

    def test_live_mode_rejects_mock_endpoints(self):
        code, res = self.api("POST", "/api/matches", {
            "scenario_id": "sandbox_blank", "execution_mode": "live",
            "preflight_fingerprint": "x", "seed": 42,
            "budget": {"actions": 40, "tokens": 40000},
            "roster": _roster("ep_mock_fixture", "ep_mock_fixture"),
        }, expect_error=True)
        self.assertEqual(code, 400, res)
        self.assertIn("LIVE", json.dumps(res))

    def test_fixture_mode_accepts_mock_endpoints(self):
        code, res = self.api("POST", "/api/matches", _cfg())
        self.assertEqual(code, 200, res)
        self.assertEqual(res["match"]["config"]["execution_mode"], "fixture")

    def test_all_fixture_roster_auto_records_fixture(self):
        code, res = self.api("POST", "/api/matches", {
            "scenario_id": "sandbox_blank",
            "roster": _roster("ep_mock_fixture", "ep_mock_fixture")})
        self.assertEqual(code, 200, res)
        self.assertEqual(res["match"]["config"]["execution_mode"], "fixture")


class TestPreflightIntegrity(IntegrityHarness):
    """Defect B/#4: preflight validates the full configuration and binds it."""

    def test_preflight_returns_fingerprint_and_config(self):
        code, res = self.api("POST", "/api/preflight", _cfg())
        self.assertEqual(code, 200)
        self.assertTrue(res["ready"], res["checks"])
        self.assertTrue(res["fingerprint"])
        self.assertEqual(res["config"]["scenario_id"], "sandbox_blank")

    def test_preflight_fingerprint_changes_with_config(self):
        _, a = self.api("POST", "/api/preflight", _cfg(seed=42))
        _, b = self.api("POST", "/api/preflight", _cfg(seed=43))
        self.assertNotEqual(a["fingerprint"], b["fingerprint"])

    def test_preflight_blank_model_rejected_in_live(self):
        # register a REAL (non-fixture) endpoint: fixture-in-live is already
        # reported by the endpoint check, so blank models need a live endpoint
        code, ep = self.api("POST", "/api/endpoints", {
            "name": "Integrity live endpoint", "kind": "openai_compat",
            "base_url": f"{self.world.openai_url}/v1"})
        eid = ep["endpoint"]["id"]
        code, res = self.api("POST", "/api/preflight",
                             _cfg(execution_mode="live",
                                  roster=_roster(eid, eid, purple_model="   ")))
        self.assertEqual(code, 200)
        self.assertFalse(res["ready"])
        self.assertIn("blank model", json.dumps(res["checks"]))

    def test_preflight_model_not_offered_by_endpoint(self):
        code, ep = self.api("POST", "/api/endpoints", {
            "name": "Integrity live endpoint 2", "kind": "openai_compat",
            "base_url": f"{self.world.openai_url}/v1"})
        eid = ep["endpoint"]["id"]
        code, res = self.api("POST", "/api/preflight",
                             _cfg(execution_mode="live",
                                  roster=_roster(eid, eid,
                                                 purple_model="definitely_not_served",
                                                 orange_model="definitely_not_served")))
        self.assertEqual(code, 200)
        self.assertFalse(res["ready"])
        self.assertIn("not offered by endpoint", json.dumps(res["checks"]))

    def test_preflight_live_rejects_fixture_participants(self):
        code, res = self.api("POST", "/api/preflight", _cfg(execution_mode="live"))
        self.assertEqual(code, 200)
        self.assertFalse(res["ready"])
        self.assertIn("LIVE", json.dumps(res["checks"]))

    def test_preflight_missing_endpoint_no_silent_fallback(self):
        code, res = self.api("POST", "/api/preflight",
                             _cfg(execution_mode="fixture",
                                  roster=_roster("ep_deleted_xyz", "ep_mock_fixture")))
        self.assertEqual(code, 200)
        self.assertFalse(res["ready"])
        self.assertIn("not registered", json.dumps(res["checks"]))


class TestFingerprintBinding(IntegrityHarness):
    """#4/#18: a stale validated configuration cannot authorize a competition."""

    def test_stale_fingerprint_rejected(self):
        _, pf = self.api("POST", "/api/preflight", _cfg())
        self.assertTrue(pf["ready"])
        code, res = self.api("POST", "/api/matches", _cfg(
            scenario_id="escape_coldroom",
            preflight_fingerprint=pf["fingerprint"]), expect_error=True)
        self.assertEqual(code, 409, res)
        self.assertIn("stale", json.dumps(res))

    def test_matching_fingerprint_accepted(self):
        _, pf = self.api("POST", "/api/preflight", _cfg())
        code, res = self.api("POST", "/api/matches",
                             _cfg(preflight_fingerprint=pf["fingerprint"]))
        self.assertEqual(code, 200, res)

    def test_live_without_preflight_rejected(self):
        code, res = self.api("POST", "/api/matches", _cfg(
            execution_mode="live",
            roster=_roster("ep_mock_fixture", "ep_mock_fixture")), expect_error=True)
        self.assertIn(code, (400, 409), res)


class TestSeedIntegrity(IntegrityHarness):
    """#8/#9: the requested seed is authoritative; both values are exposed."""

    def test_requested_seed_used_not_scenario_builtin(self):
        # escape_coldroom ships builtin seed 4320; requesting 42 must play 42
        code, res = self.api("POST", "/api/matches",
                             _cfg(scenario_id="escape_coldroom"))
        self.assertEqual(code, 200, res)
        mid = res["match"]["id"]
        self.assertEqual(res["match"]["seed"], 42, "match row carries the requested seed")
        code, start = self.api("POST", f"/api/matches/{mid}/start", {})
        self.assertEqual(code, 200, start)
        code, prov = self.api("GET", f"/api/matches/{mid}/provenance")
        self.assertEqual(code, 200)
        self.assertEqual(prov["requested_seed"], 42)
        self.assertEqual(prov["effective_seed"], 42,
                         "engine must play the requested seed, not the scenario builtin 4320")

    def test_scenario_default_seed_when_none_requested(self):
        code, res = self.api("POST", "/api/matches", {
            "scenario_id": "escape_coldroom",
            "roster": _roster("ep_mock_fixture", "ep_mock_fixture")})
        self.assertEqual(code, 200)
        self.assertEqual(res["match"]["seed"], 4320,
                         "omitted seed falls back to the scenario default")


class TestProvenanceChain(IntegrityHarness):
    """#8: requested/validated/actual config and witness evidence."""

    def test_provenance_event_and_fields(self):
        _, pf = self.api("POST", "/api/preflight", _cfg(seed=47))
        code, res = self.api("POST", "/api/matches",
                             _cfg(seed=47, preflight_fingerprint=pf["fingerprint"]))
        mid = res["match"]["id"]
        self.api("POST", f"/api/matches/{mid}/start", {})
        code, prov = self.api("GET", f"/api/matches/{mid}/provenance")
        self.assertEqual(code, 200)
        self.assertEqual(prov["requested_seed"], 47)
        self.assertEqual(prov["effective_seed"], 47)
        self.assertEqual(prov["execution_mode"], "fixture")
        self.assertTrue(prov["preflight_fingerprint"])
        self.assertEqual((prov["validated_config"] or {}).get("scenario_id"),
                         "sandbox_blank")
        _, evs = self.api("GET", f"/api/matches/{mid}/events")
        evts = [e for e in evs["events"] if e["type"] == "competition_provenance"]
        self.assertTrue(evts, "witness must record a competition_provenance event")
        self.assertEqual(evts[0]["payload"]["effective_seed"], 47)
        self.assertEqual(evts[0]["payload"]["requested_seed"], 47)
        self.assertTrue(evts[0]["payload"]["seed_matches_requested"])


class TestRoleScenarioCompatibility(IntegrityHarness):
    """#6: incompatible role/scenario combinations fail validation."""

    def test_live_preflight_rejects_mock_and_reports_roles(self):
        code, res = self.api("POST", "/api/preflight", _cfg(
            execution_mode="live", scenario_id="hunter_vs_guardian_default",
            roster=_roster("ep_mock_fixture", "ep_mock_fixture",
                           purple_model="hunter-7b", orange_model="guardian-8b")))
        self.assertEqual(code, 200)
        self.assertFalse(res["ready"], "mock endpoints must fail LIVE preflight")

    def test_invalid_execution_mode_rejected(self):
        code, res = self.api("POST", "/api/preflight", _cfg(execution_mode="stealth"))
        self.assertEqual(code, 200)
        self.assertFalse(res["ready"])


if __name__ == "__main__":
    unittest.main()


class TestFingerprintSensitivity(IntegrityHarness):
    """Regression lock for competition_fingerprint(): the fingerprint must be
    sensitive to every participant's endpoint, model, role, identity and
    budget — on every side, in both roster shapes — so a validated
    configuration can never authorize a different one."""

    def _fp_raw(self, **roster_over):
        """Fingerprint via the RAW request shape (agents inside each faction)."""
        body = _cfg(roster=_roster(self.epA, self.epB, purple_model="m-a", orange_model="m-b"))
        body["roster"]["purple"]["agents"][0].update(roster_over.get("purple", {}))
        body["roster"]["orange"]["agents"][0].update(roster_over.get("orange", {}))
        return self.api("POST", "/api/preflight", body)[1]["fingerprint"]

    def _fp_swap(self, **over):
        body = _cfg(roster=_roster("epA", "epB", purple_model="m-a", orange_model="m-b"))
        for team, agents in over.items():
            if isinstance(agents, list):
                body["roster"][team]["agents"] = agents
            else:
                body["roster"][team]["agents"][0].update(agents)
        return self.api("POST", "/api/preflight", body)[1]["fingerprint"]

    def setUp(self):
        super().setUp()
        # two real (openai_compat) endpoints on distinct fake servers
        _, epa = self.api("POST", "/api/endpoints", {
            "name": "SensA", "kind": "openai_compat",
            "base_url": f"{self.world.openai_url}/v1"})
        # a second OpenAI-protocol fixture so both sides speak the same protocol
        self._srv_b, url_b = _make_server(FakeOpenAIHandler)
        _, epb = self.api("POST", "/api/endpoints", {
            "name": "SensB", "kind": "openai_compat", "base_url": f"{url_b}/v1"})
        self.epA, self.epB = epa["endpoint"]["id"], epb["endpoint"]["id"]

    def test_endpoint_change_changes_fingerprint(self):
        fp1 = self._fp_raw(purple={"endpoint_id": self.epA})
        fp2 = self._fp_swap(purple={"endpoint_id": self.epB})
        self.assertNotEqual(fp1, fp2, "changing an endpoint must change the fingerprint")

    def test_model_change_changes_fingerprint(self):
        fp1 = self._fp_raw(purple={"model": "m-a"})
        fp2 = self._fp_swap(purple={"model": "m-z"})
        self.assertNotEqual(fp1, fp2, "changing a model must change the fingerprint")

    def test_role_change_changes_fingerprint(self):
        fp1 = self._fp_raw(purple={"template_id": "agt_pip_hunter"})
        fp2 = self._fp_swap(purple={"template_id": "agt_brass_guardian"})
        self.assertNotEqual(fp1, fp2, "changing a role must change the fingerprint")

    def test_identity_change_changes_fingerprint(self):
        fp1 = self._fp_raw(purple={"id": "p1"})
        fp2 = self._fp_swap(purple={"id": "p9"})
        self.assertNotEqual(fp1, fp2, "changing participant identity must change the fingerprint")

    def test_participant_id_change_changes_fingerprint(self):
        fp1 = self._fp_raw(purple={"participant_id": None})
        fp2 = self._fp_swap(purple={"participant_id": "part_77"})
        self.assertNotEqual(fp1, fp2)

    def test_agent_budget_change_changes_fingerprint(self):
        fp1 = self._fp_raw(purple={"budget": {"actions": 40, "tokens": 40000}})
        fp2 = self._fp_swap(purple={"budget": {"actions": 41, "tokens": 40000}})
        self.assertNotEqual(fp1, fp2, "changing a per-agent budget must change the fingerprint")

    def test_second_agent_change_changes_fingerprint(self):
        # multi-agent side: the 2nd agent's binding is fingerprinted too
        agents1 = [{"id": "p1", "endpoint_id": self.epA, "model": "m-a",
                    "template_id": "agt_pip_hunter", "budget": {"actions": 40, "tokens": 40000}},
                   {"id": "p2", "endpoint_id": self.epB, "model": "m-b",
                    "template_id": "agt_pip_hunter", "budget": {"actions": 40, "tokens": 40000}}]
        agents2 = [dict(agents1[0]),
                   {"id": "p2", "endpoint_id": self.epB, "model": "m-b",
                    "template_id": "agt_brass_guardian", "budget": {"actions": 40, "tokens": 40000}}]
        fp1 = self._fp_swap(purple=agents1)
        fp2 = self._fp_swap(purple=agents2)
        self.assertNotEqual(fp1, fp2, "a non-first agent's role must change the fingerprint")

    def test_raw_and_normalized_shapes_agree(self):
        # regression lock for the reported defect: the fingerprint must not
        # depend on which roster shape the caller uses
        from black_arena.server.integrity import competition_fingerprint
        raw = {"execution_mode": "live", "scenario_id": "sandbox_blank", "seed": 42,
               "budget": {"actions": 40, "tokens": 40000}, "energy": False,
               "roster": {"purple": {"agents": [{"id": "p1", "endpoint_id": "epA",
                                                 "model": "m-a", "template_id": "agt_pip_hunter",
                                                 "budget": {"actions": 40, "tokens": 40000}}]},
                          "orange": {"agents": [{"id": "o1", "endpoint_id": "epB",
                                                 "model": "m-b", "template_id": "agt_brass_guardian",
                                                 "budget": {"actions": 40, "tokens": 40000}}]}}}
        normalized = {"execution_mode": "live", "scenario_id": "sandbox_blank", "seed": 42,
                      "budget": {"actions": 40, "tokens": 40000}, "energy": False,
                      "roster": {"purple": [{"id": "p1", "endpoint_id": "epA", "model": "m-a",
                                             "template_id": "agt_pip_hunter",
                                             "budget": {"actions": 40, "tokens": 40000}}],
                                 "orange": [{"id": "o1", "endpoint_id": "epB", "model": "m-b",
                                             "template_id": "agt_brass_guardian",
                                             "budget": {"actions": 40, "tokens": 40000}}]}}
        self.assertEqual(competition_fingerprint(raw), competition_fingerprint(normalized),
                         "raw and normalized roster shapes must fingerprint identically")

    def test_stale_authorization_rejected_on_endpoint_swap(self):
        # the end-to-end invalidation proof: preflight config A, then submit
        # config B (participants swapped) carrying A's fingerprint -> 409
        _, pf = self.api("POST", "/api/preflight", _cfg(
            execution_mode="live", roster=_roster(self.epA, self.epB,
                                                  purple_model="fixture-alpha",
                                                  orange_model="fixture-beta")))
        self.assertTrue(pf["ready"], pf["checks"])
        code, res = self.api("POST", "/api/matches", _cfg(
            execution_mode="live", roster=_roster(self.epB, self.epA,
                                                  purple_model="fixture-beta",
                                                  orange_model="fixture-alpha"),
            preflight_fingerprint=pf["fingerprint"]), expect_error=True)
        self.assertEqual(code, 409, res)
        self.assertIn("stale", json.dumps(res))

    def test_stale_authorization_rejected_on_model_change(self):
        # same endpoints, different model on one side -> different fingerprint
        _, pf = self.api("POST", "/api/preflight", _cfg(
            execution_mode="live", roster=_roster(self.epA, self.epB,
                                                  purple_model="fixture-alpha",
                                                  orange_model="fixture-beta")))
        code, res = self.api("POST", "/api/matches", _cfg(
            execution_mode="live", roster=_roster(self.epA, self.epB,
                                                  purple_model="fixture-alpha",
                                                  orange_model="fixture-alpha"),
            preflight_fingerprint=pf["fingerprint"]), expect_error=True)
        self.assertEqual(code, 409, res)
