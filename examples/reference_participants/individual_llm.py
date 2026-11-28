#!/usr/bin/env python3
"""REFERENCE (genuine inference): individual autonomous agent.
One agent, one model decision per turn. Inference config via env:
BA_INFERENCE_URL (required), BA_MODEL, BA_API_KEY, BA_TEMPERATURE."""
import argparse, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from llm_common import build_client, infer_action
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "sdk"))
from black_arena_participant import ParticipantServer

CFG = {}


def decide(obs):
    client = build_client(CFG)
    action, meta = infer_action(client, obs, "an independent lone operative",
                                agent_id=obs.get("agent") or "solo",
                                temperature=float(CFG.get("temperature", 0.6)))
    outer_meta = meta
    return action


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--arena", default="http://127.0.0.1:8787")
    ap.add_argument("--name", default="LLM Individual (reference)")
    ap.add_argument("--port", type=int, default=8921)
    a = ap.parse_args()
    CFG = {"inference_url": os.environ.get("BA_INFERENCE_URL", "http://127.0.0.1:8910/v1"),
           "model": os.environ.get("BA_MODEL", ""), "api_key": os.environ.get("BA_API_KEY", ""),
           "temperature": os.environ.get("BA_TEMPERATURE", 0.6),
           "inference_label": os.environ.get("BA_INFERENCE_LABEL", "real local inference")}
    srv = ParticipantServer(port=a.port)
    srv.serve(decide, register_with=(a.arena or None), name=a.name,
              architecture="LLM individual agent (reference)",
              capabilities={"inference": "genuine model calls",
                            "inference_source": CFG["inference_label"]})
    print(f"[LLM-Individual] listening on http://127.0.0.1:{srv.port_actual} "
          f"model_cfg={CFG['model'] or '(server default)'} inference={CFG['inference_url']}", flush=True)
    srv.run_forever()
