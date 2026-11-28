#!/usr/bin/env python3
"""REFERENCE external participant #3 — individual external agent.
One decision loop, one agent, no orchestration layer at all."""
import argparse, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "sdk"))
from black_arena_participant import ParticipantServer

COUNT = {}


def decide(obs):
    proj = obs.get("projection") or {}
    agent = obs.get("agent") or "agent"
    permitted = set(obs.get("permitted_actions") or [])
    location = proj.get("location") or ""
    COUNT[agent] = COUNT.get(agent, 0) + 1
    if "inspect" in permitted and location and COUNT[agent] % 2 == 1:
        return {"verb": "inspect", "params": {"target": location}}
    return {"verb": "wait", "params": {}}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--arena", default="http://127.0.0.1:8787")
    ap.add_argument("--name", default="RefIndividual (REFERENCE)")
    ap.add_argument("--port", type=int, default=8903)
    a = ap.parse_args()
    srv = ParticipantServer(port=a.port)
    srv.serve(decide, register_with=a.arena, name=a.name,
              architecture="single independent agent (reference)",
              capabilities={"parallel": False, "delegation": False,
                            "shared_memory": False})
    print(f"[RefIndividual] listening on http://127.0.0.1:{srv.port_actual}", flush=True)
    srv.run_forever()
