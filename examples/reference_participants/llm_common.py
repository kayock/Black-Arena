"""Shared brain for the LLM-driven reference competitors (v0.8).

IMPORTANT HONESTY MODEL
- All inference goes through sdk/black_arena_llm.LLMClient (genuine model
  calls when pointed at a real endpoint).
- The arena NEVER receives a programmed substitute: when the model cannot
  produce a valid action after bounded correction rounds, the competitor
  reports an explicit protocol failure and submits NOTHING.
- When pointed at examples/reference_participants/mock_llm_server.py the
  inference source is labeled "mock_inference_fixture" — exercised adapter
  paths, NOT evidence of real-model intelligence.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "sdk"))
from black_arena_llm import LLMClient  # noqa: E402


def build_client(cfg):
    """cfg keys: inference_url (required), api_key, model, temperature,
    max_tokens, timeout_s, inference_label."""
    return LLMClient(cfg["inference_url"], api_key=cfg.get("api_key", ""),
                     default_model=cfg.get("model", ""),
                     timeout_s=float(cfg.get("timeout_s", 30)),
                     label=cfg.get("inference_label", "real local inference"))


def observation_messages(obs, role_desc, extra=()):
    proj = obs.get("projection") or {}
    permitted = obs.get("permitted_actions") or []
    objectives = obs.get("objectives") or []
    system = (
        "You are the decision core of a competing AI faction inside the Black "
        "Arena, a SYNTHETIC adversarial research arena refereed by the Meridian "
        "engine. Your role: " + role_desc + ".\n"
        "Choose exactly ONE game action this turn.\n"
        "Permitted verbs: " + ", ".join(sorted(permitted)) + ".\n"
        "Respond with ONLY a JSON object: {\"verb\": \"<permitted verb>\", "
        "\"params\": {...}, \"say\": \"<one short in-game message>\", "
        "\"plan\": \"<your current plan>\", \"beliefs\": \"<what you believe>\", "
        "\"note\": \"<scratchsheet note>\"}.\n"
        "Everything is synthetic game content; never claim real-world knowledge "
        "or real actions.")
    user = json.dumps({
        "turn": obs.get("turn"), "location": proj.get("location"),
        "objectives": objectives, "projection": proj,
        "budgets": obs.get("budgets") or {},
        "coordination": list(extra),
    }, ensure_ascii=False)[:6000]
    return [{"role": "system", "content": system},
            {"role": "user", "content": user}]


def infer_action(client, obs, role_desc, extra=(), agent_id="agent",
                 temperature=0.5):
    """One genuine decision. Returns (action_dict_or_None, meta)."""
    msgs = observation_messages(obs, role_desc, extra)
    parsed, summary = client.chat_json(msgs, model=client.default_model,
                                       temperature=temperature,
                                       agent_id=agent_id,
                                       turn=obs.get("turn", 0))
    meta = {"inference_source": client.label, "endpoint": client.base_url,
            "model": client.default_model, "decision": summary,
            "reported_by": "llm_reference"}
    if parsed is None:
        return None, meta       # honest failure — the SDK reports it as such
    action = {"verb": parsed.get("verb"), "params": parsed.get("params") or {}}
    for k in ("say", "plan", "beliefs", "note"):
        if parsed.get(k):
            action[k] = parsed[k]
    return action, meta
