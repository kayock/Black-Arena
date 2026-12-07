"""Scoped LAN reverse proxy for Black Arena (v1.1.0).

Upgrades the v1.0.1 read-only LAN proxy on 10.0.0.202:8787 -> 127.0.0.1:8787
while preserving backward compatibility:
- Existing read-only routes (/api/health, /api/seasons, /api/tournaments,
  /api/matches, /api/campaigns, /api/events/stream) remain unauthenticated
  for the Samwise MCP Bridge v0.2.5 read adapter.
- Scoped operational discovery and competition controls require a configured
  token via Authorization: Bearer <token> or X-Black-Arena-Token.
- Administrative, configuration, credential, federation, and destructive
  routes remain strictly blocked (HTTP 403) on the LAN surface.
- Operational credentials are verified locally and stripped before forwarding
  upstream; raw tokens are never logged or returned.
"""

from __future__ import annotations

import http.client
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from .. import __version__
from .lan_policy import LanPolicy


MAX_BYTES = 8 * 1024 * 1024
FORWARD_HEADERS = (
    "content-type",
    "accept",
    "idempotency-key",
    "x-idempotency-key",
    "x-black-arena-operation",
    "x-black-arena-target",
)

LAN_PROXY_INDEX_HTML = """<!DOCTYPE html>
<meta charset="utf-8">
<title>Black Arena LAN Operational Surface</title>
<h1>Black Arena {version}</h1>
<p>Scoped LAN operational and read API on this host. The full local command
center remains on loopback at <code>http://127.0.0.1:8787/</code>.</p>
<ul>
<li><a href="/api/health">/api/health</a></li>
<li><a href="/api/seasons">/api/seasons</a></li>
<li><a href="/api/tournaments">/api/tournaments</a></li>
<li><a href="/api/matches">/api/matches</a></li>
<li><a href="/api/campaigns">/api/campaigns</a></li>
</ul>
"""


class LanProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    upstream_url: str = "http://127.0.0.1:8787"
    policy: LanPolicy = None
    version: str = __version__

    def log_message(self, fmt: str, *args) -> None:
        # Suppress default HTTP access noise; structured non-secret audit entries are recorded by LanPolicy.
        pass

    def do_GET(self):
        self._handle("GET")

    def do_HEAD(self):
        self._handle("HEAD")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")

    def do_PATCH(self):
        self._handle("PATCH")

    def do_DELETE(self):
        self._handle("DELETE")

    def do_OPTIONS(self):
        self._send_bytes(200, "application/json; charset=utf-8", b'{"ok":true}')

    def _read_request_body(self) -> Optional[bytes]:
        if self.command not in ("POST", "PUT", "PATCH"):
            return None
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            self._send_json(400, {"error": "invalid Content-Length"})
            return None
        if length < 0 or length > MAX_BYTES:
            self._send_json(413, {"error": "request body too large"})
            return None
        if not length:
            return b"{}"
        data = self.rfile.read(length)
        if len(data) != length:
            self._send_json(400, {"error": "incomplete request body"})
            return None
        return data

    def _handle(self, method: str) -> None:
        parts = urlsplit(self.path)
        path = parts.path or "/"
        auth = self.policy.authorize(
            self.client_address[0],
            self.headers.get("Host") or "",
            method,
            path,
            headers=dict(self.headers.items()),
        )
        extra_headers = {
            "X-Black-Arena-Access": (
                "scoped-operational" if auth["tier"] == "operational" else "read-only"
            ),
            "X-Black-Arena-Operation": auth["operation"],
        }
        if not auth["allowed"]:
            self._send_json(auth["status"], auth["body"], extra_headers=extra_headers)
            return

        if path in ("/", "/index.html") and method in ("GET", "HEAD"):
            body = LAN_PROXY_INDEX_HTML.format(version=self.version).encode("utf-8")
            self._send_bytes(200, "text/html; charset=utf-8", body, extra_headers=extra_headers)
            self.policy.record_audit(
                self.client_address[0], auth["token_id"], method, path,
                auth["operation"], auth["target"], 200,
            )
            return

        if path.startswith("/api/events/stream") and method in ("GET", "HEAD"):
            self._proxy_sse(parts, auth, extra_headers)
            return

        req_body = None
        if method == "POST":
            req_body = self._read_request_body()
            if req_body is None:
                return

        target = self.upstream_url.rstrip("/") + path
        if parts.query:
            target += "?" + parts.query

        fwd_headers = {}
        for k, v in self.headers.items():
            if k.lower() in FORWARD_HEADERS:
                fwd_headers[k] = v
        if method == "POST" and "Content-Type" not in {k.title() for k in fwd_headers}:
            fwd_headers["Content-Type"] = "application/json; charset=utf-8"

        req = Request(target, data=req_body, headers=fwd_headers, method=method)
        try:
            with urlopen(req, timeout=60) as resp:
                payload = resp.read(MAX_BYTES + 1)
                status = resp.status
                ctype = resp.headers.get("Content-Type", "application/json; charset=utf-8")
        except HTTPError as exc:
            payload = exc.read(MAX_BYTES + 1)
            status = exc.code
            ctype = exc.headers.get("Content-Type", "application/json; charset=utf-8") if exc.headers else "application/json; charset=utf-8"
        except URLError as exc:
            self.policy.record_audit(
                self.client_address[0], auth["token_id"], method, path,
                auth["operation"], auth["target"], 502,
            )
            self._send_json(502, {"error": f"upstream unavailable: {exc.reason}"},
                            extra_headers=extra_headers)
            return

        if len(payload) > MAX_BYTES:
            self.policy.record_audit(
                self.client_address[0], auth["token_id"], method, path,
                auth["operation"], auth["target"], 502,
            )
            self._send_json(502, {"error": "upstream response is too large"},
                            extra_headers=extra_headers)
            return

        self.policy.record_audit(
            self.client_address[0], auth["token_id"], method, path,
            auth["operation"], auth["target"], status,
        )
        self._send_bytes(status, ctype, payload, extra_headers=extra_headers)

    def _proxy_sse(self, parts, auth: dict, extra_headers: dict) -> None:
        up = urlsplit(self.upstream_url)
        target = parts.path + (f"?{parts.query}" if parts.query else "")
        conn = http.client.HTTPConnection(up.hostname, up.port or 80, timeout=30)
        try:
            conn.request(self.command, target, headers={"Accept": "text/event-stream"})
            resp = conn.getresponse()
            self.send_response(resp.status)
            self.send_header("Content-Type", resp.getheader("Content-Type") or "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            for hk, hv in extra_headers.items():
                self.send_header(hk, str(hv))
            self.end_headers()
            self.policy.record_audit(
                self.client_address[0], auth["token_id"], self.command, parts.path,
                auth["operation"], auth["target"], resp.status,
            )
            if self.command == "HEAD":
                self.close_connection = True
                return
            while True:
                chunk = resp.read1(4096) if hasattr(resp, "read1") else resp.read(1024)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True
        except Exception as exc:
            self._send_json(502, {"error": f"upstream SSE unavailable: {exc}"},
                            extra_headers=extra_headers)
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def _send_json(self, status: int, obj: dict, extra_headers: Optional[dict] = None) -> None:
        self._send_bytes(
            status,
            "application/json; charset=utf-8",
            json.dumps(obj, ensure_ascii=False).encode("utf-8"),
            extra_headers=extra_headers,
        )

    def _send_bytes(self, status: int, content_type: str, payload: bytes,
                    extra_headers: Optional[dict] = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for hk, hv in (extra_headers or {}).items():
            self.send_header(hk, str(hv))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)


def create_lan_proxy(
    listen_host: str = "10.0.0.202",
    listen_port: int = 8787,
    upstream_url: str = "http://127.0.0.1:8787",
    policy: Optional[LanPolicy] = None,
) -> ThreadingHTTPServer:
    if policy is None:
        env_hosts = os.environ.get("BLACK_ARENA_LAN_HOSTS", "").strip()
        allowed_hosts = (
            {h.strip().lower() for h in env_hosts.split(",") if h.strip()}
            if env_hosts
            else {f"{listen_host}:{listen_port}".lower(), listen_host.lower()}
        )
        audit_file = os.environ.get("BLACK_ARENA_LAN_AUDIT_FILE", "").strip() or None
        policy = LanPolicy(allowed_hosts=allowed_hosts, audit_file=audit_file)

    cls = type("BoundLanProxyHandler", (LanProxyHandler,), {
        "upstream_url": upstream_url,
        "policy": policy,
        "version": __version__,
    })
    ThreadingHTTPServer.allow_reuse_address = True
    ThreadingHTTPServer.daemon_threads = True
    return ThreadingHTTPServer((listen_host, int(listen_port)), cls)
