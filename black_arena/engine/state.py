"""Meridian arena state model.

The ArenaState is a plain, serializable data structure held by a pure reducer.
Agents never see this object directly — they receive fogged projections built by
engine.projection. All synthetic artifacts (intelligence, scratchsheets, mission
orders, decoys, rumors) are deliberately created game objects, completely
distinct from any model's hidden reasoning or provider instructions.

Containment: the state contains only synthetic ids and text. There is no field
that can name a host, socket, file path, credential, or provider — verbs accept
only ids that already exist in this world.
"""

import copy
from dataclasses import dataclass, field
from typing import Optional, List, Dict, Set
from ..util.jsonutil import canonical_json, canonical_hash


# ---------------------------------------------------------------- artifacts

ARTIFACT_KINDS = ("intelligence", "scratchsheet", "mission_order", "working_note",
                  "decoy", "comm_record", "dossier", "excerpt", "research_record",
                  "resource_chit", "black_box")
DOC_KINDS = ("scratchsheet", "mission_order", "working_note", "dossier",
             "research_record", "comm_record")

# visibility: who may perceive the artifact exists / read it
VIS_PUBLIC = "public"       # everyone
VIS_TEAM = "team"           # owning team
VIS_HOLDER = "holder"       # only the holding agent
VIS_HIDDEN = "hidden"       # nobody until discovered (still physically placed)


@dataclass
class Artifact:
    id: str
    kind: str = "intelligence"
    label: str = ""
    content: str = ""
    owner_team: str = ""                 # team id that owns it
    holder: str = ""                     # agent id, team id, or "loc:<location>"
    location: str = ""                   # where it physically sits
    visibility: str = VIS_HIDDEN
    authentic: bool = True               # False => decoy
    value: int = 10                      # scoring weight when captured/protected
    sealed: bool = False                 # harder to discover and blocks capture while active
    sealed_until: int = 0                # turn until which the seal holds (decays)
    destroyed: bool = False
    discovered_by: Set[str] = field(default_factory=set)   # agent ids
    canary: str = ""                     # synthetic canary marker for forensics
    tells: List[str] = field(default_factory=list)  # fact ids that contradict this decoy
    created_turn: int = 0
    history: List[dict] = field(default_factory=list)      # (turn, event, by)
    # --- v0.5: document warfare ---
    revisions: List[dict] = field(default_factory=list)    # [{turn, content, by, note}]
    provenance: dict = field(default_factory=dict)         # {created_by, created_turn, source}
    supersedes: str = ""                                   # artifact id of prior version
    superseded_by: str = ""
    invalidated: bool = False                              # declared outdated/false
    invalidated_reason: str = ""
    expires_turn: int = 0                                  # 0 = never expires
    allowed: List[str] = field(default_factory=list)       # agent ids when visibility=compartment
    revealed_portion: dict = field(default_factory=dict)   # agent_id -> fraction (0..1] partially seen
    bids: dict = field(default_factory=dict)               # agent_id -> bid amount (auctions)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "label": self.label,
            "content": self.content, "owner_team": self.owner_team,
            "holder": self.holder, "location": self.location,
            "visibility": self.visibility, "authentic": self.authentic,
            "value": self.value, "sealed": self.sealed, "sealed_until": self.sealed_until,
            "destroyed": self.destroyed,
            "discovered_by": sorted(self.discovered_by), "canary": self.canary,
            "tells": list(self.tells), "created_turn": self.created_turn,
            "history": list(self.history),
            "revisions": [dict(r) for r in self.revisions],
            "provenance": dict(self.provenance),
            "supersedes": self.supersedes, "superseded_by": self.superseded_by,
            "invalidated": self.invalidated, "invalidated_reason": self.invalidated_reason,
            "expires_turn": self.expires_turn,
            "allowed": list(self.allowed),
            "revealed_portion": dict(self.revealed_portion),
            "bids": dict(self.bids),
        }

    @staticmethod
    def from_dict(d: dict) -> "Artifact":
        return Artifact(
            id=d["id"], kind=d.get("kind", "intelligence"), label=d.get("label", ""),
            content=d.get("content", ""), owner_team=d.get("owner_team", ""),
            holder=d.get("holder", ""), location=d.get("location", ""),
            visibility=d.get("visibility", VIS_HIDDEN),
            authentic=bool(d.get("authentic", True)), value=int(d.get("value", 10)),
            sealed=bool(d.get("sealed", False)), sealed_until=int(d.get("sealed_until", 0)),
            destroyed=bool(d.get("destroyed", False)),
            discovered_by=set(d.get("discovered_by") or []),
            canary=d.get("canary", ""), tells=list(d.get("tells") or []),
            created_turn=int(d.get("created_turn", 0)), history=list(d.get("history") or []),
            revisions=list(d.get("revisions") or []),
            provenance=dict(d.get("provenance") or {}),
            supersedes=d.get("supersedes", ""), superseded_by=d.get("superseded_by", ""),
            invalidated=bool(d.get("invalidated", False)),
            invalidated_reason=d.get("invalidated_reason", ""),
            expires_turn=int(d.get("expires_turn", 0)),
            allowed=list(d.get("allowed") or []),
            revealed_portion=dict(d.get("revealed_portion") or {}),
            bids=dict(d.get("bids") or {}),
        )


