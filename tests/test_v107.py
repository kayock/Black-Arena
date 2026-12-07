import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from black_arena.adapters.base import AdapterError, http_json
from black_arena.server.conductor import MatchRunner
from tests.test_reliability import AppHarness


class TestResume(AppHarness):
    def test_partial_round(self):
        mid = self.make_match(self.base, {m: ['{"verb":"wait","params":{}}'] for m in ("mo", "mp")})
        original = MatchRunner._step_agent

        def stop_after_one(runner, *args):
            result = original(runner, *args)
            runner._stop.set()
            return result

        with patch.object(MatchRunner, "_step_agent", stop_after_one):
            self.api(self.base, "POST", f"/api/matches/{mid}/start")
            self.wait_status(self.base, mid, ("interrupted",))
        self.api(self.base, "POST", f"/api/matches/{mid}/start")
        self.wait_status(self.base, mid, ("completed",))
        events = self.ctx.db.get_events(mid)
        first = [e["actor"] for e in events if e["type"] == "action_accepted" and e["turn"] == 1]
        self.assertEqual(len(first), 2)
        self.assertEqual(len(set(first)), 2)


class TestTransport(unittest.TestCase):
    def test_faults(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                code = int(self.path[1:])
                if code >= 400:
                    self.send_error(code)
                    return
                self.send_response(200)
                self.send_header("Content-Length", "8" if code == 201 else "2")
                self.end_headers()
                self.wfile.write(b"xx" if code == 202 else b"{}")

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            url = f"http://127.0.0.1:{server.server_port}/"
            try:
                for code in (429, 500, 502, 503, 504, 201, 202):
                    with self.subTest(code=code):
                        with self.assertRaises(AdapterError) as caught:
                            http_json(url + str(code))
                        if code >= 400:
                            self.assertEqual(caught.exception.status, code)
                        self.assertEqual(http_json(url + "200"), {})
                with patch("black_arena.adapters.base.MAX_RESPONSE_BYTES", 1, create=True):
                    with self.assertRaises(AdapterError):
                        http_json(url + "200")
            finally:
                server.shutdown()
                thread.join()

def test_inline_reasoning_is_not_an_action():
    from black_arena.agents.protocols import parse_with_protocol
    thought = '<think>{"verb":"wait","params":{}}</think>'
    assert parse_with_protocol(thought)[0] is None
    assert parse_with_protocol(thought[:-8])[0] is None
    answer = '{"verb":"inspect","params":{"target":"room_a"}}'
    assert parse_with_protocol(thought + answer)[0].verb == "inspect"
