"""Scoped LAN operational authorization & policy enforcement (v1.1.0).

Design goals:
- Preserve existing unauthenticated read-only LAN routes (/api/health,
  /api/seasons, /api/tournaments, /api/matches, /api/campaigns) so the
  Windows Samwise MCP Bridge v0.2.5 read adapter continues working unchanged.
- Require scoped bearer/header authorization on operational discovery and
  competition lifecycle endpoints.
- Block administrative, credential-bearing, federation, and destructive routes
  over the LAN surface even when an operational token is presented.
- Never return or log raw secret tokens.
"""

from collections import deque
import hashlib
import hmac
import ipaddress
import json
import os
import threading
from typing import Optional, Tuple

from ..util.jsonutil import now_iso


DEFAULT_ALLOWED_CLIENTS = ("10.0.0.104", "10.0.0.202", "127.0.0.1")

_PUBLIC_READ_PREFIXES = (
    "/api/health",
    "/api/seasons",
    "/api/tournaments",
    "/api/matches",
    "/api/campaigns",
    "/api/events/stream",
)

_OPERATIONAL_READ_PREFIXES = (
    "/api/capabilities",
    "/api/meta",
    "/api/protocols",
    "/api/modes",
    "/api/scenarios",
    "/api/providers",
    "/api/models",
    "/api/endpoints",
    "/api/connections/status",
    "/api/rosters",
    "/api/agents",
    "/api/roles",
    "/api/teams",
    "/api/career",
    "/api/research/summary",
)