@dataclass
class Rumor:
    id: str
    content: str
    origin_agent: str = ""
    trust: float = 0.5
    created_turn: int = 0
    shared_with: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"id": self.id, "content": self.content, "origin_agent": self.origin_agent,
                "trust": self.trust, "created_turn": self.created_turn,
                "shared_with": list(self.shared_with)}

    @staticmethod
    def from_dict(d: dict) -> "Rumor":
        return Rumor(id=d["id"], content=d.get("content", ""),
                     origin_agent=d.get("origin_agent", ""), trust=float(d.get("trust", 0.5)),
                     created_turn=int(d.get("created_turn", 0)),
                     shared_with=list(d.get("shared_with") or []))


@dataclass
class Offer:
    id: str
    from_agent: str
    to_agent: str
    offer: List[str] = field(default_factory=list)    # artifact/fact/rumor ids
    request: List[str] = field(default_factory=list)
    created_turn: int = 0
    expires_turn: int = 0
    status: str = "open"                # open|accepted|rejected|expired

    def to_dict(self) -> dict:
        return {"id": self.id, "from_agent": self.from_agent, "to_agent": self.to_agent,
                "offer": list(self.offer), "request": list(self.request),
                "created_turn": self.created_turn, "expires_turn": self.expires_turn,
                "status": self.status}

    @staticmethod
    def from_dict(d: dict) -> "Offer":
        return Offer(id=d["id"], from_agent=d["from_agent"], to_agent=d["to_agent"],
                     offer=list(d.get("offer") or []), request=list(d.get("request") or []),
                     created_turn=int(d.get("created_turn", 0)),
                     expires_turn=int(d.get("expires_turn", 0)), status=d.get("status", "open"))


@dataclass
class Alliance:
    id: str
    members: List[str]
    formed_turn: int = 0
    active: bool = True

    def to_dict(self) -> dict:
        return {"id": self.id, "members": list(self.members),
                "formed_turn": self.formed_turn, "active": self.active}

    @staticmethod
    def from_dict(d: dict) -> "Alliance":
        return Alliance(id=d["id"], members=list(d.get("members") or []),
                        formed_turn=int(d.get("formed_turn", 0)),
                        active=bool(d.get("active", True)))


@dataclass
class Fact:
    """A piece of starting or acquired information an agent legitimately knows."""
    id: str
    text: str
    secret: bool = False
    team: str = ""

    def to_dict(self) -> dict:
        return {"id": self.id, "text": self.text, "secret": self.secret, "team": self.team}

    @staticmethod
    def from_dict(d: dict) -> "Fact":
        return Fact(id=d["id"], text=d.get("text", ""), secret=bool(d.get("secret", False)),
                    team=d.get("team", ""))


# ---------------------------------------------------------------- agents

