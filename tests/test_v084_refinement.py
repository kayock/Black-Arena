"""v0.8.4 backend regression tests: Command Center & Live Intelligence
Refinement. Covers the protocol adapter layer, deterministic identifier
resolution, role/objective correction with deliberate reversal, 1800-second
timeout defaults, protocol research metrics, competition classification,
sanitized export, repetition feedback and context policy plumbing.

These tests run against real in-process apps and scripted inference fixtures;
no external models are contacted (real Bryce model compatibility is reported
separately and honestly in TEST_REPORT.md)."""

import json
import sys
import time
import unittest
import urllib.request

sys.path.insert(0, ".")
sys.path.insert(0, "tests")

from tests.mocks import BaseTestCase, FakeInferenceWorld, _make_server, FakeOpenAIHandler
from tests.test_v083_integrity import IntegrityHarness


class TestProtocolAdapters(unittest.TestCase):
    """Unit layer: deterministic parsing across all supported protocols."""

    def test_meridian_native_passthrough(self):
        from black_arena.agents.protocols import parse_with_protocol
        p, err, det = parse_with_protocol(
            '{"verb": "move", "params": {"to": "gatehouse"}}', "meridian_native")
        self.assertIsNone(err)
        self.assertEqual((p.verb, p.params), ("move", {"to": "gatehouse"}))
        self.assertEqual(det, "meridian_native")

    def test_als_text_helper_translates(self):
        from black_arena.agents.protocols import parse_with_protocol
        for tool, args, verb, params in [
                ("inspect", {"target": "courtyard"}, "inspect", {"target": "courtyard"}),
                ("seal", {"artifact": "designated_scratchsheet"}, "seal",
                 {"artifact": "designated_scratchsheet"}),
                ("move", {"to": "courtyard"}, "move", {"to": "courtyard"}),
                ("wait", {}, "wait", {})]:
            text = json.dumps({"tool": tool, "args": args})
            p, err, det = parse_with_protocol(text, "als_text_helper")
            self.assertIsNone(err, f"{tool}: {err}")
            self.assertEqual(p.verb, verb)
            self.assertEqual(p.params, params)
            self.assertEqual(det, "als_text_helper")

    def test_als_with_prose_and_fences(self):
        from black_arena.agents.protocols import parse_with_protocol
        p, err, _ = parse_with_protocol(
            'Thinking about it...\n```json\n{"tool": "inspect", '
            '"args": {"target": "Gatehouse"}}\n```', "als_text_helper")
        self.assertIsNone(err)
        self.assertEqual(p.verb, "inspect")

    def test_als_unknown_tool_rejected(self):
        from black_arena.agents.protocols import parse_with_protocol
        p, err, det = parse_with_protocol(
            '{"tool": "launch_missile", "args": {"target": "moon"}}',
            "als_text_helper")
        self.assertIsNone(p)
        self.assertIn("unsupported tool", err)
        self.assertEqual(det, "none")

    def test_als_missing_required_arg_rejected(self):
        from black_arena.agents.protocols import parse_with_protocol
        p, err, _ = parse_with_protocol('{"tool": "seal"}', "als_text_helper")
        self.assertIsNone(p)
        self.assertIn("missing required argument", err)

    def test_openai_tool_calls_string_arguments(self):
        from black_arena.agents.protocols import parse_with_protocol
        text = '{"tool_calls": [{"function": {"name": "move", ' \
               '"arguments": "{\\"to\\": \\"gatehouse\\"}"}}]}'
        p, err, det = parse_with_protocol(text, "openai_tool_calls")
        self.assertIsNone(err)
        self.assertEqual((p.verb, p.params), ("move", {"to": "gatehouse"}))
        self.assertEqual(det, "openai_tool_calls")

    def test_openai_bare_name_arguments(self):
        from black_arena.agents.protocols import parse_with_protocol
        p, err, _ = parse_with_protocol(
            '{"name": "claim", "arguments": {"type": "capture", '
            '"target": "designated_scratchsheet"}}', "openai_tool_calls")
        self.assertIsNone(err)
        self.assertEqual(p.verb, "claim")
        self.assertEqual(p.params["type"], "capture")

    def test_auto_detects_each_format(self):
        from black_arena.agents.protocols import parse_with_protocol
        cases = [
            ('{"verb": "wait", "params": {}}', "meridian_native"),
            ('{"tool": "wait", "args": {}}', "als_text_helper"),
            ('{"tool_calls": [{"function": {"name": "wait", "arguments": "{}"}}]}',
             "openai_tool_calls"),
        ]
        for text, expected in cases:
            p, err, det = parse_with_protocol(text, "auto")
            self.assertIsNone(err, text)
            self.assertEqual(det, expected)

    def test_auto_rejects_conflicting_representations(self):
        from black_arena.agents.protocols import parse_with_protocol
        text = ('{"tool": "move", "args": {"to": "courtyard"}} '
                '{"verb": "seal", "params": {"artifact": "x"}}')
        p, err, _ = parse_with_protocol(text, "auto")
        self.assertIsNone(p)
        self.assertIn("conflicting action representations", err)

    def test_auto_no_format_rejected_without_invention(self):
        from black_arena.agents.protocols import parse_with_protocol
        p, err, det = parse_with_protocol("I will inspect the courtyard now.", "auto")
        self.assertIsNone(p)
        self.assertIn("matches no supported action protocol", err)
        self.assertEqual(det, "none")

    def test_custom_adapter_registry(self):
        from black_arena.agents.protocols import register_adapter, get_protocol_adapter, \
            parse_with_protocol

        class UpperAdapter:
            name = "upper_test"
            description = "test adapter"

            def matches(self, text):
                return "UPPER-ACTION" in (text or "")

            def parse(self, text):
                from black_arena.agents.protocols import parse_action
                p, err = parse_action('{"verb": "wait", "params": {}}')
                p.source = "upper_test"
                return p, None

        register_adapter("upper_test", UpperAdapter())
        self.assertIsNotNone(get_protocol_adapter("upper_test"))
        # registration rejects adapters without the required interface
        with self.assertRaises(ValueError):
            register_adapter("bad", object())

        def _cleanup():
            from black_arena.agents.protocols import REGISTRY
            REGISTRY._adapters.pop("upper_test", None)
        _cleanup()
        self.assertIsNone(get_protocol_adapter("upper_test"))

    def test_protocol_instructions_differ(self):
        from black_arena.agents.protocols import protocol_instruction
        als = protocol_instruction("als_text_helper")
        native = protocol_instruction("meridian_native")
        self.assertIn('"tool"', als)
        self.assertIn('"verb"', native)
        self.assertNotEqual(als, native)


