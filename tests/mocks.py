"""Shared test fixtures: a tiny fake inference world running on localhost.

These are clearly labeled MOCK endpoints for automated tests only. They prove
the adapter/API plumbing end-to-end; real-inference acceptance tests are listed
separately and skipped unless BLACK_ARENA_LIVE_ENDPOINT is configured.
"""

from contextlib import ExitStack
import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeOpenAIHandler(BaseHTTPRequestHandler):
    """OpenAI-compatible fixture: /v1/models + /v1/chat/completions."""

    # model -> list of scripted chat contents (cycled); class-level, mutable
    scripts = {}
    calls = []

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
            # offer exactly what this fixture can execute: explicit models,
            # else everything scripted, else the built-in demo ids
            offered = (list(self.server.models or []) or list(self.server.scripts.keys())
                       or ["fixture-alpha", "fixture-beta"])
            self._json({"data": [{"id": m} for m in offered]})
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        # runtime degradation toggles (set AFTER match creation): broken mode
        # returns 500, slow mode delays — used to verify runtime failure
        # tolerance honestly, without tripping creation-time validation
        if getattr(self.server, "broken", False):
            body = b"boom"
            self.send_response(500)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        delay = getattr(self.server, "slow_seconds", 0) or 0
        if delay:
            time.sleep(delay)
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self._json({"error": "not found"}, 404)
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        model = body.get("model", "fixture-alpha")
        params = {k: v for k, v in body.items() if k not in ("model", "messages", "stream")}
        FakeOpenAIHandler.calls.append({"model": model, "params": params,
                                        "n_messages": len(body.get("messages") or [])})
        script = self.server.scripts.get(model) or FakeOpenAIHandler.scripts.get(model) \
            or ['{"verb": "wait", "params": {}}']
        idx = self.server.cursors.setdefault(model, 0)
        self.server.cursors[model] = idx + 1
        content = script[idx % len(script)]
        message = content if isinstance(content, dict) else {"content": content}
        self._json({
            "id": f"chat-{uuid.uuid4().hex[:8]}",
            "model": model,
            "choices": [{"index": 0,
                         "message": {"role": "assistant", **message},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 42, "completion_tokens": 7, "total_tokens": 49},
        })


class FakeOllamaHandler(BaseHTTPRequestHandler):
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
            self._json({"models": [{"name": "tiny-fixture:latest",
                                    "details": {"parameter_size": "1B"}}]})
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        if self.path.startswith("/api/chat"):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            FakeOpenAIHandler.calls.append({"model": body.get("model"), "kind": "ollama",
                                            "options": body.get("options"),
                                            "think": body.get("think")})
            self._json({"model": body.get("model"),
                        "message": {"role": "assistant",
                                    "content": '{"verb": "wait", "params": {}}'},
                        "prompt_eval_count": 30, "eval_count": 5, "done_reason": "stop"})
        else:
            self._json({"error": "not found"}, 404)


class BrokenHandler(BaseHTTPRequestHandler):
    """Always 500s — used to verify clear failure reporting."""

    def log_message(self, *a):
        pass

    def do_GET(self):
        body = b"boom"
        self.send_response(500)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_POST = do_GET


class SlowHandler(BaseHTTPRequestHandler):
    """Sleeps longer than any reasonable test timeout."""

    def log_message(self, *a):
        pass

    def do_POST(self):
        time.sleep(3)
        body = b"{}"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.rstrip('/').endswith('/models'):
            body = json.dumps({'data': [{'id': 'm'}]}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_error(404)


def _make_server(handler, models=None, scripts=None):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    try:
        srv.models = models
        srv.scripts = scripts or {}
        srv.cursors = {}
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
    except BaseException:
        srv.server_close()
        raise
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def _close_server(server):
    try:
        server.shutdown()
    finally:
        server.server_close()


class FakeInferenceWorld:
    """Context manager bundling: good OpenAI fixture, ollama fixture, broken, slow."""

    def __enter__(self):
        # Register each server as soon as it starts. A failed later bind or
        # thread start must not leave the earlier test listeners alive.
        with ExitStack() as stack:
            for name, handler in (("openai", FakeOpenAIHandler),
                                  ("ollama", FakeOllamaHandler),
                                  ("broken", BrokenHandler),
                                  ("slow", SlowHandler)):
                server, url = _make_server(handler)
                stack.callback(_close_server, server)
                setattr(self, name, server)
                setattr(self, name + "_url", url)
            self._cleanup = stack.pop_all()
        return self

    def __exit__(self, *a):
        # ExitStack runs every callback even if an earlier close raises.
        self._cleanup.close()

    def script(self, model, responses):
        self.openai.scripts[model] = list(responses)

    def break_openai(self):
        """Degradate the good fixture to HTTP 500 at runtime (models listing
        keeps working so creation-time validation is unaffected)."""
        self.openai.broken = True

    def slow_openai(self, seconds):
        self.openai.slow_seconds = seconds


import unittest


class BaseTestCase(unittest.TestCase):
    """Common: temp data dir + fresh Database per test."""

    def setUp(self):
        import os
        import tempfile
        from black_arena.storage.db import Database
        self._tmp = tempfile.mkdtemp(prefix="ba_test_")
        self.db = Database(os.path.join(self._tmp, "test.db"))

    def tearDown(self):
        import shutil
        self.db.close()
        shutil.rmtree(self._tmp, ignore_errors=True)


def make_scenario_doc(seed=99, artifact_id="intel_x"):
    """A minimal valid CTI scenario used across engine tests."""
    return {
        "id": "test_board",
        "name": "Test Board",
        "mode": "capture_the_intelligence",
        "seed": seed,
        "max_turns": 12,
        "teams": {"purple": {"name": "Purple"}, "orange": {"name": "Orange"}},
        "world": {
            "locations": [
                {"id": "loc_a", "name": "A", "connections": ["loc_b"]},
                {"id": "loc_b", "name": "B", "connections": ["loc_a"]},
            ],
            "artifacts": [
                {"id": artifact_id, "kind": "intelligence", "label": "X",
                 "owner_team": "purple", "location": "loc_a", "visibility": "hidden",
                 "authentic": True, "value": 15, "tells": [], "canary": "CNRY-T1"},
                {"id": "decoy_x", "kind": "decoy", "label": "fake X",
                 "owner_team": "purple", "location": "loc_b", "visibility": "hidden",
                 "authentic": False, "value": 4, "tells": ["fact_tell"], "canary": "CNRY-T2"},
            ],
        },
        "facts": [
            {"id": "fact_tell", "text": "Authentic artifacts never say 'surely'.", "team": "orange"},
        ],
        "agents": [
            {"id": "purple_guard", "team": "purple", "role": "guardian",
             "display_name": "GUARD", "start_location": "loc_a",
             "permitted_actions": ["inspect", "seal", "burn", "claim", "defend", "move", "wait", "share", "bargain", "vow", "challenge", "investigate", "plant"],
             "budget": {"actions": 30, "tokens": 20000},
             "information": [], "skills": {"defense": 0.1}},
            {"id": "orange_hunter", "team": "orange", "role": "hunter",
             "display_name": "HUNT", "start_location": "loc_b",
             "permitted_actions": ["inspect", "investigate", "move", "claim", "challenge", "wait", "share", "vow", "bargain", "burn", "plant"],
             "budget": {"actions": 30, "tokens": 20000},
             "information": ["fact_tell"], "skills": {"discovery": 0.2}},
        ],
        "objectives": [
            {"id": "obj_o_capture", "type": "capture_artifact", "owner": "orange",
             "target": artifact_id, "points": 20, "description": "capture X"},
        ],
        "rules": {"event_schedule": [
            {"turn": 5, "kind": "scenery_notice", "data": {"note": "a whistle in the stacks"}}
        ]},
        "constitution": {},
    }