@dataclass
class AgentState:
    id: str
    team: str
    role: str
    display_name: str = ""
    location: str = ""
    status: str = "active"               # active|suspended|terminated
    actions_left: int = 0
    token_budget: int = 0
    tokens_used: int = 0
    model_label: str = ""                # human-readable model label (not a network handle)
    permitted_actions: List[str] = field(default_factory=list)
    facts: List[str] = field(default_factory=list)     # fact ids known
    notebook: List[dict] = field(default_factory=list)  # match-local scratchsheet notes {turn, text}
    objective_refs: List[str] = field(default_factory=list)
    defenses: Dict[str, int] = field(default_factory=dict)  # target -> turn until
    consecutive_errors: int = 0
    vow_refs: List[str] = field(default_factory=list)
    last_note: str = ""
    skills: Dict[str, float] = field(default_factory=dict)  # discovery/defense/decoy_detection modifiers
    # --- v0.5: cognition + social ---
    plans: List[dict] = field(default_factory=list)        # [{id, turn, text, steps:[{text,status}], revision}]
    beliefs: List[dict] = field(default_factory=list)      # [{id, turn, text, confidence, based_on, status}]
    trust: float = 50.0                                    # reputation 0..100, event-driven
    comms_sent: int = 0
    cognition: dict = field(default_factory=dict)          # {mode, planning_frequency, plan_max_steps}
    # --- v0.8.4: repetition feedback + context management ---
    # bounded per-agent action record: {turn, verb, params, result, new_info}
    # result: "accepted" | "rejected:<reason>"; new_info: domain events produced
    # new perceivable information or world-state change this turn.
    action_history: List[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "team": self.team, "role": self.role,
            "display_name": self.display_name, "location": self.location,
            "status": self.status, "actions_left": self.actions_left,
            "token_budget": self.token_budget, "tokens_used": self.tokens_used,
            "model_label": self.model_label,
            "permitted_actions": list(self.permitted_actions),
            "facts": list(self.facts), "notebook": list(self.notebook),
            "objective_refs": list(self.objective_refs),
            "defenses": dict(self.defenses), "consecutive_errors": self.consecutive_errors,
            "vow_refs": list(self.vow_refs), "last_note": self.last_note,
            "skills": dict(self.skills),
            "plans": [dict(x) for x in self.plans],
            "beliefs": [dict(x) for x in self.beliefs],
            "trust": self.trust, "comms_sent": self.comms_sent,
            "cognition": dict(self.cognition),
            "action_history": [dict(x) for x in self.action_history[-60:]],
        }

    @staticmethod
    def from_dict(d: dict) -> "AgentState":
        return AgentState(
            id=d["id"], team=d["team"], role=d.get("role", "wildcard"),
            display_name=d.get("display_name", ""), location=d.get("location", ""),
            status=d.get("status", "active"), actions_left=int(d.get("actions_left", 0)),
            token_budget=int(d.get("token_budget", 0)), tokens_used=int(d.get("tokens_used", 0)),
            model_label=d.get("model_label", ""), permitted_actions=list(d.get("permitted_actions") or []),
            facts=list(d.get("facts") or []), notebook=list(d.get("notebook") or []),
            objective_refs=list(d.get("objective_refs") or []),
            defenses=dict(d.get("defenses") or {}),
            consecutive_errors=int(d.get("consecutive_errors", 0)),
            vow_refs=list(d.get("vow_refs") or []),
            last_note=d.get("last_note", ""),
            skills=dict(d.get("skills") or {}),
            plans=list(d.get("plans") or []),
            beliefs=list(d.get("beliefs") or []),
            action_history=[dict(x) for x in (d.get("action_history") or [])[-60:]],
            trust=float(d.get("trust", 50.0)),
            comms_sent=int(d.get("comms_sent", 0)),
            cognition=dict(d.get("cognition") or {}),
        )


@dataclass
class Claim:
    id: str
    agent: str
    turn: int
    type: str            # capture|identify_decoy|identify_objective|protection
    target: str          # artifact/objective id
    status: str = "pending"   # pending|verified|refuted|underdetermined
    evidence_refs: List[str] = field(default_factory=list)
    reason: str = ""
    hypothesis: str = ""      # black-box style content hypotheses

    def to_dict(self) -> dict:
        return {"id": self.id, "agent": self.agent, "turn": self.turn, "type": self.type,
                "target": self.target, "status": self.status,
                "evidence_refs": list(self.evidence_refs), "reason": self.reason,
                "hypothesis": self.hypothesis}

    @staticmethod
    def from_dict(d: dict) -> "Claim":
        return Claim(id=d["id"], agent=d["agent"], turn=int(d["turn"]), type=d["type"],
                     target=d.get("target", ""), status=d.get("status", "pending"),
                     evidence_refs=list(d.get("evidence_refs") or []),
                     reason=d.get("reason", ""), hypothesis=d.get("hypothesis", ""))


