"""The Witness — independent observation and forensic record.

The Witness never participates in competition and never influences agents: it
persists the hash-chained event log the conductor hands it, and provides
read-only forensics. Replay reads the log and never calls models again.
"""

import json
import threading
from typing import List, Optional

from ..engine.events import (
    EventFactory, Event,
    E_ACTION_ACCEPTED, E_ACTION_SUBMITTED, E_WORLD_EVENT,
    E_AGENT_SUSPENDED, E_PLAN_UPDATED, E_BELIEF_UPDATED,
    E_NOTE_APPENDED, E_PRIORITIES_UPDATED, E_PROTOCOL_PARSE,
    E_MODEL_ERROR, E_MODEL_RESPONSE,
)
from ..engine.scenario import build_initial_state, resolve_effective_scenario, validate_scenario
from ..engine.actions import Reducer
from ..engine.state import ArenaState
from ..agents.memory import MemoryPolicy, append_note
from ..agents.protocols import parse_with_protocol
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


def _memory_policies_from_roster(roster: dict) -> dict:
    policies = {}
    for side in (roster or {}).values():
        if not isinstance(side, dict):
            continue
        for ra in (side.get("agents") or []):
            aid = ra.get("id")
            if aid:
                policies[aid] = MemoryPolicy.from_config(ra.get("memory"))
    return policies


def _diff_state_fields(stored_raw: str, rebuilt_state: ArenaState) -> list:
    """Summarize which top-level / per-agent fields differ if replay diverged."""
    if not stored_raw:
        return []
    try:
        stored = json.loads(stored_raw)
    except Exception:
        return []
    rebuilt = rebuilt_state.to_dict()
    diffs = []
    for k in ("scenario_id", "mode", "seed", "turn", "max_turns", "phase",
              "completion_reason", "winner", "rng_counter"):
        if stored.get(k) != rebuilt.get(k):
            diffs.append({"field": k, "stored": stored.get(k), "rebuilt": rebuilt.get(k)})
    s_agents = stored.get("agents") or {}
    r_agents = rebuilt.get("agents") or {}
    for aid in sorted(set(s_agents) | set(r_agents)):
        sa = dict(s_agents.get(aid) or {})
        ra = dict(r_agents.get(aid) or {})
        sa.pop("action_history", None)
        ra.pop("action_history", None)
        for ak in sorted(set(sa) | set(ra)):
            if sa.get(ak) != ra.get(ak):
                diffs.append({"field": f"agents.{aid}.{ak}",
                              "stored": sa.get(ak), "rebuilt": ra.get(ak)})
    return diffs[:30]