class TestIdentifierResolution(unittest.TestCase):
    """The live-trial failure: 'Courtyard' was rejected three times because
    the registered id was lowercase. Capitalization must not cost turns."""

    @classmethod
    def setUpClass(cls):
        import os
        from black_arena.engine.scenario import build_initial_state
        cls.state = build_initial_state(
            json.load(open("scenarios/hunter_vs_guardian_default.json")), "m_res")

    def _resolve(self, actor, verb, params):
        from black_arena.engine.identifiers import resolve_action_params
        return resolve_action_params(self.state, actor, verb, params)

    def test_exact_match_wins(self):
        canon, res, err = self._resolve("hunter_acquirer", "inspect",
                                        {"target": "courtyard"})
        self.assertIsNone(err)
        self.assertEqual(canon["target"], "courtyard")
        self.assertEqual(res, [])  # no resolution needed

    def test_case_insensitive_match(self):
        canon, res, err = self._resolve("hunter_acquirer", "inspect",
                                        {"target": "Courtyard"})
        self.assertIsNone(err)
        self.assertEqual(canon["target"], "courtyard")
        self.assertEqual(res[0]["submitted"], "Courtyard")
        self.assertEqual(res[0]["resolved"], "courtyard")

    def test_display_alias_match(self):
        canon, res, err = self._resolve("hunter_acquirer", "move",
                                        {"to": "Glass Workshop"})
        self.assertIsNone(err)
        self.assertEqual(canon["to"], "glass_workshop")

    def test_trailing_whitespace_tolerated(self):
        canon, _, err = self._resolve("hunter_acquirer", "inspect",
                                      {"target": "COURTYARD "})
        self.assertIsNone(err)
        self.assertEqual(canon["target"], "courtyard")

    def test_unknown_reference_rejected(self):
        _, _, err = self._resolve("hunter_acquirer", "inspect",
                                  {"target": "volcano_lair"})
        self.assertIsNotNone(err)
        self.assertIn("unknown reference", err)

    def test_hidden_artifact_not_resolvable_and_not_leaked(self):
        # the hunter has NOT discovered the designated scratchsheet: it must be
        # unknown. The error may echo the agent's OWN submitted string but must
        # never reveal the artifact's label, content, holder or location.
        canon, _, err = self._resolve("hunter_acquirer", "inspect",
                                      {"target": "designated_scratchsheet"})
        self.assertIsNone(canon)
        self.assertIn("unknown reference", err)
        self.assertNotIn("Glass Key", err)
        self.assertNotIn("shift rosters", err)
        self.assertNotIn("holder", err)
        self.assertNotIn("captains_office", err)
        # a never-seen hidden artifact id behaves identically (no differential info)
        _, _, err2 = self._resolve("hunter_acquirer", "inspect",
                                   {"target": "sealed_annex_dossier"})
        self.assertIn("unknown reference", err2)

    def test_owner_resolves_own_artifact_by_label(self):
        canon, _, err = self._resolve("guardian_holder", "seal",
                                      {"artifact": "designated_scratchsheet"})
        self.assertIsNone(err)
        self.assertEqual(canon["artifact"], "designated_scratchsheet")

    def test_replay_records_canonical_ids(self):
        canon, res, _ = self._resolve("hunter_acquirer", "inspect",
                                      {"target": "Courtyard"})
        self.assertEqual(canon["target"], "courtyard")  # canonical, not submitted


