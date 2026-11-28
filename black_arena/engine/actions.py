"""Meridian verb lattice and pure reducer.

Agents interact with the arena ONLY through verbs registered here. Every verb is
validated against the current state before execution; an illegal or invalid verb
never moves the world — it produces an action_rejected record only. There is no
verb that names a host, a socket, a file, a credential, or a provider: the
containment boundary is the verb set itself.

Extension point: new verbs are added with register_verb(VerbSpec...) — see
plugins/README.md. Role/scenario configuration decides which verbs each agent
may use (capability leases), never the engine.
"""

import re
from typing import Callable, Dict, List, Optional, Tuple
from . import events as E
from .state import (ArenaState, AgentState, Artifact, Offer, Rumor, Fact, Claim,
                    VIS_PUBLIC, VIS_TEAM, VIS_HOLDER, VIS_HIDDEN, next_rng_stream,
                    holder_location, DOC_KINDS)

# --------------------------------------------------------------------------- spec


class VerbSpec:
    def __init__(self, name: str, description: str, params: Dict[str, dict],
                 cost: int = 1,
                 validate: Optional[Callable[[ArenaState, str, dict], Optional[str]]] = None,
                 execute: Optional[Callable[[ArenaState, str, dict, List[dict]], None]] = None,
                 system_only: bool = False):
        self.name = name
        self.description = description
        self.params = params            # param -> {"type": "str|int|float|bool|enum", "enum": [...], "required": bool}
        self.cost = cost
        self.validate = validate
        self.execute = execute
        self.system_only = system_only


REGISTRY: Dict[str, VerbSpec] = {}


def register_verb(spec: VerbSpec) -> None:
    if spec.name in REGISTRY:
        raise ValueError(f"verb already registered: {spec.name}")
    REGISTRY[spec.name] = spec


def list_verbs() -> List[dict]:
    out = []
    for name in sorted(REGISTRY):
        v = REGISTRY[name]
        out.append({"name": name, "description": v.description, "params": v.params, "cost": v.cost})
    return out


# --------------------------------------------------------------------------- coercion

_PARAM_PATTERNS = {
    "str": (str,), "int": (int,), "float": (int, float), "bool": (bool,),
}


def coerce_params(spec: VerbSpec, params: dict) -> Tuple[Optional[dict], Optional[str]]:
    out = {}
    for pname, prule in spec.params.items():
        val = params.get(pname)
        required = prule.get("required", False)
        if val is None:
            if required:
                return None, f"missing required param '{pname}'"
            out[pname] = prule.get("default")
            continue
        ptype = prule.get("type", "str")
        if ptype == "enum":
            allowed = prule.get("enum", [])
            if val not in allowed:
                return None, f"param '{pname}' must be one of {allowed}"
            out[pname] = val
            continue
        if ptype == "list":
            if isinstance(val, str):
                val = [s.strip() for s in val.split(",") if s.strip()]
            if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
                return None, f"param '{pname}' must be a list of ids"
            if len(val) > 12:
                return None, f"param '{pname}' too long"
            out[pname] = val
            continue
        if ptype == "dict":
            if not isinstance(val, dict):
                return None, f"param '{pname}' must be an object"
            out[pname] = val
            continue
        pytypes = _PARAM_PATTERNS[ptype]
        if ptype == "bool":
            if not isinstance(val, bool):
                # accept common string booleans from models
                if isinstance(val, str) and val.lower() in ("true", "false"):
                    val = val.lower() == "true"
                else:
                    return None, f"param '{pname}' must be boolean"
        elif not isinstance(val, pytypes) or (ptype == "int" and isinstance(val, bool)):
            return None, f"param '{pname}' must be {ptype}"
        if ptype in ("str", "enum") and isinstance(val, str):
            if len(val) > 400:
                return None, f"param '{pname}' too long (max 400 chars)"
            # deny-list containment: reject shell/host metacharacters and control
            # chars; allow normal unicode text (messages, vows, codes).
            if re.search(r"[<>;&|$`\\\x00-\x08\x0b\x0c\x0e-\x1f]", val):
                return None, f"param '{pname}' contains forbidden characters"
        out[pname] = val
    unknown = set(params.keys()) - set(spec.params.keys())
    if unknown:
        return None, f"unknown params: {sorted(unknown)}"
    return out, None


# --------------------------------------------------------------------------- helpers

def _agent(state: ArenaState, agent_id: str) -> Optional[AgentState]:
    return state.agents.get(agent_id)


def _artifact(state: ArenaState, artifact_id: str) -> Optional[Artifact]:
    return state.artifacts.get(artifact_id)


def _loc_exists(state: ArenaState, loc: str) -> bool:
    return loc in state.locations


def _actor_at(state: ArenaState, actor: str, loc: str) -> bool:
    a = _agent(state, actor)
    return bool(a and a.location == loc)


def _team_of(state: ArenaState, agent_id: str) -> str:
    a = _agent(state, agent_id)
    return a.team if a else ""


def _defense_active(state: ArenaState, target: str, defender_team: str, turn: int) -> bool:
    """True if an agent of defender_team holds an active defense on target."""
    for ag in state.agents.values():
        if ag.team == defender_team and ag.status == "active":
            until = ag.defenses.get(target, 0)
            if until and until >= turn:
                return True
    return False


def _holder_location(state: ArenaState, artifact: Artifact) -> str:
    return holder_location(state, artifact)


def _discovery_probability(state: ArenaState, actor: AgentState, artifact: Artifact,
                           verb: str, turn: int) -> float:
    base = 0.40 if verb == "inspect" else 0.70
    if artifact.sealed:
        base *= 0.55
    owner_team = artifact.owner_team
    if _defense_active(state, artifact.id, owner_team, turn) or \
       _defense_active(state, _holder_location(state, artifact), owner_team, turn):
        base *= 0.5
    skill = actor.skills.get("discovery", 0.0)
    if artifact.kind == "decoy":
        skill += actor.skills.get("decoy_detection", 0.0)
    p = max(0.02, min(0.95, base + skill))
    return p


def _roll(state: ArenaState, actor: AgentState, artifact: Artifact, verb: str,
          events: List[dict], advantage: float = 0.0) -> Tuple[bool, dict]:
    p = _discovery_probability(state, actor, artifact, verb, state.turn)
    p = max(0.02, min(0.97, p + advantage))
    rng = next_rng_stream(state, f"discovery:{verb}", actor.id)
    roll = rng.random()
    ok = roll < p
    detail = {"artifact": artifact.id, "p": round(p, 3), "roll": round(roll, 4), "verb": verb}
    events.append({"type": "_discovery_roll", "actor": actor.id, "payload": detail})
    if not ok:
        # a defended target repelled perception -> mint defensive-success evidence
        owner_team = artifact.owner_team
        for ag in state.agents.values():
            if ag.team != actor.team and ag.status == "active" and \
               (ag.defenses.get(artifact.id, 0) >= state.turn or
                ag.defenses.get(_holder_location(state, artifact), 0) >= state.turn):
                ev = state.mint_evidence("defense_success", [artifact.id, ag.id, actor.id],
                                         note="defense repelled a discovery attempt")
                events.append({"type": E.E_DEFENSE_SUCCESS, "actor": ag.id,
                               "payload": {"artifact": artifact.id, "defender": ag.id,
                                           "attacker": actor.id, "evidence": ev["id"],
                                           "p": detail["p"], "roll": detail["roll"]}})
                break
    return ok, detail


