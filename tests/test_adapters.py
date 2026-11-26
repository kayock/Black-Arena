"""Adapter tests against localhost mock inference servers (clearly labeled).

These verify the real adapter code paths (HTTP, discovery, params passthrough,
thinking controls, error classification). Real-inference endpoints are exercised
separately — see tests/acceptance.
"""

import json
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.mocks import BaseTestCase, FakeInferenceWorld, FakeOpenAIHandler
from black_arena.adapters import get_adapter, AdapterError
from black_arena.engine.events import EventFactory, Event
from black_arena.witness.recorder import verify_log
from black_arena.witness.twinforge import plan_twin


class TestAdapters(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.world = FakeInferenceWorld().__enter__()

    def tearDown(self):
        self.world.__exit__()
        super().tearDown()

    def test_openai_discovery(self):
        a = get_adapter("openai_compat")
        ep = {"name": "fixture", "kind": "openai_compat", "base_url": self.world.openai_url}
        models = a.discover(ep)
        ids = [m["id"] for m in models]
        self.assertIn("fixture-alpha", ids)

    def test_openai_test_ok(self):
        a = get_adapter("openai_compat")
        ep = {"name": "fixture", "kind": "openai_compat", "base_url": self.world.openai_url}
        res = a.test(ep)
        self.assertTrue(res["ok"])
        self.assertGreaterEqual(res["models"], 1)

    def test_openai_complete_and_params_passthrough(self):
        a = get_adapter("openai_compat")
        ep = {"name": "fixture", "kind": "openai_compat", "base_url": self.world.openai_url}
        res = a.complete(ep, "fixture-alpha",
                         [{"role": "user", "content": "act"}],
                         {"temperature": 0.31, "max_tokens": 128, "reasoning_effort": "low"})
        self.assertIn("verb", res["text"])
        self.assertEqual(res["usage"]["total_tokens"], 49)
        calls = [c for c in FakeOpenAIHandler.calls if c["model"] == "fixture-alpha"]
        self.assertEqual(calls[-1]["params"]["temperature"], 0.31)
        self.assertEqual(calls[-1]["params"]["reasoning_effort"], "low")
        self.assertNotIn("thinking", calls[-1]["params"])

    def test_user_params_never_overridden(self):
        a = get_adapter("vllm")
        ep = {"name": "v", "kind": "vllm", "base_url": self.world.openai_url}
        a.complete(ep, "fixture-beta", [{"role": "user", "content": "x"}],
                   {"temperature": 0.9, "chat_template_kwargs": {"enable_thinking": False}})
        call = [c for c in FakeOpenAIHandler.calls if c["model"] == "fixture-beta"][-1]
        self.assertEqual(call["params"]["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(call["params"]["temperature"], 0.9)

    def test_thinking_toggle_off_maps_for_compat(self):
        a = get_adapter("openai_compat")
        ep = {"name": "f", "kind": "openai_compat", "base_url": self.world.openai_url}
        a.complete(ep, "fixture-alpha", [{"role": "user", "content": "x"}], {"thinking": False})
        call = [c for c in FakeOpenAIHandler.calls if c["model"] == "fixture-alpha"][-1]
        self.assertEqual(call["params"]["reasoning_effort"], "low")

    def test_ollama_discovery_and_chat(self):
        a = get_adapter("ollama")
        ep = {"name": "ol", "kind": "ollama", "base_url": self.world.ollama_url}
        models = a.discover(ep)
        self.assertIn("tiny-fixture:latest", [m["id"] for m in models])
        res = a.complete(ep, "tiny-fixture:latest", [{"role": "user", "content": "x"}],
                         {"temperature": 0.5, "num_ctx": 4096, "thinking": False})
        self.assertIn("verb", res["text"])
        call = [c for c in FakeOpenAIHandler.calls if c.get("kind") == "ollama"][-1]
        self.assertEqual(call["options"]["temperature"], 0.5)
        self.assertEqual(call["options"]["num_ctx"], 4096)
        self.assertFalse(call["think"])

    def test_broken_endpoint_reports_clearly(self):
        a = get_adapter("openai_compat")
        ep = {"name": "broken", "kind": "openai_compat", "base_url": self.world.broken_url}
        res = a.test(ep)
        self.assertFalse(res["ok"])
        self.assertIn("HTTP 500", res["detail"])

    def test_connection_refused_classified(self):
        a = get_adapter("openai_compat")
        ep = {"name": "dead", "kind": "openai_compat",
              "base_url": "http://127.0.0.1:1/v1", "params": {"timeout": 2}}
        res = a.test(ep)
        self.assertFalse(res["ok"])
        self.assertIn(res["detail"].split(":")[0], ("connection failed", "connection"))

    def test_slow_endpoint_times_out(self):
        a = get_adapter("openai_compat")
        ep = {"name": "slow", "kind": "openai_compat", "base_url": self.world.slow_url}
        with self.assertRaises(AdapterError) as ctx:
            a.complete(ep, "m", [{"role": "user", "content": "x"}], {"timeout": 1})
        self.assertEqual(ctx.exception.kind, "timeout")

    def test_unknown_kind_rejected(self):
        with self.assertRaises(AdapterError):
            get_adapter("not_a_kind")

    def test_mock_adapter_labeled_fixture(self):
        a = get_adapter("mock")
        ep = {"name": "MOCK FIXTURE", "kind": "mock", "base_url": "mock://fixture"}
        res = a.test(ep)
        self.assertIn("not real inference", res["detail"])
        self.assertTrue(all("MOCK" in m["label"] for m in a.discover(ep)))


class TestEventChainAndLog(BaseTestCase):
    def test_verify_detects_payload_tamper(self):
        f = EventFactory()
        evs = [f.emit("t", "a", 0, {"n": i}) for i in range(4)]
        ok, _ = EventFactory.verify_chain(evs)
        self.assertTrue(ok)
        evs[2].payload["n"] = 42
        ok, bad = EventFactory.verify_chain(evs)
        self.assertFalse(ok)
        self.assertEqual(bad, 3)

    def test_db_log_roundtrip(self):
        from black_arena.storage.db import Database
        import tempfile
        d = tempfile.mkdtemp()
        db = Database(d + "/x.db")
        rec = __import__("black_arena.witness.recorder", fromlist=["x"]).WitnessRecorder("m1", db)
        e1 = rec.emit("match_started", None, 0, {"seed": 5})
        e2 = rec.emit("action_accepted", "a1", 1, {"verb": "wait"})
        self.assertEqual(e2["prev_hash"], e1["hash"])
        events = db.get_events("m1")
        self.assertEqual(len(events), 2)
        ok, bad = EventFactory.verify_chain([Event.from_dict(x) for x in events])
        self.assertTrue(ok)
        res = verify_log(db, "m1")
        self.assertTrue(res["intact"])
        db.close()


if __name__ == "__main__":
    unittest.main()
