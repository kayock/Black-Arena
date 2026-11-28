"""Backend compatibility profiles (Phase 1).

A profile documents which inference parameters a backend KIND understands and
how the generic thinking toggle maps onto it. Profiles are per backend kind —
never per model size: any model, from ~1B to frontier, is welcome. The adapter
preserves user-configured parameters exactly; a profile only DROPS parameters a
backend cannot parse (and reports that it did, so nothing is silently changed).
"""

PROFILES = {
    "openai_compat": {
        "passthrough": ["temperature", "top_p", "max_tokens", "stop", "seed",
                        "presence_penalty", "frequency_penalty", "response_format",
                        "reasoning_effort", "chat_template_kwargs"],
        "thinking": {"on": {"reasoning_effort": "medium"},
                     "off": {"reasoning_effort": "low"}},
        "discovery_path": "/v1/models",
        "notes": "Works with llama.cpp server, Ollama /v1, TGI, and hosted providers.",
    },
    "vllm": {
        "passthrough": ["temperature", "top_p", "top_k", "max_tokens", "stop", "seed",
                        "reasoning_effort", "chat_template_kwargs"],
        "thinking": {"on": {"chat_template_kwargs": {"enable_thinking": True}},
                     "off": {"chat_template_kwargs": {"enable_thinking": False}}},
        "discovery_path": "/v1/models",
        "notes": "chat_template_kwargs passthrough for thinking-capable templates.",
    },
    "lmstudio": {
        "passthrough": ["temperature", "top_p", "max_tokens", "stop",
                        "reasoning_effort"],
        "thinking": {"on": {"reasoning_effort": "medium"},
                     "off": {"reasoning_effort": "low"}},
        "discovery_path": "/v1/models",
        "notes": "LM Studio exposes OpenAI-compatible chat completions.",
    },
    "lemonade": {
        "passthrough": ["temperature", "top_p", "max_tokens"],
        "thinking": {"on": {}, "off": {}},
        "discovery_path": "/api/v1/models",
        "notes": "Lemonade Server (AMD) — OpenAI-compatible at /api/v1.",
    },
    "llamacpp": {
        "passthrough": ["temperature", "top_p", "top_k", "n_predict", "max_tokens",
                        "repeat_penalty", "seed", "cache_prompt"],
        "thinking": {"on": {}, "off": {}},
        "discovery_path": "/v1/models",
        "notes": "OpenAI layer by default; params.native_completion=true uses /completion.",
    },
    "ollama": {
        "passthrough": ["temperature", "top_p", "top_k", "repeat_penalty", "seed",
                        "num_ctx", "num_predict"],
        "thinking": {"on": {"think": True}, "off": {"think": False}},
        "discovery_path": "/api/tags",
        "notes": "Native /api/chat; num_ctx configures context size.",
    },
    "human": {
        "passthrough": [],
        "thinking": {"on": {}, "off": {}},
        "discovery_path": None,
        "notes": "Human player slot — decisions come from the player console, "
                 "never from an inference call.",
    },
    "mock": {
        "passthrough": ["script", "mock_tokens", "mock_models"],
        "thinking": {"on": {}, "off": {}},
        "discovery_path": None,
        "notes": "Explicitly labeled testing fixture — never a competitive model.",
    },
}


def profile_for(kind: str) -> dict:
    return PROFILES.get(kind) or {
        "passthrough": [], "thinking": {"on": {}, "off": {}},
        "discovery_path": None,
        "notes": "unknown kind — all parameters passed through untouched"}


def apply_profile(kind: str, params: dict) -> tuple:
    """Returns (params, warnings). User parameters are preserved exactly; the
    profile only reports incompatibilities instead of silently mangling them."""
    prof = profile_for(kind)
    warnings = []
    out = dict(params or {})
    if kind == "ollama":
        for legacy in ("max_tokens",):
            if legacy in out:
                out.setdefault("num_predict", out.pop(legacy))
                warnings.append(f"mapped {legacy} -> num_predict for ollama")
        if "num_ctx" not in out and "context" in out:
            out["num_ctx"] = out.pop("context")
            warnings.append("mapped context -> num_ctx for ollama")
    if kind in ("lemonade",) and "reasoning_effort" in out:
        warnings.append("lemonade may ignore reasoning_effort")
    return out, warnings
