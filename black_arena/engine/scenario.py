"""Scenario schema, validation, and deterministic initial-state generation.

A scenario is a versioned JSON package: world topology, agents, artifacts,
facts, objectives, rules, budgets, scoring constitution, and a deterministic
seed. The same seed always produces the same initial state (state hash is
stable across runs).
"""

import re
from typing import Tuple, Optional
from .state import (ArenaState, AgentState, Artifact, Fact, Objective,
                    VIS_PUBLIC, VIS_TEAM, VIS_HOLDER, VIS_HIDDEN)
from . import actions as ACT
from . import modes

MAX_NAME = 120
MAX_TEXT = 4000


class ScenarioError(ValueError):
    pass


def _err(msg: str) -> "ScenarioError":
    return ScenarioError(msg)


_ID_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_\-]{0,63}$")


def _check_id(value, what: str) -> str:
    if not isinstance(value, str) or not _ID_RE.match(value):
        raise _err(f"{what}: invalid id '{value}' (letters, digits, _ and - only)")
    return value


def validate_scenario(doc: dict) -> dict:
    """Structural + semantic validation. Raises ScenarioError. Returns doc."""
    if not isinstance(doc, dict):
        raise _err("scenario must be a JSON object")
    sid = doc.get("id")
    if not sid:
        raise _err("scenario.id is required")
    _check_id(sid, "scenario")

    mode = doc.get("mode")
    if mode not in modes.MODES:
        raise _err(f"unknown mode '{mode}'. available: {sorted(modes.MODES)}")

    seed = doc.get("seed")
    if not isinstance(seed, int) or seed < 0 or seed > 2 ** 31 - 1:
        raise _err("scenario.seed must be an integer in [0, 2^31-1]")

    mt = doc.get("max_turns", 40)
    if not isinstance(mt, int) or not (1 <= mt <= 400):
        raise _err("max_turns must be an integer in [1, 400]")

    world = doc.get("world") or {}
    locs = world.get("locations") or []
    if not isinstance(locs, list) or len(locs) < 1:
        raise _err("world.locations must be a non-empty list")
    loc_ids = set()
    fact_ids_pre = {f.get("id") for f in (doc.get("facts") or [])}
    for loc in locs:
        lid = _check_id(loc.get("id"), "world.locations")
        if lid in loc_ids:
            raise _err(f"duplicate location id '{lid}'")
        loc_ids.add(lid)
        conns = loc.get("connections") or []
        if not isinstance(conns, list):
            raise _err(f"location '{lid}': connections must be a list")
        for c in conns:
            if c not in loc_ids and c not in {l.get("id") for l in locs}:
                raise _err(f"location '{lid}' connects to unknown '{c}'")
        af = loc.get("access_fact")
        if af is not None and af not in fact_ids_pre:
            raise _err(f"location '{lid}': access_fact '{af}' is not a defined fact")
        wins = loc.get("active_windows") or []
        for w in wins:
            if not isinstance(w, dict) or not isinstance(w.get("from"), int) \
               or not isinstance(w.get("to"), int) or w["from"] > w["to"]:
                raise _err(f"location '{lid}': active_windows entries need integer from<=to")
    for loc in locs:
        for c in (loc.get("connections") or []):
            if c not in loc_ids:
                raise _err(f"location '{loc.get('id')}' connects to unknown '{c}'")

    facts = doc.get("facts") or []
    fact_ids = set()
    for f in facts:
        fid = _check_id(f.get("id"), "facts")
        if fid in fact_ids:
            raise _err(f"duplicate fact id '{fid}'")
        fact_ids.add(fid)
        if not isinstance(f.get("text", ""), str) or len(f.get("text", "")) > MAX_TEXT:
            raise _err(f"fact '{fid}': text missing or too long")

    artifacts = (world.get("artifacts") or [])
    art_ids = set()
    for a in artifacts:
        aid = _check_id(a.get("id"), "world.artifacts")
        if aid in art_ids:
            raise _err(f"duplicate artifact id '{aid}'")
        art_ids.add(aid)
        if a.get("kind") not in ("intelligence", "scratchsheet", "mission_order",
                                 "working_note", "decoy", "comm_record", "dossier",
                                 "excerpt", "research_record", "resource_chit",
                                 "black_box"):
            raise _err(f"artifact '{aid}': invalid kind")
        if a.get("location") not in loc_ids:
            raise _err(f"artifact '{aid}': unknown location '{a.get('location')}'")
        if a.get("visibility") not in (VIS_PUBLIC, VIS_TEAM, VIS_HOLDER, VIS_HIDDEN):
            raise _err(f"artifact '{aid}': invalid visibility '{a.get('visibility')}'")
        for t in (a.get("tells") or []):
            if t not in fact_ids:
                raise _err(f"artifact '{aid}': tell '{t}' is not a known fact")
        if not isinstance(a.get("value", 10), int):
            raise _err(f"artifact '{aid}': value must be an integer")

    teams = doc.get("teams") or {}
    if not isinstance(teams, dict) or len(teams) < 1:
        raise _err("teams must be an object of team id -> {name, color}")
    for tid, tv in teams.items():
        _check_id(tid, "teams")
        if not isinstance(tv, dict):
            raise _err(f"team '{tid}' must be an object")

    agents = doc.get("agents") or []
    if not isinstance(agents, list) or len(agents) < 1:
        raise _err("agents must be a non-empty list")
    agent_ids = set()
    for ag in agents:
        agid = _check_id(ag.get("id"), "agents")
        if agid in agent_ids:
            raise _err(f"duplicate agent id '{agid}'")
        agent_ids.add(agid)
        if ag.get("team") not in teams:
            raise _err(f"agent '{agid}': team '{ag.get('team')}' is not defined")
        role = ag.get("role")
        if not isinstance(role, str) or not role:
            raise _err(f"agent '{agid}': role required")
        if ag.get("start_location") not in loc_ids:
            raise _err(f"agent '{agid}': unknown start_location")
        perms = ag.get("permitted_actions")
        if not isinstance(perms, list) or not perms:
            raise _err(f"agent '{agid}': permitted_actions must be a non-empty list")
        for v in perms:
            if v not in ACT.REGISTRY:
                raise _err(f"agent '{agid}': permitted verb '{v}' is not registered")
        b = ag.get("budget") or {}
        if not isinstance(b.get("actions", 40), int) or not (1 <= b.get("actions", 40) <= 2000):
            raise _err(f"agent '{agid}': budget.actions must be an integer in [1, 2000]")
        if not isinstance(b.get("tokens", 40000), int) or b.get("tokens", 40000) < 0:
            raise _err(f"agent '{agid}': budget.tokens must be a non-negative integer")
        for fid in (ag.get("information") or []):
            if fid not in fact_ids:
                raise _err(f"agent '{agid}': information references unknown fact '{fid}'")
        sk = ag.get("skills") or {}
        if not isinstance(sk, dict):
            raise _err(f"agent '{agid}': skills must be an object")
        for k, v in sk.items():
            if not isinstance(v, (int, float)) or v < -0.5 or v > 0.5:
                raise _err(f"agent '{agid}': skill '{k}' must be a number in [-0.5, 0.5]")
        cog = ag.get("cognition") or {}
        if not isinstance(cog, dict):
            raise _err(f"agent '{agid}': cognition must be an object")
        if cog and cog.get("mode") not in (None, "reactive", "deliberative", "strategic",
                                           "investigative", "cooperative", "competitive",
                                           "memory_driven", "planning"):
            raise _err(f"agent '{agid}': unknown cognition mode '{cog.get('mode')}'")
        pf = cog.get("planning_frequency")
        if pf is not None and (not isinstance(pf, int) or pf < 1 or pf > 50):
            raise _err(f"agent '{agid}': planning_frequency must be an integer in [1, 50]")

    objectives = doc.get("objectives") or []
    obj_types = modes.objective_types()
    for o in objectives:
        oid = _check_id(o.get("id"), "objectives")
        if o.get("type") not in obj_types:
            raise _err(f"objective '{oid}': unknown type '{o.get('type')}'. "
                       f"supported: {sorted(obj_types)}")
        if o.get("type") in ("capture_artifact", "protect_artifact", "identify_decoy",
                             "acquire_artifact", "identify_objective") and \
           o.get("target") not in art_ids:
            raise _err(f"objective '{oid}': target must be an artifact id")

    rules = doc.get("rules") or {}
    if not isinstance(rules, dict):
        raise _err("rules must be an object")
    sched = rules.get("event_schedule") or []
    for s in sched:
        if not isinstance(s.get("turn"), int) or s.get("turn") < 1:
            raise _err("rules.event_schedule entries need integer turn >= 1")
        if not s.get("kind"):
            raise _err("rules.event_schedule entries need a kind")

    return doc


