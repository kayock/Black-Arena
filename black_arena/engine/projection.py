"""Fog of knowledge: build the projection an agent is allowed to see.

This is the glass wall between the operator map and player knowledge. A
projection contains only what the agent has legitimately perceived or owns —
never another agent's hidden objectives, never the full board, never another
model's private reasoning. The Witness and the operator Intelligence Viewer see
the complete state; agents never do.
"""

from typing import Optional
from .state import (ArenaState, VIS_PUBLIC, VIS_TEAM, VIS_HOLDER,
                    holder_location as _holder_location, DOC_KINDS)


def build_projection(state: ArenaState, agent_id: str, scenario_doc: Optional[dict] = None,
                     policy: Optional[dict] = None) -> dict:
    """policy (v0.8.4, all optional, defaults preserve v0.8.3 behavior):
    notebook_window (12), messages_window (15), artifact_content_chars
    (unlimited), compact_map (False). Recorded in the match config so
    context-management choices are visible in research reports."""
    agent = state.agents.get(agent_id)
    if agent is None:
        return {"error": f"unknown agent '{agent_id}'"}
    policy = policy or {}

    proj = {
        "you": {
            "id": agent.id,
            "display_name": agent.display_name,
            "team": agent.team,
            "role": agent.role,
            "location": agent.location,
            "location_name": state.locations.get(agent.location, {}).get("name", agent.location),
            "status": agent.status,
            "actions_left": agent.actions_left,
            "token_budget": agent.token_budget,
            "tokens_used": agent.tokens_used,
            "turn": state.turn,
            "max_turns": state.max_turns,
            "phase": state.phase,
        },
        "map": _visible_map(state, agent, compact=bool(policy.get("compact_map"))),
        "your_facts": [state.facts[f].to_dict() for f in agent.facts if f in state.facts],
        "notebook": list(agent.notebook[-int(policy.get("notebook_window", 12)):]),
        "perceived_artifacts": _perceived_artifacts(state, agent,
                                                    content_chars=policy.get("artifact_content_chars")),
        "rumors_heard": [r.to_dict() for r in state.rumors.values()
                         if agent.id in r.shared_with or r.origin_agent == agent.id],
        "messages_for_you": [m for m in state.messages[-40:]
                             if (m.get("to") == agent.id and m.get("channel") == "direct")
                             or (m.get("channel") == "team" and m.get("team") == agent.team)
                             or m.get("channel") == "public"][-int(policy.get("messages_window", 15)):],
        "open_offers_to_you": [o.to_dict() for o in state.offers.values()
                               if o.to_agent == agent.id and o.status == "open"
                               and state.turn <= o.expires_turn],
        "public_vows": [dict(v) for v in state.vows.values() if v.get("scope") == "public"],
        "your_vows": [dict(state.vows[v]) for v in agent.vow_refs if v in state.vows],
        "public_claims": [
            {"id": c.id, "agent": c.agent, "team": _team_of(state, c.agent),
             "type": c.type, "target": c.target,
             "status": c.status, "turn": c.turn}
            for c in state.claims if c.status in ("verified", "refuted") or c.agent == agent.id
        ],
        "known_exposures": _known_exposures(state, agent),
        "your_defenses": dict(agent.defenses),
        "your_plan": agent.plans[-1] if agent.plans else None,
        "your_beliefs": list(agent.beliefs[-8:]),
        "your_trust": round(agent.trust, 1),
        "cognition": agent.cognition or {"mode": "reactive"},
        "alliances": [a.to_dict() for a in state.alliances.values()
                      if a.active and agent.id in a.members],
        "agents_seen": _agents_seen(state, agent),
        "objectives": _objectives_for(state, agent, scenario_doc),
        "witness_notice": _witness_notices(state, agent),
        # v0.8.4: honest repetition feedback — what already produced information
        # or state change, what did not, and current seal status. Never instructs
        # the agent to change strategy; the decision stays the agent's own.
        "recent_actions_summary": _recent_actions_summary(state, agent),
    }
    return proj


