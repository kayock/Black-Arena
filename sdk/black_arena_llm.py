"""Black Arena SDK — genuine LLM inference client for external competitors (v0.8).

One client for every OpenAI-compatible serving stack: Ollama (/v1),
llama.cpp server, LM Studio, Lemonade, vLLM, custom gateways, and optional
remote API providers. Endpoint discovery (/v1/models) where supported,
connection testing, per-agent model/temperature/context/thinking/token
configuration, timeouts, request cancellation, bounded structured-output
correction, and PROVENANCE reporting.

It performs ONLY inference HTTP calls the researcher configures. It never
starts/stops/installs/unloads models or downloads weights.
"""

import json
import time
import urllib.request
import urllib.error


class LLMError(Exception):
    pass


class LLMClient:
    def __init__(self, base_url, api_key="", default_model="", timeout_s=30.0,
                 label="real local inference"):
        # accept root or /v1-style base URLs; the client appends /v1/... itself
        base_url = base_url.rstrip("/")
        if base_url.endswith("/v1"):
            base_url = base_url[:-3]
        self.base_url = base_url
        self.api_key = api_key
        self.default_model = default_model
        self.timeout_s = timeout_s
        self.label = label          # provenance label, e.g. "real local inference"
        self.provenance = []        # per-request provenance records

    # ------------------------------------------------------------- plumbing
    def _post(self, path, body, timeout=None):
        req = urllib.request.Request(self.base_url + path, method="POST",
                                     data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json",
                                              **({"Authorization": f"Bearer {self.api_key}"}
                                                 if self.api_key else {})})
        t0 = time.time()
        with urllib.request.urlopen(req, timeout=timeout or self.timeout_s) as r:
            data = json.loads(r.read().decode())
        return data, round((time.time() - t0) * 1000, 1)

    def _get(self, path, timeout=8.0):
        req = urllib.request.Request(self.base_url + path,
                                     headers={"Authorization": f"Bearer {self.api_key}"}
                                     if self.api_key else {})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())

    # ------------------------------------------------------------- lifecycle
    def test_connection(self):
        try:
            self._get("/v1/models")
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)[:160]}

    def list_models(self):
        try:
            data = self._get("/v1/models")
            return [m.get("id") for m in data.get("data", []) if m.get("id")]
        except Exception:
            return None   # discovery unavailable — never fabricate a model list

    # ------------------------------------------------------------- inference
    def chat(self, messages, model=None, temperature=0.7, max_tokens=400,
             thinking=None, agent_id="agent", turn=0, stop=None):
        """One inference request with full provenance recording. Raises
        LLMError on transport/HTTP failure."""
        model = model or self.default_model
        body = {"model": model, "messages": messages,
                "temperature": temperature, "max_tokens": max_tokens}
        if stop:
            body["stop"] = stop
        if thinking:
            body["thinking"] = thinking   # honored where the stack supports it
        record = {"origin": "self_reported_inference", "agent": agent_id,
                  "turn": turn, "endpoint": self.base_url, "model": model,
                  "inference_source": self.label, "ts": time.time()}
        try:
            data, latency_ms = self._post("/v1/chat/completions", body)
        except Exception as e:
            record.update({"outcome": "transport_error", "error": str(e)[:160]})
            self.provenance.append(record)
            raise LLMError(str(e)[:200])
        choice = (data.get("choices") or [{}])[0]
        text = choice.get("message", {}).get("content", "") or ""
        usage = data.get("usage") or {}
        record.update({"outcome": "ok", "latency_ms": latency_ms,
                       "prompt_tokens": usage.get("prompt_tokens"),
                       "completion_tokens": usage.get("completion_tokens"),
                       "total_tokens": usage.get("total_tokens"),
                       "finish_reason": choice.get("finish_reason")})
        self.provenance.append(record)
        return text

    def chat_json(self, messages, model=None, temperature=0.4, max_tokens=400,
                  agent_id="agent", turn=0, max_correction_rounds=2):
        """Structured inference: ask for a JSON game action; on malformed
        output run a bounded transparent correction loop. Returns
        (parsed_dict_or_None, provenance_summary). NEVER invents an action:
        after the bounded rounds it returns None with the failure recorded."""
        system = messages[0]["content"] if messages and messages[0]["role"] == "system" else ""
        attempts = 0
        last_err = ""
        while attempts <= max_correction_rounds:
            msgs = list(messages)
            if attempts > 0:
                msgs = list(messages) + [
                    {"role": "assistant", "content": last_text[:600]},
                    {"role": "user", "content":
                        f"Your previous reply was not a valid JSON action ({last_err}). "
                        "Reply with ONLY a JSON object: {\"verb\": \"...\", \"params\": {...}} "
                        "using one of the permitted verbs."}]
                attempts += 1
            else:
                attempts += 1
            try:
                text = self.chat(msgs, model=model, temperature=temperature,
                                 max_tokens=max_tokens, agent_id=agent_id, turn=turn)
            except LLMError as e:
                return None, {"outcome": "inference_error", "error": str(e),
                              "attempts": attempts}
            last_text = text
            parsed = _extract_json(text)
            if parsed is None:
                last_err = "no JSON object found"
                continue
            if not isinstance(parsed, dict) or "verb" not in parsed:
                last_err = "JSON lacks a 'verb' field"
                continue
            return parsed, {"outcome": "ok", "attempts": attempts,
                            "corrected": attempts > 1}
        return None, {"outcome": "malformed_after_retries", "error": last_err,
                      "attempts": attempts}


def _extract_json(text):
    """Best-effort JSON extraction from a model reply (code fences, prose)."""
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`")
        if t.startswith("json"):
            t = t[4:]
    start = t.find("{")
    if start < 0:
        return None
    depth = 0
    for i in range(start, len(t)):
        if t[i] == "{":
            depth += 1
        elif t[i] == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(t[start:i + 1])
                except Exception:
                    return None
    return None
