"""Adapter registry — importing this package registers all backend kinds."""

from .base import (AdapterError, ModelAdapter, get_adapter, register, ADAPTERS,
                   http_json, join_url, normalize_base)
from . import openai_compat   # noqa: F401  (registers openai_compat, vllm, lmstudio, lemonade, llamacpp)
from . import ollama_native   # noqa: F401  (registers ollama)
from . import mock            # noqa: F401  (registers mock fixture)


SUPPORTED_KINDS = [
    {"kind": "openai_compat", "name": "OpenAI-compatible endpoint",
     "default_url": "http://localhost:8000/v1",
     "hint": "Works with llama.cpp server, Ollama /v1, TGI, or any hosted provider."},
    {"kind": "ollama", "name": "Ollama (native API)",
     "default_url": "http://localhost:11434",
     "hint": "Model discovery via /api/tags; thinking control supported."},
    {"kind": "llamacpp", "name": "llama.cpp server",
     "default_url": "http://localhost:8080",
     "hint": "OpenAI layer by default; enable params.native_completion for /completion."},
    {"kind": "lmstudio", "name": "LM Studio",
     "default_url": "http://localhost:1234/v1",
     "hint": "OpenAI-compatible local server."},
    {"kind": "lemonade", "name": "Lemonade",
     "default_url": "http://localhost:8000/api/v1",
     "hint": "AMD Lemonade Server, OpenAI-compatible at /api/v1."},
    {"kind": "vllm", "name": "vLLM",
     "default_url": "http://localhost:8000/v1",
     "hint": "OpenAI-compatible; supports chat_template_kwargs passthrough."},
    {"kind": "mock", "name": "Mock fixture (TESTING ONLY)",
     "default_url": "mock://fixture",
     "hint": "Explicitly labeled testing fixture — never a competitive model."},
    {"kind": "human", "name": "Human player slot",
     "default_url": "human://console",
     "hint": "A human plays this slot from the player console under the same rules; no inference calls."},
]