def parse_client_ip(raw: str) -> Optional[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return None
    mapped = getattr(ip, "ipv4_mapped", None)
    return mapped or ip


def _sha256_digest(secret: str) -> bytes:
    return hashlib.sha256(secret.encode("utf-8")).digest()


def load_tokens_from_env_and_file(token_env: str = "BLACK_ARENA_LAN_TOKEN",
                                  file_env: str = "BLACK_ARENA_LAN_TOKEN_FILE") -> list:
    tokens = []
    raw = os.environ.get(token_env, "").strip()
    if raw:
        for part in raw.split(","):
            t = part.strip()
            if t:
                tokens.append(t)
    tfile = os.environ.get(file_env, "").strip()
    if tfile and os.path.isfile(tfile):
        try:
            with open(tfile, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#"):
                        tokens.append(line)
        except OSError:
            pass
    return tokens


def classify_lan_route(method: str, path: str) -> Tuple[str, str, str]:
    """Classify a request on the LAN surface into (tier, operation, target).

    tier is one of:
      - 'public_read': existing read-only LAN surface (no token required)
      - 'operational': scoped discovery or operational control (token required)
      - 'forbidden': administrative, destructive, or unrelated surface (blocked 403)
    """
    m = (method or "GET").upper()
    p = path or "/"
    if ".." in p or "\\" in p or "\x00" in p:
        return ("forbidden", "invalid.path", "unknown")

    parts = [seg for seg in p.strip("/").split("/") if seg]
    if m in ("GET", "HEAD"):
        if p in ("/", "/index.html"):
            return ("public_read", "ui.index", "index")
        if p == "/api/health":
            return ("public_read", "health.read", "system")
        if len(parts) >= 2 and parts[0] == "api":
            head, rest = parts[1], parts[2:]
            if head == "seasons":
                return ("public_read", "season.read", rest[0] if rest else "seasons")
            if head == "tournaments":
                if len(rest) == 2 and rest[1] == "export":
                    return ("public_read", "tournament.export", rest[0])
                return ("public_read", "tournament.read", rest[0] if rest else "tournaments")
            if head == "matches":
                target = rest[0] if rest else "matches"
                sub = rest[1] if len(rest) >= 2 else ""
                op = f"match.{sub}" if sub in ("progress", "metrics", "results", "replay", "verify", "score", "export", "events", "state", "provenance") else "match.read"
                return ("public_read", op, target)
            if head == "campaigns":
                if len(rest) == 2 and rest[1] == "export":
                    return ("public_read", "campaign.export", rest[0])
                return ("public_read", "campaign.read", rest[0] if rest else "campaigns")
            if p.startswith("/api/events/stream"):
                return ("public_read", "events.stream", "stream")

            # Scoped operational discovery (read-only, requires operational token)
            if head == "capabilities" and not rest:
                return ("operational", "capabilities.read", "system")
            if head == "meta" and not rest:
                return ("operational", "meta.read", "system")
            if head == "protocols" and not rest:
                return ("operational", "protocols.read", "system")
            if head == "modes" and len(rest) <= 1:
                return ("operational", "modes.read", rest[0] if rest else "modes")
            if head == "scenarios" and len(rest) <= 1:
                return ("operational", "scenarios.read", rest[0] if rest else "scenarios")
            if head == "providers" and len(rest) <= 1:
                return ("operational", "providers.read", rest[0] if rest else "providers")
            if head == "models" and not rest:
                return ("operational", "models.read", "models")
            if head == "endpoints":
                if len(rest) == 0:
                    return ("operational", "endpoints.read", "endpoints")
                if len(rest) == 1:
                    return ("operational", "endpoints.read", rest[0])
                if len(rest) == 2 and rest[1] in ("models", "inspect"):
                    return ("operational", f"provider.{rest[1]}", rest[0])
            if head == "connections" and rest == ["status"]:
                return ("operational", "connections.status", "providers")
            if head == "rosters" and len(rest) <= 1:
                return ("operational", "rosters.read", rest[0] if rest else "rosters")
            if head == "agents" and (len(rest) <= 1 or (len(rest) == 2 and rest[1] == "export")):
                return ("operational", "agents.read", rest[0] if rest else "agents")
            if head == "roles" and len(rest) <= 1:
                return ("operational", "roles.read", rest[0] if rest else "roles")
            if head == "teams" and not rest:
                return ("operational", "teams.read", "teams")
            if head == "career" and not rest:
                return ("operational", "career.read", "career")
            if head == "research" and rest == ["summary"]:
                return ("operational", "research.read", "summary")
        return ("forbidden", f"blocked.{m.lower()}", p)

    if m == "POST" and len(parts) >= 2 and parts[0] == "api":
        head, rest = parts[1], parts[2:]
        if head == "preflight" and not rest:
            return ("operational", "competition.preflight", "config")
        if head == "endpoints" and len(rest) == 2 and rest[1] == "test" and rest[0] != "probe":
            return ("operational", "provider.test", rest[0])
        if head == "matches":
            if not rest:
                return ("operational", "match.create", "matches")
            if rest == ["validate"]:
                return ("operational", "match.validate", "config")
            if len(rest) == 2 and rest[1] in ("start", "pause", "resume", "cancel", "terminate", "rematch", "score", "export"):
                return ("operational", f"match.{rest[1]}", rest[0])
        if head == "tournaments":
            if not rest:
                return ("operational", "tournament.create", "tournaments")
            if len(rest) == 2 and rest[1] in ("start", "run", "cancel", "export"):
                op = "tournament.start" if rest[1] in ("start", "run") else f"tournament.{rest[1]}"
                return ("operational", op, rest[0])
        if head == "campaigns":
            if not rest:
                return ("operational", "campaign.create", "campaigns")
            if len(rest) == 2 and rest[1] in ("start", "run-next", "pause", "resume", "cancel", "export"):
                op_tail = rest[1].replace("-", "_")
                return ("operational", f"campaign.{op_tail}", rest[0])

    return ("forbidden", f"blocked.{m.lower()}", p)


class LanPolicy:
    """Enforces client IP allowlist, host check, scoped token check, and non-secret audit logging."""

    def __init__(self, tokens: Optional[list] = None,
                 allowed_clients: Optional[set] = None,
                 allowed_hosts: Optional[set] = None,
                 audit_file: Optional[str] = None):
        raw_tokens = tokens if tokens is not None else load_tokens_from_env_and_file()
        self._token_hashes = [_sha256_digest(t) for t in raw_tokens if isinstance(t, str) and t.strip()]
        if allowed_clients is None:
            env_c = os.environ.get("BLACK_ARENA_LAN_CLIENTS", "").strip()
            items = [x.strip() for x in env_c.split(",") if x.strip()] if env_c else list(DEFAULT_ALLOWED_CLIENTS)
            self.allowed_clients = {parse_client_ip(x) for x in items if parse_client_ip(x) is not None}
        else:
            self.allowed_clients = {parse_client_ip(str(x)) for x in allowed_clients if parse_client_ip(str(x)) is not None}
        if allowed_hosts is None:
            env_h = os.environ.get("BLACK_ARENA_LAN_HOSTS", "").strip()
            self.allowed_hosts = {h.strip().lower() for h in env_h.split(",") if h.strip()} if env_h else None
        else:
            self.allowed_hosts = {h.strip().lower() for h in allowed_hosts if h.strip()}
        self.audit_file = audit_file
        self._audit_lock = threading.Lock()
        self._audit_ring = deque(maxlen=500)

    def __repr__(self) -> str:
        return f"<LanPolicy configured_tokens={len(self._token_hashes)} clients={len(self.allowed_clients)}>"

    @property
    def configured(self) -> bool:
        return bool(self._token_hashes)

    def check_client_and_host(self, client_addr: str, host_header: str) -> Optional[Tuple[int, dict]]:
        ip = parse_client_ip(client_addr or "")
        if self.allowed_clients and ip not in self.allowed_clients:
            return 403, {"error": "client is not allowed", "code": "forbidden_client"}
        if self.allowed_hosts is not None:
            host = (host_header or "").strip().lower()
            if host not in self.allowed_hosts:
                return 403, {"error": "host is not allowed", "code": "forbidden_host"}
        return None

    def extract_token(self, headers: dict) -> str:
        low = {str(k).lower(): v for k, v in (headers or {}).items()}
        auth = (low.get("authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        return (low.get("x-black-arena-token") or "").strip()

    def verify_token(self, presented: str) -> Optional[str]:
        if not presented or not self._token_hashes:
            return None
        cand = _sha256_digest(presented)
        for digest in self._token_hashes:
            if hmac.compare_digest(cand, digest):
                return f"tok_{cand.hex()[:8]}"
        return None

    def authorize(self, client_addr: str, host_header: str, method: str, path: str,
                  headers: Optional[dict] = None) -> dict:
        """Authorize a LAN request. Returns {allowed, status, error, tier, operation, target, token_id}."""
        ch = self.check_client_and_host(client_addr, host_header)
        tier, op, target = classify_lan_route(method, path)
        if ch is not None:
            st, err = ch
            self.record_audit(client_addr, None, method, path, op, target, st)
            return {"allowed": False, "status": st, "body": err, "tier": tier,
                    "operation": op, "target": target, "token_id": None}

        if tier == "forbidden":
            body = {"error": "operation is outside the scoped LAN operational surface",
                    "code": "forbidden_scope", "operation": op, "target": target}
            self.record_audit(client_addr, None, method, path, op, target, 403)
            return {"allowed": False, "status": 403, "body": body, "tier": tier,
                    "operation": op, "target": target, "token_id": None}

        low = {str(k).lower(): v for k, v in (headers or {}).items()}
        decl_op = (low.get("x-black-arena-operation") or "").strip()
        decl_target = (low.get("x-black-arena-target") or "").strip()
        if decl_op and decl_op != op and not (decl_op == "tournament.run" and op == "tournament.start"):
            body = {"error": f"declared operation '{decl_op}' does not match route operation '{op}'",
                    "code": "operation_mismatch", "operation": op, "target": target}
            self.record_audit(client_addr, None, method, path, op, target, 400)
            return {"allowed": False, "status": 400, "body": body, "tier": tier,
                    "operation": op, "target": target, "token_id": None}
        if decl_target and decl_target != target:
            body = {"error": f"declared target '{decl_target}' does not match route target '{target}'",
                    "code": "target_mismatch", "operation": op, "target": target}
            self.record_audit(client_addr, None, method, path, op, target, 400)
            return {"allowed": False, "status": 400, "body": body, "tier": tier,
                    "operation": op, "target": target, "token_id": None}

        if tier == "public_read":
            return {"allowed": True, "status": 200, "body": None, "tier": tier,
                    "operation": op, "target": target, "token_id": "public_read"}

        # tier == "operational": requires valid scoped token; fail closed if unconfigured
        if not self.configured:
            body = {"error": "LAN operational authorization is not configured on this server",
                    "code": "auth_not_configured", "operation": op, "target": target}
            self.record_audit(client_addr, None, method, path, op, target, 503)
            return {"allowed": False, "status": 503, "body": body, "tier": tier,
                    "operation": op, "target": target, "token_id": None}

        presented = self.extract_token(headers or {})
        token_id = self.verify_token(presented)
        if not token_id:
            body = {"error": "missing or invalid operational authorization token",
                    "code": "unauthorized", "operation": op, "target": target}
            self.record_audit(client_addr, None, method, path, op, target, 401)
            return {"allowed": False, "status": 401, "body": body, "tier": tier,
                    "operation": op, "target": target, "token_id": None}

        return {"allowed": True, "status": 200, "body": None, "tier": tier,
                "operation": op, "target": target, "token_id": token_id}

    def record_audit(self, client_ip: str, token_id: Optional[str], method: str, path: str,
                     operation: str, target: str, status: int):
        entry = {
            "ts": now_iso(),
            "client_ip": str(client_ip or ""),
            "token_id": token_id or "anonymous",
            "method": method,
            "path": path,
            "operation": operation,
            "target": target,
            "status": int(status),
        }
        with self._audit_lock:
            self._audit_ring.append(entry)
            if self.audit_file:
                try:
                    os.makedirs(os.path.dirname(self.audit_file) or ".", exist_ok=True)
                    with open(self.audit_file, "a", encoding="utf-8") as f:
                        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
                except OSError:
                    pass

    def recent_audit(self, limit: int = 50) -> list:
        with self._audit_lock:
            items = list(self._audit_ring)
        return items[-max(1, min(limit, 500)):]
