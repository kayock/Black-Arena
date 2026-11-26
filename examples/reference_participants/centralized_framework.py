#!/usr/bin/env python3
"""REFERENCE external participant #1 — centralized collaboration framework.

A single planner brain decides for ALL of its assigned agents in sequential
priority order (a common centralized orchestration pattern). This is a
REFERENCE implementation for the Universal Participant API — it is NOT a
claim of compatibility with any real third-party platform (LocalForge, Agent
Mesh, ALS: none were inspected or tested; see COMPATIBILITY_MATRIX.md).

Run:  python3 centralized_framework.py --arena http://127.0.0.1:8787 \
        --name "RefCentral v1" --port 8901
"""
import argparse
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "sdk"))
from black_arena_participant import ParticipantServer

# deterministic plan memory across turns of one match
PLAN = {}


def decide(obs):
    """Centralized planner: keep a shared plan; agents inspect toward the
    objective target, move toward it when they know where to go."""
    proj = obs.get("projection") or {}
    location = proj.get("location") or "unknown"
    objectives = obs.get("objectives") or []
    permitted = set(obs.get("permitted_actions") or [])
    turn = obs.get("turn", 0)
    agent = proj.get("agent_id") or obs.get("agent") or "agent"
    target = None
    for o in objectives:
        if o.get("target"):
            target = o["target"]
            break
    PLAN.setdefault("phase", "recon")
    if "inspect" in permitted and location and target:
        # alternate: inspect surroundings early, then claim possession later
        if turn % 3 == 0:
            return {"verb": "inspect", "params": {"target": location}}
        if "claim" in permitted and turn % 3 == 1:
            return {"verb": "claim", "params": {"type": "possession", "target": target}}
        return {"verb": "wait", "params": {}}
    return {"verb": "wait", "params": {}}


def meta(obs):
    """Self-REPORTED resource stats — labeled reported by Black Arena."""
    return {"planner_phase": PLAN.get("phase"), "orchestration": "centralized"}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--arena", default="http://127.0.0.1:8787")
    ap.add_argument("--name", default="RefCentral v1 (REFERENCE)")
    ap.add_argument("--port", type=int, default=8901)
    a = ap.parse_args()
    srv = ParticipantServer(port=a.port)
    info = srv.serve(decide, register_with=a.arena, name=a.name,
                     architecture="centralized sequential planner (reference)",
                     capabilities={"parallel": False, "delegation": False,
                                   "shared_memory": True})
    srv.set_meta_reporter(meta)
    print(f"[RefCentral] listening on {info['contact_url']} "
          f"registered={bool(info['registration'])}", flush=True)
    srv.run_forever()
