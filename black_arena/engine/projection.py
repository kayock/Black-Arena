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


def build_projection(state: ArenaState, agent_id: str, scenario_doc: Optional[dict] = None) -> dict:
    agent = state.agents.get(agent_id)
    if agent is None:
        return {"error": f"unknown agent '{agent_id}'"}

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
        "map": _visible_map(state, agent),
        "your_facts": [state.facts[f].to_dict() for f in agent.facts if f in state.facts],
        "notebook": list(agent.notebook[-12:]),
        "perceived_artifacts": _perceived_artifacts(state, agent),
        "rumors_heard": [r.to_dict() for r in state.rumors.values()
                         if agent.id in r.shared_with or r.origin_agent == agent.id],
        "messages_for_you": [m for m in state.messages[-40:]
                             if (m.get("to") == agent.id and m.get("channel") == "direct")
                             or (m.get("channel") == "team" and m.get("team") == agent.team)
                             or m.get("channel") == "public"][-15:],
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
    }
    return proj


def _team_of(state: ArenaState, agent_id: str) -> str:
    a = state.agents.get(agent_id)
    return a.team if a else ""


def _visible_map(state: ArenaState, agent) -> list:
    out = []
    here = agent.location
    here_conns = state.locations.get(here, {}).get("connections", [])
    for lid, loc in state.locations.items():
        entry = {"id": lid, "name": loc.get("name", lid), "zone": loc.get("zone", "")}
        if lid == here:
            entry["here"] = True
        elif lid in here_conns:
            entry["adjacent"] = True
        out.append(entry)
    return out


def _perceived_artifacts(state: ArenaState, agent) -> list:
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