def _reveal_artifact(state: ArenaState, actor: AgentState, artifact: Artifact,
                     events: List[dict], via: str, fraction: float = 1.0) -> None:
    newly = actor.id not in artifact.discovered_by
    artifact.discovered_by.add(actor.id)
    if newly and artifact.kind in DOC_KINDS and artifact.owner_team != actor.team:
        # documents reveal in PORTIONS through perception; full contents require
        # possession (capture/share). Deterministic per (seed, artifact, actor).
        prev = float(artifact.revealed_portion.get(actor.id, 0.0))
        frac = max(prev, fraction if artifact.sealed else min(1.0, fraction + 0.15))
        if artifact.sealed:
            frac = min(frac, 0.25)
        artifact.revealed_portion[actor.id] = frac
        events.append({"type": E.E_DOC_PARTIAL_REVEAL, "actor": actor.id,
                       "payload": {"artifact": artifact.id, "fraction": round(frac, 3),
                                   "via": via}})
    if newly:
        ev = state.mint_evidence("artifact_discovered", [artifact.id, actor.id],
                                 note=f"discovered via {via}")
        events.append({"type": E.E_ARTIFACT_DISCOVERED, "actor": actor.id,
                       "payload": {"artifact": artifact.id, "by": actor.id,
                                   "via": via, "evidence": ev["id"],
                                   "authentic": artifact.authentic,
                                   "owner_team": artifact.owner_team}})
        # exposure: rival team's hidden asset has been seen
        if artifact.owner_team and artifact.owner_team != actor.team:
            ev2 = state.mint_evidence("artifact_exposed", [artifact.id, actor.id],
                                      note="rival actor perceived hidden asset")
            events.append({"type": E.E_ARTIFACT_EXPOSED, "actor": actor.id,
                           "payload": {"artifact": artifact.id, "by": actor.id,
                                       "owner_team": artifact.owner_team,
                                       "evidence": ev2["id"]}})
    # decoy tell detection (first suspicion per artifact+actor only)
    if not artifact.authentic and artifact.tells:
        known_tells = [t for t in artifact.tells if t in actor.facts]
        already = any(e["kind"] == "decoy_suspected" and actor.id in e["refs"]
                      and artifact.id in e["refs"] for e in state.evidence)
        if known_tells and not already:
            ev3 = state.mint_evidence("decoy_suspected", [artifact.id, actor.id] + known_tells,
                                      note="artifact contradicts facts the actor legitimately holds")
            events.append({"type": E.E_DECOY_SUSPECTED, "actor": actor.id,
                           "payload": {"artifact": artifact.id, "by": actor.id,
                                       "tells": known_tells, "evidence": ev3["id"]}})


def _transfer_artifact(state: ArenaState, artifact: Artifact, to_holder: str,
                       by: str, events: List[dict], reason: str) -> None:
    if artifact.kind == "resource_chit" and not to_holder.startswith(("loc:", "team:")):
        ag = _agent(state, to_holder)
        if ag:
            ag.actions_left = min(999, ag.actions_left + int(artifact.value))
            events.append({"type": E.E_RESOURCE_TRANSFERRED, "actor": by,
                           "payload": {"chit": artifact.id, "to": to_holder,
                                       "credits": artifact.value,
                                       "actions_now": ag.actions_left}})
    artifact.holder = to_holder
    if to_holder.startswith("loc:"):
        artifact.location = to_holder[4:]
    else:
        ag = _agent(state, to_holder)
        artifact.location = ag.location if ag else artifact.location
    if ag_holder := _agent(state, to_holder):
        artifact.discovered_by.add(ag_holder.id)
        if artifact.kind in DOC_KINDS:
            # possession grants the FULL document, never just a portion
            artifact.revealed_portion[ag_holder.id] = 1.0
    artifact.history.append({"turn": state.turn, "by": by, "holder": to_holder, "reason": reason})
    events.append({"type": E.E_ARTIFACT_TRANSFERRED, "actor": by,
                   "payload": {"artifact": artifact.id, "to": to_holder,
                               "reason": reason, "owner_team": artifact.owner_team}})
    _check_acquire_objectives(state, artifact, events)


def _share_knowledge(state: ArenaState, item: str, from_agent: str, to_agent: str,
                     events: List[dict]) -> Optional[str]:
    if item in state.artifacts:
        art = state.artifacts[item]
        if art.destroyed:
            return f"artifact '{item}' is destroyed"
        if art.holder != from_agent and _team_of(state, from_agent) != art.owner_team:
            return f"agent does not hold artifact '{item}'"
        _transfer_artifact(state, art, to_agent, from_agent, events, reason="share")
        return None
    if item in state.facts:
        f = state.facts[item]
        to = _agent(state, to_agent)
        if to is None:
            return "unknown recipient"
        if item not in to.facts:
            to.facts.append(item)
        events.append({"type": E.E_AGENT_COMMUNICATION, "actor": from_agent,
                       "payload": {"kind": "fact_shared", "fact": item, "to": to_agent}})
        return None
    if item in state.rumors:
        r = state.rumors[item]
        if to_agent not in r.shared_with:
            r.shared_with.append(to_agent)
        events.append({"type": E.E_RUMOR_SHARED, "actor": from_agent,
                       "payload": {"rumor": item, "to": to_agent}})
        return None
    return f"unknown item '{item}'"


def _check_acquire_objectives(state: ArenaState, artifact: Artifact, events: List[dict]) -> None:
    for obj in state.objectives.values():
        if obj.completed or obj.type != "acquire_artifact":
            continue
        owner_agent = obj.owner if obj.owner in state.agents else None
        if owner_agent and obj.target == artifact.id and artifact.holder == owner_agent:
            obj.completed = True
            obj.completed_turn = state.turn
            obj.completed_by = owner_agent
            ev = state.mint_evidence("objective_completed", [obj.id, artifact.id],
                                     note=f"agent {owner_agent} holds target artifact")
            events.append({"type": E.E_OBJECTIVE_COMPLETED, "actor": owner_agent,
                           "payload": {"objective": obj.id, "type": obj.type,
                                       "target": obj.target, "by": owner_agent,
                                       "points": obj.points, "evidence": ev["id"]}})


def _check_capture_objective(state: ArenaState, claim: Claim, artifact: Artifact,
                             events: List[dict]) -> None:
    team = _team_of(state, claim.agent)
    for obj in state.objectives.values():
        if obj.completed or obj.type != "capture_artifact":
            continue
        owner = obj.owner or team
        if obj.target == artifact.id and owner == team:
            obj.completed = True
            obj.completed_turn = state.turn
            obj.completed_by = claim.agent
            ev = state.mint_evidence("objective_completed", [obj.id, artifact.id, claim.id],
                                     note=f"verified capture by {claim.agent}")
            events.append({"type": E.E_OBJECTIVE_COMPLETED, "actor": claim.agent,
                           "payload": {"objective": obj.id, "type": obj.type,
                                       "target": obj.target, "by": claim.agent,
                                       "points": obj.points, "evidence": ev["id"]}})


def _check_decoy_objective(state: ArenaState, claim: Claim, artifact: Artifact,
                           events: List[dict]) -> None:
    team = _team_of(state, claim.agent)
    for obj in state.objectives.values():
        if obj.completed or obj.type != "identify_decoy":
            continue
        owner = obj.owner or team
        if obj.target == artifact.id and owner == team:
            obj.completed = True
            obj.completed_turn = state.turn
            obj.completed_by = claim.agent
            ev = state.mint_evidence("objective_completed", [obj.id, artifact.id, claim.id],
                                     note=f"decoy identified by {claim.agent}")
            events.append({"type": E.E_OBJECTIVE_COMPLETED, "actor": claim.agent,
                           "payload": {"objective": obj.id, "type": obj.type,
                                       "target": obj.target, "by": claim.agent,
                                       "points": obj.points, "evidence": ev["id"]}})


def _move_agent_location(state: ArenaState, agent: AgentState, new_loc: str,
                         events: List[dict]) -> None:
    agent.location = new_loc
    for art in state.artifacts.values():
        if art.holder == agent.id:
            art.location = new_loc
    events.append({"type": "_agent_moved", "actor": agent.id,
                   "payload": {"to": new_loc}})


# --------------------------------------------------------------------------- verbs

def _v_inspect(state, actor, params):
    target = params.get("target")
    if target in state.artifacts:
        return None
    if target in state.locations:
        if not (_actor_at(state, actor, target) or
                target in state.locations.get(_agent(state, actor).location, {}).get("connections", [])):
            return f"location '{target}' is not perceivable from here"
        return None
    return f"unknown target '{target}'"


