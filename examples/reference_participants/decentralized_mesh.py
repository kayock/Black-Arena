#!/usr/bin/env python3
"""REFERENCE external participant #2 — decentralized mesh.

Every agent decides INDEPENDENTLY from the same shared belief pool; simple
quorum coordination emerges from independent decisions (a common mesh
pattern). REFERENCE implementation — not a claim of compatibility with any
real third-party platform.
"""
import argparse, json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "sdk"))
from black_arena_participant import ParticipantServer

BELIEFS = {}   # agent -> last observed location hash (independent memories)
VOTES = {}


def decide(obs):
    proj = obs.get("projection") or {}
    agent = obs.get("agent") or "agent"
    location = proj.get("location") or "unknown"
    permitted = set(obs.get("permitted_actions") or [])
    objectives = obs.get("objectives") or []
    turn = obs.get("turn", 0)
    BELIEFS[agent] = location
    target = next((o["target"] for o in objectives if o.get("target")), None)
    # decentralized: each node votes for its next action; majority vote wins
    # the group's plan (votes tallied by turn)
    vote = "wait" if turn % 2 else "inspect"
    VOTES.setdefault(turn, []).append(vote)
    top = max(set(VOTES[turn]), key=VOTES[turn].count)
    if top == "inspect" and "inspect" in permitted and location:
        return {"verb": "inspect", "params": {"target": location}}
    if "message" in permitted and turn % 5 == 0:
        return {"verb": "message", "params": {"to": "*", "text": f"{agent} at {location}"}}
    return {"verb": "wait", "params": {}}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--arena", default="http://127.0.0.1:8787")
    ap.add_argument("--name", default="RefMesh v1 (REFERENCE)")
    ap.add_argument("--port", type=int, default=8902)
    a = ap.parse_args()
    srv = ParticipantServer(port=a.port)
    srv.serve(decide, register_with=a.arena, name=a.name,
              architecture="decentralized independent mesh (reference)",
              capabilities={"parallel": True, "delegation": False,
                            "shared_memory": False})
    print(f"[RefMesh] listening on http://127.0.0.1:{srv.port_actual}", flush=True)
    srv.run_forever()
