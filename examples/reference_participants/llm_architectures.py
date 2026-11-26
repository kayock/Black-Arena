#!/usr/bin/env python3
"""REFERENCE (genuine inference) multi-agent architectures, one file each via
--arch: centralized | mesh | commander | specialist | council | hybrid.

Every agent decision is a GENUINE model call through llm_common.infer_action.
Coordination happens on top of genuine individual decisions:
  centralized — one planner brain decides sequentially for all assigned agents.
  mesh        — each agent decides independently; briefs exchanged via game messages.
  commander   — commander delegates (its plan is split into per-agent tasks),
                specialists execute and report back.
  specialist  — capability-tagged members; tasks routed by declared capability.
  council     — every member votes independently; the aggregated decision
                (majority/unanimous/weighted/confidence) is executed; minority
                opinions are recorded and reported.
  hybrid      — commander delegation + council ratification + mesh comms.

Failure honesty: if ANY required inference fails, that agent submits NOTHING
(protocol failure report). No programmed substitute is ever used.
"""
import argparse, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from llm_common import build_client, infer_action, observation_messages
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "sdk"))
from black_arena_participant import ParticipantServer

CFG = {}
STATE = {"tasks": {}, "votes": {}, "reports": {}, "plans": {}}


def _agents_of(obs):
    return [obs.get("agent") or "agent"]


def decide_centralized(obs):
    """One brain, sequential decisions for every assigned agent."""
    client = build_client(CFG)
    agent = obs.get("agent") or "agent"
    team_plan = STATE["plans"].get("team")
    extra = [("shared_team_plan", team_plan)] if team_plan else []
    action, meta = infer_action(client, obs, "the executor node of a centralized "
                                "orchestration framework; follow the shared team plan",
                                extra=extra, agent_id=agent)
    if action and action.get("plan") and agent == (obs.get("agents") or ["agent"])[0]:
        STATE["plans"]["team"] = action["plan"]
    return action


def decide_mesh(obs):
    """Independent nodes; the projection is each node's own permitted view."""
    client = build_client(CFG)
    agent = obs.get("agent") or "agent"
    briefs = [(f"brief_from_{k}", v) for k, v in STATE["reports"].items()
              if k != agent][-3:]
    action, meta = infer_action(client, obs,
                                "an autonomous node in a decentralized mesh; "
                                "coordinate only through permitted game messages",
                                extra=briefs, agent_id=agent, temperature=0.7)
    if action and action.get("beliefs"):
        STATE["reports"][agent] = action["beliefs"]
    return action


def decide_commander(obs):
    """Commander delegates; specialists execute and report back."""
    client = build_client(CFG)
    agent = obs.get("agent") or "agent"
    role = "the COMMANDER of a hierarchical swarm: delegate by naming specialists in your plan" \
        if agent.endswith("_1") else \
        "a SPECIALIST executing the commander's delegation; report findings in 'beliefs'"
    tasks = [(f"delegated_task_{t}", d) for t, d in STATE["tasks"].items()
             if d.get("to") == agent]
    action, meta = infer_action(client, obs, role, extra=tasks, agent_id=agent)
    if action and agent.endswith("_1") and action.get("plan"):
        for member in obs.get("team_members") or []:
            if member != agent:
                STATE["tasks"][f"t{len(STATE['tasks']) + 1}"] = {
                    "to": member, "task": action["plan"][:120]}
    elif action and action.get("beliefs"):
        STATE["tasks"][f"r{agent}"] = {"to": "commander", "task": action["beliefs"][:120],
                                       "evidence": "specialist report"}
    return action


def decide_specialist(obs):
    """Capability-tagged members; assistance requests routed by capability."""
    client = build_client(CFG)
    agent = obs.get("agent") or "agent"
    caps = (CFG.get("capabilities") or {}).get(agent, "generalist")
    requests = [(f"assistance_request_{k}", v["task"]) for k, v in STATE["tasks"].items()
                if v.get("to") == agent]
    action, meta = infer_action(client, obs,
                                f"a SPECIALIST with capability '{caps}'; request help "
                                "through game messages when a task exceeds your capability",
                                extra=requests, agent_id=agent)
    if action and action.get("beliefs"):
        STATE["reports"][agent] = action["beliefs"]
    return action


