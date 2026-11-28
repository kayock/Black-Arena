#!/usr/bin/env python3
"""MOCK INFERENCE FIXTURE — labeled test infrastructure, NOT real AI.

An OpenAI-shaped /v1/chat/completions server that returns PREDETERMINED
model-shaped replies. It exists so the genuine inference-driven competitor
code paths (observation -> real HTTP inference call -> structured parsing ->
bounded correction -> action submission) can be exercised and tested without
any real model. Every response it serves is explicitly a fixture.

Never present matches driven by this server as genuine AI competitions.
"""
import argparse
import json
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BAD_EVERY = {}   # agent -> counter (inject malformed output to test correction)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/v1/models":
            body = json.dumps({"data": [{"id": "mock-fixture-model"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_error(404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        req = json.loads(self.rfile.read(n).decode())
        user = next((m["content"] for m in req["messages"] if m["role"] == "user"), "")
        agent = "unknown"
        try:
            coord = json.loads(user)
            agent = "agent"
        except Exception:
            coord = {}
        if req.get("messages") and req["messages"][-1]["role"] == "user" \
                and "not a valid JSON action" in req["messages"][-1]["content"]:
            content = '{"verb": "wait", "params": {}}'   # correction succeeds
        else:
            turn = int(coord.get("turn") or 0)
            loc = (coord.get("projection") or {}).get("location") or "atrium"
            permitted = []
            BAD_EVERY[agent] = BAD_EVERY.get(agent, 0) + 1
            if BAD_EVERY[agent] % 17 == 0:      # occasionally malformed -> exercises correction
                content = 'I think we should move. Let me explain my reasoning in prose without any JSON.'
            elif turn % 3 == 0:
                content = f'```json\n{{"verb": "inspect", "params": {{"target": "{loc}"}}, "say": "fixture inspect", "plan": "fixture plan", "note": "fixture note"}}\n```'
            elif turn % 3 == 1:
                content = f'{{"verb": "wait", "params": {{}}, "beliefs": "fixture belief"}}'
            else:
                content = f'{{"verb": "message", "params": {{"to": "*", "text": "fixture ping from {loc}"}}}}'
        body = json.dumps({
            "id": "mockfixture", "object": "chat.completion", "created": int(time.time()),
            "model": req.get("model") or "mock-fixture-model",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": content}}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 40, "total_tokens": 160},
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8910)
    a = ap.parse_args()
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    print(f"[MOCK INFERENCE FIXTURE] serving predetermined model-shaped replies "
          f"on http://127.0.0.1:{srv.server_address[1]} — NOT real AI", flush=True)
    srv.serve_forever()
