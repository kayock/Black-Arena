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
        models = data.get("models") or []
        out = []
        for m in models:
            name = m.get("name") or m.get("model") or ""
            if name:
                detail = m.get("details") or {}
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

    def complete(self, endpoint: dict, model: str, messages: list,
                 params: Optional[dict] = None, timeout: float = 60.0) -> dict:
        params = dict((endpoint.get("params") or {}), **(params or {}))
        tmo = float(params.get("timeout") or timeout)
        body = {"model": model, "messages": messages, "stream": False}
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
        msg = data.get("message") or {}
        usage = {
            "prompt_tokens": int(data.get("prompt_eval_count", 0) or 0),
            "completion_tokens": int(data.get("eval_count", 0) or 0),
        }
        usage["total_tokens"] = usage["prompt_tokens"] + usage["completion_tokens"]
        return {
            "text": msg.get("content", "") or "",
            "reasoning": msg.get("thinking", "") or "",
            "usage": usage,
            "finish_reason": data.get("done_reason"),
            "model": data.get("model", ""),
        }