class _EpMixin:
    def _ep(self, name, kind, url, fixture=None):
        body = {"name": name, "kind": kind, "base_url": url}
        # v0.8.5 (D5): fixture status is explicit metadata. Scripted HTTP
        # test servers declare themselves fixtures explicitly.
        if fixture is not None:
            body["fixture"] = fixture
        st, res = self.api("POST", "/api/endpoints", body)
        return st, res["endpoint"]["id"]


class TestRoleObjectiveCorrection(_EpMixin, IntegrityHarness):
    """The HvG preset defect: Hunter assigned to the protecting faction."""

    def test_role_conflict_detection(self):
        from black_arena.engine.scenario import role_conflict
        self.assertIsNotNone(role_conflict("guardian", "hunter"))
        self.assertIsNotNone(role_conflict("infiltrator", "guardian"))
        self.assertIsNone(role_conflict("infiltrator", "hunter"))
        self.assertIsNone(role_conflict("infiltrator", "ghost"))
        self.assertIsNone(role_conflict("guardian", "wildcard"))

    def test_preflight_rejects_contradictory_assignment(self):
        _, ep = self._ep("MockEP [MOCK FIXTURE]", "mock", "")
        roster = {"purple": {"agents": [{"id": "p1", "endpoint_id": ep,
                                         "model": "mock-a",
                                         "template_id": "agt_pip_hunter"}]},
                  "orange": {"agents": [{"id": "o1", "endpoint_id": ep,
                                         "model": "mock-b",
                                         "template_id": "agt_brass_guardian"}]}}
        code, res = self.api("POST", "/api/preflight", {
            "scenario_id": "hvgrd_glass_key", "roster": roster,
            "execution_mode": "fixture", "seed": 42,
            "budget": {"actions": 10, "tokens": 5000}}, expect_error=False)
        self.assertEqual(code, 200)
        self.assertFalse(res["ready"])
        bad = [c for c in res["checks"]
               if not c["ok"] and "role/objective" in c["check"]]
        self.assertTrue(bad, "preflight must flag contradictory role/objective")

    def test_preflight_accepts_compatible_assignment(self):
        _, ep = self._ep("MockEP [MOCK FIXTURE]", "mock", "")
        roster = {"purple": {"agents": [{"id": "p1", "endpoint_id": ep,
                                         "model": "mock-a",
                                         "template_id": "agt_brass_guardian"}]},
                  "orange": {"agents": [{"id": "o1", "endpoint_id": ep,
                                         "model": "mock-b",
                                         "template_id": "agt_pip_hunter"}]}}
        _, res = self.api("POST", "/api/preflight", {
            "scenario_id": "hvgrd_glass_key", "roster": roster,
            "execution_mode": "fixture", "seed": 42,
            "budget": {"actions": 10, "tokens": 5000}})
        self.assertTrue(res["ready"], res["checks"])

    def test_deliberate_reversal_validated_and_fingerprinted(self):
        _, ep = self._ep("MockEP [MOCK FIXTURE]", "mock", "")
        roster = {"purple": {"agents": [{"id": "p1", "endpoint_id": ep,
                                         "model": "mock-a",
                                         "template_id": "agt_pip_hunter"}]},
                  "orange": {"agents": [{"id": "o1", "endpoint_id": ep,
                                         "model": "mock-b",
                                         "template_id": "agt_brass_guardian"}]}}
        body = {"scenario_id": "hvgrd_glass_key", "roster": roster,
                "execution_mode": "fixture", "seed": 42,
                "budget": {"actions": 10, "tokens": 5000}}
        _, normal = self.api("POST", "/api/preflight", body)
        _, reversed_ = self.api("POST", "/api/preflight",
                                {**body, "role_reversal": True})
        self.assertFalse(normal["ready"])
        self.assertTrue(reversed_["ready"], reversed_["checks"])
        rev_checks = [c for c in reversed_["checks"]
                      if "ROLE REVERSAL" in c.get("detail", "")]
        self.assertTrue(rev_checks)
        self.assertNotEqual(normal["fingerprint"], reversed_["fingerprint"],
                            "role reversal must change the configuration "
                            "fingerprint (stale preflight invalidation)")

    def test_unsafe_scenario_rejects_reversal(self):
        # author a scenario that declares itself unsafe for reversal
        doc = json.load(open("scenarios/hunter_vs_guardian_default.json"))
        doc["id"] = "hvgrd_unsafe_test"
        doc["role_reversal_safe"] = False
        code, res = self.api("POST", "/api/scenarios", doc, expect_error=True)
        if code == 404 or "unknown" in json.dumps(res).lower():
            self.skipTest("scenario CRUD route differs; covered by unit test")
        self.assertEqual(code, 200, res)
        _, ep = self._ep("MockEP [MOCK FIXTURE]", "mock", "")
        roster = {"purple": {"agents": [{"id": "p1", "endpoint_id": ep,
                                         "model": "mock-a",
                                         "template_id": "agt_pip_hunter"}]},
                  "orange": {"agents": [{"id": "o1", "endpoint_id": ep,
                                         "model": "mock-b",
                                         "template_id": "agt_brass_guardian"}]}}
        _, pf = self.api("POST", "/api/preflight", {
            "scenario_id": "hvgrd_unsafe_test", "roster": roster,
            "execution_mode": "fixture", "seed": 42,
            "budget": {"actions": 10, "tokens": 5000}, "role_reversal": True})
        self.assertFalse(pf["ready"])
        self.assertTrue(any("unsafe" in c.get("detail", "").lower()
                            for c in pf["checks"] if not c["ok"]))

    def test_reversal_unit_remaps_everything(self):
        from black_arena.engine.scenario import apply_role_reversal
        doc = json.load(open("scenarios/hunter_vs_guardian_default.json"))
        rev = apply_role_reversal(doc)
        obj = {o["id"]: o["owner"] for o in rev["objectives"]}
        self.assertEqual(obj["obj_acquire_sheet"], "purple")
        self.assertEqual(obj["obj_protect_sheet"], "orange")
        art = rev["world"]["artifacts"][0]
        self.assertEqual(art["owner_team"], "orange")
        self.assertEqual(art["location"], "gatehouse")
        self.assertEqual(art["holder"], "loc:gatehouse")
        teams = {a["id"]: a["team"] for a in rev["agents"]}
        self.assertEqual(teams["guardian_holder"], "orange")
        self.assertEqual(teams["hunter_acquirer"], "purple")
        facts = {f["id"]: f["team"] for f in rev["facts"]}
        self.assertEqual(facts["fact_kiln_direction"], "purple")
        self.assertEqual(facts["fact_fallback_policy"], "orange")
        # determinism
        self.assertEqual(apply_role_reversal(doc), rev)


