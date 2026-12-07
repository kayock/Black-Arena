"""Mock adapter — EXPLICITLY LABELED TESTING FIXTURE.

Mock agents are never competitive participants: the UI badges them "MOCK FIXTURE"
and the docs say so. They exist so automated tests and offline UI demos can run
without real inference servers. Every competitive decision in a real match must
come from a real model response.
"""

from typing import Optional
from .base import ModelAdapter, register


@register
class MockAdapter(ModelAdapter):
    kind = "mock"

    def discover(self, endpoint: dict) -> list:
        params = endpoint.get("params") or {}
        names = params.get("mock_models") or ["mock-1b-fixture", "mock-7b-fixture"]
        return [{"id": n, "label": f"{n} (MOCK)"} for n in names]

    def test(self, endpoint: dict) -> dict:
        return {"ok": True, "latency_ms": 1, "models": len(self.discover(endpoint)),
                "detail": "mock fixture endpoint (not real inference)"}

    def inspect_provider(self, endpoint: dict) -> dict:
        models = self.discover(endpoint)
        return {
            "reachable": True,
            "compatible": True,
            "fixture": True,
            "latency_ms": 1,
            "stored_models": [],
            "loaded_models": [],
            "served_models": [{**m, "loaded": True, "stored": False, "fixture": True} for m in models],
            "error": None,
        }

    def complete(self, endpoint: dict, model: str, messages: list,
                 params: Optional[dict] = None, timeout: float = 60.0) -> dict:
        # `params` (per-binding) is the caller's live dict; the script cursor
        # persists per agent because the conductor reuses the same dict object.
        params = params if params is not None else {}
        script = params.get("script") or (endpoint.get("params") or {}).get("script") or []
        idx = int(params.get("_cursor", 0))
        if script:
            text = script[idx % len(script)]
            params["_cursor"] = idx + 1
        else:
            text = '{"verb": "wait", "params": {}}'
        return {
            "text": text, "reasoning": "",
            "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                      "total_tokens": int(params.get("mock_tokens", 15))},
            "finish_reason": "stop", "model": model,
        }
