"""Model adapter base interface and error types.

The model adapter is the ONLY component in Black Arena that opens network
connections to inference providers. Agents never receive network handles —
they receive projections and return verbs.
"""

import json
import socket
import time
import urllib.error
import urllib.request
from typing import Optional


class AdapterError(Exception):
    """User-facing model communication failure, reported clearly by the Witness."""

    def __init__(self, message: str, kind: str = "error", status: Optional[int] = None):
        super().__init__(message)
        self.kind = kind          # connection|timeout|http|bad_response|config
        self.status = status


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
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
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
            detail = e.read().decode("utf-8", errors="replace")[:500]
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
    except OSError as e:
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

    def complete(self, endpoint, model, messages, params=None, timeout=60.0):
        raise AdapterError("human turns are handled by the conductor player console",
                           kind="config")


register(_HumanAdapter)
