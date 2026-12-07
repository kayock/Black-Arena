"""Model adapter base interface and error types.

The model adapter is the ONLY component in Black Arena that opens network
connections to inference providers. Agents never receive network handles —
they receive projections and return verbs.
"""

import json
import http.client
import threading
from contextvars import ContextVar
import socket
import time
import urllib.error
import urllib.request
from typing import Optional


MAX_RESPONSE_BYTES = 16 * 1024 * 1024


class AdapterError(Exception):
    """User-facing model communication failure, reported clearly by the Witness."""

    def __init__(self, message: str, kind: str = "error", status: Optional[int] = None):
        super().__init__(message)
        self.kind = kind          # connection|timeout|http|bad_response|config
        self.status = status


_active_request = ContextVar("arena_request", default=None)


class PendingRequest:
    """Own a duplicate socket until the worker exits, including header reads."""

    def __init__(self):
        self.lock = threading.Lock()
        self.socket = None
        self.cancelled = False

    def run(self, function, *args, **kwargs):
        token = _active_request.set(self)
        try:
            return function(*args, **kwargs)
        finally:
            _active_request.reset(token)
            with self.lock:
                if self.socket is not None:
                    self.socket.close()
                    self.socket = None

    def connect(self, *args, **kwargs):
        sock = socket.create_connection(*args, **kwargs)
        with self.lock:
            if self.cancelled:
                sock.close()
                raise OSError("request cancelled")
            if self.socket is not None:
                self.socket.close()
            self.socket = sock.dup()
        return sock

    def cancel(self):
        with self.lock:
            self.cancelled = True
            if self.socket is not None:
                try:
                    self.socket.shutdown(socket.SHUT_RDWR)
                except OSError:
                    # The peer may already have closed its end.
                    pass


class _RequestHandler(urllib.request.HTTPHandler, urllib.request.HTTPSHandler):
    def do_open(self, http_class, req, **kwargs):
        def connection(*args, **options):
            conn = http_class(*args, **options)
            conn._create_connection = _active_request.get().connect
            return conn
        return super().do_open(connection, req, **kwargs)


def http_json(url: str, method: str = "GET", body: Optional[dict] = None,
              headers: Optional[dict] = None, timeout: float = 30.0) -> dict:
    """Minimal stdlib HTTP JSON client with clear error classification."""
    data = None
    hdrs = {"Content-Type": "application/json", "Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    if body is not None:
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        open_request = urllib.request.urlopen
        if _active_request.get() is not None:
            open_request = urllib.request.build_opener(_RequestHandler()).open
        with open_request(req, timeout=timeout) as resp:
            expected = resp.length
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise AdapterError("provider response exceeds size limit", kind="bad_response")
            if expected is not None and len(raw) != expected:
                raise AdapterError("provider disconnected before completing response", kind="connection")
            ctype = resp.headers.get("Content-Type", "")
            if "json" in ctype or not ctype:
                try:
                    return json.loads(raw.decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    raise AdapterError(
                        f"endpoint returned non-JSON body ({len(raw)} bytes)",
                        kind="bad_response")
            return {"raw": raw.decode("utf-8", errors="replace")}
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            with e:
                detail = e.read(2000).decode("utf-8", errors="replace")[:500]
        except Exception:
            pass
        raise AdapterError(f"HTTP {e.code} from endpoint: {detail or e.reason}",
                           kind="http", status=e.code)
    except urllib.error.URLError as e:
        cause = getattr(e, "reason", e)
        if isinstance(cause, (TimeoutError, socket.timeout)):
            raise AdapterError(f"request timed out after {timeout}s", kind="timeout") from e
        reason = str(cause)
        raise AdapterError(f"connection failed: {reason}", kind="connection")
    except (TimeoutError, socket.timeout):
        raise AdapterError(f"request timed out after {timeout}s", kind="timeout")
    except (OSError, http.client.HTTPException) as e:
        raise AdapterError(f"connection failed: {e}", kind="connection")


def join_url(base: str, path: str) -> str:
    return base.rstrip("/") + "/" + path.lstrip("/")


def normalize_base(base: str) -> str:
    base = (base or "").strip()
    if base and not base.startswith(("http://", "https://")):
        base = "http://" + base
    return base.rstrip("/")


class ModelAdapter:
    """Interface every backend implements."""
    kind = "base"

    def discover(self, endpoint: dict) -> list:
        raise NotImplementedError

    def test(self, endpoint: dict) -> dict:
        raise NotImplementedError

    def inspect_provider(self, endpoint: dict) -> dict:
        """Read-only inspection distinguishing stored, loaded, and served models."""
        try:
            models, ms = measure_latency(lambda: self.discover(endpoint))
            return {
                "reachable": True,
                "compatible": True,
                "latency_ms": ms,
                "stored_models": [],
                "loaded_models": [],
                "served_models": list(models or []),
                "error": None,
            }
        except AdapterError as e:
            return {
                "reachable": False if e.kind in ("connection", "timeout") else True,
                "compatible": False if e.kind in ("bad_response", "http", "config") else None,
                "latency_ms": None,
                "stored_models": [],
                "loaded_models": [],
                "served_models": [],
                "error": f"{e.kind}: {e}",
                "error_kind": e.kind,
            }

    def complete(self, endpoint: dict, model: str, messages: list,
                 params: Optional[dict] = None, timeout: float = 60.0) -> dict:
        """Returns {text, usage:{prompt_tokens,completion_tokens,total_tokens},
        latency_ms, finish_reason, raw}."""
        raise NotImplementedError


# Registry populated by openai_compat / ollama_native / mock modules.
ADAPTERS = {}


def register(cls):
    ADAPTERS[cls.kind] = cls()
    return cls


def get_adapter(kind: str) -> ModelAdapter:
    if kind not in ADAPTERS:
        raise AdapterError(f"unknown endpoint kind '{kind}'. "
                           f"supported: {sorted(ADAPTERS)}", kind="config")
    return ADAPTERS[kind]


def measure_latency(fn):
    t0 = time.monotonic()
    result = fn()
    return result, round((time.monotonic() - t0) * 1000)


class _HumanAdapter(ModelAdapter):
    """Placeholder so kind='human' validates. The conductor never calls it:
    human turns pause the match and wait for the player console submission."""
    kind = "human"

    def discover(self, endpoint):
        return [{"id": "human-player", "label": "human player"}]

    def test(self, endpoint):
        return {"ok": True, "latency_ms": 0, "models": 1,
                "detail": "human player slot — decisions come from the console"}

    def inspect_provider(self, endpoint: dict) -> dict:
        return {
            "reachable": True,
            "compatible": True,
            "human": True,
            "latency_ms": 0,
            "stored_models": [],
            "loaded_models": [],
            "served_models": [],
            "error": None,
        }

    def complete(self, endpoint, model, messages, params=None, timeout=60.0):
        raise AdapterError("human turns are handled by the conductor player console",
                           kind="config")


register(_HumanAdapter)