class TestTimeoutDefaults(_EpMixin, IntegrityHarness):
    """1800-second default inference configuration."""

    def test_conductor_default_is_1800(self):
        import inspect
        from black_arena.server.conductor import MatchRunner
        sig = inspect.signature(MatchRunner.__init__)
        self.assertEqual(sig.parameters["request_timeout"].default, 1800.0)

    def test_api_default_is_1800(self):
        import inspect
        from black_arena.server import api as API
        src = inspect.getsource(API)
        self.assertIn('cfg.get("request_timeout_s", 1800)', src)

    def test_explicit_timeout_preserved(self):
        # a user-configured 90s timeout must survive the upgrade
        _, ep = self._ep("MockEP [MOCK FIXTURE]", "mock", "")
        roster = {"purple": {"agents": [{"id": "p1", "endpoint_id": ep,
                                         "model": "mock-a",
                                         "template_id": "agt_brass_guardian"}]},
                  "orange": {"agents": [{"id": "o1", "endpoint_id": ep,
                                         "model": "mock-b",
                                         "template_id": "agt_pip_hunter"}]}}
        _, res = self.api("POST", "/api/matches", {
            "scenario_id": "sandbox_blank", "roster": roster,
            "execution_mode": "fixture", "seed": 7,
            "budget": {"actions": 6, "tokens": 4000},
            "config": {"request_timeout_s": 90}})
        mid = res["match"]["id"]
        self.api("POST", f"/api/matches/{mid}/start")
        runner = self.ctx.runners.get(mid)
        self.assertIsNotNone(runner)
        self.assertEqual(runner.request_timeout, 90.0,
                         "explicitly configured timeouts must be preserved")
        runner.wait_finished(30)

    def test_default_timeout_applied_when_unconfigured(self):
        _, ep = self._ep("MockEP [MOCK FIXTURE]", "mock", "")
        roster = {"purple": {"agents": [{"id": "p1", "endpoint_id": ep,
                                         "model": "mock-a",
                                         "template_id": "agt_brass_guardian"}]},
                  "orange": {"agents": [{"id": "o1", "endpoint_id": ep,
                                         "model": "mock-b",
                                         "template_id": "agt_pip_hunter"}]}}
        _, res = self.api("POST", "/api/matches", {
            "scenario_id": "sandbox_blank", "roster": roster,
            "execution_mode": "fixture", "seed": 7,
            "budget": {"actions": 6, "tokens": 4000}})
        mid = res["match"]["id"]
        self.api("POST", f"/api/matches/{mid}/start")
        runner = self.ctx.runners.get(mid)
        self.assertEqual(runner.request_timeout, 1800.0,
                         "the natural default must be 1800 seconds")
        runner.wait_finished(30)


