"""Ollama native adapter (/api/tags + /api/chat, non-streaming)."""

from typing import Optional
from .base import ModelAdapter, register, http_json, join_url, normalize_base, AdapterError, measure_latency


@register
class OllamaAdapter(ModelAdapter):
    kind = "ollama"

    def _base(self, endpoint: dict) -> str:
        return normalize_base(endpoint.get("base_url", ""))

    def discover(self, endpoint: dict) -> list:
        data = http_json(join_url(self._base(endpoint), "/api/tags"),
                         timeout=endpoint.get("params", {}).get("timeout", 15) or 15)
        if not isinstance(data, dict) or not isinstance(data.get("models"), list):
            raise AdapterError("Ollama discovery response lacks a model list", kind="bad_response")
        models = data["models"]
        out = []
        for m in models:
            if not isinstance(m, dict):
                raise AdapterError("invalid Ollama model entry", kind="bad_response")
            name = m.get("name") or m.get("model") or ""
            if not isinstance(name, str) or not name.strip():
                raise AdapterError("invalid Ollama model identifier", kind="bad_response")
            if name:
                detail = m.get("details") or {}
                if not isinstance(detail, dict):
                    raise AdapterError("invalid Ollama model details", kind="bad_response")
                out.append({"id": name, "label": name,
                            "size": m.get("size"),
                            "params": detail.get("parameter_size"),
                            "quantization": detail.get("quantization_level")})
        return out

    def test(self, endpoint: dict) -> dict:
        try:
            models, ms = measure_latency(lambda: self.discover(endpoint))
            return {"ok": True, "latency_ms": ms, "models": len(models),
                    "detail": f"discovered {len(models)} model(s)"}
        except AdapterError as e:
            return {"ok": False, "latency_ms": None, "models": 0,
                    "detail": f"{e.kind}: {e}", "kind": e.kind}

    def inspect_provider(self, endpoint: dict) -> dict:
        tmo = min(float((endpoint.get("params") or {}).get("timeout") or 6.0), 8.0)
        ep_probe = {**endpoint, "params": {**(endpoint.get("params") or {}), "timeout": tmo}}
        try:
            stored, ms = measure_latency(lambda: self.discover(ep_probe))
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
        loaded = []
        try:
            ps_data = http_json(join_url(self._base(endpoint), "/api/ps"), timeout=tmo)
            if isinstance(ps_data, dict) and isinstance(ps_data.get("models"), list):
                for m in ps_data["models"]:
                    if isinstance(m, dict):
                        mid = m.get("name") or m.get("model") or ""
                        if mid:
                            loaded.append({
                                "id": mid,
                                "label": mid,
                                "size": m.get("size"),
                                "size_vram": m.get("size_vram"),
                                "expires_at": m.get("expires_at"),
                            })
        except AdapterError:
            pass
        loaded_ids = {m["id"] for m in loaded}
        served = []
        seen = set()
        for m in stored:
            mid = m.get("id") or ""
            if mid and mid not in seen:
                seen.add(mid)
                served.append({**m, "loaded": mid in loaded_ids, "stored": True})
        for m in loaded:
            mid = m.get("id") or ""
            if mid and mid not in seen:
                seen.add(mid)
                served.append({"id": mid, "label": mid, "loaded": True, "stored": False})
        return {
            "reachable": True,
            "compatible": True,
            "latency_ms": ms,
            "stored_models": stored,
            "loaded_models": loaded,
            "served_models": served,
            "error": None,
        }

    def complete(self, endpoint: dict, model: str, messages: list,
                 params: Optional[dict] = None, timeout: float = 60.0) -> dict:
        params = dict((endpoint.get("params") or {}), **(params or {}))
        tmo = float(params.get("timeout") or timeout)
        body = {"model": model, "messages": messages, "stream": False}
        for key in ("tools", "format"):
            if params.get(key) is not None:
                body[key] = params[key]
        options = {}
        for key in ("temperature", "top_p", "top_k", "repeat_penalty", "seed", "num_ctx", "num_predict"):
            if params.get(key) is not None:
                options[key] = params[key]
        if options:
            body["options"] = options
        if params.get("thinking") is not None:
            body["think"] = bool(params["thinking"]) and params["thinking"] not in ("off", "false")
        data = http_json(join_url(self._base(endpoint), "/api/chat"), method="POST",
                         body=body, timeout=tmo)
        if not isinstance(data, dict) or not isinstance(data.get("message"), dict):
            raise AdapterError("invalid Ollama completion message", kind="bad_response")
        msg = data["message"]
        for field in ("content", "thinking"):
            if msg.get(field) is not None and not isinstance(msg[field], str):
                raise AdapterError(f"invalid Ollama message {field}", kind="bad_response")
        tool_calls = msg.get("tool_calls")
        if tool_calls is not None and not isinstance(tool_calls, list):
            raise AdapterError("invalid Ollama message tool_calls", kind="bad_response")

        def count(field):
            value = data.get(field)
            if value is None:
                return 0
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise AdapterError(f"invalid Ollama token count: {field}", kind="bad_response")
            return value
        usage = {"prompt_tokens": count("prompt_eval_count"),
                 "completion_tokens": count("eval_count")}
        usage["total_tokens"] = usage["prompt_tokens"] + usage["completion_tokens"]
        return {
            "text": msg.get("content", "") or "",
            "reasoning": msg.get("thinking", "") or "",
            "usage": usage,
            "tool_calls": tool_calls or [],
            "finish_reason": data.get("done_reason"),
            "model": data.get("model", ""),
        }