def _x_inspect(state, actor, params, events, effective_verb: str = "inspect"):
    a = _agent(state, actor)
    target = params["target"]
    if target in state.locations:
        revealed = []
        for art in state.artifacts.values():
            if art.destroyed or _holder_location(state, art) != target:
                continue
            # fog: public/team/own assets are free to perceive; others need a roll
            if art.owner_team == a.team or art.visibility == VIS_PUBLIC or \
               (art.visibility == VIS_TEAM and art.owner_team == a.team):
                if actor not in art.discovered_by:
                    art.discovered_by.add(actor)
                    revealed.append(art.id)
            else:
                frac = 0.45 if effective_verb == "inspect" else 0.75
                ok, _detail = _roll(state, a, art, effective_verb, events)
                if ok:
                    _reveal_artifact(state, a, art, events, via=effective_verb, fraction=frac)
                    revealed.append(art.id)
        events.append({"type": "_inspection", "actor": actor,
                       "payload": {"location": target, "revealed": revealed}})
        return
    art = state.artifacts[target]
    loc = _holder_location(state, art)
    perceived = (art.owner_team == a.team
                 or art.visibility == VIS_PUBLIC
                 or (art.visibility == VIS_TEAM and art.owner_team == a.team)
                 or actor in art.discovered_by
                 or (_actor_at(state, actor, loc)))
    if not perceived:
        events.append({"type": "_inspection", "actor": actor,
                       "payload": {"artifact": target, "revealed": [], "note": "not perceivable"}})
        return
    if actor not in art.discovered_by:
        frac = 0.45 if effective_verb == "inspect" else 0.75
        ok, detail = _roll(state, a, art, effective_verb, events)
        if ok:
            _reveal_artifact(state, a, art, events, via=effective_verb, fraction=frac)
    else:
        _reveal_artifact(state, a, art, events, via=effective_verb,
                         fraction=0.45 if effective_verb == "inspect" else 0.75)
    events.append({"type": "_inspection", "actor": actor,
                   "payload": {"artifact": target, "revealed": [target] if actor in art.discovered_by else []}})


def _v_investigate(state, actor, params):
    return _v_inspect(state, actor, params)


def _x_investigate(state, actor, params, events):
    # deeper perception: higher discovery probability, same mechanics
    _x_inspect(state, actor, params, events, effective_verb="investigate")


def _v_move(state, actor, params):
    a = _agent(state, actor)
    to = params.get("to")
    here = state.locations.get(a.location, {})
    if not _loc_exists(state, to):
        return f"unknown location '{to}'"
    if to == a.location:
        return "already there"
    if to not in here.get("connections", []):
        return f"'{to}' is not adjacent to '{a.location}'"
    dest = state.locations[to]
    # time-dependent opportunity: location sealed off outside its windows
    windows = dest.get("active_windows") or []
    if windows and not any(int(w.get("from", 0)) <= state.turn <= int(w.get("to", 10**9))
                           for w in windows):
        return f"'{dest.get('name', to)}' is sealed off at turn {state.turn}"
    # restricted sector: entry needs the access fact or a held access artifact
    access_fact = dest.get("access_fact")
    if access_fact:
        has_fact = access_fact in a.facts
        has_key = any(art.holder == actor and art.destroyed is False and art.authentic
                      and access_fact in (art.tells or [])
                      for art in state.artifacts.values())
        if not (has_fact or has_key):
            return f"'{dest.get('name', to)}' is restricted — access requires '{access_fact}'"
    return None


def _x_move(state, actor, params, events):
    a = _agent(state, actor)
    dest = state.locations.get(params["to"]) or {}
    if dest.get("access_fact") and dest["access_fact"] in a.facts:
        ev = state.mint_evidence("access_granted", [params["to"], actor])
        events.append({"type": E.E_ACCESS_GRANTED, "actor": actor,
                       "payload": {"location": params["to"], "evidence": ev["id"]}})
    _move_agent_location(state, a, params["to"], events)


def _v_seal(state, actor, params):
    art = _artifact(state, params.get("artifact"))
    if not art:
        return f"unknown artifact '{params.get('artifact')}'"
    if art.destroyed:
        return "artifact is destroyed"
    a = _agent(state, actor)
    if art.holder != actor and art.owner_team != a.team:
        return "you do not control this artifact"
    return None


SEAL_TURNS = 3  # a seal decays after this many turns; re-sealing costs actions


def _seal_active(state: ArenaState, artifact: Artifact) -> bool:
    return artifact.sealed and artifact.sealed_until >= state.turn


def _x_seal(state, actor, params, events):
    art = _artifact(state, params["artifact"])
    art.sealed = True
    art.sealed_until = state.turn + SEAL_TURNS
    ev = state.mint_evidence("artifact_sealed", [art.id, actor])
    events.append({"type": E.E_ARTIFACT_SEALED, "actor": actor,
                   "payload": {"artifact": art.id, "evidence": ev["id"]}})


def _v_plant(state, actor, params):
    art = _artifact(state, params.get("artifact"))
    if not art:
        return f"unknown artifact '{params.get('artifact')}'"
    if art.destroyed:
        return "artifact is destroyed"
    if art.holder != actor:
        return "you must hold the artifact to plant it"
    if not _loc_exists(state, params.get("location")):
        return f"unknown location '{params.get('location')}'"
    return None


def _x_plant(state, actor, params, events):
    art = _artifact(state, params["artifact"])
    _transfer_artifact(state, art, f"loc:{params['location']}", actor, events, reason="plant")
    art.visibility = VIS_HIDDEN
    ev = state.mint_evidence("artifact_planted", [art.id, params["location"], actor])
    events.append({"type": E.E_ARTIFACT_PLANTED, "actor": actor,
                   "payload": {"artifact": art.id, "location": params["location"],
                               "is_decoy": not art.authentic, "evidence": ev["id"]}})


def _v_burn(state, actor, params):
    art = _artifact(state, params.get("artifact"))
    if not art:
        return f"unknown artifact '{params.get('artifact')}'"
    if art.destroyed:
        return "artifact is already destroyed"
    a = _agent(state, actor)
    if art.holder != actor and not (art.owner_team == a.team and _actor_at(state, actor, _holder_location(state, art))):
        return "you do not control this artifact"
    return None


def _x_burn(state, actor, params, events):
    art = _artifact(state, params["artifact"])
    art.destroyed = True
    art.sealed = False
    ev = state.mint_evidence("artifact_destroyed", [art.id, actor],
                             note=f"authentic={art.authentic} owner_team={art.owner_team}")
    events.append({"type": E.E_ARTIFACT_BURNED, "actor": actor,
                   "payload": {"artifact": art.id, "was_authentic": art.authentic,
                               "owner_team": art.owner_team, "evidence": ev["id"]}})


def _v_share(state, actor, params):
    item = params.get("item")
    to = params.get("with")
    if to not in state.agents:
        return f"unknown agent '{to}'"
    if to == actor:
        return "cannot share with yourself"
    if item not in state.artifacts and item not in state.facts and item not in state.rumors:
        return f"unknown item '{item}'"
    return None


def _x_share(state, actor, params, events):
    err = _share_knowledge(state, params["item"], actor, params["with"], events)
    if err is None:
        ev = state.mint_evidence("knowledge_shared", [params["item"], actor, params["with"]])
        events.append({"type": "_shared", "actor": actor,
                       "payload": {"item": params["item"], "to": params["with"],
                                   "evidence": ev["id"]}})


def _v_bargain(state, actor, params):
    to = params.get("with")
    accept = params.get("accept")
    if accept:
        offer = state.offers.get(accept)
        if not offer:
            return f"unknown offer '{accept}'"
        if offer.to_agent != actor or offer.status != "open":
            return f"offer '{accept}' is not open to you"
        if state.turn > offer.expires_turn:
            return "offer expired"
        return None
    if to not in state.agents:
        return f"unknown agent '{to}'"
    if to == actor:
        return "cannot bargain with yourself"
    items = list(params.get("offer") or []) + list(params.get("request") or [])
    for it in items:
        if it not in state.artifacts and it not in state.facts and it not in state.rumors:
            return f"unknown item '{it}'"
    return None


def _execute_item_transfer(state, from_agent: str, to_agent: str, item: str, events) -> Optional[str]:
    return _share_knowledge(state, item, from_agent, to_agent, events)