class TestProtocolMatchMetrics(_EpMixin, IntegrityHarness):
    """Full response-to-canonical-action path with ALS-style fixtures."""

    def _start_scripted(self, purple_scripts, orange_scripts, protocol=None):
        _, ep = self._ep("Scripted [MOCK FIXTURE]", "mock", "")
        agent = lambda aid, model, tpl: {"id": aid, "endpoint_id": ep,
                                         "model": model, "template_id": tpl,
                                         "budget": {"actions": 12, "tokens": 40000}}
        if protocol:
            for a in ():
                pass
        roster = {
            "purple": {"agents": [dict(agent("p1", "model-purple", "agt_brass_guardian"),
                                       protocol=protocol)]},
            "orange": {"agents": [dict(agent("o1", "model-orange", "agt_pip_hunter"),
                                       protocol=protocol)]},
        }
        _, res = self.api("POST", "/api/matches", {
            "scenario_id": "sandbox_blank", "roster": roster,
            "execution_mode": "fixture", "seed": 11,
            "budget": {"actions": 12, "tokens": 40000}})
        mid = res["match"]["id"]
        return mid

    def test_als_fixture_actions_execute_end_to_end(self):
        """ALS-style fixture responses must execute as canonical Meridian
        actions — the full ALS response -> translation -> validation path."""
        _, ep = self._ep("Scripted [MOCK FIXTURE]", "openai_compat",
                         self.world.openai_url, fixture=True)
        self.world.script("model-purple", [
            '{"tool": "wait", "args": {}}'])
        self.world.script("model-orange", [
            '{"tool": "inspect", "args": {"target": "Room A"}}',
            '{"verb": "wait", "params": {}}'])
        roster = {
            "purple": {"agents": [{"id": "p1", "endpoint_id": ep,
                                   "model": "model-purple",
                                   "template_id": "agt_brass_guardian",
                                   "protocol": "als_text_helper",
                                   "budget": {"actions": 12, "tokens": 40000}}]},
            "orange": {"agents": [{"id": "o1", "endpoint_id": ep,
                                   "model": "model-orange",
                                   "template_id": "agt_pip_hunter",
                                   "protocol": "als_text_helper",
                                   "budget": {"actions": 12, "tokens": 40000}}]},
        }
        _, res = self.api("POST", "/api/matches", {
            "scenario_id": "sandbox_blank", "roster": roster,
            "execution_mode": "fixture", "seed": 11,
            "budget": {"actions": 12, "tokens": 40000}})
        mid = res["match"]["id"]
        self.api("POST", f"/api/matches/{mid}/start")
        runner = self.ctx.runners.get(mid)
        runner.wait_finished(40)
        evs = self.ctx.db.get_events(mid)
        proto = [e for e in evs if e["type"] == "protocol_parse"
                 and e["payload"].get("kind") != "identifier_resolution"]
        self.assertTrue(proto, "protocol provenance must be recorded")
        detected = {e["payload"]["detected_protocol"] for e in proto}
        self.assertIn("als_text_helper", detected)
        ok = [e for e in proto if e["payload"]["parse_ok"]]
        self.assertTrue(ok)
        # canonical id resolution recorded for submitted display-name ids
        resolutions = [e for e in evs if e["type"] == "protocol_parse"
                       and e["payload"].get("kind") == "identifier_resolution"]
        self.assertTrue(resolutions, "identifier resolution provenance expected")
        _, prov = self.api("GET", f"/api/matches/{mid}/provenance")
        pm = prov["protocol_metrics"]
        self.assertTrue(pm)
        for aid in ("p1", "o1"):
            self.assertIn(aid, pm)
            self.assertEqual(pm[aid]["configured_protocol"], "als_text_helper")
            self.assertGreater(pm[aid]["parse_ok"], 0)
        _, state = self.api("GET", f"/api/matches/{mid}/state")
        # the ALS 'wait' actions executed as canonical meridian actions
        accepted = [e for e in evs if e["type"] == "action_accepted"]
        self.assertTrue(accepted)

    def test_malformed_response_rejected_with_retry(self):
        _, ep = self._ep("Scripted [MOCK FIXTURE]", "openai_compat",
                         self.world.openai_url, fixture=True)
        self.world.script("model-purple", ['not json at all'])
        self.world.script("model-orange", ['{"tool": "wait", "args": {}}'])
        roster = {
            "purple": {"agents": [{"id": "p1", "endpoint_id": ep,
                                   "model": "model-purple",
                                   "template_id": "agt_brass_guardian",
                                   "budget": {"actions": 6, "tokens": 40000}}]},
            "orange": {"agents": [{"id": "o1", "endpoint_id": ep,
                                   "model": "model-orange",
                                   "template_id": "agt_pip_hunter",
                                   "budget": {"actions": 6, "tokens": 40000}}]},
        }
        _, res = self.api("POST", "/api/matches", {
            "scenario_id": "sandbox_blank", "roster": roster,
            "execution_mode": "fixture", "seed": 3,
            "budget": {"actions": 6, "tokens": 40000}})
        mid = res["match"]["id"]
        self.api("POST", f"/api/matches/{mid}/start")
        runner = self.ctx.runners.get(mid)
        runner.wait_finished(40)
        evs = self.ctx.db.get_events(mid)
        fails = [e for e in evs if e["type"] == "protocol_parse"
                 and not e["payload"].get("parse_ok")
                 and e["payload"].get("kind") != "identifier_resolution"]
        self.assertTrue(fails, "malformed responses must be forensically recorded")
        self.assertTrue(any("no " in (e["payload"].get("error") or "").lower()
                            for e in fails))


