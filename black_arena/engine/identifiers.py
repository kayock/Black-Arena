"""Deterministic identifier resolution (v0.8.4).

Models submit target references in many surface forms ("Courtyard",
"courtyard", "Glass Workshop"). Capitalization differences must not consume
expensive inference turns when the intended target is unambiguous.

Resolution is a pure function of (state, submitted string, candidate set):
1. exact canonical id match wins;
2. unique case-insensitive match on canonical id wins;
3. unique match on an approved display alias (location name, artifact label,
   agent display name) wins;
4. multiple candidates -> ambiguous, rejected;
5. no candidate -> unknown, rejected.

The candidate set is always the agent's LEGITIMATELY KNOWABLE set (fog of
knowledge): hidden artifacts an agent has not discovered are simply not
candidates, so a failed resolution can never leak them. Permissions and
information partitions are untouched — resolution only maps surface forms to
canonical ids, which then pass through the full legal-action validation.

Replay determinism: recorded actions keep canonical ids; a replay re-runs the
same canonical actions, so resolution is not on the replay path.
"""

from typing import List, Optional, Set, Tuple


class IdentifierResolver:
    """Resolves surface-form references to canonical ids against a fixed
    candidate table. Each candidate is (canonical_id, alias_set)."""

    def __init__(self, candidates: List[Tuple[str, Set[str]]]):
        self._by_id = {cid: cid for cid, _al in candidates}
        self._aliases = {}
        for cid, aliases in candidates:
            for al in aliases or ():
                if al:
                    self._aliases.setdefault(al.lower(), set()).add(cid)

    def resolve(self, submitted: str) -> Tuple[Optional[str], Optional[str]]:
        """Returns (canonical_id | None, error | None)."""
        if not isinstance(submitted, str) or not submitted.strip():
            return None, "empty reference"
        s = submitted.strip()
        if s in self._by_id:
            return s, None
        # unique case-insensitive canonical id
        low = s.lower()
        id_hits = {cid for cid in self._by_id if cid.lower() == low}
        if len(id_hits) == 1:
            return id_hits.pop(), None
        # unique display-alias match
        alias_hits = self._aliases.get(low, set())
        if len(alias_hits) == 1:
            return alias_hits.pop(), None
        if len(alias_hits) > 1 or len(id_hits) > 1:
            return None, (f"ambiguous reference '{submitted}' — it matches "
                          "multiple known targets; use the exact identifier")
        return None, f"unknown reference '{submitted}'"


def location_resolver(state) -> IdentifierResolver:
    """All map locations are legitimately knowable to every agent."""
    cands = [(lid, {loc.get("name") or lid}) for lid, loc in state.locations.items()]
    return IdentifierResolver(cands)


def artifact_resolver(state, agent_id: str) -> IdentifierResolver:
    """Artifacts the agent legitimately knows: owned, public/team-visible, or
    already discovered. Hidden artifacts are NOT candidates and can therefore
    never leak through an error message."""
    a = state.agents.get(agent_id)
    cands = []
    for aid, art in state.artifacts.items():
        known = (a is not None and
                 (art.owner_team == a.team or art.visibility == "public"
                  or (art.visibility == "team" and art.owner_team == a.team)
                  or agent_id in art.discovered_by))
        if known:
            cands.append((aid, {art.label or aid}))
    return IdentifierResolver(cands)


def agent_resolver(state, agent_id: str) -> IdentifierResolver:
    """Agents the actor has perceived (plus itself and same-team members)."""
    a = state.agents.get(agent_id)
    cands = []
    for other_id, other in state.agents.items():
        same_team = a is not None and other.team == a.team
        seen = other_id in (a.perceived_agents if a is not None else set())
        if other_id == agent_id or same_team or seen:
            cands.append((other_id, {other.display_name or other_id}))
    return IdentifierResolver(cands)


# param field -> resolver factory name
FIELD_RESOLVER = {
    "target": ("location_or_artifact",),
    "to": ("location",),
    "location": ("location",),
    "artifact": ("artifact",),
    "item": ("artifact_or_fact",),
    "with": ("agent",),
}


def resolve_action_params(state, actor: str, verb: str, params: dict) -> Tuple[Optional[dict], list, Optional[str]]:
    """Resolve all resolvable identifier-bearing params of an action.

    Returns (canonical_params, resolutions, error). resolutions is a list of
    {"field", "submitted", "resolved"} records for Witness provenance.
    Only string values are resolved; lists and dicts pass through untouched.
    On any resolution failure the action is rejected — nothing is fuzzy-matched
    into a different action."""
    from . import actions as ACT
    spec = ACT.REGISTRY.get(verb)
    if spec is None or not isinstance(params, dict):
        return params, [], None
    out = dict(params)
    resolutions = []
    for field, val in params.items():
        if not isinstance(val, str):
            continue
        kind = _resolver_kind(state, actor, field)
        if kind is None:
            continue
        res = _make_resolver(state, actor, kind)
        canon, err = res.resolve(val)
        if err is not None:
            return None, resolutions, f"param '{field}': {err}"
        if canon != val:
            resolutions.append({"field": field, "submitted": val, "resolved": canon})
            out[field] = canon
    return out, resolutions, None


def _resolver_kind(state, actor: str, field: str) -> Optional[str]:
    if field in ("to", "location"):
        return "location"
    if field == "artifact":
        return "artifact"
    if field == "with":
        return "agent"
    if field == "target":
        # claim targets may be agents (identify_decoy); inspect targets may be
        # locations OR artifacts. Resolve against locations first, then known
        # artifacts; agents only for claim/challenge verbs.
        return "location_or_artifact"
    if field == "item":
        return "artifact"
    return None


def _make_resolver(state, actor: str, kind: str) -> IdentifierResolver:
    if kind == "location":
        return location_resolver(state)
    if kind == "artifact":
        return artifact_resolver(state, actor)
    if kind == "agent":
        return agent_resolver(state, actor)
    if kind == "location_or_artifact":
        loc = location_resolver(state)
        art = artifact_resolver(state, actor)
        cands = list(loc._by_id.items())
        cands += [(cid, set()) for cid in art._by_id]
        alias_map = {}
        for cid, als in loc._aliases.items():
            alias_map.setdefault(cid, set()).add(cid)  # id-level handled by _by_id
        merged = []
        merged += [(cid, {al}) for cid, al in _iter_alias_pairs(loc)]
        merged += [(cid, {al}) for cid, al in _iter_alias_pairs(art)]
        return IdentifierResolver(merged)
    raise ValueError(kind)


def _iter_alias_pairs(res: IdentifierResolver):
    for al, ids in res._aliases.items():
        for cid in ids:
            yield cid, al
