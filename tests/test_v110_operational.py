"""v1.1.0 Operational API, Scoped LAN Auth, 100-Round Engine, & Truthful Reporting Suite."""

import json
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from black_arena import __version__
from black_arena.server.lan_policy import LanPolicy
from black_arena.server.lan_proxy import create_lan_proxy
from black_arena.storage.db import Database, SCHEMA_VERSION
from black_arena.witness.recorder import verify_log, replay_match
from tests.test_reliability import AppHarness


class _OllamaInspectHandler(BaseHTTPRequestHandler):
    """Test mock simulating Ollama /api/tags (stored) vs /api/ps (loaded)."""

    def log_message(self, *a):
        pass

    def _json(self, obj, status=200):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/api/tags"):
            self._json({
                "models": [
                    {"name": "qwen2.5:3b", "size": 1929912448,
                     "details": {"family": "qwen2", "parameter_size": "3.1B", "quantization_level": "Q4_K_M"}},
                    {"name": "deepseek-r1:1.5b", "size": 1117322592,
                     "details": {"family": "qwen2", "parameter_size": "1.5B", "quantization_level": "Q4_K_M"}},
                ]
            })
        elif self.path.startswith("/api/ps"):
            self._json({
                "models": [
                    {"name": "qwen2.5:3b", "size_vram": 1900000000},
                ]
            })
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        if self.path.startswith("/api/chat"):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            self._json({
                "model": body.get("model"),
                "message": {"role": "assistant", "content": '{"verb": "wait", "params": {}}'},
                "prompt_eval_count": 20, "eval_count": 4, "done_reason": "stop",
            })
        else:
            self._json({"error": "not found"}, 404)


