"""Black Arena Platform Adapter SDK — reference client (v0.7).

Integrate an EXTERNAL orchestration platform into Black Arena competitions
without adopting Black Arena internals. Your architecture keeps its own
orchestration: the SDK receives the assigned synthetic observation and returns
one permitted game action per turn.

Contract (protocol_v=1, HTTP/JSON):
  Arena POSTs to your contact_url:
    {"protocol_v": 1, "match_id", "turn", "agent", "nonce",
     "observation": {...}, "deadline_s"}
  You respond in the same request:
    {"protocol_v": 1, "nonce_reply": <nonce>,
     "action": {"verb": "...", "params": {...}},
     "meta": {...self-reported resource stats (labeled REPORTED, never
              treated as measured)...}}

Containment: the SDK performs HTTP calls to the arena URL you configure and
runs YOUR decision callback. It contains no remote code execution, no host
shell access, and no network targeting beyond your configured arena.

Usage:
    from black_arena_participant import ParticipantServer

    def decide(observation):
        # YOUR architecture decides here (planners, swarms, meshes, humans...)
        return {"verb": "inspect", "params": {"target": observation["projection"]["location"]}}

    ParticipantServer(port=8901).serve(decide, register_with="http://127.0.0.1:8787",
                                       name="MyPlatform", architecture="my-arch-v1")
"""

import json
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PROTOCOL_V = 1


class ParticipantServer:
    def __init__(self, port: int = 0, secret: str = ""):
        self.port = port
        self.secret = secret
        self._decide = None
        self._httpd = None
        self._hb_stop = threading.Event()
        self.port_actual = None

    def serve(self, decide, register_with=None, name="external participant",
              architecture="", participant_type="external_platform",
              capabilities=None, arena_secret=None):
        """Start listening, optionally self-register with the arena, and
        dispatch every observation to `decide(observation) -> action dict`."""
        self._decide = decide
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                try:
                    payload = json.loads(self.rfile.read(length).decode())
                except Exception:
                    self._reply({"error": "malformed json"})
                    return
                if payload.get("ping"):
                    self._reply({"protocol_v": PROTOCOL_V, "ping_ok": True})
                    return
                if payload.get("protocol_v") not in (1, 1.1):
                    self._reply({"error": "protocol version mismatch"})
                    return
                t0 = time.time()
                failure = None
                try:
                    action = outer._decide(payload.get("observation") or {})
                    if callable(getattr(action, "__next__", None)):
                        action = next(action)   # generators: one action per turn
                    if action is None:
                        # genuine inference failure: report honestly, never invent
                        failure = {"reason": "no valid action produced",
                                   "detail": str(getattr(outer, "last_failure", "decision returned None"))[:300]}
                except Exception as e:
                    failure = {"reason": "decision callback raised", "detail": str(e)[:300]}
                if failure:
                    self._reply({"protocol_v": 1.1,
                                 "nonce_reply": payload.get("nonce"),
                                 "action": None, "failure": failure,
                                 "meta": {"reported_by": name}})
                    return
                meta = {}
                try:
                    meta_fn = getattr(outer, "_meta_reporter", None)
                    if meta_fn:
                        meta = meta_fn(payload) or {}
                except Exception:
                    meta = {}
                self._reply({
                    "protocol_v": PROTOCOL_V,
                    "nonce_reply": payload.get("nonce"),
                    "action": action,
                    "meta": {"decision_ms": round((time.time() - t0) * 1000, 1),
                             "reported_by": name, **meta},
                })

            def _reply(self, obj):
                body = json.dumps(obj).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self._httpd = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        self.port_actual = self._httpd.server_address[1]
        contact = f"http://127.0.0.1:{self.port_actual}"
        registered = None
        if register_with:
            registered = self.register(register_with, name, architecture,
                                       participant_type, capabilities,
                                       arena_secret, contact)
        return {"contact_url": contact, "registration": registered}

    def set_meta_reporter(self, fn):
        """Optional: self-reported resource statistics. These are labeled
        REPORTED by Black Arena and never merged with measured telemetry."""
        self._meta_reporter = fn

    def register(self, arena_url, name, architecture, participant_type,
                 capabilities, arena_secret, contact_url):
        body = {"name": name, "type": participant_type,
                "architecture": architecture, "capabilities": capabilities or {},
                "contact_url": contact_url}
        req = urllib.request.Request(arena_url.rstrip("/") + "/api/participants",
                                     method="POST",
                                     data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.loads(r.read().decode())
        # response closed by the with-block (v0.8 resource-cleanup audit)
        self.secret = data.get("secret") or ""
        return data

    def heartbeat_loop(self, arena_url, participant_id, interval_s=10.0):
        while not self._hb_stop.wait(interval_s):
            try:
                with urllib.request.urlopen(urllib.request.Request(
                        f"{arena_url.rstrip('/')}/api/participants/{participant_id}/heartbeat",
                        method="POST",
                        headers={"X-Participant-Secret": self.secret}), timeout=5) as _hb:
                    _hb.read()
            except Exception:
                continue

    def run_forever(self):
        self._httpd.serve_forever()

    def shutdown(self):
        self._hb_stop.set()
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