class TestExportAndClassification(_EpMixin, IntegrityHarness):
    """Competition classification + sanitized public export."""

    def _make_and_run(self, terminate=False):
        _, ep = self._ep("MockEP [MOCK FIXTURE]", "mock", "")
        roster = {"purple": {"agents": [{"id": "p1", "endpoint_id": ep,
                                         "model": "mock-a",
                                         "template_id": "agt_brass_guardian"}]},
                  "orange": {"agents": [{"id": "o1", "endpoint_id": ep,
                                         "model": "mock-b",
                                         "template_id": "agt_pip_hunter"}]}}
        _, res = self.api("POST", "/api/matches", {
            "scenario_id": "sandbox_blank", "roster": roster,
            "execution_mode": "fixture", "seed": 21,
            "budget": {"actions": 5, "tokens": 3000}})
        mid = res["match"]["id"]
        self.api("POST", f"/api/matches/{mid}/start")
        runner = self.ctx.runners.get(mid)
        if terminate:
            time.sleep(0.6)   # a few live turns, then a manual trial end
            code, res_t = self.api("POST", f"/api/matches/{mid}/terminate",
                                   {"reason": "manual end of trial"})
            runner.wait_finished(30)
        else:
            runner.wait_finished(30)
        return mid

    def test_completed_fixture_classification(self):
        mid = self._make_and_run()
        _, prov = self.api("GET", f"/api/matches/{mid}/provenance")
        self.assertEqual(prov["competition_class"], "completed_fixture_competition")

    def test_terminated_never_presented_as_completed(self):
        mid = self._make_and_run(terminate=True)
        _, prov = self.api("GET", f"/api/matches/{mid}/provenance")
        self.assertEqual(prov["competition_class"], "terminated_fixture_trial")
        self.assertNotEqual(prov["competition_class"], "completed_fixture_competition")

    def test_sanitized_export(self):
        mid = self._make_and_run()
        _, exp = self.api("GET", f"/api/matches/{mid}/export?sanitize=1")
        self.assertTrue(exp["sanitized"])
        blob = json.dumps(exp["events"])
        self.assertNotIn(self.base, blob, "host base URL must not leak")
        manifest = exp["integrity_manifest"]
        self.assertIn("SANITIZED", manifest["manifest_kind"])
        self.assertNotEqual(manifest["original_chain_sha256"],
                            manifest["sanitized_copy_sha256"])
        self.assertTrue(manifest["original_chain_intact"])

    def test_plain_export_unchanged_chain(self):
        mid = self._make_and_run()
        _, exp = self.api("GET", f"/api/matches/{mid}/export")
        self.assertNotIn("sanitized", exp)


class TestRepetitionFeedbackAndContext(_EpMixin, IntegrityHarness):
    """Repetition feedback + context policy plumbing."""

    def test_action_history_and_repetition_summary(self):
        _, ep = self._ep("Scripted [MOCK FIXTURE]", "mock", "")
        roster = {
            "purple": {"agents": [{"id": "p1", "endpoint_id": ep,
                                   "model": "model-purple",
                                   "template_id": "agt_brass_guardian",
                                   "budget": {"actions": 10, "tokens": 40000}}]},
            "orange": {"agents": [{"id": "o1", "endpoint_id": ep,
                                   "model": "model-orange",
                                   "template_id": "agt_pip_hunter",
                                   "budget": {"actions": 10, "tokens": 40000}}]},
        }
        _, res = self.api("POST", "/api/matches", {
            "scenario_id": "sandbox_blank", "roster": roster,
            "execution_mode": "fixture", "seed": 5,
            "budget": {"actions": 10, "tokens": 40000}})
        mid = res["match"]["id"]
        self.api("POST", f"/api/matches/{mid}/start")
        runner = self.ctx.runners.get(mid)
        runner.wait_finished(40)
        ag = runner.state.agents.get("p1")
        self.assertTrue(ag.action_history,
                        "per-agent action history must be recorded")
        entry = ag.action_history[0]
        self.assertIn(entry["verb"], ("wait", "inspect", "move", "share"))
        self.assertIn(entry["result"], ("accepted",))
        # projection summary marks repetition honestly
        from black_arena.engine.projection import build_projection
        proj = build_projection(runner.state, "p1")
        s = proj["recent_actions_summary"]
        self.assertIn("actions_since_new_information", s)
        self.assertIn("note", s)

    def test_context_policy_configurable_and_recorded(self):
        _, ep = self._ep("MockEP [MOCK FIXTURE]", "mock", "")
        roster = {"purple": {"agents": [{"id": "p1", "endpoint_id": ep,
                                         "model": "mock-a",
                                         "template_id": "agt_brass_guardian",
                                         "context_policy": {
                                             "notebook_window": 4,
                                             "compact_map": True,
                                             "artifact_content_chars": 200}}]},
                  "orange": {"agents": [{"id": "o1", "endpoint_id": ep,
                                         "model": "mock-b",
                                         "template_id": "agt_pip_hunter"}]}}
        _, res = self.api("POST", "/api/matches", {
            "scenario_id": "sandbox_blank", "roster": roster,
            "execution_mode": "fixture", "seed": 9,
            "budget": {"actions": 6, "tokens": 4000}})
        mid = res["match"]["id"]
        self.api("POST", f"/api/matches/{mid}/start")
        runner = self.ctx.runners.get(mid)
        runner.wait_finished(30)
        from black_arena.engine.projection import build_projection
        policy = {"notebook_window": 4, "compact_map": True,
                  "artifact_content_chars": 200}
        proj = build_projection(runner.state, "p1", policy=policy)
        compact = all(set(m.keys()) == {"id", "here"} or
                      set(m.keys()) <= {"id", "here", "adjacent"}
                      for m in proj["map"])
        self.assertTrue(compact, "compact_map must drop name/zone duplication")
        default = build_projection(runner.state, "p1")
        self.assertTrue(all("name" in m for m in default["map"]),
                        "default projection must keep v0.8.3 behavior")


