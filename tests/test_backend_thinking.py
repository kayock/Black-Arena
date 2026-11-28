"""Backend-specific inference control regressions (no live inference)."""
import pytest
from black_arena.adapters import get_adapter


@pytest.mark.parametrize("kind,thinking,expected", [
    ("vllm", False, {"chat_template_kwargs": {"enable_thinking": False}}),
    ("vllm", True, {"chat_template_kwargs": {"enable_thinking": True}}),
    ("llamacpp", False, {}),
    ("lemonade", True, {}),
    ("openai_compat", False, {"reasoning_effort": "low"}),
    ("lmstudio", True, {"reasoning_effort": "medium"}),
])
def test_backend_thinking_mapping(kind, thinking, expected):
    payload = get_adapter(kind)._build_payload("fixture", [], {"thinking": thinking})
    assert payload == {"model": "fixture", "messages": [], **expected}


def test_explicit_reasoning_effort_takes_priority():
    payload = get_adapter("openai_compat")._build_payload(
        "fixture", [], {"thinking": False, "reasoning_effort": "high"})
    assert payload["reasoning_effort"] == "high"


def test_vllm_preserves_explicit_template_controls():
    payload = get_adapter("vllm")._build_payload(
        "fixture", [], {"thinking": False,
                         "chat_template_kwargs": {"enable_thinking": True, "custom": 42}})
    assert payload["chat_template_kwargs"] == {"enable_thinking": True, "custom": 42}
    assert "reasoning_effort" not in payload


def test_vllm_merges_unrelated_template_controls():
    payload = get_adapter("vllm")._build_payload(
        "fixture", [], {"thinking": False, "chat_template_kwargs": {"custom": 42}})
    assert payload["chat_template_kwargs"] == {"enable_thinking": False, "custom": 42}


def test_vllm_does_not_inject_template_toggle_over_explicit_effort():
    payload = get_adapter("vllm")._build_payload(
        "fixture", [], {"thinking": False, "reasoning_effort": "high"})
    assert payload["reasoning_effort"] == "high"
    assert "chat_template_kwargs" not in payload