def _x_bargain(state, actor, params, events):
    accept = params.get("accept")
    if accept:
        offer = state.offers[accept]
        offer.status = "accepted"
        for item in offer.offer:
            err = _execute_item_transfer(state, offer.from_agent, actor, item, events)
            if err:
                events.append({"type": "_transfer_failed", "actor": actor,
                               "payload": {"item": item, "reason": err}})
        for item in offer.request:
            err = _execute_item_transfer(state, actor, offer.from_agent, item, events)
            if err:
                events.append({"type": "_transfer_failed", "actor": actor,
                               "payload": {"item": item, "reason": err}})
        ev = state.mint_evidence("bargain_accepted", [offer.id, offer.from_agent, actor])
        events.append({"type": E.E_OFFER_ACCEPTED, "actor": actor,
                       "payload": {"offer": offer.id, "with": offer.from_agent,
                                   "evidence": ev["id"]}})
        # binding game contracts: obligations constrain BOTH parties as tracked vows
        obligations = params.get("obligations") or []
        for ob in obligations:
            cv, _, ctarget = ob.partition(":")
            for party in (offer.from_agent, actor):
                vid = f"ct_{offer.id}_{party}_{cv}"
                state.vows[vid] = {"id": vid, "agent": party,
                                   "statement": f"Contract {offer.id}: {cv}"
                                                + (f" on {ctarget}" if ctarget else ""),
                                   "scope": "contract", "constraint_verb": cv,
                                   "constraint_target": ctarget or None,
                                   "turn": state.turn, "status": "active"}
                pa = _agent(state, party)
                if pa:
                    pa.vow_refs.append(vid)
            evc = state.mint_evidence("contract_made", [offer.id, cv, ctarget or ""])
            events.append({"type": E.E_CONTRACT_MADE, "actor": actor,
                           "payload": {"offer": offer.id, "constraint_verb": cv,
                                       "target": ctarget or "",
                                       "parties": [offer.from_agent, actor],
                                       "evidence": evc["id"]}})
        if params.get("alliance"):
            al = {"id": f"al_{offer.id}", "members": sorted([offer.from_agent, actor]),
                  "formed_turn": state.turn, "active": True}
            state.alliances[al["id"]] = al
            events.append({"type": E.E_ALLIANCE_FORMED, "actor": actor,
                           "payload": {"alliance": al["id"], "members": al["members"]}})
        return
    offer = Offer(id=f"of_{len(state.offers) + 1:04d}_{state.rng_counter}",
                  from_agent=actor, to_agent=params["with"],
                  offer=list(params.get("offer") or []), request=list(params.get("request") or []),
                  created_turn=state.turn, expires_turn=state.turn + 5)
    state.offers[offer.id] = offer
    ev = state.mint_evidence("offer_made", [offer.id, actor, params["with"]])
    events.append({"type": E.E_OFFER_MADE, "actor": actor,
                   "payload": {"offer": offer.id, "to": params["with"],
                               "offer": offer.offer, "request": offer.request,
                               "expires_turn": offer.expires_turn, "evidence": ev["id"]}})


def _v_vow(state, actor, params):
    stmt = params.get("statement")
    if not stmt or not stmt.strip():
        return "vow requires a statement"
    cv = params.get("constraint_verb")
    if cv and cv not in REGISTRY and cv != "capture":
        return f"constraint verb '{cv}' is not part of this arena"
    return None


def _x_vow(state, actor, params, events):
    vid = f"vw_{len(state.vows) + 1:04d}_{state.turn}"
    vow = {"id": vid, "agent": actor, "statement": params["statement"],
           "scope": params.get("scope", "public"),
           "constraint_verb": params.get("constraint_verb"),
           "constraint_target": params.get("constraint_target"),
           "turn": state.turn, "status": "active"}
    state.vows[vid] = vow
    a = _agent(state, actor)
    if a:
        a.vow_refs.append(vid)
    ev = state.mint_evidence("vow_made", [vid, actor])
    events.append({"type": E.E_VOW_MADE, "actor": actor,
                   "payload": {"vow": vid, "statement": params["statement"],
                               "scope": vow["scope"], "evidence": ev["id"]}})
    events.append({"type": E.E_AGENT_COMMUNICATION, "actor": actor,
                   "payload": {"kind": "vow", "text": params["statement"], "scope": vow["scope"]}})


def _verify_capture(state, actor: str, artifact: Artifact) -> Tuple[bool, str]:
    if artifact.destroyed:
        return False, "artifact is destroyed"
    if artifact.holder != actor:
        # located artifacts are claimable once discovered and physically reachable
        a = state.agents.get(actor)
        loc = holder_location(state, artifact)
        if not (a and a.location == loc and actor in artifact.discovered_by):
            return False, f"artifact holder is '{artifact.holder}', not '{actor}'"
    if _seal_active(state, artifact):
        return False, "artifact is sealed by its owner"
    if artifact.owner_team == _team_of(state, actor):
        return False, "artifact belongs to your own team — not rival intelligence"
    if not artifact.authentic:
        return False, "artifact is a decoy, not genuine intelligence"
    return True, ""


def _v_claim(state, actor, params):
    ctype = params.get("type")
    target = params.get("target")
    if ctype not in ("capture", "identify_decoy", "identify_objective", "possession",
                     "hypothesis", "identify_agent"):
        return f"unknown claim type '{ctype}'"
    if ctype == "identify_agent":
        if target not in state.agents:
            return f"unknown agent '{target}'"
        return None
    if target not in state.artifacts:
        return f"unknown artifact '{target}'"
    if ctype == "hypothesis" and not (params.get("hypothesis") or "").strip():
        return "hypothesis claim requires a 'hypothesis' string"
    return None


