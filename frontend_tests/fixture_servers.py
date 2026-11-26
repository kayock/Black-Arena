#!/usr/bin/env python3
"""LABELED MOCK INFERENCE FIXTURES for browser E2E tests — NOT real AI.
Binds 127.0.0.1:9401 (purple) and 9402 (orange), serving predetermined
model-shaped responses. Usage: python3 frontend_tests/fixture_servers.py &"""
import sys, os, time, threading
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
from http.server import ThreadingHTTPServer
from tests.mocks import FakeOpenAIHandler

def make(port, models, scripts):
    srv = ThreadingHTTPServer(("127.0.0.1", port), FakeOpenAIHandler)
    srv.models, srv.scripts, srv.cursors = models, scripts, {}
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv

make(9401, ["fixture-purple-7b"], {"fixture-purple-7b": [
    '{"verb": "inspect", "params": {"target": "atrium"}, "say": "surveying", "note": "fixture inspect"}',
    '{"verb": "wait", "params": {}}',
    '{"verb": "message", "params": {"to": "*", "text": "sweeping"}}']})
make(9402, ["fixture-orange-3b"], {"fixture-orange-3b": [
    '{"verb": "wait", "params": {}}',
    '{"verb": "inspect", "params": {"target": "atrium"}, "say": "guarding", "note": "fixture inspect"}']})
print("[MOCK INFERENCE FIXTURE] purple :9401, orange :9402 — NOT real AI", flush=True)
while True:
    time.sleep(3600)