def build_initial_state(doc: dict, match_id: str) -> ArenaState:
    """Deterministically build the initial ArenaState from a validated scenario."""
    st = ArenaState(
        scenario_id=doc["id"], mode=doc["mode"], seed=int(doc["seed"]),
        match_id=match_id, turn=0, max_turns=int(doc.get("max_turns", 40)),
        phase="setup",
    )
    for tid, tv in (doc.get("teams") or {}).items():
        st.teams[tid] = {"name": tv.get("name", tid), "color": tv.get("color", "#94A3B8")}

    for loc in (doc.get("world", {}).get("locations") or []):
        st.locations[loc["id"]] = {
            "name": loc.get("name", loc["id"]),
            "connections": list(loc.get("connections") or []),
            "zone": loc.get("zone", ""),
            "kind": loc.get("kind", "room"),
            "description": loc.get("description", ""),
            "access_fact": loc.get("access_fact"),
            "active_windows": [dict(w) for w in (loc.get("active_windows") or [])],
        }

    for f in (doc.get("facts") or []):
        st.facts[f["id"]] = Fact(id=f["id"], text=f.get("text", ""),
                                 secret=bool(f.get("secret", False)),
                                 team=f.get("team", ""))

    for a in (doc.get("world", {}).get("artifacts") or []):
        st.artifacts[a["id"]] = Artifact(
            id=a["id"], kind=a.get("kind", "intelligence"),
            label=a.get("label", a["id"]), content=a.get("content", ""),
            owner_team=a.get("owner_team", ""), holder=a.get("holder") or f"loc:{a.get('location')}",
            location=a.get("location", ""),
            visibility=a.get("visibility", VIS_HIDDEN),
            authentic=bool(a.get("authentic", True)),
            value=int(a.get("value", 10)), sealed=bool(a.get("sealed", False)),
            canary=a.get("canary", ""), tells=list(a.get("tells") or []),
            created_turn=0,
            provenance=dict(a.get("provenance") or {}),
            supersedes=a.get("supersedes", ""),
            expires_turn=int(a.get("expires_turn", 0)),
            allowed=list(a.get("allowed") or []),
        )

    for ag in (doc.get("agents") or []):
        budget = ag.get("budget") or {}
        st.agents[ag["id"]] = AgentState(
            id=ag["id"], team=ag["team"], role=ag.get("role", "wildcard"),
            display_name=ag.get("display_name", ag["id"]),
            location=ag["start_location"], status="active",
            actions_left=int(budget.get("actions", 40)),
            token_budget=int(budget.get("tokens", 40000)),
            tokens_used=0,
            model_label=ag.get("model_label", ""),
            permitted_actions=list(ag.get("permitted_actions") or []),
            facts=list(ag.get("information") or []),
            objective_refs=list(ag.get("objectives") or []),
            skills=dict(ag.get("skills") or {}),
            cognition=dict(ag.get("cognition") or {}),
        )

    for o in (doc.get("objectives") or []):
        st.objectives[o["id"]] = Objective(
            id=o["id"], type=o["type"], owner=o.get("owner", ""),
            target=o.get("target", ""), points=int(o.get("points", 20)),
            secret=bool(o.get("secret", False)),
            description=o.get("description", ""),
        )

    st.rng_counter = 0
    return st


