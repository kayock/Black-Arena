"""OpenAI-compatible adapter plus backend-specific subclasses.

One client covers: generic OpenAI-compatible endpoints, vLLM, LM Studio,
Lemonade, llama.cpp server (OpenAI layer), Ollama's /v1 shim, and hosted
providers. Users configure extra parameters (reasoning effort, thinking
toggles, top_p, stop, etc.) per endpoint or per model binding and those
parameters are preserved exactly — the adapter never overrides them.
"""

from typing import Optional
from .base import ModelAdapter, register, http_json, join_url, normalize_base, AdapterError, measure_latency
from .profiles import profile_for


class OpenAICompatAdapter(ModelAdapter):
    kind = "openai_compat"
    api_prefix = "/v1"
    supports_thinking = True          # exposes reasoning_effort when configured

    # ------------------------------------------------------------- paths
    def _models_url(self, endpoint: dict) -> str:
        base = normalize_base(endpoint.get("base_url", ""))
        prefix = (endpoint.get("params") or {}).get("api_prefix", self.api_prefix)
        if base.endswith("/v1"):
            return join_url(base, "models")
        return join_url(base, prefix.lstrip("/") + "/models")

    def _chat_url(self, endpoint: dict) -> str:
        base = normalize_base(endpoint.get("base_url", ""))
        prefix = (endpoint.get("params") or {}).get("api_prefix", self.api_prefix)
        if base.endswith("/v1"):
            return join_url(base, "chat/completions")
        return join_url(base, prefix.lstrip("/") + "/chat/completions")

    def _headers(self, endpoint: dict) -> dict:
        key = endpoint.get("api_key") or ""
        out = {}
        if key:
            out["Authorization"] = f"Bearer {key}"
        return out

    # ------------------------------------------------------------- discovery / probe
    def discover(self, endpoint: dict) -> list:
        data = http_json(self._models_url(endpoint), headers=self._headers(endpoint),
                         timeout=endpoint.get("params", {}).get("timeout", 15) or 15)
        models = data.get("data") or data.get("models") or []
        out = []
        for m in models:
            if isinstance(m, str):
                out.append({"id": m, "label": m})
            elif isinstance(m, dict):
                mid = m.get("id") or m.get("name") or ""
                if mid:
                    out.append({"id": mid,
                                "label": m.get("owned_by") and f"{mid} ({m.get('owned_by')})" or mid,
                                "context": m.get("context_window") or m.get("max_model_len") or None})
        return out

    def test(self, endpoint: dict) -> dict:
        try:
            models, ms = measure_latency(lambda: self.discover(endpoint))
            return {"ok": True, "latency_ms": ms, "models": len(models),
                    "detail": f"discovered {len(models)} model(s)"}
        except AdapterError as e:
            return {"ok": False, "latency_ms": None, "models": 0,
                    "detail": f"{e.kind}: {e}", "kind": e.kind}

    # ------------------------------------------------------------- completion
    def _build_payload(self, model: str, messages: list, params: dict) -> dict:
        payload = {"model": model, "messages": messages}
        # user-configured inference parameters are preserved exactly; the kind
        # profile only documents what this backend understands
        passthrough = {}
        prof = profile_for(self.kind).get("passthrough", [])
        for key in prof + ["stream"]:
            if key in params and params[key] is not None:
                passthrough[key] = params[key]
        payload.update(passthrough)
        if params.get("thinking") is not None and "reasoning_effort" not in passthrough:
            # generic thinking toggle: mapped to reasoning_effort for compat servers
            payload["reasoning_effort"] = "low" if params["thinking"] in (False, "off") else "medium"
        return payload

    def complete(self, endpoint: dict, model: str, messages: list,
                 params: Optional[dict] = None, timeout: float = 60.0) -> dict:
        params = dict((endpoint.get("params") or {}), **(params or {}))
        tmo = float(params.get("timeout") or timeout)
        payload = self._build_payload(model, messages, params)
        data = http_json(self._chat_url(endpoint), method="POST", body=payload,
                         headers=self._headers(endpoint), timeout=tmo)
        return self._parse_response(data)

    def _parse_response(self, data: dict) -> dict:
        choices = data.get("choices") or []
        if not choices:
            raise AdapterError(f"no choices in response: {str(data)[:300]}", kind="bad_response")
        ch = choices[0]
        msg = ch.get("message") or {}
        text = msg.get("content")
        if text is None and ch.get("text") is not None:
            text = ch.get("text")
        reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
        usage = data.get("usage") or {}
        return {
            "text": text if isinstance(text, str) else json.dumps(text),
            "reasoning": reasoning if isinstance(reasoning, str) else "",
            "usage": {
                "prompt_tokens": int(usage.get("prompt_tokens", 0) or 0),
                "completion_tokens": int(usage.get("completion_tokens", 0) or 0),
                "total_tokens": int(usage.get("total_tokens", 0) or
                                    (usage.get("prompt_tokens", 0) or 0) +
                                    (usage.get("completion_tokens", 0) or 0)),
            },
            "finish_reason": ch.get("finish_reason"),
            "model": data.get("model", ""),
        }


@register
class OpenAICompat(OpenAICompatAdapter):
    pass


@register
class VllmAdapter(OpenAICompatAdapter):
    """vLLM OpenAI-compatible server (default /v1)."""
    kind = "vllm"


@register
class LmStudioAdapter(OpenAICompatAdapter):
    """LM Studio local server (default http://localhost:1234/v1)."""
    kind = "lmstudio"


@register
class LemonadeAdapter(OpenAICompatAdapter):
    """Lemonade Server uses /api/v1 as its OpenAI-compatible prefix."""
    kind = "lemonade"
    api_prefix = "/api/v1"


@register
class LlamaCppAdapter(OpenAICompatAdapter):
    """llama.cpp server. OpenAI-compatible by default; set params.native_completion=true
    to use the native /completion endpoint instead."""
    kind = "llamacpp"

    def complete(self, endpoint: dict, model: str, messages: list,
                 params: Optional[dict] = None, timeout: float = 60.0) -> dict:
        params = dict((endpoint.get("params") or {}), **(params or {}))
        if params.get("native_completion"):
            return self._native_complete(endpoint, model, messages, params, timeout)
        return super().complete(endpoint, model, messages, params, timeout)

    def _native_complete(self, endpoint: dict, model: str, messages: list,
                         params: dict, timeout: float) -> dict:
        base = normalize_base(endpoint.get("base_url", ""))
        prompt = "\n".join([f"{m.get('role','user')}: {m.get('content','')}" for m in messages])
        prompt += "\nassistant:"
        body = {"prompt": prompt, "stream": False}
        for key in ("temperature", "top_p", "top_k", "n_predict", "repeat_penalty", "seed"):
            if params.get(key) is not None:
                body[key] = params[key]
        data = http_json(join_url(base, "/completion"), method="POST", body=body,
                         timeout=float(params.get("timeout") or timeout))
        usage = data.get("tokens_evaluated", 0), data.get("tokens_predicted", 0)
        return {
            "text": data.get("content", ""),
            "reasoning": "",
            "usage": {"prompt_tokens": int(usage[0] or 0),
                      "completion_tokens": int(usage[1] or 0),
                      "total_tokens": int(usage[0] or 0) + int(usage[1] or 0)},
            "finish_reason": data.get("stop_reason") or data.get("stop_type"),
            "model": model,
        }