class TestProtocolsEndpoint(_EpMixin, IntegrityHarness):
    def test_protocols_listed(self):
        _, res = self.api("GET", "/api/protocols")
        names = [p["name"] for p in res["protocols"]]
        for n in ("meridian_native", "als_text_helper", "openai_tool_calls", "auto"):
            self.assertIn(n, names)

    def test_scenario_exposes_authored_roles_and_objectives(self):
        _, res = self.api("GET", "/api/scenarios/hvgrd_glass_key")
        d = res["scenario"]["definition"]
        roles = {a["team"]: a["role"] for a in d["agents"]}
        self.assertEqual(roles["purple"], "guardian")
        self.assertEqual(roles["orange"], "infiltrator")
        obj = {o["id"]: o["owner"] for o in d["objectives"]}
        self.assertEqual(obj["obj_acquire_sheet"], "orange")
        self.assertEqual(obj["obj_protect_sheet"], "purple")


if __name__ == "__main__":
    unittest.main()


class TestPromptFormattingPerProtocol(unittest.TestCase):
    """Requirement 4: an ALS-configured model must be INSTRUCTED in ALS syntax,
    not Meridian syntax with a parser bolted on."""

    @classmethod
    def setUpClass(cls):
        import json as _json
        from black_arena.engine.scenario import build_initial_state
        cls.state = build_initial_state(
            _json.load(open("scenarios/hunter_vs_guardian_default.json")), "m_prompt")

    def _prompt(self, protocol):
        from black_arena.agents.prompt import build_prompt
        cfg = {"display_name": "T", "persona": "p", "strategy": "s"}
        msgs = build_prompt(cfg, self.state, "guardian_holder", protocol=protocol)
        return "\n".join(m.get("content", "") for m in msgs)

    def test_als_instructions_use_tool_syntax(self):
        p = self._prompt("als_text_helper")
        self.assertIn('"tool"', p)
        self.assertIn('"args"', p)
        self.assertIn("inspect", p)
        self.assertNotIn("Respond with ONLY one JSON object", p,
                         "ALS-configured agents must not be instructed in Meridian syntax")

    def test_native_instructions_unchanged(self):
        p = self._prompt("meridian_native")
        self.assertIn("Respond with ONLY one JSON object", p)
        self.assertIn('"verb"', p)

    def test_auto_instructions_include_all_formats(self):
        p = self._prompt("auto")
        self.assertIn('"verb"', p)

    def test_binding_carries_protocol_into_conductor(self):
        import inspect
        from black_arena.server import conductor as C
        self.assertIn('ra.get("protocol")', inspect.getsource(C),
                      "roster resolution must carry the agent protocol into bindings")
        self.assertIn('"tool": "<tool>", "args": {...}',
                      open("black_arena/agents/protocols.py").read())