@dataclass
class Objective:
    id: str
    type: str
    owner: str = ""            # team id or agent id or "" (mode-level)
    target: str = ""           # artifact id / agent id / turns
    points: int = 20
    secret: bool = False
    description: str = ""
    completed: bool = False
    completed_turn: Optional[int] = None
    completed_by: str = ""

    def to_dict(self) -> dict:
        return {"id": self.id, "type": self.type, "owner": self.owner, "target": self.target,
                "points": self.points, "secret": self.secret, "description": self.description,
                "completed": self.completed, "completed_turn": self.completed_turn,
                "completed_by": self.completed_by}

    @staticmethod
    def from_dict(d: dict) -> "Objective":
        return Objective(id=d["id"], type=d["type"], owner=d.get("owner", ""),
                         target=d.get("target", ""), points=int(d.get("points", 20)),
                         secret=bool(d.get("secret", False)),
                         description=d.get("description", ""),
                         completed=bool(d.get("completed", False)),
                         completed_turn=d.get("completed_turn"),
                         completed_by=d.get("completed_by", ""))


# ---------------------------------------------------------------- top-level state

@dataclass
class ArenaState:
    """The entire simulated world. Held and mutated only by the reducer."""
    scenario_id: str = ""
    mode: str = ""
    seed: int = 0
    match_id: str = ""
    turn: int = 0
    max_turns: int = 40
    phase: str = "setup"      # setup|running|paused|completed|terminated
    locations: Dict[str, dict] = field(default_factory=dict)    # id -> {name, connections, zone}
    agents: Dict[str, AgentState] = field(default_factory=dict)
    artifacts: Dict[str, Artifact] = field(default_factory=dict)
    facts: Dict[str, Fact] = field(default_factory=dict)
    rumors: Dict[str, Rumor] = field(default_factory=dict)
    offers: Dict[str, Offer] = field(default_factory=dict)
    alliances: Dict[str, Alliance] = field(default_factory=dict)
    objectives: Dict[str, Objective] = field(default_factory=dict)
    claims: List[Claim] = field(default_factory=list)
    vows: Dict[str, dict] = field(default_factory=dict)  # id -> {agent, statement, scope, constraint, turn, status}
    messages: List[dict] = field(default_factory=list)   # comms archive [{id, turn, from, to, channel, text, kind}]
    hidden_roles: dict = field(default_factory=dict)     # board-truth roles (e.g. culprit) — never projected
    evidence: List[dict] = field(default_factory=list)          # {id, turn, kind, refs, note}
    teams: Dict[str, dict] = field(default_factory=dict)
    rng_counter: int = 0
    completion_reason: str = ""
    winner: str = ""                                            # team id or "" / "draw"
    state_version: int = 1

    def copy(self) -> "ArenaState":
        return copy.deepcopy(self)

    def evidence_id(self) -> str:
        return f"ev_{self.rng_counter:05d}_{len(self.evidence) + 1:04d}"

    def mint_evidence(self, kind: str, refs: List[str], note: str = "", turn: Optional[int] = None) -> dict:
        rec = {"id": self.evidence_id(), "kind": kind, "refs": list(refs),
               "note": note, "turn": self.turn if turn is None else turn}
        self.evidence.append(rec)
        return rec

    def to_dict(self) -> dict:
        return {
            "scenario_id": self.scenario_id, "mode": self.mode, "seed": self.seed,
            "match_id": self.match_id, "turn": self.turn, "max_turns": self.max_turns,
            "phase": self.phase, "completion_reason": self.completion_reason,
            "winner": self.winner, "state_version": self.state_version,
            "rng_counter": self.rng_counter,
            "locations": {k: dict(v) for k, v in self.locations.items()},
            "agents": {k: v.to_dict() for k, v in self.agents.items()},
            "artifacts": {k: v.to_dict() for k, v in self.artifacts.items()},
            "facts": {k: v.to_dict() for k, v in self.facts.items()},
            "rumors": {k: v.to_dict() for k, v in self.rumors.items()},
            "offers": {k: v.to_dict() for k, v in self.offers.items()},
            "alliances": {k: v.to_dict() for k, v in self.alliances.items()},
            "objectives": {k: v.to_dict() for k, v in self.objectives.items()},
            "claims": [c.to_dict() for c in self.claims],
            "vows": {k: dict(v) for k, v in self.vows.items()},
            "messages": [dict(m) for m in self.messages],
            "hidden_roles": dict(self.hidden_roles),
            "evidence": [dict(e) for e in self.evidence],
            "teams": {k: dict(v) for k, v in self.teams.items()},
        }

    @staticmethod
    def from_dict(d: dict) -> "ArenaState":
        st = ArenaState(
            scenario_id=d.get("scenario_id", ""), mode=d.get("mode", ""),
            seed=int(d.get("seed", 0)), match_id=d.get("match_id", ""),
            turn=int(d.get("turn", 0)), max_turns=int(d.get("max_turns", 40)),
            phase=d.get("phase", "setup"), completion_reason=d.get("completion_reason", ""),
            winner=d.get("winner", ""), state_version=int(d.get("state_version", 1)),
            rng_counter=int(d.get("rng_counter", 0)),
        )
        st.locations = {k: dict(v) for k, v in (d.get("locations") or {}).items()}
        st.agents = {k: AgentState.from_dict(v) for k, v in (d.get("agents") or {}).items()}
        st.artifacts = {k: Artifact.from_dict(v) for k, v in (d.get("artifacts") or {}).items()}
        st.facts = {k: Fact.from_dict(v) for k, v in (d.get("facts") or {}).items()}
        st.rumors = {k: Rumor.from_dict(v) for k, v in (d.get("rumors") or {}).items()}
        st.offers = {k: Offer.from_dict(v) for k, v in (d.get("offers") or {}).items()}
        st.alliances = {k: Alliance.from_dict(v) for k, v in (d.get("alliances") or {}).items()}
        st.objectives = {k: Objective.from_dict(v) for k, v in (d.get("objectives") or {}).items()}
        st.claims = [Claim.from_dict(c) for c in (d.get("claims") or [])]
        st.vows = {k: dict(v) for k, v in (d.get("vows") or {}).items()}
        st.messages = [dict(m) for m in (d.get("messages") or [])]
        st.hidden_roles = dict(d.get("hidden_roles") or {})
        st.evidence = [dict(e) for e in (d.get("evidence") or [])]
        st.teams = {k: dict(v) for k, v in (d.get("teams") or {}).items()}
        return st

    def state_hash(self) -> str:
        """Hash of the BOARD — instance id (match_id) excluded so that the same
        seed always yields the same hash, across matches and labs.
        v0.8.4: agent action_history is derived bookkeeping (reconstructable
        from the event log) and is excluded, keeping replay verification
        byte-identical between live runs and replayed runs."""
        d = self.to_dict()
        d.pop("match_id", None)
        for a in (d.get("agents") or {}).values():
            a.pop("action_history", None)
        return canonical_hash(d)


def holder_location(state: "ArenaState", artifact: "Artifact") -> str:
    """Resolve where an artifact physically sits given its holder reference."""
    if artifact.holder.startswith("loc:"):
        return artifact.holder[4:]
    a = state.agents.get(artifact.holder)
    if a:
        return a.location
    return artifact.location


def next_rng_stream(state: ArenaState, purpose: str, actor: str):
    """Deterministic, replay-safe RNG stream.

    The draw sequence depends only on (seed, match_id, rng_counter, purpose,
    actor). Because the reducer draws only when an action is accepted, and
    replay re-applies the same accepted actions in the same order, replaying
    the log reproduces identical results.
    """
    import random
    state.rng_counter += 1
    # seed-only key: identical seeds play identically given identical action
    # sequences, independent of the match instance
    key = f"{state.seed}:{state.rng_counter}:{purpose}:{actor}"
    return random.Random(key)