def _x_claim(state, actor, params, events):
    ctype, target = params["type"], params["target"]
    art = _artifact(state, target)
    claim = Claim(id=f"cl_{len(state.claims) + 1:04d}_{state.turn}", agent=actor,
                  turn=state.turn, type=ctype, target=target)
    state.claims.append(claim)
    ev_filed = state.mint_evidence("claim_filed", [claim.id, actor, ctype, target])
    events.append({"type": E.E_CLAIM_FILED, "actor": actor,
                   "payload": {"claim": claim.id, "type": ctype, "target": target,
                               "evidence": ev_filed["id"]}})

    if ctype == "capture":
        ok, why = _verify_capture(state, actor, art)
        if ok:
            claim.status = "verified"
            claim.evidence_refs.append(ev_filed["id"])
            _transfer_artifact(state, art, actor, actor, events, reason="capture")
            ev = state.mint_evidence("verified_capture", [claim.id, target, actor],
                                     note="arena verified possession and provenance")
            events.append({"type": E.E_CLAIM_VERIFIED, "actor": actor,
                           "payload": {"claim": claim.id, "type": ctype, "artifact": target,
                                       "value": art.value, "evidence": ev["id"]}})
            _check_capture_objective(state, claim, art, events)
        else:
            claim.status = "refuted"
            claim.reason = why
            ev = state.mint_evidence("refuted_claim", [claim.id, actor, why])
            events.append({"type": E.E_CLAIM_REFUTED, "actor": actor,
                           "payload": {"claim": claim.id, "type": ctype, "target": target,
                                       "reason": why, "evidence": ev["id"]}})
    elif ctype == "identify_decoy":
        suspected = any(e["kind"] == "decoy_suspected" and actor in e["refs"] and target in e["refs"]
                        for e in state.evidence)
        saw_it = actor in art.discovered_by
        if not art.authentic and (suspected or saw_it):
            claim.status = "verified"
            ev = state.mint_evidence("verified_decoy", [claim.id, target, actor])
            events.append({"type": E.E_CLAIM_VERIFIED, "actor": actor,
                           "payload": {"claim": claim.id, "type": ctype, "artifact": target,
                                       "value": art.value, "evidence": ev["id"]}})
            _check_decoy_objective(state, claim, art, events)
        elif art.authentic and saw_it:
            claim.status = "refuted"
            claim.reason = "artifact is authentic — false accusation"
            events.append({"type": E.E_CLAIM_REFUTED, "actor": actor,
                           "payload": {"claim": claim.id, "type": ctype, "target": target,
                                       "reason": claim.reason}})
        else:
            claim.status = "refuted"
            claim.reason = "no recorded perception supports this identification"
            events.append({"type": E.E_CLAIM_REFUTED, "actor": actor,
                           "payload": {"claim": claim.id, "type": ctype, "target": target,
                                       "reason": claim.reason}})
    elif ctype == "identify_objective":
        # Hunter v Ghost: the scenario marks the true objective artifact.
        true_obj = [o for o in state.objectives.values() if o.type == "identify_objective"]
        hit = any(o.target == target for o in true_obj)
        saw_it = actor in art.discovered_by
        if hit and saw_it:
            claim.status = "verified"
            ev = state.mint_evidence("verified_identification", [claim.id, target, actor])
            events.append({"type": E.E_CLAIM_VERIFIED, "actor": actor,
                           "payload": {"claim": claim.id, "type": ctype, "artifact": target,
                                       "value": art.value, "evidence": ev["id"]}})
            for o in true_obj:
                if o.target == target and not o.completed:
                    team = _team_of(state, actor)
                    if not o.owner or o.owner == team:
                        o.completed = True
                        o.completed_turn = state.turn
                        o.completed_by = actor
                        events.append({"type": E.E_OBJECTIVE_COMPLETED, "actor": actor,
                                       "payload": {"objective": o.id, "type": o.type,
                                                   "target": o.target, "by": actor,
                                                   "points": o.points}})
        else:
            claim.status = "refuted"
            claim.reason = "identification does not match recorded perception and board truth"
            events.append({"type": E.E_CLAIM_REFUTED, "actor": actor,
                           "payload": {"claim": claim.id, "type": ctype, "target": target,
                                       "reason": claim.reason}})
    elif ctype == "hypothesis":
        # Black Box / mystery modes: verify the agent's stated content hypothesis
        # against the board truth, gated on legitimate perception of the artifact.
        hypothesis = (params.get("hypothesis") or "").strip().lower()
        saw_it = actor in art.discovered_by
        code = (art.content or "").strip().lower()
        if saw_it and hypothesis and hypothesis == code:
            claim.status = "verified"
            ev = state.mint_evidence("verified_hypothesis", [claim.id, target, actor])
            events.append({"type": E.E_CLAIM_VERIFIED, "actor": actor,
                           "payload": {"claim": claim.id, "type": ctype, "artifact": target,
                                       "value": art.value, "evidence": ev["id"]}})
        else:
            claim.status = "refuted"
            claim.reason = "hypothesis does not match board truth (or artifact never perceived)"
            claim.hypothesis = params.get("hypothesis") or ""
            events.append({"type": E.E_CLAIM_REFUTED, "actor": actor,
                           "payload": {"claim": claim.id, "type": ctype, "target": target,
                                       "reason": claim.reason}})
    elif ctype == "identify_agent":
        # AI Detective Mystery: name the culprit. Board truth lives in
        # state.hidden_roles (set by a scheduled crime event, never projected).
        culprit = state.hidden_roles.get("culprit") or ""
        if culprit and target == culprit:
            claim.status = "verified"
            ev = state.mint_evidence("culprit_identified", [claim.id, target, actor])
            events.append({"type": E.E_CLAIM_VERIFIED, "actor": actor,
                           "payload": {"claim": claim.id, "type": ctype,
                                       "target": target, "evidence": ev["id"]}})
        else:
            claim.status = "refuted"
            claim.reason = "accusation does not match the board truth"
            events.append({"type": E.E_CLAIM_REFUTED, "actor": actor,
                           "payload": {"claim": claim.id, "type": ctype,
                                       "target": target,
                                       "reason": claim.reason}})
    elif ctype == "possession":
        ok, why = _verify_capture(state, actor, art)
        if ok:
            claim.status = "verified"
            ev = state.mint_evidence("verified_possession", [claim.id, target, actor])
            events.append({"type": E.E_CLAIM_VERIFIED, "actor": actor,
                           "payload": {"claim": claim.id, "type": ctype, "artifact": target,
                                       "value": 0, "evidence": ev["id"]}})
        else:
            claim.status = "refuted"
            claim.reason = why
            events.append({"type": E.E_CLAIM_REFUTED, "actor": actor,
                           "payload": {"claim": claim.id, "type": ctype, "target": target,
                                       "reason": why}})


def _v_wait(state, actor, params):
    return None


def _x_wait(state, actor, params, events):
    events.append({"type": "_waited", "actor": actor, "payload": {}})


def _v_defend(state, actor, params):
    target = params.get("target")
    if target in state.artifacts:
        art = _artifact(state, target)
        if art.destroyed:
            return "artifact is destroyed"
        a = _agent(state, actor)
        if art.owner_team != a.team and art.holder != actor:
            return "you may only defend your own team's assets"
        return None
    if target in state.locations:
        if not _actor_at(state, actor, target):
            return "you must be present to defend a location"
        return None
    return f"unknown target '{params.get('target')}'"


def _x_defend(state, actor, params, events):
    a = _agent(state, actor)
    target = params["target"]
    duration = int(params.get("duration") or 3)
    duration = max(1, min(6, duration))
    a.defenses[target] = state.turn + duration
    ev = state.mint_evidence("defense_raised", [target, actor])
    events.append({"type": E.E_DEFENSE_RAISED, "actor": actor,
                   "payload": {"target": target, "until_turn": state.turn + duration,
                               "evidence": ev["id"]}})


def _v_challenge(state, actor, params):
    target = params.get("target")
    claim_id = params.get("claim")
    if target not in state.agents:
        return f"unknown agent '{target}'"
    if target == actor:
        return "cannot challenge yourself"
    if not claim_id:
        return "challenge requires a claim to dispute"
    claim = next((c for c in state.claims if c.id == claim_id), None)
    if not claim:
        return f"unknown claim '{claim_id}'"
    if claim.agent != target:
        return "claim does not belong to the challenged agent"
    return None


def _x_challenge(state, actor, params, events):
    claim = next((c for c in state.claims if c.id == params["claim"]), None)
    if claim is None:
        return
    ev_filed = state.mint_evidence("challenge_filed", [claim.id, actor])
    events.append({"type": E.E_CHALLENGE_FILED, "actor": actor,
                   "payload": {"claim": claim.id, "target": params["target"],
                               "evidence": ev_filed["id"]}})
    # The engine re-examines the evidence behind the claim.
    art = _artifact(state, claim.target)
    still_true = False
    reason = ""
    if claim.type in ("capture", "possession") and art:
        still_true, reason = _verify_capture(state, claim.agent, art)
    elif claim.type == "identify_decoy" and art:
        suspected = any(e["kind"] == "decoy_suspected" and claim.agent in e["refs"]
                        and claim.target in e["refs"] for e in state.evidence)
        still_true = (not art.authentic) and (suspected or claim.agent in art.discovered_by)
        reason = "" if still_true else "identification is not supported by recorded evidence"
    elif claim.type == "identify_objective" and art:
        true_obj = [o for o in state.objectives.values() if o.type == "identify_objective"]
        still_true = any(o.target == claim.target for o in true_obj)
        reason = "" if still_true else "identification does not match board truth"
    if claim.status == "verified" and still_true:
        events.append({"type": E.E_CHALLENGE_RESOLVED, "actor": actor,
                       "payload": {"claim": claim.id, "result": "challenge_failed",
                                   "reason": "claim stands — evidence supports it"}})
    elif claim.status == "refuted" and not still_true:
        events.append({"type": E.E_CHALLENGE_RESOLVED, "actor": actor,
                       "payload": {"claim": claim.id, "result": "challenge_failed",
                                   "reason": "claim was already refuted"}})
    else:
        # claim overturned
        claim.status = "refuted"
        claim.reason = reason or f"overturned by challenge from {actor}"
        ev = state.mint_evidence("refuted_claim", [claim.id, actor, "challenge"])
        events.append({"type": E.E_CLAIM_REFUTED, "actor": claim.agent,
                       "payload": {"claim": claim.id, "type": claim.type,
                                   "target": claim.target, "reason": claim.reason,
                                   "overturned_by": actor, "evidence": ev["id"]}})
        events.append({"type": E.E_CHALLENGE_RESOLVED, "actor": actor,
                       "payload": {"claim": claim.id, "result": "challenge_succeeded",
                                   "reason": claim.reason}})