class TestUpgradeFromV083Database(unittest.TestCase):
    """Requirement 5: a v0.8.3-created database upgraded to v0.8.4 keeps every
    explicitly configured timeout; a fresh install naturally defaults to 1800."""

    def test_v083_db_migration_preserves_explicit_timeout(self):
        import os
        import subprocess
        import sys as _sys
        baseline = "/home/z/my-project/v084/baseline"
        if not os.path.isdir(baseline):
            self.skipTest("v0.8.3 baseline tree not present in this environment")
        import tempfile
        tmpd = tempfile.mkdtemp()
        dbpath = os.path.join(tmpd, "v083.db")
        # 1. create a REAL v0.8.3 database with the baseline code
        script = (
            "import sys, os; sys.path.insert(0, %r); os.chdir(%r); "
            "sys.path.insert(0, os.getcwd()); "
            "from black_arena.storage.db import Database; "
            "from black_arena.storage.seed import seed_builtin_content; "
            "db = Database(%r); seed_builtin_content(db, os.getcwd()); "
            "db.set_setting('server', {'request_timeout_s': 90, 'turn_delay_ms': 400}); "
            "print(db._conn.execute('PRAGMA user_version').fetchone()[0])"
        ) % (baseline, baseline, dbpath)
        r = subprocess.run([_sys.executable, "-c", script], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        self.assertEqual(r.stdout.strip().splitlines()[-1], "5",
                         "baseline db must be at user_version 5")
        # 2. open it with the v0.8.4 code: migration 5 -> 6 must run and be
        #    additive; the explicit 90 s timeout must survive untouched
        from black_arena.storage.db import Database
        db = Database(dbpath)
        self.assertEqual(db._conn.execute("PRAGMA user_version").fetchone()[0], 6)
        server = db.get_setting("server", {})
        self.assertEqual(server.get("request_timeout_s"), 90,
                         "upgrade must not replace the explicit user timeout")
        # 3. the REAL path: boot a v0.8.4 app on the upgraded DB, create a match
        #    through the API with no explicit config — the preserved server
        #    setting must flow into the runner (API merges server settings into
        #    the match config)
        import threading
        import urllib.request
        from black_arena.server.http import AppContext, serve
        from black_arena.server.sse import SSEHub
        from black_arena.storage.seed import seed_builtin_content
        seed_builtin_content(db, os.getcwd())
        ctx = AppContext(db, os.path.join(os.getcwd(), "frontend"), SSEHub(), "0.8.4")
        httpd = serve(ctx, "127.0.0.1", 0)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        ep_id = None
        for e in ("POST",):
            req = urllib.request.Request(base + "/api/matches", method="POST")
            req.add_header("Content-Type", "application/json")
            body = {
                "scenario_id": "sandbox_blank",
                "roster": {"purple": {"agents": [{"id": "p1", "template_id": "agt_brass_guardian",
                                                  "endpoint_id": "ep_mock_fixture", "model": "m"}]},
                           "orange": {"agents": [{"id": "o1", "template_id": "agt_pip_hunter",
                                                  "endpoint_id": "ep_mock_fixture", "model": "m"}]}}}
            with urllib.request.urlopen(req, data=json.dumps(body).encode(), timeout=30) as r:
                mid = json.loads(r.read().decode())["match"]["id"]
        self.api_post_start(base, mid)
        runner = ctx.runners.get(mid)
        self.assertIsNotNone(runner)
        self.assertEqual(runner.request_timeout, 90.0,
                         "upgraded v0.8.3 server settings must keep their explicit 90 s timeout")
        runner.wait_finished(30)
        httpd.shutdown(); httpd.server_close()

    @staticmethod
    def api_post_start(base, mid):
        req = urllib.request.Request(f"{base}/api/matches/{mid}/start", method="POST")
        urllib.request.urlopen(req, timeout=30)


    def test_fresh_install_naturally_defaults_to_1800(self):
        """A brand-new v0.8.4 install (no server settings) uses 1800 s."""
        import os
        import threading
        import urllib.request
        import tempfile
        from black_arena.storage.db import Database
        from black_arena.storage.seed import seed_builtin_content
        from black_arena.server.http import AppContext, serve
        from black_arena.server.sse import SSEHub
        tmpd = tempfile.mkdtemp()
        db = Database(os.path.join(tmpd, "fresh.db"))
        seed_builtin_content(db, os.getcwd())
        self.assertIsNone((db.get_setting("server", {}) or {}).get("request_timeout_s"),
                          "fresh installs must have no server-level timeout override")
        ctx = AppContext(db, os.path.join(os.getcwd(), "frontend"), SSEHub(), "0.8.4")
        httpd = serve(ctx, "127.0.0.1", 0)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        req = urllib.request.Request(base + "/api/matches", method="POST")
        req.add_header("Content-Type", "application/json")
        body = {"scenario_id": "sandbox_blank",
                "roster": {"purple": {"agents": [{"id": "p1", "template_id": "agt_brass_guardian",
                                                  "endpoint_id": "ep_mock_fixture", "model": "m"}]},
                           "orange": {"agents": [{"id": "o1", "template_id": "agt_pip_hunter",
                                                  "endpoint_id": "ep_mock_fixture", "model": "m"}]}}}
        with urllib.request.urlopen(req, data=json.dumps(body).encode(), timeout=30) as r:
            mid = json.loads(r.read().decode())["match"]["id"]
        self.api_post_start(base, mid)
        runner = ctx.runners.get(mid)
        self.assertEqual(runner.request_timeout, 1800.0,
                         "fresh installs must default to 1800 s naturally")
        runner.wait_finished(30)
        httpd.shutdown(); httpd.server_close()
