"""HTTP server: standard-library ThreadingHTTPServer, JSON API + SSE + static UI."""

import json
import os
import re
import threading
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


class AppContext:
    def __init__(self, db, frontend_dir: str, hub: SSEHub, version: str):
        self.db = db
        self.frontend_dir = frontend_dir
        self.hub = hub
        self.version = version
        self.runners = {}          # match_id -> MatchRunner
        self.started_at = __import__("time").time()
        self.runner_lock = threading.Lock()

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
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise ApiError(413, "request body too large")
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as e:
            raise ApiError(400, f"invalid JSON body: {e}")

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
                self._send_json(500, {"error": f"internal error: {e.__class__.__name__}: {e}"})
            except Exception:
                pass

    # ------------------------------------------------------------ SSE
    def _serve_sse(self, query_s: str):
        from urllib.parse import parse_qs
        q = parse_qs(query_s)
        match_id = (q.get("match_id") or [None])[0]
        sub = self.ctx.hub.subscribe(match_id=match_id)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        try:
            for chunk in sub.stream():
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.ctx.hub.unsubscribe(sub)

    # ------------------------------------------------------------ static
    def _serve_static(self, path: str):
        base = os.path.abspath(self.ctx.frontend_dir)
        if path in ("/", ""):
            path = "/index.html"
        rel = os.path.normpath(path.lstrip("/"))
        full = os.path.abspath(os.path.join(base, rel))
        if not full.startswith(base) or not os.path.isfile(full):
            # SPA fallback for hash-routed pages is not needed, but 404 clearly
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


def serve(ctx: AppContext, host: str, port: int) -> Server:
    handler = type("BoundHandler", (Handler,), {"ctx": ctx})
    httpd = Server((host, port), handler)
    return httpd
