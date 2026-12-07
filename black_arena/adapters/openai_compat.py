"""OpenAI-compatible adapter plus backend-specific subclasses.

One client covers: generic OpenAI-compatible endpoints, vLLM, LM Studio,
Lemonade, llama.cpp server (OpenAI layer), Ollama's /v1 shim, and hosted
providers. Users configure extra parameters (reasoning effort, thinking
toggles, top_p, stop, etc.) per endpoint or per model binding and those
parameters are preserved exactly — the adapter never overrides them.
"""

import json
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
        if not isinstance(data, dict):
            raise AdapterError("model discovery response must be an object", kind="bad_response")
        models = data.get("data", data.get("models"))
        if not isinstance(models, list):
            raise AdapterError("model discovery response lacks a model list", kind="bad_response")
        out = []
        for m in models:
            if isinstance(m, str) and m.strip():
                out.append({"id": m, "label": m})
            elif isinstance(m, dict):
                mid = m.get("id") or m.get("name") or ""
                if isinstance(mid, str) and mid.strip():
                    out.append({"id": mid,
                                "label": m.get("owned_by") and f"{mid} ({m.get('owned_by')})" or mid,
                                "context": m.get("context_window") or m.get("max_model_len") or None})
        if models and len(out) != len(models):
            raise AdapterError("invalid model discovery entry", kind="bad_response")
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
            models, ms = measure_latency(lambda: self.discover(ep_probe))
            served = [{**m, "loaded": True, "stored": None} for m in models]
            loaded = [{"id": m.get("id"), "label": m.get("label")} for m in models if m.get("id")]
            return {
                "reachable": True,
                "compatible": True,
                "latency_ms": ms,
                "stored_models": [],
                "loaded_models": loaded,
                "served_models": served,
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

    # ------------------------------------------------------------- completion
    def _build_payload(self, model: str, messages: list, params: dict) -> dict:
        payload = {"model": model, "messages": messages}
        # user-configured inference parameters are preserved exactly; the kind
        # profile only documents what this backend understands
        passthrough = {}
        prof = profile_for(self.kind).get("passthrough", [])
        for key in prof + ["stream", "tools", "tool_choice", "parallel_tool_calls"]:
            if key in params and params[key] is not None:
                passthrough[key] = params[key]
        if passthrough.get("stream"):
            raise AdapterError("streaming responses are not supported by this adapter; select non-streaming", kind="config")
        if self.kind == "llamacpp":
            legacy = passthrough.pop("n_predict", None)
            if legacy is not None and "max_tokens" not in passthrough:
                passthrough["max_tokens"] = legacy
        payload.update(passthrough)
        if params.get("thinking") is not None:
            mode = "off" if params["thinking"] in (False, "off") else "on"
            mapping = profile_for(self.kind).get("thinking", {}).get(mode, {})
            for key, value in mapping.items():
                # Explicit backend controls always win. Preserve unrelated
                # chat template arguments when applying the generic toggle.
                if key == "chat_template_kwargs":
                    if "reasoning_effort" in passthrough:
                        continue
                    explicit = payload.get(key, {})
                    if not isinstance(explicit, dict):
                        raise AdapterError("chat_template_kwargs must be an object", kind="config")
                    payload[key] = {**value, **explicit}
                elif key not in payload and "chat_template_kwargs" not in passthrough:
                    payload[key] = value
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
        # D1 (v0.8.5): robust response parsing. Null content, structured
        # content, reasoning-only responses, tool-call responses and malformed
        # responses are handled explicitly here — a parser defect must never
        # surface as an unhandled exception (the old build crashed with
        # NameError: json on any non-string content), and internal reasoning
        # is NEVER substituted for the model's answer text (that substitution
        # would smuggle chain-of-thought into the action parser).
        if not isinstance(data, dict):
            raise AdapterError(f"malformed response (not an object): {str(data)[:300]}",
                               kind="bad_response")
        choices = data.get("choices") or []
        if not choices:
            err = data.get("error")
            if err:
                raise AdapterError(f"server error: {str(err)[:300]}", kind="bad_response")
            raise AdapterError(f"no choices in response: {str(data)[:300]}", kind="bad_response")
        if not isinstance(choices, list):
            raise AdapterError("malformed choices (expected list)", kind="bad_response")
        ch = choices[0]
        if not isinstance(ch, dict):
            raise AdapterError(f"malformed choice entry: {str(ch)[:300]}", kind="bad_response")
        msg = ch.get("message") or {}
        if not isinstance(msg, dict):
            msg = {}

        text = msg.get("content")
        if text is None and ch.get("text") is not None:
            # legacy completions shape
            text = ch.get("text")
        if isinstance(text, str):
            content_text = text
        elif text is None:
            content_text = ""
        elif isinstance(text, list):
            # structured (multi-part) content: keep the human-visible text
            # parts in order; non-text parts are not model prose
            parts = []
            for part in text:
                if isinstance(part, str):
                    parts.append(part)
                elif isinstance(part, dict) and isinstance(part.get("text"), str):
                    parts.append(part["text"])
            content_text = "".join(parts)
        else:
            # any other structured content is serialized for the forensic
            # record only — the action parser decides what to do with it
            try:
                content_text = json.dumps(text, ensure_ascii=False)
            except (TypeError, ValueError):
                content_text = str(text)

        reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
        if not isinstance(reasoning, str):
            reasoning = ""
        tool_calls = msg.get("tool_calls")
        if tool_calls is not None and not isinstance(tool_calls, list):
            raise AdapterError("invalid completion tool_calls", kind="bad_response")

        usage = data.get("usage") or {}
        if not isinstance(usage, dict):
            usage = {}
        def token_count(key):
            val = usage.get(key)
            if val is None:
                return 0
            if isinstance(val, bool) or not isinstance(val, int) or val < 0:
                raise AdapterError(f"invalid usage field: {key}", kind="bad_response")
            return val
        prompt_count, completion_count = token_count("prompt_tokens"), token_count("completion_tokens")
        total_count = token_count("total_tokens") or prompt_count + completion_count
        return {
            "text": content_text,
            "reasoning": reasoning,
            "tool_calls": tool_calls or [],
            "usage": {
                "prompt_tokens": prompt_count,
                "completion_tokens": completion_count,
                "total_tokens": total_count,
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
        if base.endswith("/v1"):
            base = base[:-3]
        prompt = "\n".join([f"{m.get('role','user')}: {m.get('content','')}" for m in messages])
        prompt += "\nassistant:"
        body = {"prompt": prompt, "stream": False}
        for key in ("temperature", "top_p", "top_k", "n_predict", "repeat_penalty", "seed"):
            if params.get(key) is not None:
                body[key] = params[key]
        if "n_predict" not in body and params.get("max_tokens") is not None:
            body["n_predict"] = params["max_tokens"]
        data = http_json(join_url(base, "/completion"), method="POST", body=body,
                         headers=self._headers(endpoint),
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
