"""HTTP server: standard-library ThreadingHTTPServer, JSON API + SSE + static UI."""

import json
import os
import re
import threading
import time
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import ThreadingMixIn

from .api import route, dispatch, ApiError
from .sse import SSEHub

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".md": "text/markdown; charset=utf-8",
    ".woff2": "font/woff2",
}

MAX_BODY = 8 * 1024 * 1024
REQUEST_BODY_TIMEOUT = 60.0  # inbound upload only; not an inference deadline


class AppContext:
    def __init__(self, db, frontend_dir: str, hub: SSEHub, version: str):
        self.db = db
        self.frontend_dir = frontend_dir
        self.hub = hub
        self.version = version
        self.runners = {}          # match_id -> MatchRunner
        self.started_at = __import__("time").time()
        self.runner_lock = threading.Lock()
        self.research_lock = threading.Lock()
        self.research_active = set()
        self.tournament_lock = threading.Lock()
        self.tournament_workers = {}
        self.shutting_down = threading.Event()

    def start_research_match(self, runner):
        with self.runner_lock:
            if self.shutting_down.is_set():
                return {"error": "application shutting down"}
            if runner.match_id in self.runners:
                return {"error": "match already has a runner"}
            self.runners[runner.match_id] = runner
            return runner.start()

    def run_research(self, key, callback):
        with self.research_lock:
            if self.shutting_down.is_set():
                raise ApiError(503, "application shutting down")
            if key in self.research_active:
                raise ApiError(409, "research execution already active")
            self.research_active.add(key)
        try:
            return callback()
        finally:
            with self.research_lock:
                self.research_active.discard(key)

    def runner(self, match_id):
        with self.runner_lock:
            return self.runners.get(match_id)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "BlackArena"
    ctx: AppContext = None     # set by serve()

    # ------------------------------------------------------------ plumbing
    def log_message(self, fmt, *args):
        pass  # keep the command center quiet; errors surface in the UI

    def _send_json(self, status: int, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            self.close_connection = True
            raise ApiError(400, "invalid Content-Length")
        if length < 0:
            self.close_connection = True
            raise ApiError(400, "invalid Content-Length")
        if length > MAX_BODY:
            self.close_connection = True
            raise ApiError(413, "request body too large")
        if self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            raise ApiError(400, "unsupported Transfer-Encoding")
        if not length:
            return {}
        deadline = time.monotonic() + REQUEST_BODY_TIMEOUT
        previous_timeout = self.connection.gettimeout()
        chunks = bytearray()
        try:
            while len(chunks) < length:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise socket.timeout("request upload deadline")
                self.connection.settimeout(remaining)
                chunk = self.rfile.read1(min(65536, length - len(chunks)))
                if not chunk:
                    self.close_connection = True
                    raise ApiError(400, "incomplete request body")
                chunks.extend(chunk)
        except (socket.timeout, TimeoutError):
            self.close_connection = True
            raise ApiError(408, "request body upload timed out")
        finally:
            self.connection.settimeout(previous_timeout)
        raw = bytes(chunks)
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            raise ApiError(400, f"invalid JSON body: {e}")
        if not isinstance(obj, dict):
            raise ApiError(400, "JSON body must be an object")
        return obj

    # ------------------------------------------------------------ methods
    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_PUT(self):
        self._route("PUT")

    def do_DELETE(self):
        self._route("DELETE")

    def do_OPTIONS(self):
        self._send_json(200, {"ok": True})

    def _route(self, method: str):
        path, _, query_s = self.path.partition("?")
        try:
            if self.ctx.shutting_down.is_set() and method != "GET":
                raise ApiError(503, "application shutting down")
            # SSE stream
            if method == "GET" and path.startswith("/api/events/stream"):
                self._serve_sse(query_s)
                return
            # static frontend
            if not path.startswith("/api/"):
                self._serve_static(path)
                return

            query = {}
            for part in query_s.split("&"):
                if not part:
                    continue
                k, _, v = part.partition("=")
                from urllib.parse import unquote_plus
                query[unquote_plus(k)] = unquote_plus(v)

            body = self._read_body() if method in ("POST", "PUT") else {}
            query["_headers"] = {k.lower(): v for k, v in self.headers.items()}
            status, obj = dispatch(self.ctx, method, path, query, body)
            self._send_json(status, obj)
        except ApiError as e:
            try:
                self._send_json(e.status, {"error": e.message})
            except (BrokenPipeError, ConnectionResetError):
                pass
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # last-resort guard
            import traceback
            traceback.print_exc()
            try:
                self._send_json(500, {"error": "internal server error; see server log"})
            except Exception:
                pass

    # ------------------------------------------------------------ SSE
    def _serve_sse(self, query_s: str):
        from urllib.parse import parse_qs
        q = parse_qs(query_s)
        match_id = (q.get("match_id") or [None])[0]
        # D13 (v0.8.5): a reconnecting client presents `since=<witness seq>`;
        # persisted events after that seq are replayed from SQLite before the
        # live stream resumes, so no event is lost across disconnects.
        try:
            since = int((q.get("since") or ["0"])[0] or 0)
        except ValueError:
            since = 0
        sub = self.ctx.hub.subscribe(match_id=match_id,
                                     since_seq=since if since else None)
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            if match_id:
                try:
                    rows = self.ctx.db.get_events(match_id, since_seq=max(0, since))
                except Exception:
                    self.wfile.write(sub._sse_frame("replay_error", {"match_id": match_id,
                        "note": "persisted replay unavailable; reconnect to retry"}))
                    self.wfile.flush()
                    self.close_connection = True
                    return
                for ev in rows:
                    self.wfile.write(sub._sse_frame("arena", {**ev, "match_id": match_id}))
                    sub.advance(ev["seq"])
                self.wfile.write(b":replay_complete\n\n")
                self.wfile.flush()
            for chunk in sub.stream():
                if self.ctx.shutting_down.is_set():
                    self.close_connection = True
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True
        finally:
            self.ctx.hub.unsubscribe(sub)

    # ------------------------------------------------------------ static
    def _serve_static(self, path: str):
        # D18 (v0.8.5): canonical path containment. The old check was a plain
        # string-prefix comparison (`full.startswith(base)`), which a sibling
        # directory (`/arena-frontend`, `/arenaX`) satisfies; encoded traversal
        # (%2e%2e) decodes before this point, and symlinks could point
        # anywhere. Resolve every path to its real location and require the
        # resolved path to be strictly inside the resolved frontend root.
        import posixpath
        from urllib.parse import unquote
        base = os.path.realpath(self.ctx.frontend_dir)
        if path in ("/", ""):
            path = "/index.html"
        # decode percent-escapes, collapse dots/segments, strip query leftovers
        rel = posixpath.normpath(unquote(path).lstrip("/"))
        if rel in ("", "."):
            rel = "index.html"
        full = os.path.realpath(os.path.join(base, rel))
        try:
            contained = os.path.commonpath([base, full]) == base
        except ValueError:
            contained = False   # e.g. different roots — never serve
        if not contained or not os.path.isfile(full):
            body = b"not found"
            self.send_response(404)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        ext = os.path.splitext(full)[1].lower()
        ctype = CONTENT_TYPES.get(ext, "application/octet-stream")
        with open(full, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, *args, **kwargs):
        self._requests = set()
        self._requests_changed = threading.Condition()
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        # Register before ThreadingMixIn starts the worker, including the
        # interval when a newly scheduled worker has not entered its handler.
        with self._requests_changed:
            self._requests.add(request)
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._request_finished(request)
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._request_finished(request)

    def _request_finished(self, request):
        with self._requests_changed:
            self._requests.discard(request)
            self._requests_changed.notify_all()

    def wait_for_requests(self, timeout):
        with self._requests_changed:
            self._requests_changed.wait_for(lambda: not self._requests,
                                            timeout=timeout)
            return len(self._requests)


def serve(ctx: AppContext, host: str, port: int) -> Server:
    handler = type("BoundHandler", (Handler,), {"ctx": ctx})
    httpd = Server((host, port), handler)
    return httpd