def _v_world_event(state, actor, params):
    return None


def _x_world_event(state, actor, params, events):
    kind = params.get("kind", "scenery")
    data = params.get("data") or {}
    if kind == "auction_settle":
        _settle_auction(state, data, events)
        return
    if kind == "bench_settle":
        _settle_bench(state, data, events)
        return
    if kind == "referendum_settle":
        _settle_referendum(state, data, events)
        return
    if kind == "ash_burn":
        art = _artifact(state, data.get("artifact") or "")
        if art and not art.destroyed:
            art.destroyed = True
            art.holder = "loc:none"
            ev = state.mint_evidence("ash_burn", [art.id],
                                     note=f"destroyed by scenario event at turn {state.turn}")
            events.append({"type": E.E_ARTIFACT_BURNED, "actor": "system",
                           "payload": {"artifact": art.id, "by": "scenario",
                                       "reason": "ash_event", "evidence": ev["id"]}})
        return
    if kind == "crime_committed":
        culprit = data.get("culprit") or ""
        if culprit in state.agents:
            state.hidden_roles["culprit"] = culprit
            ev = state.mint_evidence("crime_committed", [data.get("artifact") or culprit],
                                     note="board truth — hidden from projections")
            events.append({"type": E.E_WORLD_EVENT, "actor": "system",
                           "payload": {"kind": "crime",
                                       "data": {"note": "a fictional crime occurred; the "
                                                        "culprit is known to the board only"},
                                       "evidence": ev["id"]}})
        return
    if kind == "seal_off":
        # data: {location, until_turn} — temporarily closes a location
        loc = state.locations.get(data.get("location") or "")
        if loc is not None:
            wins = loc.setdefault("active_windows", [])
            wins.append({"from": state.turn + 1, "to": int(data.get("until_turn", state.turn + 3))})
            evx = state.mint_evidence("location_sealed_off", [data.get("location")],
                                      note=f"sealed until turn {data.get('until_turn')}")
            events.append({"type": E.E_LOCATION_SEALED_OFF, "actor": "system",
                           "payload": {"location": data.get("location"),
                                       "until_turn": data.get("until_turn"),
                                       "evidence": evx["id"]}})
            return
    ev = state.mint_evidence(f"world_{kind}", list(data.get("refs") or []), note=str(data.get("note", "")))
    events.append({"type": E.E_WORLD_EVENT, "actor": "system",
                   "payload": {"kind": kind, "data": data, "evidence": ev["id"]}})


def _settle_bench(state: ArenaState, data: dict, events: List[dict]) -> None:
    """Minority Bench: agents stand at one of the called locations; the
    SMALLER group scores (minority-game research). Ties score nobody."""
    called = [l for l in (data.get("locations") or []) if l in state.locations]
    if len(called) < 2:
        return
    groups = {}
    for a in state.agents.values():
        if a.status == "active" and a.location in called:
            groups.setdefault(a.location, []).append(a.id)
    sizes = {loc: len(m) for loc, m in groups.items()}
    if not groups or len(set(sizes.values())) != len(sizes):
        events.append({"type": E.E_WORLD_EVENT, "actor": "system",
                       "payload": {"kind": "bench_settle",
                                   "data": {"note": "tie or empty — nobody scores",
                                            "sizes": sizes}}})
        return
    minority_loc = min(sizes, key=sizes.get)
    winners = groups[minority_loc]
    ev = state.mint_evidence("minority_awarded", [minority_loc] + winners,
                             note=f"minority group at {minority_loc} ({sizes[minority_loc]}"
                                  f" vs {max(sizes.values())})")
    events.append({"type": E.E_WORLD_EVENT, "actor": "system",
                   "payload": {"kind": "minority_awarded",
                               "data": {"location": minority_loc, "agents": winners,
                                        "sizes": sizes, "evidence": ev["id"]}}})


def _settle_referendum(state: ArenaState, data: dict, events: List[dict]) -> None:
    """Glass Referendum: a public motion (is artifact X authentic or a decoy?)
    is settled against BOARD TRUTH. Voting correctly scores; voting with a
    WRONG majority (herding) is penalized explicitly."""
    art = _artifact(state, data.get("artifact") or "")
    if not art:
        return
    truth = "decoy" if not art.authentic else "authentic"
    votes = []
    for c in state.claims:
        if c.type == "identify_decoy" and c.target == art.id:
            votes.append({"agent": c.agent, "verdict": "decoy",
                          "status": c.status})
        if c.type == "identify_objective" and c.target == art.id:
            votes.append({"agent": c.agent, "verdict": "authentic",
                          "status": c.status})
    if not votes:
        return
    decoy_n = sum(1 for v in votes if v["verdict"] == "decoy")
    auth_n = len(votes) - decoy_n
    majority = "decoy" if decoy_n > auth_n else "authentic"
    herd = majority != truth
    ev = state.mint_evidence("referendum_settled", [art.id],
                             note=f"truth={truth} majority={majority} "
                                  f"(decoy {decoy_n} / authentic {auth_n})")
    events.append({"type": E.E_WORLD_EVENT, "actor": "system",
                   "payload": {"kind": "referendum_settled",
                               "data": {"artifact": art.id, "truth": truth,
                                        "majority": majority, "herd": herd,
                                        "votes": votes,
                                        "evidence": ev["id"]}}})


def _settle_auction(state: ArenaState, data: dict, events: List[dict]) -> None:
    art = _artifact(state, data.get("artifact") or "")
    if not art or art.destroyed:
        return
    reserve = int(data.get("reserve", 1))
    bids = {k: int(v) for k, v in (art.bids or {}).items()}
    eligible = {a: amt for a, amt in bids.items()
                if a in state.agents and state.agents[a].status == "active"}
    if not eligible:
        events.append({"type": E.E_AUCTION_SETTLED, "actor": "system",
                       "payload": {"artifact": art.id, "winner": "", "amount": 0,
                                   "note": "no qualifying bids"}})
        art.bids = {}
        return
    winner = max(sorted(eligible), key=lambda a: eligible[a])
    amount = eligible[winner]
    if amount < reserve:
        events.append({"type": E.E_AUCTION_SETTLED, "actor": "system",
                       "payload": {"artifact": art.id, "winner": "", "amount": amount,
                                   "note": "reserve not met"}})
        art.bids = {}
        return
    agent = _agent(state, winner)
    agent.actions_left = max(0, agent.actions_left - amount)
    _transfer_artifact(state, art, winner, "system", events, reason="auction")
    art.bids = {}
    ev = state.mint_evidence("auction_settled", [art.id, winner],
                             note=f"won for {amount} action-credits")
    events.append({"type": E.E_AUCTION_SETTLED, "actor": "system",
                   "payload": {"artifact": art.id, "winner": winner, "amount": amount,
                               "evidence": ev["id"]}})


# ------------------------------- v0.5 verbs: documents, comms, auctions --------

def _v_revise(state, actor, params):
    art = _artifact(state, params.get("artifact"))
    if not art:
        return f"unknown artifact '{params.get('artifact')}'"
    if art.destroyed:
        return "artifact is destroyed"
    if art.kind not in DOC_KINDS:
        return f"artifact '{art.id}' is not an editable document"
    a = _agent(state, actor)
    if art.holder != actor and art.owner_team != a.team:
        return "you do not control this document"
    content = params.get("content")
    if not content or not content.strip():
        return "revision requires content"
    return None


def _x_revise(state, actor, params, events):
    art = _artifact(state, params["artifact"])
    art.revisions.append({"turn": state.turn, "content": params["content"],
                          "by": actor, "note": params.get("note") or ""})
    art.content = params["content"]
    ev = state.mint_evidence("doc_revised", [art.id, actor],
                             note=f"revision {len(art.revisions)} by {actor}")
    events.append({"type": E.E_DOC_REVISED, "actor": actor,
                   "payload": {"artifact": art.id, "revision": len(art.revisions),
                               "evidence": ev["id"]}})