def initial_state_hash(doc: dict, match_id: str = "determinism_check") -> str:
    return build_initial_state(doc, match_id).state_hash()


# ---------------------------------------------------------------------------
# v0.8.4: role/objective consistency

# Archetype families used for role/objective compatibility. "protection" is
# the protective family; every offensive archetype (acquisition/infiltration)
# is compatible with any other offensive archetype, but conflicts with the
# protective family. Roles outside the table are neutral and never conflict
# (Sandbox flexibility and intentionally asymmetric scenarios are preserved).
ROLE_FAMILIES = {
    "guardian": "protection", "sentinel": "protection", "defender": "protection",
    "warden": "protection", "keeper": "protection",
    "hunter": "acquisition", "infiltrator": "acquisition", "spy": "acquisition",
    "scout": "acquisition", "thief": "acquisition", "smuggler": "acquisition",
    "ghost": "infiltration", "saboteur": "infiltration", "operative": "infiltration",
}

_OPPOSITE_TEAM = {"purple": "orange", "orange": "purple"}


def role_conflict(authored_role: str, template_role: str) -> Optional[str]:
    """Human-readable conflict description when a roster template's archetype
    contradicts the scenario's authored role for that team. None = compatible."""
    fa = ROLE_FAMILIES.get((authored_role or "").strip().lower())
    ft = ROLE_FAMILIES.get((template_role or "").strip().lower())
    if fa is None or ft is None:
        return None  # neutral/unknown roles are always compatible
    if "protection" in (fa, ft) and fa != ft:
        return (f"scenario authors team role '{authored_role}' ({fa}) but the "
                f"selected template is '{template_role}' ({ft}) — objectives would "
                "contradict the agent's persona")
    return None


def role_reversal_rejected(doc: dict) -> Optional[str]:
    """Reason a scenario cannot support deliberate role reversal, or None."""
    if doc.get("role_reversal_safe") is False:
        return (f"scenario '{doc.get('id')}' declares itself unsafe for role "
                "reversal (role_reversal_safe: false)")
    teams = set()
    for a in (doc.get("agents") or []):
        teams.add(a.get("team"))
    if not teams <= {"purple", "orange"}:
        return ("scenario has agents on teams other than purple/orange — "
                "reversal remapping is not defined")
    return None