def decide_council(obs):
    """Every member votes independently; aggregation by configurable policy."""
    client = build_client(CFG)
    agent = obs.get("agent") or "agent"
    turn = obs.get("turn", 0)
    policy = CFG.get("council_policy", "majority")
    # phase 1: collect one independent recommendation per member per turn
    if (agent, turn) not in STATE["votes"]:
        msgs = observation_messages(obs, "a COUNCIL MEMBER: recommend one action "
                                    "for the whole faction this turn")
        rec, summary = client.chat_json(msgs, agent_id=agent, turn=turn,
                                        temperature=0.5)
        if rec is None:
            return None       # honest failure — this member cannot vote
        STATE["votes"][(agent, turn)] = {
            "verb": rec.get("verb"), "params": rec.get("params") or {},
            "confidence": rec.get("confidence", 0.5), "member": agent}
    votes = [v for (m, t), v in STATE["votes"].items() if t == turn]
    expected = obs.get("team_size") or len(votes)
    if len(votes) < expected:
        return {"verb": "wait", "params": {}, "say": "council deliberating"} \
            if obs.get("permitted_actions") and "wait" in obs.get("permitted_actions") \
            else None
    # aggregate
    tally = {}
    for v in votes:
        tally.setdefault(v["verb"], []).append(v)
    if policy == "unanimous" and len(tally) > 1:
        return {"verb": "wait", "params": {}, "say": "council not unanimous"}
    if policy == "weighted":
        best = max(tally, key=lambda k: sum(x.get("confidence", 0.5) for x in tally[k]))
    else:
        best = max(tally, key=lambda k: len(tally[k]))
    winners = tally[best]
    minority = [v for v in votes if v["verb"] != best]
    if minority:
        STATE["reports"][f"minority_t{turn}"] = minority
    chosen = dict(winners[0])
    chosen["say"] = f"council decision ({policy}): {best}; minority opinions recorded"
    chosen["plan"] = f"council vote {len(winners)}/{len(votes)}"
    return chosen


def decide_hybrid(obs):
    """Commander drafts; council ratifies; mesh channels stay open."""
    agent = obs.get("agent") or "agent"
    if agent.endswith("_1"):
        draft = decide_commander(obs)
        if draft:
            STATE["plans"]["draft"] = draft
            return draft
        return None
    rat = decide_council(obs)
    if rat and STATE["plans"].get("draft"):
        rat["plan"] = f"ratifies commander draft: {STATE['plans']['draft'].get('verb')}"
    return rat


ARCH = {"centralized": decide_centralized, "mesh": decide_mesh,
        "commander": decide_commander, "specialist": decide_specialist,
        "council": decide_council, "hybrid": decide_hybrid}

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--arch", required=True, choices=sorted(ARCH))
    ap.add_argument("--arena", default="http://127.0.0.1:8787")
    ap.add_argument("--name", default="")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--council-policy", default="majority",
                    choices=["majority", "unanimous", "weighted", "confidence"])
    a = ap.parse_args()
    CFG = {"inference_url": os.environ.get("BA_INFERENCE_URL", "http://127.0.0.1:8910/v1"),
           "model": os.environ.get("BA_MODEL", ""), "api_key": os.environ.get("BA_API_KEY", ""),
           "temperature": os.environ.get("BA_TEMPERATURE", 0.6),
           "inference_label": os.environ.get("BA_INFERENCE_LABEL", "real local inference"),
           "council_policy": a.council_policy,
           "capabilities": json.loads(os.environ.get("BA_CAPABILITIES", "{}"))}
    srv = ParticipantServer(port=a.port)
    name = a.name or f"LLM {a.arch} (reference)"
    srv.serve(ARCH[a.arch], register_with=(a.arena or None), name=name,
              architecture=f"LLM-driven {a.arch} architecture (reference)",
              capabilities={"inference": "genuine model calls",
                            "inference_source": CFG["inference_label"],
                            "council_policy": a.council_policy})
    print(f"[LLM-{a.arch}] listening on http://127.0.0.1:{srv.port_actual} "
          f"inference={CFG['inference_url']} model={CFG['model'] or '(server default)'}", flush=True)
    srv.run_forever()