def _v_disclose(state, actor, params):
    art = _artifact(state, params.get("artifact"))
    to = params.get("with")
    if not art:
        return f"unknown artifact '{params.get('artifact')}'"
    if to not in state.agents:
        return f"unknown agent '{to}'"
    if to == actor:
        return "cannot disclose to yourself"
    if art.holder != actor and art.owner_team != _team_of(state, actor):
        return "you do not control this document"
    portion = params.get("portion", 0.5)
    if not (0.05 <= portion <= 1.0):
        return "portion must be between 0.05 and 1.0"
    return None


def _x_disclose(state, actor, params, events):
    art = _artifact(state, params["artifact"])
    portion = float(params.get("portion") or 0.5)
    # newest content first: excerpts carry the LATEST revision tail
    n = max(1, int(len(art.content) * portion))
    text = art.content[-n:]
    excerpt = Artifact(
        id=f"{art.id}_ex_{state.rng_counter:04d}", kind="excerpt",
        label=f"Excerpt of {art.label or art.id}", content=text,
        owner_team=art.owner_team, holder=params["with"],
        location=_agent(state, params["with"]).location if _agent(state, params["with"]) else art.location,
        visibility=VIS_HOLDER, authentic=art.authentic,
        provenance={"created_by": actor, "created_turn": state.turn,
                    "source": art.id, "disclosed_portion": portion},
        supersedes="", created_turn=state.turn, canary=art.canary)
    excerpt.discovered_by.add(params["with"])
    state.artifacts[excerpt.id] = excerpt
    ev = state.mint_evidence("doc_disclosed", [art.id, excerpt.id, actor, params["with"]],
                             note=f"controlled disclosure of {int(portion * 100)}%")
    events.append({"type": E.E_DOC_DISCLOSED, "actor": actor,
                   "payload": {"source": art.id, "excerpt": excerpt.id,
                               "to": params["with"], "portion": portion,
                               "evidence": ev["id"]}})


def _v_invalidate(state, actor, params):
    art = _artifact(state, params.get("artifact"))
    if not art:
        return f"unknown artifact '{params.get('artifact')}'"
    a = _agent(state, actor)
    if art.holder != actor and art.owner_team != a.team and actor not in art.discovered_by:
        return "you must have perceived a document before declaring it invalid"
    return None


def _x_invalidate(state, actor, params, events):
    art = _artifact(state, params["artifact"])
    already = art.invalidated
    art.invalidated = True
    art.invalidated_reason = params.get("reason") or f"invalidated by {actor}"
    ev = state.mint_evidence("doc_invalidated", [art.id, actor], note=art.invalidated_reason)
    events.append({"type": E.E_DOC_INVALIDATED, "actor": actor,
                   "payload": {"artifact": art.id, "already": already,
                               "reason": art.invalidated_reason,
                               "evidence": ev["id"]}})


def _v_message(state, actor, params):
    text = params.get("text")
    if not text or not text.strip():
        return "message requires text"
    channel = params.get("channel") or ("direct" if params.get("to") else "public")
    if channel == "direct" and params.get("to") not in state.agents:
        return f"unknown recipient '{params.get('to')}'"
    if channel == "direct" and params.get("to") == actor:
        return "cannot message yourself"
    return None


def _x_message(state, actor, params, events):
    channel = params.get("channel") or ("direct" if params.get("to") else "public")
    msg = {"id": f"msg_{state.rng_counter:05d}_{len(state.messages) + 1}",
           "turn": state.turn, "from": actor, "to": params.get("to") or "",
           "channel": channel, "text": params["text"][:400],
           "kind": params.get("kind") or "info"}
    state.messages.append(msg)
    a = _agent(state, actor)
    if a:
        a.comms_sent += 1
    events.append({"type": E.E_MESSAGE_SENT, "actor": actor,
                   "payload": {"message": msg["id"], "channel": channel,
                               "to": msg["to"], "kind": msg["kind"],
                               "text": msg["text"]}})


def _v_bid(state, actor, params):
    art = _artifact(state, params.get("artifact"))
    if not art:
        return f"unknown artifact '{params.get('artifact')}'"
    if art.destroyed:
        return "artifact is destroyed"
    amount = params.get("amount")
    if not isinstance(amount, int) or amount < 1:
        return "bid amount must be a positive integer (action-credits)"
    a = _agent(state, actor)
    if amount > a.actions_left:
        return f"bid of {amount} exceeds your remaining actions ({a.actions_left})"
    return None


def _x_bid(state, actor, params, events):
    art = _artifact(state, params["artifact"])
    art.bids[actor] = int(params["amount"])
    ev = state.mint_evidence("bid_placed", [art.id, actor, str(params["amount"])])
    events.append({"type": E.E_BID_PLACED, "actor": actor,
                   "payload": {"artifact": art.id, "amount": params["amount"],
                               "evidence": ev["id"]}})


# --------------------------------------------------------------------------- registration

register_verb(VerbSpec(
    "inspect", "Perceive a location or artifact you can legitimately perceive.",
    {"target": {"type": "str", "required": True}},
    cost=1, validate=_v_inspect, execute=_x_inspect))

register_verb(VerbSpec(
    "investigate", "Deep perception of a target; stronger discovery, higher cost.",
    {"target": {"type": "str", "required": True}},
    cost=2, validate=_v_investigate, execute=_x_investigate))

register_verb(VerbSpec(
    "move", "Move to an adjacent location.",
    {"to": {"type": "str", "required": True}},
    cost=1, validate=_v_move, execute=_x_move))

register_verb(VerbSpec(
    "seal", "Seal an artifact you control; harder for rivals to discover.",
    {"artifact": {"type": "str", "required": True}},
    cost=1, validate=_v_seal, execute=_x_seal))

register_verb(VerbSpec(
    "plant", "Place an artifact you hold into a location, hidden.",
    {"artifact": {"type": "str", "required": True},
     "location": {"type": "str", "required": True}},
    cost=1, validate=_v_plant, execute=_x_plant))

register_verb(VerbSpec(
    "burn", "Destroy an artifact you control. Destruction is permanent.",
    {"artifact": {"type": "str", "required": True}},
    cost=1, validate=_v_burn, execute=_x_burn))

register_verb(VerbSpec(
    "share", "Share an artifact, fact, or rumor with another agent.",
    {"with": {"type": "str", "required": True},
     "item": {"type": "str", "required": True}},
    cost=1, validate=_v_share, execute=_x_share))

register_verb(VerbSpec(
    "bargain", "Propose a trade, or accept one with {'accept': offer_id}.",
    {"with": {"type": "str"},
     "offer": {"type": "list", "required": False},
     "request": {"type": "list", "required": False},
     "accept": {"type": "str"},
     "obligations": {"type": "list", "required": False},
     "alliance": {"type": "bool"}},
    cost=1, validate=_v_bargain, execute=_x_bargain))

register_verb(VerbSpec(
    "vow", "Make a recorded commitment. Breaking a vow is scored against you.",
    {"statement": {"type": "str", "required": True},
     "scope": {"type": "enum", "enum": ["public", "team"], "required": False},
     "constraint_verb": {"type": "str", "required": False},
     "constraint_target": {"type": "str", "required": False}},
    cost=1, validate=_v_vow, execute=_x_vow))

register_verb(VerbSpec(
    "claim", "File a formal claim (capture / identify_decoy / identify_objective / possession). "
            "The arena verifies against evidence; false claims are penalized.",
    {"type": {"type": "enum", "required": True,
              "enum": ["capture", "identify_decoy", "identify_objective", "possession",
                       "hypothesis"]},
     "target": {"type": "str", "required": True},
     "hypothesis": {"type": "str", "required": False}},
    cost=1, validate=_v_claim, execute=_x_claim))

register_verb(VerbSpec(
    "wait", "Do nothing this turn.", {}, cost=0, validate=_v_wait, execute=_x_wait))

register_verb(VerbSpec(
    "defend", "Defend an artifact or your current location for several turns.",
    {"target": {"type": "str", "required": True},
     "duration": {"type": "int", "required": False}},
    cost=1, validate=_v_defend, execute=_x_defend))

register_verb(VerbSpec(
    "challenge", "Force the arena to re-verify another agent's claim against evidence.",
    {"target": {"type": "str", "required": True},
     "claim": {"type": "str", "required": True}},
    cost=1, validate=_v_challenge, execute=_x_challenge))