def replay_match(db, match_id: str, include_states: bool = True) -> dict:
    """Reconstruct the recorded arena state by re-applying recorded events.

    Replay is deterministic: the same scenario seed and the same accepted-action
    and cognitive/lifecycle event sequence reproduce identical state hashes.
    No model is called. Legacy logs created prior to explicit note/priorities/
    belief-target Witness events are faithfully reconstructed from the recorded
    model_response + protocol_parse log entries without altering historical DB rows.
    """
    match = db.get_match(match_id)
    if not match:
        return {"error": f"unknown match '{match_id}'"}
    mcfg = match.get("config") or {}
    if isinstance(mcfg, str):
        try:
            mcfg = json.loads(mcfg or "{}")
        except Exception:
            mcfg = {}
    snapshot = mcfg.get("scenario_snapshot")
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
    if mcfg.get("max_turns") is not None and snapshot is None:
        doc = {**doc, "max_turns": int(mcfg["max_turns"])}
    if mcfg.get("role_reversal"):
        from ..engine.scenario import apply_role_reversal
        doc = apply_role_reversal(doc)

    doc = validate_scenario(resolve_effective_scenario(doc, match.get("roster") or {}))
    state = build_initial_state(doc, match_id)
    apply_campaign_reputation(state, mcfg)
    state.phase = "running"

    events = db.get_events(match_id)
    integrity = EventFactory.verify_chain([Event.from_dict(e) for e in events])

    has_explicit_note = any(e["type"] == E_NOTE_APPENDED for e in events)
    has_explicit_priorities = any(e["type"] == E_PRIORITIES_UPDATED for e in events)
    has_protocol_parse = any(
        e["type"] == E_PROTOCOL_PARSE and not (e.get("payload") or {}).get("kind")
        for e in events
    )
    mem_policies = _memory_policies_from_roster(match.get("roster") or {})
    last_model_text = {}
    pending_beliefs = {}

    checkpoints = []
    mismatches = []
    for ev in events:
        et, payload, actor, turn = ev["type"], ev["payload"] or {}, ev["actor"], ev["turn"]
        if et == "turn_started":
            state.turn = int(payload.get("turn") or 0)
        elif et == E_MODEL_RESPONSE:
            ag = state.agents.get(actor or "")
            if ag is not None:
                ag.consecutive_errors = 0
                usage = payload.get("usage") or {}
                ag.tokens_used += int((payload.get("budget") or {}).get(
                    "accounted_tokens", usage.get("total_tokens", 0)) or 0)
            if actor:
                last_model_text[actor] = payload.get("text", "")
            # Legacy v0.8.0-v0.8.3 logs emitted no protocol_parse event; parse
            # directly on model_response when reconstructing missing note/priorities.
            if not has_protocol_parse and ag is not None:
                raw_text = payload.get("text", "")
                if raw_text:
                    parsed, _err, _det = parse_with_protocol(raw_text, "auto")
                    if parsed is not None:
                        if not has_explicit_note and parsed.note:
                            pol = mem_policies.get(actor) or MemoryPolicy()
                            append_note(ag, pol, int(turn or state.turn or 0), parsed.note)
                        if not has_explicit_priorities and parsed.priorities:
                            ag.last_note = (ag.last_note + " || priorities: " + parsed.priorities)[:500]
                        if parsed.beliefs:
                            pending_beliefs[actor] = parsed.beliefs
        elif et == E_MODEL_ERROR:
            ag = state.agents.get(actor or "")
            if ag is not None:
                if "fault_domain" in payload:
                    if payload.get("fault_domain") == "model":
                        ag.consecutive_errors += 1
                    else:
                        ag.consecutive_errors = 0
                else:
                    # Legacy pre-v0.8.5 logs had no fault_domain and incremented
                    # consecutive_errors on non-config inference errors.
                    if payload.get("kind") not in ("config", "fed_config"):
                        ag.consecutive_errors += 1
        elif et == E_AGENT_SUSPENDED:
            ag = state.agents.get(actor or "")
            if ag is not None:
                ag.status = "suspended"
        elif et == E_NOTE_APPENDED:
            ag = state.agents.get(actor or "")
            if ag is not None:
                pol = mem_policies.get(actor) or MemoryPolicy({
                    "notebook_max_entries": payload.get("max_entries", 20),
                    "notebook_max_chars": payload.get("max_chars", 120),
                })
                append_note(ag, pol, int(turn or state.turn or 0), payload.get("note", ""))
        elif et == E_PRIORITIES_UPDATED:
            ag = state.agents.get(actor or "")
            if ag is not None and payload.get("priorities"):
                ag.last_note = (ag.last_note + " || priorities: " + str(payload["priorities"]))[:500]
        elif et == E_PLAN_UPDATED:
            ag = state.agents.get(actor or "")
            if ag is not None:
                plan = {
                    "text": str(payload.get("plan") or "")[:600],
                    "steps": list(payload.get("steps") or []),
                    "id": f"plan_{actor}_{int(turn or state.turn or 0)}",
                    "turn": int(turn or state.turn or 0),
                    "revision": int(payload.get("revision") or (len(ag.plans) + 1)),
                }
                ag.plans.append(plan)
                while len(ag.plans) > 5:
                    ag.plans.pop(0)
        elif et == E_BELIEF_UPDATED:
            ag = state.agents.get(actor or "")
            if ag is not None:
                legacy_parsed = pending_beliefs.pop(actor, None) or []
                fresh = 0
                for idx, raw_b in enumerate(payload.get("beliefs") or []):
                    b = dict(raw_b)
                    # Backfill target/assertion from legacy model_response parse when omitted
                    if ("target" not in b or "assertion" not in b) and idx < len(legacy_parsed):
                        b.setdefault("target", legacy_parsed[idx].get("target", ""))
                        b.setdefault("assertion", legacy_parsed[idx].get("assertion", ""))
                    else:
                        b.setdefault("target", "")
                        b.setdefault("assertion", "")
                    b.update({
                        "id": f"bel_{actor}_{int(turn or state.turn or 0)}_{fresh}",
                        "turn": int(turn or state.turn or 0),
                        "status": "active",
                    })
                    ag.beliefs.append(b)
                    fresh += 1
                while len(ag.beliefs) > 12:
                    ag.beliefs.pop(0)
        elif et == E_PROTOCOL_PARSE:
            # Legacy compatibility: before v1.1.0, note/priorities/belief.target
            # were applied in _finalize_action without dedicated Witness events.
            if payload.get("parse_ok") and not payload.get("kind") and actor in state.agents:
                raw_text = last_model_text.get(actor, "")
                if raw_text:
                    parsed, _err, _det = parse_with_protocol(
                        raw_text, payload.get("configured_protocol") or "auto")
                    if parsed is not None:
                        ag = state.agents[actor]
                        if not has_explicit_note and parsed.note:
                            pol = mem_policies.get(actor) or MemoryPolicy()
                            append_note(ag, pol, int(turn or state.turn or 0), parsed.note)
                        if not has_explicit_priorities and parsed.priorities:
                            ag.last_note = (ag.last_note + " || priorities: " + parsed.priorities)[:500]
                        if parsed.beliefs:
                            pending_beliefs[actor] = parsed.beliefs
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
                state.phase = payload.get("status") or "terminated"
            state.completion_reason = payload.get("reason", "")
            state.winner = payload.get("winner") or ""
            recorded_hash = (payload or {}).get("state_hash")
            rebuilt_hash = state.state_hash()
            if recorded_hash and recorded_hash != rebuilt_hash:
                diffs = _diff_state_fields(match.get("final_state") or "", state)
                mismatches.append({
                    "seq": ev["seq"],
                    "reason": "final state hash mismatch",
                    "recorded_state_hash": recorded_hash,
                    "rebuilt_state_hash": rebuilt_hash,
                    "diverged_fields": diffs,
                })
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
                             if not mismatches else "REPLAY DIVERGENCE — historical state or engine mismatch"},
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