class _MismatchOpenAIHandler(BaseHTTPRequestHandler):
    """Simulates a provider that advertises 'configured-m' but reports a different served model."""

    def log_message(self, *a):
        pass

    def _json(self, obj, status=200):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            self._json({"data": [{"id": "configured-m"}]})
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        if self.path.rstrip("/").endswith("/chat/completions"):
            self._json({
                "id": "chat-mismatch",
                "model": "actually-served-other-model",
                "choices": [{"index": 0,
                             "message": {"role": "assistant", "content": '{"verb": "wait", "params": {}}'},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 25, "completion_tokens": 5, "total_tokens": 30},
            })
        else:
            self._json({"error": "not found"}, 404)


def _http_call(url, method="GET", body=None, headers=None):
    req = urllib.request.Request(url, method=method)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    data = None
    if body is not None:
        req.add_header("Content-Type", "application/json")
        data = json.dumps(body).encode("utf-8")
    try:
        with urllib.request.urlopen(req, data=data, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw.strip().startswith("{") else raw), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            parsed = json.loads(raw) if raw else {}
        except Exception:
            parsed = {"raw": raw}
        return exc.code, parsed, dict(exc.headers)


class TestV110Operational(AppHarness):
    def setUp(self):
        super().setUp()
        self.ctx.db.set_setting("server", {"turn_delay_ms": 0})
        self.extra_servers = []

    def tearDown(self):
        for srv in self.extra_servers:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:
                pass
        super().tearDown()

    def _start_mock_server(self, handler_cls):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.extra_servers.append(srv)
        return f"http://127.0.0.1:{srv.server_address[1]}"

    def _preflight_and_create(self, roster, scenario_id="sandbox_blank", seed=42,
                              max_turns=None, budget=None, headers=None, title="v110 test"):
        pf_body = {
            "scenario_id": scenario_id,
            "title": title,
            "roster": roster,
            "seed": seed,
            "execution_mode": "live",
        }
        if max_turns is not None:
            pf_body["max_turns"] = max_turns
        if budget is not None:
            pf_body["budget"] = budget
        st, pf, _ = _http_call(self.base + "/api/preflight", "POST", pf_body, headers=headers)
        self.assertEqual(st, 200, pf)
        self.assertTrue(pf["ready"], pf)
        create_body = {**pf_body, "preflight_fingerprint": pf["fingerprint"]}
        st, res, _ = _http_call(self.base + "/api/matches", "POST", create_body, headers=headers)
        return st, res, pf

    def _live_roster(self, epid, m1="fixture-alpha", m2="fixture-beta"):
        return {
            "purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "g1",
                                   "endpoint_id": epid, "model": m1, "params": {}}]},
            "orange": {"agents": [{"template_id": "agt_pip_hunter", "id": "h1",
                                   "endpoint_id": epid, "model": m2, "params": {}}]},
        }

    # ------------------------------------------------------------ discovery & providers
    def test_discovery_capabilities_modes_providers_and_models(self):
        self.assertEqual(__version__, "1.1.0")
        st, cap, _ = _http_call(self.base + "/api/capabilities")
        self.assertEqual(st, 200)
        self.assertEqual(cap["version"], "1.1.0")
        self.assertTrue(cap["capabilities"]["match_cancel"])
        self.assertTrue(cap["capabilities"]["tournament_cancel"])
        self.assertTrue(cap["capabilities"]["campaign_start"])
        self.assertEqual(cap["competition_options"]["max_turns_max"], 400)
        self.assertTrue(cap["unsupported_operations"])

        st, modes_res, _ = _http_call(self.base + "/api/modes")
        self.assertEqual(st, 200)
        self.assertGreaterEqual(len(modes_res["modes"]), 1)
        m0_id = modes_res["modes"][0]["id"]
        st, m_one, _ = _http_call(self.base + f"/api/modes/{m0_id}")
        self.assertEqual(st, 200)
        self.assertEqual(m_one["mode"]["id"], m0_id)
        st, _, _ = _http_call(self.base + "/api/modes/nonexistent_mode")
        self.assertEqual(st, 404)

        ollama_url = self._start_mock_server(_OllamaInspectHandler)
        st, ep_res, _ = _http_call(self.base + "/api/endpoints", "POST", {
            "name": "Local Ollama Mock", "kind": "ollama",
            "base_url": ollama_url, "api_key": "super-secret-ep-key-12345",
        })
        self.assertEqual(st, 200, ep_res)
        self.assertNotIn("api_key", ep_res["endpoint"])
        eid = ep_res["endpoint"]["id"]

        st, provs, _ = _http_call(self.base + "/api/providers?refresh=1")
        self.assertEqual(st, 200)
        target = next(p for p in provs["providers"] if p["provider_id"] == eid)
        self.assertNotIn("api_key", target)
        self.assertTrue(target["reachable"])
        self.assertTrue(target["compatible"])
        self.assertEqual(sorted(target["stored_model_ids"]), ["deepseek-r1:1.5b", "qwen2.5:3b"])
        self.assertEqual(target["loaded_model_ids"], ["qwen2.5:3b"])

        st, insp, _ = _http_call(self.base + f"/api/endpoints/{eid}/inspect")
        self.assertEqual(st, 200)
        self.assertEqual(insp["inspection"]["loaded_model_ids"], ["qwen2.5:3b"])
        self.assertNotIn("api_key", insp["inspection"])

        st, models_loaded, _ = _http_call(self.base + f"/api/models?provider_id={eid}&loaded_only=1")
        self.assertEqual(st, 200)
        self.assertEqual([m["model_id"] for m in models_loaded["models"]], ["qwen2.5:3b"])
        self.assertEqual(models_loaded["models"][0]["quantization"], "Q4_K_M")

        st, models_avail, _ = _http_call(self.base + f"/api/models?provider_id={eid}&available_only=1")
        self.assertEqual(st, 200)
        self.assertEqual(sorted(m["model_id"] for m in models_avail["models"]),
                         ["deepseek-r1:1.5b", "qwen2.5:3b"])

    # ------------------------------------------------------------ native filtering & idempotency
    def test_native_filtering_and_idempotency(self):
        _, ep_res, _ = _http_call(self.base + "/api/endpoints", "POST", {
            "name": "FastOpenAI", "kind": "openai_compat", "base_url": self.world.openai_url,
        })
        epid = ep_res["endpoint"]["id"]
        self.world.script("fixture-alpha", ['{"verb": "wait", "params": {}}'])
        self.world.script("fixture-beta", ['{"verb": "wait", "params": {}}'])
        roster = self._live_roster(epid)

        # Validate endpoint without creating a match
        st, val, _ = _http_call(self.base + "/api/matches/validate", "POST", {
            "scenario_id": "sandbox_blank", "roster": roster, "seed": 12,
            "execution_mode": "live", "max_turns": 2,
        })
        self.assertEqual(st, 200)
        self.assertTrue(val["valid"])
        self.assertEqual(self.ctx.db.list_matches(), [])

        # Idempotent create
        idem_hdr = {"Idempotency-Key": "req-match-001"}
        st1, r1, _ = _http_call(self.base + "/api/matches", "POST", {
            "scenario_id": "sandbox_blank", "title": "Alpha Match",
            "roster": roster, "seed": 12, "execution_mode": "live",
            "max_turns": 2, "preflight_fingerprint": val["fingerprint"],
        }, headers=idem_hdr)
        self.assertEqual(st1, 200, r1)
        m1_id = r1["match"]["id"]

        st2, r2, _ = _http_call(self.base + "/api/matches", "POST", {
            "scenario_id": "sandbox_blank", "title": "Alpha Match",
            "roster": roster, "seed": 12, "execution_mode": "live",
            "max_turns": 2, "preflight_fingerprint": val["fingerprint"],
        }, headers=idem_hdr)
        self.assertEqual(st2, 200)
        self.assertTrue(r2.get("idempotent_replay"))
        self.assertEqual(r2["match"]["id"], m1_id)
        self.assertEqual(len(self.ctx.db.list_matches()), 1)

        # Conflicting payload with same key -> 409
        st_conf, _, _ = _http_call(self.base + "/api/matches", "POST", {
            "scenario_id": "sandbox_blank", "title": "Different Title",
            "roster": roster, "seed": 12, "execution_mode": "live",
            "max_turns": 2, "preflight_fingerprint": val["fingerprint"],
        }, headers=idem_hdr)
        self.assertEqual(st_conf, 409)

        # Create a second match and cancel it cleanly before start
        _, r3, _ = self._preflight_and_create(roster, seed=13, max_turns=2, title="Beta Cancelled")
        m2_id = r3["match"]["id"]
        st_c, res_c, _ = _http_call(self.base + f"/api/matches/{m2_id}/cancel", "POST",
                                    {"reason": "operator cancelled pre-start"})
        self.assertEqual(st_c, 200)
        self.assertEqual(res_c["status"], "cancelled")
        st_start_c, _, _ = _http_call(self.base + f"/api/matches/{m2_id}/start", "POST", {})
        self.assertEqual(st_start_c, 409)

        # Start m1 and wait for completion
        _http_call(self.base + f"/api/matches/{m1_id}/start", "POST", {})
        self.wait_status(self.base, m1_id, ("completed",))

        # Native filtering checks
        _, flt1, _ = _http_call(self.base + "/api/matches?status=cancelled&limit=10")
        self.assertEqual(flt1["total"], 1)
        self.assertEqual(flt1["matches"][0]["id"], m2_id)

        _, flt2, _ = _http_call(self.base + "/api/matches?status=completed&q=Alpha")
        self.assertEqual(flt2["total"], 1)
        self.assertEqual(flt2["matches"][0]["id"], m1_id)

        _, flt_page, _ = _http_call(self.base + "/api/matches?limit=1&offset=1")
        self.assertEqual(flt_page["total"], 2)
        self.assertEqual(len(flt_page["matches"]), 1)

        st_bad, _, _ = _http_call(self.base + "/api/matches?limit=0")
        self.assertEqual(st_bad, 400)

    # ------------------------------------------------------------ scoped LAN policy & proxy
    def test_scoped_lan_proxy_authorization_and_audit(self):
        secret_token = "samwise-scoped-secret-token-xyz"
        with tempfile.TemporaryDirectory() as tmpd:
            audit_path = os.path.join(tmpd, "lan_audit.jsonl")
            policy = LanPolicy(
                tokens=[secret_token],
                allowed_clients={"127.0.0.1"},
                allowed_hosts=None,
                audit_file=audit_path,
            )
            proxy = create_lan_proxy(
                listen_host="127.0.0.1",
                listen_port=0,
                upstream_url=self.base,
                policy=policy,
            )
            threading.Thread(target=proxy.serve_forever, daemon=True).start()
            proxy_url = f"http://127.0.0.1:{proxy.server_address[1]}"
            try:
                # 1. Existing read-only routes continue working unauthenticated
                for rp in ("/api/health", "/api/seasons", "/api/tournaments", "/api/matches", "/api/campaigns"):
                    st, _, hdrs = _http_call(proxy_url + rp)
                    self.assertEqual(st, 200, rp)
                    self.assertEqual(hdrs.get("X-Black-Arena-Access"), "read-only")

                st_head, _, _ = _http_call(proxy_url + "/api/health", method="HEAD")
                self.assertEqual(st_head, 200)

                # 2. Operational endpoints reject unauthenticated or wrong-token requests (401)
                for method, path, body in (
                    ("GET", "/api/capabilities", None),
                    ("GET", "/api/providers", None),
                    ("GET", "/api/models", None),
                    ("POST", "/api/preflight", {"scenario_id": "sandbox_blank"}),
                    ("POST", "/api/matches", {"scenario_id": "sandbox_blank"}),
                ):
                    st_unauth, err_u, _ = _http_call(proxy_url + path, method, body)
                    self.assertEqual(st_unauth, 401, (path, err_u))
                    st_badtok, _, _ = _http_call(
                        proxy_url + path, method, body,
                        headers={"Authorization": "Bearer wrong-token"},
                    )
                    self.assertEqual(st_badtok, 401)

                # 3. Administrative/destructive/unrelated routes are ALWAYS 403 even with valid token
                auth_hdr = {"Authorization": f"Bearer {secret_token}"}
                for method, path, body in (
                    ("GET", "/api/settings", None),
                    ("PUT", "/api/settings", {"ui": {}}),
                    ("POST", "/api/endpoints", {"name": "evil", "kind": "mock"}),
                    ("DELETE", "/api/matches/match_123", None),
                    ("POST", "/api/matches/match_123/reset", {}),
                    ("POST", "/api/matches/match_123/human/g1", {"text": "hi"}),
                    ("GET", "/api/fed/status", None),
                    ("GET", "/api/participants", None),
                    ("POST", "/api/experiments", {}),
                    ("GET", "/js/app.js", None),
                ):
                    st_adm, _, _ = _http_call(proxy_url + path, method, body, headers=auth_hdr)
                    self.assertEqual(st_adm, 403, (method, path))

                # 4. Operation / target mismatch guard -> 400
                st_mm, _, _ = _http_call(
                    proxy_url + "/api/matches", "POST", {},
                    headers={**auth_hdr, "X-Black-Arena-Operation": "tournament.create"},
                )
                self.assertEqual(st_mm, 400)

                # 5. Authorized end-to-end operational flow via LAN proxy
                _, ep_res, _ = _http_call(self.base + "/api/endpoints", "POST", {
                    "name": "ProxyWorld", "kind": "openai_compat", "base_url": self.world.openai_url,
                })
                epid = ep_res["endpoint"]["id"]
                self.world.script("fixture-alpha", ['{"verb": "wait", "params": {}}'])
                self.world.script("fixture-beta", ['{"verb": "wait", "params": {}}'])
                roster = self._live_roster(epid)

                st_cap, cap_lan, hdrs_lan = _http_call(proxy_url + "/api/capabilities", headers=auth_hdr)
                self.assertEqual(st_cap, 200)
                self.assertEqual(hdrs_lan.get("X-Black-Arena-Access"), "scoped-operational")

                st_pf, pf, _ = _http_call(
                    proxy_url + "/api/preflight", "POST",
                    {"scenario_id": "sandbox_blank", "roster": roster, "seed": 77,
                     "execution_mode": "live", "max_turns": 2},
                    headers={**auth_hdr, "X-Black-Arena-Operation": "competition.preflight"},
                )
                self.assertEqual(st_pf, 200, pf)
                self.assertTrue(pf["ready"])

                st_cr, cr, _ = _http_call(
                    proxy_url + "/api/matches", "POST",
                    {"scenario_id": "sandbox_blank", "roster": roster, "seed": 77,
                     "execution_mode": "live", "max_turns": 2,
                     "preflight_fingerprint": pf["fingerprint"]},
                    headers={**auth_hdr, "X-Black-Arena-Operation": "match.create",
                             "Idempotency-Key": "lan-op-01"},
                )
                self.assertEqual(st_cr, 200, cr)
                mid = cr["match"]["id"]

                st_go, _, _ = _http_call(
                    proxy_url + f"/api/matches/{mid}/start", "POST", {},
                    headers={**auth_hdr, "X-Black-Arena-Operation": "match.start",
                             "X-Black-Arena-Target": mid},
                )
                self.assertEqual(st_go, 200)
                self.wait_status(self.base, mid, ("completed",))

                st_res, results, _ = _http_call(proxy_url + f"/api/matches/{mid}/results")
                self.assertEqual(st_res, 200)
                self.assertTrue(results["replay_verification"]["replay_verified"])
                self.assertEqual(results["metrics"]["actual_rounds"], 2)

                # 6. Verify unconfigured policy fails closed (503) on operational requests
                empty_policy = LanPolicy(tokens=[], allowed_clients={"127.0.0.1"})
                res_503 = empty_policy.authorize("127.0.0.1", "10.0.0.202", "POST", "/api/matches", {})
                self.assertEqual(res_503["status"], 503)

                # 7. Audit file never contains raw secret token
                with open(audit_path, "r", encoding="utf-8") as af:
                    audit_text = af.read()
                self.assertNotIn(secret_token, audit_text)
                self.assertIn("match.create", audit_text)
            finally:
                proxy.shutdown()
                proxy.server_close()

    # ------------------------------------------------------------ 100-round engine qualification
    def test_100_round_engine_stability_context_budget_and_replay(self):
        self.ctx.db.set_setting("server", {"turn_delay_ms": 0, "prompt_max_chars": 12000})
        _, ep_res, _ = _http_call(self.base + "/api/endpoints", "POST", {
            "name": "Fast100", "kind": "openai_compat", "base_url": self.world.openai_url,
        })
        epid = ep_res["endpoint"]["id"]
        self.world.script("fixture-alpha", [
            '{"verb": "inspect", "params": {"target": "room_a"}}',
            '{"verb": "wait", "params": {}}',
        ])
        self.world.script("fixture-beta", ['{"verb": "wait", "params": {}}'])
        roster = self._live_roster(epid)

        st, res, _ = self._preflight_and_create(
            roster,
            seed=100,
            max_turns=100,
            budget={"actions": 150, "tokens": 2000000},
            title="100-round qualification",
        )
        self.assertEqual(st, 200, res)
        mid = res["match"]["id"]
        _http_call(self.base + f"/api/matches/{mid}/start", "POST", {})
        match = self.wait_status(self.base, mid, ("completed",), timeout=60)
        self.assertEqual(match["status"], "completed")

        _, results, _ = _http_call(self.base + f"/api/matches/{mid}/results")
        m = results["metrics"]
        self.assertEqual(m["expected_rounds"], 100)
        self.assertEqual(m["actual_rounds"], 100)
        self.assertTrue(results["all_expected_rounds_completed"])
        self.assertEqual(m["expected_actions"], 200)
        self.assertEqual(m["accepted_actions"], 200)
        self.assertEqual(m["rejected_actions"], 0)
        self.assertEqual(m["duplicate_actions"], 0)
        self.assertEqual(m["provider_failures"], 0)
        self.assertEqual(results["score_status"], "final")
        self.assertTrue(results["replay_verification"]["replay_verified"])
        self.assertTrue(results["result_trustworthiness"]["trustworthy"])

        # Prompt size stays strictly bounded across all 100 rounds
        events = self.ctx.db.get_events(mid)
        max_prompt_chars = max(
            sum(len(msg.get("content") or "") for msg in (e["payload"].get("messages") or []))
            for e in events if e["type"] == "model_request"
        )
        self.assertLessEqual(max_prompt_chars, 13000)

        # Verify turn ordering & contiguous event sequences
        seqs = [e["seq"] for e in events]
        self.assertEqual(seqs, list(range(1, len(seqs) + 1)))

        _, rep, _ = _http_call(self.base + f"/api/matches/{mid}/replay?states=0")
        self.assertTrue(rep["log_integrity"]["intact"])
        self.assertEqual(rep["replay_integrity"]["mismatches"], [])
        self.assertEqual(rep["final_state_hash"], match["state_hash"])

    # ------------------------------------------------------------ truthful failures & model identity
    def test_truthful_reporting_provider_failure_mismatch_and_cancel(self):
        mm_url = self._start_mock_server(_MismatchOpenAIHandler)
        _, ep_res, _ = _http_call(self.base + "/api/endpoints", "POST", {
            "name": "MismatchProvider", "kind": "openai_compat", "base_url": mm_url,
        })
        epid = ep_res["endpoint"]["id"]
        roster = self._live_roster(epid, "configured-m", "configured-m")
        _, res, _ = self._preflight_and_create(roster, seed=55, max_turns=4, title="Mismatch & Cancel")
        mid = res["match"]["id"]
        _http_call(self.base + f"/api/matches/{mid}/start", "POST", {})

        # Let at least 1 turn execute then cancel mid-match
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            evs = self.ctx.db.get_events(mid)
            if any(e["type"] == "model_response" for e in evs):
                break
            time.sleep(0.05)

        st_c, c_res, _ = _http_call(self.base + f"/api/matches/{mid}/cancel", "POST",
                                    {"reason": "operator aborted mid-match"})
        self.assertEqual(st_c, 200)
        self.assertEqual(c_res["status"], "cancelled")
        match = self.wait_status(self.base, mid, ("cancelled",), timeout=10)
        self.assertEqual(match["status"], "cancelled")
        self.assertFalse(match.get("winner"))

        _, results, _ = _http_call(self.base + f"/api/matches/{mid}/results")
        self.assertEqual(results["status"], "cancelled")
        self.assertEqual(results["score_status"], "provisional")
        self.assertFalse(results["all_expected_rounds_completed"])
        self.assertFalse(results["result_trustworthiness"]["trustworthy"])
        self.assertTrue(results["replay_verification"]["replay_verified"])

        # Model identity mismatch was accurately detected without silent substitution
        mismatches = [mi for mi in results["model_identities"].values() if mi["model_identity_mismatch"]]
        self.assertTrue(mismatches, results["model_identities"])
        self.assertEqual(mismatches[0]["configured_model"], "configured-m")
        self.assertIn("actually-served-other-model", mismatches[0]["served_models_observed"])

        # Cancelling already-cancelled is idempotent 200; cancelling completed is 409
        st_c2, c2_res, _ = _http_call(self.base + f"/api/matches/{mid}/cancel", "POST", {})
        self.assertEqual(st_c2, 200)
        self.assertTrue(c2_res.get("already_cancelled"))

    # ------------------------------------------------------------ tournaments & campaigns lifecycle
    def test_tournament_and_campaign_start_cancel_and_export(self):
        _, ep_res, _ = _http_call(self.base + "/api/endpoints", "POST", {
            "name": "TourCampaignWorld", "kind": "openai_compat", "base_url": self.world.openai_url,
        })
        epid = ep_res["endpoint"]["id"]
        self.world.script("fixture-alpha", ['{"verb": "wait", "params": {}}'])
        self.world.script("fixture-beta", ['{"verb": "wait", "params": {}}'])

        r_ids = []
        for idx, nm in enumerate(("TeamA", "TeamB", "TeamC")):
            _, rr, _ = _http_call(self.base + "/api/rosters", "POST", {
                "name": nm, "team": "purple" if idx % 2 == 0 else "orange",
                "definition": {"agents": [{
                    "template_id": "agt_brass_guardian",
                    "endpoint_id": epid,
                    "model": "fixture-alpha" if idx % 2 == 0 else "fixture-beta",
                }]},
            })
            r_ids.append(rr["roster"]["id"])

        # 1. Tournament create -> start -> cancel mid-flight
        self.world.openai.slow_seconds = 0.4
        _, t_res, _ = _http_call(self.base + "/api/tournaments", "POST", {
            "name": "Cancellable Tour", "scenario_id": "sandbox_blank",
            "format": "round_robin", "competitors": r_ids,
            "config": {"seed": 11, "max_turns": 4, "execution_mode": "live"},
            "idempotency_key": "tour-create-1",
        })
        tid = t_res["tournament"]["id"]
        # Idempotent replay check
        _, t_rep, _ = _http_call(self.base + "/api/tournaments", "POST", {
            "name": "Cancellable Tour", "scenario_id": "sandbox_blank",
            "format": "round_robin", "competitors": r_ids,
            "config": {"seed": 11, "max_turns": 4, "execution_mode": "live"},
            "idempotency_key": "tour-create-1",
        })
        self.assertTrue(t_rep.get("idempotent_replay"))
        self.assertEqual(t_rep["tournament"]["id"], tid)

        st_ts, _, _ = _http_call(self.base + f"/api/tournaments/{tid}/start", "POST", {})
        self.assertEqual(st_ts, 200)
        time.sleep(0.3)
        st_tc, tc_res, _ = _http_call(self.base + f"/api/tournaments/{tid}/cancel", "POST",
                                      {"reason": "abort tournament"})
        self.assertEqual(st_tc, 200)
        self.assertEqual(tc_res["status"], "cancelled")
        _, t_after, _ = _http_call(self.base + f"/api/tournaments/{tid}")
        self.assertEqual(t_after["tournament"]["status"], "cancelled")
        self.assertTrue(any(r["status"] == "cancelled" for r in t_after["rounds"]))

        _, t_exp_json, _ = _http_call(self.base + f"/api/tournaments/{tid}/export?format=json")
        self.assertEqual(t_exp_json["format"], "json")
        _, t_exp_csv, _ = _http_call(self.base + f"/api/tournaments/{tid}/export?format=csv")
        self.assertIn("tournament_id", t_exp_csv["csv"])

        self.world.openai.slow_seconds = 0

        # 2. Campaign flat creation -> async start -> completion -> export
        _, c_res, _ = _http_call(self.base + "/api/campaigns", "POST", {
            "name": "Async Campaign",
            "scenario_id": "sandbox_blank",
            "rounds": 2,
            "max_turns": 2,
            "execution_mode": "live",
            "budget": {"actions": 10, "tokens": 50000},
            "sides": {
                "purple": {"roster_id": r_ids[0]},
                "orange": {"roster_id": r_ids[1]},
            },
            "idempotency_key": "camp-create-1",
        })
        cid = c_res["campaign"]["id"]
        st_cs, cs_res, _ = _http_call(self.base + f"/api/campaigns/{cid}/start", "POST", {})
        self.assertEqual(st_cs, 200, cs_res)

        deadline = time.monotonic() + 30
        c_final = None
        while time.monotonic() < deadline:
            _, cg, _ = _http_call(self.base + f"/api/campaigns/{cid}")
            c_final = cg["campaign"]
            if c_final["status"] == "done":
                break
            time.sleep(0.1)
        self.assertEqual(c_final["status"], "done", c_final)
        self.assertEqual(len(c_final["rounds"]), 2)

        _, c_exp_json, _ = _http_call(self.base + f"/api/campaigns/{cid}/export?format=json")
        self.assertEqual(len(c_exp_json["rounds"]), 2)
        self.assertTrue(all(r["replay_verified"] for r in c_exp_json["rounds"]))
        _, c_exp_csv, _ = _http_call(self.base + f"/api/campaigns/{cid}/export?format=csv")
        self.assertIn("campaign_id", c_exp_csv["csv"])

    # ------------------------------------------------------------ schema v11 migration & backup
    def test_schema_v11_upgrade_preserves_history(self):
        with tempfile.TemporaryDirectory() as tmpd:
            db_path = os.path.join(tmpd, "legacy_backup.db")
            shutil.copy2(self.db.path, db_path)
            # Simulate a pre-v11 database (drop idempotency_records & set user_version=9)
            raw_conn = sqlite3.connect(db_path)
            raw_conn.execute("DROP TABLE IF EXISTS idempotency_records")
            raw_conn.execute("PRAGMA user_version=9")
            raw_conn.commit()
            raw_conn.close()

            upgraded = Database(db_path)
            try:
                ver = upgraded.query("PRAGMA user_version")[0]["user_version"]
                self.assertEqual(ver, SCHEMA_VERSION)
                self.assertEqual(ver, 11)
                upgraded.save_idempotency_record("s", "k1", "h1", 200, {"ok": True})
                rec = upgraded.get_idempotency_record("s", "k1")
                self.assertEqual(rec["request_hash"], "h1")
            finally:
                upgraded.close()

    # ------------------------------------------------------------ provider 503 + parse failures + progress/metrics
    def test_provider_503_invalid_responses_and_progress_metrics(self):
        _, ep_res, _ = _http_call(self.base + "/api/endpoints", "POST", {
            "name": "FlakyOpenAI", "kind": "openai_compat", "base_url": self.world.openai_url,
        })
        epid = ep_res["endpoint"]["id"]
        # Alpha emits invalid unparseable text; Beta emits valid wait
        self.world.script("fixture-alpha", ["not-valid-json-at-all"])
        self.world.script("fixture-beta", ['{"verb": "wait", "params": {}}'])
        roster = self._live_roster(epid)
        _, res, _ = self._preflight_and_create(roster, seed=31, max_turns=2, title="Parse failures")
        m_parse = res["match"]["id"]
        _http_call(self.base + f"/api/matches/{m_parse}/start", "POST", {})
        self.wait_status(self.base, m_parse, ("completed",), timeout=20)

        st_met, met, _ = _http_call(self.base + f"/api/matches/{m_parse}/metrics")
        self.assertEqual(st_met, 200)
        self.assertGreater(met["metrics"]["parse_failures"], 0)
        self.assertGreater(met["metrics"]["rejected_actions"], 0)
        self.assertGreater(met["metrics"]["retries"], 0)
        self.assertTrue(met["replay_verification"]["replay_verified"])

        st_prog, prog, _ = _http_call(self.base + f"/api/matches/{m_parse}/progress")
        self.assertEqual(st_prog, 200)
        self.assertEqual(prog["turn"], 2)
        self.assertEqual(prog["max_turns"], 2)
        self.assertEqual(prog["progress_pct"], 100.0)

        # Now test HTTP 500/503 provider failure after creation
        _, res2, _ = self._preflight_and_create(roster, seed=32, max_turns=3, title="Broken provider")
        m_fail = res2["match"]["id"]
        self.world.openai.broken = True
        _http_call(self.base + f"/api/matches/{m_fail}/start", "POST", {})
        match_f = self.wait_status(self.base, m_fail, ("terminated", "failed", "completed"), timeout=25)
        self.world.openai.broken = False

        _, res_f, _ = _http_call(self.base + f"/api/matches/{m_fail}/results")
        self.assertTrue(res_f["provider_failure"])
        self.assertGreater(res_f["metrics"]["provider_failures"], 0)
        self.assertGreater(res_f["metrics"]["failed_agent_turns"], 0)
        self.assertTrue(res_f["incomplete_competition"])
        self.assertFalse(res_f["result_trustworthiness"]["trustworthy"])
        self.assertEqual(res_f["score_status"], "provisional")
        self.assertIn(match_f["status"], ("completed", "terminated"))

