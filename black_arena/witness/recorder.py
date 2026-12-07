"""The Witness — independent observation and forensic record.

The Witness never participates in competition and never influences agents: it
persists the hash-chained event log the conductor hands it, and provides
read-only forensics. Replay reads the log and never calls models again.
"""

import json
import threading
from typing import List, Optional

from ..engine.events import EventFactory, Event
from ..engine.events import E_ACTION_ACCEPTED, E_ACTION_SUBMITTED, E_WORLD_EVENT
from ..engine.scenario import build_initial_state
from ..engine.actions import Reducer
from ..engine.state import ArenaState
from ..util.jsonutil import canonical_json


class WitnessRecorder:
    """One recorder per running match. Persists events and broadcasts to SSE.

    Resume-aware: for a match continued after an interruption, the chain
    continues at the persisted seq/hash — the log never forks."""

    def __init__(self, match_id: str, db, broadcast=None, resume: bool = False):
        self.match_id = match_id
        self.db = db
        self.factory = EventFactory()
        self._emit_lock = threading.RLock()
        self.broadcast = broadcast or (lambda event_dict: None)
        if resume:
            rows = db.get_events(match_id)
            if rows:
                last = rows[-1]
                self.factory._seq = int(last["seq"])
                self.factory._prev = last["hash"]

    def emit(self, etype: str, actor: Optional[str], turn: Optional[int],
             payload: Optional[dict] = None) -> dict:
        with self._emit_lock:
            prior = self.factory._seq, self.factory._prev
            ev = self.factory.emit(etype, actor=actor, turn=turn, payload=payload or {})
            try:
                self.db.append_event(self.match_id, ev)
            except Exception:
                self.factory._seq, self.factory._prev = prior
                raise
            d = ev.to_dict()
            self.broadcast({"match_id": self.match_id, **d})
            return d

    @property
    def seq(self) -> int:
        return self.factory.seq

    def export_jsonl(self, match_id: str) -> str:
        events = self.db.get_events(match_id)
        return "\n".join(canonical_json(e) for e in events)


def verify_log(db, match_id: str) -> dict:
    """Verify the hash chain of a persisted match log. Tampering voids the match."""
    events = db.get_events(match_id)
    ok, bad = EventFactory.verify_chain([Event.from_dict(e) for e in events])
    return {"match_id": match_id, "events": len(events), "intact": ok,
            "first_bad_seq": bad,
            "verdict": "log intact" if ok else "hash mismatch — match voided"}


def apply_campaign_reputation(state, config):
    """Apply the persisted initial trust values identically in live and replay."""
    reputation = (config or {}).get("campaign_reputation") or {}
    for agent in state.agents.values():
        if agent.team in reputation:
            agent.trust = float(reputation[agent.team])