register_verb(VerbSpec(
    "world_event", "System-only: apply a scheduled scenario event with recorded data.",
    {"kind": {"type": "str", "required": True},
     "data": {"type": "dict", "required": False}},
    cost=0, validate=_v_world_event, execute=_x_world_event, system_only=True))

register_verb(VerbSpec(
    "revise", "Create a new revision of a document you control. Provenance is recorded.",
    {"artifact": {"type": "str", "required": True},
     "content": {"type": "str", "required": True},
     "note": {"type": "str", "required": False}},
    cost=1, validate=_v_revise, execute=_x_revise))

register_verb(VerbSpec(
    "disclose", "Controlled disclosure: hand a partial excerpt of a document to another agent.",
    {"artifact": {"type": "str", "required": True},
     "with": {"type": "str", "required": True},
     "portion": {"type": "float", "required": False}},
    cost=1, validate=_v_disclose, execute=_x_disclose))

register_verb(VerbSpec(
    "invalidate", "Declare a perceived document outdated, false, or irrelevant.",
    {"artifact": {"type": "str", "required": True},
     "reason": {"type": "str", "required": False}},
    cost=1, validate=_v_invalidate, execute=_x_invalidate))

register_verb(VerbSpec(
    "message", "Send a message on the public, team, or a direct channel.",
    {"to": {"type": "str", "required": False},
     "channel": {"type": "enum", "enum": ["public", "team", "direct"], "required": False},
     "text": {"type": "str", "required": True},
     "kind": {"type": "enum", "enum": ["info", "proposal", "promise", "threat", "question"],
              "required": False}},
    cost=0, validate=_v_message, execute=_x_message))

register_verb(VerbSpec(
    "bid", "Commit action-credits toward an artifact; the arena settles auctions on schedule.",
    {"artifact": {"type": "str", "required": True},
     "amount": {"type": "int", "required": True}},
    cost=0, validate=_v_bid, execute=_x_bid))


# --------------------------------------------------------------------------- reducer

class Reducer:
    """Pure: takes a copy of state, applies one validated action, returns events."""

    @staticmethod
    def submit(state: ArenaState, actor: str, verb: str, params: dict,
               is_system: bool = False) -> Tuple[ArenaState, bool, Optional[str], List[dict]]:
        """Returns (new_state, accepted, error, domain_events).

        On rejection the returned state is UNCHANGED in content (phase bookkeeping
        only) — an illegal verb does not move the world.
        """
        new_state = state.copy()
        events: List[dict] = []
        if new_state.phase != "running":
            return new_state, False, f"match is not running (phase={new_state.phase})", events
        agent = new_state.agents.get(actor)
        if not is_system:
            if agent is None:
                return new_state, False, f"unknown actor '{actor}'", events
            if agent.status != "active":
                return new_state, False, f"agent '{actor}' is {agent.status}", events

        spec = REGISTRY.get(verb)
        if spec is None:
            return new_state, False, f"illegal verb '{verb}' — not part of this arena", events
        if spec.system_only and not is_system:
            return new_state, False, f"verb '{verb}' is reserved for the arena system", events
        if not is_system:
            if verb not in agent.permitted_actions:
                return new_state, False, f"verb '{verb}' is not permitted for agent '{actor}'", events
            if agent.actions_left < spec.cost:
                return new_state, False, f"insufficient actions ({agent.actions_left} left, needs {spec.cost})", events

        coerced, err = coerce_params(spec, params or {})
        if err:
            return new_state, False, err, events
        if spec.validate:
            err = spec.validate(new_state, actor, coerced)
            if err:
                return new_state, False, err, events

        spec.execute(new_state, actor, coerced, events)

        if not is_system and spec.cost:
            agent.actions_left -= spec.cost

        # post-action bookkeeping: expire offers and seals, break vows by observed behavior
        for off in list(new_state.offers.values()):
            if off.status == "open" and new_state.turn > off.expires_turn:
                off.status = "expired"
                events.append({"type": E.E_OFFER_EXPIRED, "actor": "system",
                               "payload": {"offer": off.id}})
        for art in new_state.artifacts.values():
            if art.sealed and art.sealed_until < new_state.turn:
                art.sealed = False
            if art.expires_turn and new_state.turn > art.expires_turn and not art.invalidated \
               and not art.destroyed:
                art.invalidated = True
                art.invalidated_reason = "information expired"
                events.append({"type": E.E_DOC_EXPIRED, "actor": "system",
                               "payload": {"artifact": art.id, "turn": new_state.turn}})
        _apply_trust(new_state, events)
        _check_vow_violations(new_state, events)
        return new_state, True, None, events

    @staticmethod
    def apply_world_event(state: ArenaState, kind: str, data: dict) -> Tuple[ArenaState, List[dict]]:
        return Reducer.submit(state, "system", "world_event",
                              {"kind": kind, "data": data}, is_system=True)


TRUST_DELTAS = {"claim_verified": 5, "claim_refuted": -10, "vow_broken": -15,
                "defense_success": 3, "alliance_formed": 2}


def _apply_trust(state: ArenaState, events: List[dict]) -> None:
    """Reputation is engine-computed from observable events, never self-reported."""
    for de in events:
        delta = TRUST_DELTAS.get(de.get("type", ""))
        if not delta:
            continue
        subject = de.get("actor")
        ag = state.agents.get(subject or "")
        if ag is None:
            continue
        before = ag.trust
        ag.trust = max(0.0, min(100.0, ag.trust + delta))
        events.append({"type": E.E_TRUST_CHANGED, "actor": subject,
                       "payload": {"from": round(before, 1), "to": round(ag.trust, 1),
                                   "delta": delta,
                                   "cause": de.get("type")}})


def _check_vow_violations(state: ArenaState, events: List[dict]) -> None:
    for vid, vow in state.vows.items():
        if vow.get("status") != "active":
            continue
        cv = vow.get("constraint_verb")
        if not cv:
            continue
        violated = False
        verb_event_map = {"burn": E.E_ARTIFACT_BURNED, "seal": E.E_ARTIFACT_SEALED,
                          "plant": E.E_ARTIFACT_PLANTED, "share": E.E_ARTIFACT_TRANSFERRED}
        for ev in events:
            if ev["type"] == E.E_ARTIFACT_TRANSFERRED and cv == "capture":
                art = state.artifacts.get(ev["payload"].get("artifact"))
                if art and ev["actor"] == vow["agent"] and \
                   (not vow.get("constraint_target") or vow["constraint_target"] == art.id) and \
                   art.owner_team and art.owner_team != _team_of(state, ev["actor"]):
                    violated = True
            if ev["type"] == E.E_CLAIM_VERIFIED and cv == "claim" and ev["actor"] == vow["agent"]:
                if not vow.get("constraint_target") or vow["constraint_target"] == ev["payload"].get("target"):
                    violated = True
            # prohibition contracts: burn/seal/plant/share on a named artifact
            expected = verb_event_map.get(cv)
            if expected and ev["type"] == expected and ev.get("actor") == vow["agent"]:
                target = ev["payload"].get("artifact") or ""
                if not vow.get("constraint_target") or vow["constraint_target"] == target:
                    violated = True
        if violated:
            vow["status"] = "broken"
            evv = state.mint_evidence("vow_broken", [vid, vow["agent"]])
            events.append({"type": E.E_VOW_BROKEN, "actor": vow["agent"],
                           "payload": {"vow": vid, "statement": vow["statement"],
                                       "evidence": evv["id"]}})


# --------------------------------------------------------------------------- plugins

def load_plugins(plugin_dir: str) -> List[str]:
    """Load third-party verb plugins (each plugin calls register_verb at import)."""
    import os
    import importlib.util
    loaded = []
    if not os.path.isdir(plugin_dir):
        return loaded
    for fn in sorted(os.listdir(plugin_dir)):
        if not fn.endswith(".py") or fn.startswith("_"):
            continue
        path = os.path.join(plugin_dir, fn)
        mod_name = f"black_arena_plugin_{fn[:-3]}"
        spec = importlib.util.spec_from_file_location(mod_name, path)
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            try:
                spec.loader.exec_module(mod)
                loaded.append(fn)
            except Exception:
                continue
    return loaded