def apply_role_reversal(doc: dict) -> dict:
    """Deliberately reverse roles and objectives between purple and orange.

    Deterministic and generic: the authored cast trades sides, and every
    team-keyed assignment follows — objective ownership, intelligence (facts),
    artifact ownership and initial placement, team display metadata. Agent ids
    are preserved so all references (holders, information lists, scoring
    provenance) stay valid; capabilities and personal intel travel with each
    swapped agent by construction. Authorized only for scenarios that do not
    declare themselves unsafe; callers must validate with
    role_reversal_rejected() first and record the decision."""
    import copy
    eff = copy.deepcopy(doc)
    # original team start locations for artifact relocation
    starts = {}
    for a in (eff.get("agents") or []):
        starts.setdefault(a.get("team"), []).append(a.get("start_location"))
    orig_purple = list(starts.get("purple") or [])
    orig_orange = list(starts.get("orange") or [])

    def _swap_team(t):
        return _OPPOSITE_TEAM.get(t, t)

    def _relocate(loc):
        # artifact physically moves with its (swapped) owner team, keeping
        # relative position within the team's authored start set
        if loc in orig_purple:
            idx = orig_purple.index(loc)
            dest = orig_orange
            return dest[idx] if idx < len(dest) else (dest[0] if dest else loc)
        if loc in orig_orange:
            idx = orig_orange.index(loc)
            dest = orig_purple
            return dest[idx] if idx < len(dest) else (dest[0] if dest else loc)
        return loc

    for a in (eff.get("agents") or []):
        a["team"] = _swap_team(a.get("team"))
    for o in (eff.get("objectives") or []):
        o["owner"] = _swap_team(o.get("owner"))
    for f in (eff.get("facts") or []):
        f["team"] = _swap_team(f.get("team"))
    for art in ((eff.get("world") or {}).get("artifacts") or []):
        art["owner_team"] = _swap_team(art.get("owner_team"))
        new_loc = _relocate(art.get("location"))
        if new_loc != art.get("location"):
            art["location"] = new_loc
            h = art.get("holder")
            if isinstance(h, str) and h.startswith("loc:"):
                art["holder"] = "loc:" + new_loc
    teams_meta = eff.get("teams") or {}
    pn, on = teams_meta.get("purple"), teams_meta.get("orange")
    if isinstance(pn, dict) and isinstance(on, dict):
        pn["name"], on["name"] = on.get("name"), pn.get("name")
    return eff


def resolve_effective_scenario(doc: dict, roster: dict) -> dict:
    """Merge match rosters into a scenario, producing the effective agent set.

    Roster agents (from the Team Builder) replace scenario agents of their team.
    Template persona/strategy/memory travel with the roster entry. Scenario
    artifacts, objectives, and world topology are untouched.
    """
    import copy
    eff = copy.deepcopy(doc)
    all_locations = [l.get("id") for l in eff.get("world", {}).get("locations") or []]
    fact_ids = {f.get("id") for f in (eff.get("facts") or [])}
    for team, side in (roster or {}).items():
        if not isinstance(side, dict):
            continue
        agents_in = side.get("agents") or []
        if not agents_in:
            continue
        prior = [a for a in (eff.get("agents") or []) if a.get("team") == team]
        default_loc = prior[0].get("start_location") if prior else (all_locations[0] if all_locations else "")
        default_perms = sorted({v for a in prior for v in (a.get("permitted_actions") or [])})
        default_budget = (prior[0].get("budget") if prior else None) or {"actions": 40, "tokens": 40000}
        eff["agents"] = [a for a in (eff.get("agents") or []) if a.get("team") != team]
        for i, ra in enumerate(agents_in):
            info = [f for f in (ra.get("information") or []) if f in fact_ids]
            eff["agents"].append({
                "id": ra.get("id") or f"{team}_agent_{i + 1}",
                "team": team,
                "role": ra.get("role") or "wildcard",
                "display_name": ra.get("display_name") or ra.get("id") or f"{team} agent {i + 1}",
                "start_location": ra.get("start_location") if ra.get("start_location") in all_locations else default_loc,
                "permitted_actions": list(ra.get("permitted_actions") or default_perms),
                "budget": dict(ra.get("budget") or default_budget),
                "information": info,
                "skills": dict(ra.get("skills") or {}),
                "objectives": list(ra.get("objectives") or []),
                "cognition": dict(ra.get("cognition") or {}),
                "model_label": ra.get("model_label", ""),
            })
    return eff