def replay_match(db, match_id: str, include_states: bool = True) -> dict:
    """Reconstruct the recorded arena state by re-applying accepted actions.

    Replay is deterministic: the same scenario seed and the same accepted-action
    sequence reproduce identical state hashes. No model is called. This is NOT
    a resampling of model behavior — a resampled comparison run is Twin Forge,
    a different kind of result, badged separately.
    """
    match = db.get_match(match_id)
    if not match:
        return {"error": f"unknown match '{match_id}'"}
    snapshot = (match.get("config") or {}).get("scenario_snapshot")
    scenario = {"definition": snapshot} if snapshot is not None else db.get_scenario(match["scenario_id"])
    if not scenario:
        return {"error": f"scenario '{match['scenario_id']}' missing"}
    doc = scenario["definition"]
    # v0.8.4: replay must honor the MATCH's authoritative seed (the conductor
    # overrides the scenario default with the operator-requested seed before
    # building state) and the validated deliberate role reversal — otherwise
    # any explicitly seeded or reversed match shows a false replay divergence.
    if match.get("seed") is not None:
        doc = {**doc, "seed": int(match["seed"])}
    mcfg = match.get("config") or {}
    if isinstance(mcfg, str):
        import json as _json
        try:
            mcfg = _json.loads(mcfg or "{}")
        except Exception:
            mcfg = {}
    if mcfg.get("role_reversal"):
        from ..engine.scenario import apply_role_reversal
        doc = apply_role_reversal(doc)

    from ..engine.scenario import resolve_effective_scenario, validate_scenario
    doc = validate_scenario(resolve_effective_scenario(doc, match.get("roster") or {}))
    state = build_initial_state(doc, match_id)
    apply_campaign_reputation(state, mcfg)
    state.phase = "running"

    events = db.get_events(match_id)
    integrity = EventFactory.verify_chain([Event.from_dict(e) for e in events])

    checkpoints = []
    mismatches = []
    for ev in events:
        et, payload, actor, turn = ev["type"], ev["payload"] or {}, ev["actor"], ev["turn"]
        if et == "turn_started":
            state.turn = int(payload.get("turn") or 0)
        elif et == "model_response":
            # token accounting is a conductor side effect; replay re-applies it
            ag = state.agents.get(ev.get("actor") or "")
            if ag is not None:
                usage = payload.get("usage") or {}
                ag.tokens_used += int((payload.get("budget") or {}).get("accounted_tokens", usage.get("total_tokens", 0)) or 0)
        elif et == E_ACTION_ACCEPTED:
            state, accepted, err, _ = Reducer.submit(
                state, payload.get("actor") or actor or "system",
                payload.get("verb", ""), payload.get("params") or {},
                is_system=(payload.get("actor") or actor) == "system")
            if not accepted:
                mismatches.append({"seq": ev["seq"], "reason": f"recorded accepted action now rejects: {err}"})
        elif et == E_WORLD_EVENT:
            # v0.8.3: tolerate unknown world-event kinds — the reducer signals
            # them with extra elements; replay only needs the state
            res = Reducer.apply_world_event(state, payload.get("kind", "scenery"),
                                            payload.get("data") or {})
            state = res[0]
        elif et in ("match_completed", "match_terminated"):
            # apply recorded match-end metadata so the rebuilt state matches the
            # state the conductor hashed at completion time
            if "completed" in et:
                state.phase = "completed"
            else:
                state.phase = "terminated"
            state.completion_reason = payload.get("reason", "")
            state.winner = payload.get("winner") or ""
            recorded_hash = (payload or {}).get("state_hash")
            if recorded_hash and recorded_hash != state.state_hash():
                mismatches.append({"seq": ev["seq"], "reason": "final state hash mismatch"})
        if et in (E_ACTION_ACCEPTED, E_WORLD_EVENT):
            if include_states and len(checkpoints) < 400:
                checkpoints.append({"seq": ev["seq"], "turn": state.turn,
                                    "state_hash": state.state_hash(),
                                    "state": state.to_dict()})
    return {
        "match_id": match_id,
        "mode": match.get("mode"),
        "scenario_id": match.get("scenario_id"),
        "seed": match.get("seed"),
        "kind": match.get("kind", "live"),
        "log_integrity": {"intact": integrity[0], "first_bad_seq": integrity[1]},
        "replay_integrity": {"mismatches": mismatches,
                             "verdict": "replay matches recorded log"
                             if not mismatches else "REPLAY DIVERGENCE — engine changed?"},
        "checkpoints": checkpoints,
        "final_state": state.to_dict(),
        "final_state_hash": state.state_hash(),
    }


def _apply_roster_to_state(state: ArenaState, doc: dict, roster: dict):
    """Ensure replay uses the same agent set the live match used."""
    from ..engine.state import AgentState
    effective = _effective_agents(doc, roster)
    state.agents = {}
    for ag in effective:
        budget = ag.get("budget") or {}
        state.agents[ag["id"]] = AgentState(
            id=ag["id"], team=ag["team"], role=ag.get("role", "wildcard"),
            display_name=ag.get("display_name", ag["id"]),
            location=ag["start_location"], status="active",
            actions_left=int(budget.get("actions", 40)),
            token_budget=int(budget.get("tokens", 40000)),
            permitted_actions=list(ag.get("permitted_actions") or []),
            facts=list(ag.get("information") or []),
            objective_refs=list(ag.get("objectives") or []),
            skills=dict(ag.get("skills") or {}),
            model_label=ag.get("model_label", ""),
        )


def _effective_agents(doc: dict, roster: dict) -> list:
    """Merge scenario agents with roster overrides (same logic as conductor)."""
    from ..engine.scenario import resolve_effective_scenario
    eff = resolve_effective_scenario(doc, roster)
    return eff.get("agents") or []