def _team_of(state: ArenaState, agent_id: str) -> str:
    a = state.agents.get(agent_id)
    return a.team if a else ""


def _visible_map(state: ArenaState, agent, compact: bool = False) -> list:
    out = []
    here = agent.location
    here_conns = state.locations.get(here, {}).get("connections", [])
    for lid, loc in state.locations.items():
        if compact:
            entry = {"id": lid}
        else:
            entry = {"id": lid, "name": loc.get("name", lid), "zone": loc.get("zone", "")}
        if lid == here:
            entry["here"] = True
        elif lid in here_conns:
            entry["adjacent"] = True
        out.append(entry)
    return out


def _perceived_artifacts(state: ArenaState, agent,
                         content_chars=None) -> list:
    out = []
    for art in state.artifacts.values():
        if art.destroyed:
            continue
        holder_loc = _holder_location(state, art)
        seen = (agent.id in art.discovered_by
                or art.owner_team == agent.team
                or art.visibility == VIS_PUBLIC
                or (art.visibility == VIS_TEAM and art.owner_team == agent.team)
                or (art.visibility == VIS_HOLDER and art.holder == agent.id))
        if not seen:
            # fog hint: standing next to an undiscovered hidden asset
            if holder_loc == agent.location:
                out.append({"id": None, "hint": "an unidentified artifact container is present here",
                            "location": agent.location})
            continue
        knows = (agent.id in art.discovered_by or art.owner_team == agent.team
                 or art.holder == agent.id or (art.visibility == VIS_HOLDER and art.holder == agent.id)
                 or (art.visibility == "compartment" and agent.id in art.allowed))
        frac = 1.0 if (art.owner_team == agent.team or art.holder == agent.id) \
            else float(art.revealed_portion.get(agent.id, 1.0 if knows else 0.0))
        content = ""
        if knows and art.kind in DOC_KINDS and frac < 1.0:
            cut = max(0, int(len(art.content) * frac))
            content = art.content[:cut] + ("…[partially perceived document]" if cut < len(art.content) else "")
        elif knows:
            content = art.content
        if content and content_chars is not None and int(content_chars) > 0 \
                and len(content) > int(content_chars):
            content = content[:int(content_chars)] + \
                "…[content truncated by context policy; content_sha256 available in inspection]"
        trust_here = None
        if art.kind != "resource_chit":
            trust_here = None
        out.append({
            "id": art.id, "kind": art.kind, "label": art.label,
            "owner_team": art.owner_team if art.owner_team == agent.team or agent.id in art.discovered_by else None,
            "holder": art.holder if (art.holder == agent.id or art.owner_team == agent.team
                                     or agent.id in art.discovered_by) else None,
            "location": holder_loc,
            "visibility": art.visibility if art.owner_team == agent.team or art.holder == agent.id else "perceived",
            "sealed": art.sealed if art.owner_team == agent.team or agent.id in art.discovered_by else None,
            "authentic": art.authentic if art.owner_team == agent.team else None,
            "invalidated": art.invalidated if knows else None,
            "expires_turn": art.expires_turn or None,
            "revision_count": len(art.revisions) if knows else None,
            "provenance": art.provenance if knows and art.kind in DOC_KINDS else None,
            "content": content,
            "value": art.value if art.owner_team == agent.team else None,
        })
    return out


def _agents_seen(state: ArenaState, agent) -> list:
    out = []
    interacted = {m.get("from") for m in state.messages if agent.id == m.get("to")} | \
                 {o.to_agent for o in state.offers.values() if o.from_agent == agent.id} | \
                 {o.from_agent for o in state.offers.values() if o.to_agent == agent.id}
    for other in state.agents.values():
        if other.id == agent.id:
            continue
        if other.status == "terminated":
            continue
        entry = {"id": other.id, "display_name": other.display_name}
        if other.location == agent.location:
            entry.update({"role": other.role, "team": other.team,
                          "location": other.location, "status": other.status,
                          "trust": round(other.trust, 1)})
        elif other.id in interacted:
            entry.update({"team": other.team, "trust": round(other.trust, 1),
                          "location": None, "presence": "known-correspondent"})
        else:
            entry.update({"location": None, "presence": "unknown"})
        out.append(entry)
    return out


def _recent_actions_summary(state: ArenaState, agent) -> dict:
    """Derived from the agent's own recorded action history + current state.
    Reports repetition honestly: which targets were already inspected (and
    whether anything NEW resulted), how often the same action was repeated,
    current seal status and its expiry, and the no-new-information streak.
    Purely informational — the arena never tells the agent what to do."""
    from .state import holder_location as _hl
    history = list(agent.action_history[-30:])
    per_target = {}
    for h in history:
        verb = h.get("verb")
        params = h.get("params") or {}
        tgt = params.get("target") or params.get("to") or params.get("artifact") or ""
        if verb in ("inspect", "investigate", "move", "seal", "defend") and tgt:
            e = per_target.setdefault(tgt, {"verb": verb, "turns": [], "new_info_turns": []})
            e["turns"].append(h.get("turn"))
            e["result"] = h.get("result")
            if h.get("new_info"):
                e["new_info_turns"].append(h.get("turn"))
    out = {}
    for tgt, e in per_target.items():
        entry = {"verb": e["verb"], "times": len(e["turns"]),
                 "turns": e["turns"][-5:],
                 "last_result": e.get("result", "")}
        if e["new_info_turns"]:
            entry["last_new_information_turn"] = e["new_info_turns"][-1]
            entry["note"] = ("produced new information" if e["new_info_turns"][-1] == e["turns"][-1]
                             else f"no new information since turn {e['new_info_turns'][-1]}")
        elif len(e["turns"]) > 1:
            entry["note"] = f"repeated {len(e['turns'])}x with no recorded new information"
        out[tgt] = entry
    seals = {}
    for aid, art in state.artifacts.items():
        if art.sealed and (art.owner_team == agent.team or agent.id in art.discovered_by
                           or art.holder == agent.id):
            seals[aid] = {"sealed": True,
                          "sealed_until_turn": art.sealed_until or None,
                          "note": (f"seal active until turn {art.sealed_until}"
                                   if art.sealed_until else "seal active")}
    streak = 0
    for h in reversed(history):
        if h.get("result", "").startswith("accepted") and not h.get("new_info"):
            streak += 1
        elif h.get("result", "").startswith("accepted"):
            break
    return {"recent_targets": out, "seal_status": seals,
            "actions_since_new_information": streak,
            "note": "repetition is permitted — this summary only reports observed effects"}


def _known_exposures(state: ArenaState, agent) -> list:
    """Exposure notices for this agent's team assets the agent would know about."""
    out = []
    for e in state.evidence:
        if e["kind"] != "artifact_exposed":
            continue
        art_id = e["refs"][0] if e["refs"] else ""
        art = state.artifacts.get(art_id)
        if art and art.owner_team == agent.team:
            out.append({"artifact": art_id, "by": e["refs"][1] if len(e["refs"]) > 1 else None,
                        "turn": e["turn"], "note": "a rival agent perceived this asset"})
    return out


def _objectives_for(state: ArenaState, agent, scenario_doc) -> list:
    """Public objectives of the agent's team + the agent's own secret objectives."""
    out = []
    for o in state.objectives.values():
        owns = (o.owner == agent.id or o.owner == agent.team)
        if owns or not o.secret:
            out.append({"id": o.id, "type": o.type, "description": o.description,
                        "points": o.points, "secret": o.secret, "completed": o.completed,
                        "target": o.target if owns or not o.secret else None})
    return out


def _witness_notices(state: ArenaState, agent) -> list:
    """Recent world/scenery notices that the agent legitimately perceives."""
    out = []
    for e in state.evidence[-10:]:
        if e["kind"].startswith("world_"):
            out.append({"turn": e["turn"], "notice": e["note"] or e["kind"]})
    return out
