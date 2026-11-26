"""Universal Participant API (v0.7) — protocol v1.

Lets independently developed AI systems compete in Black Arena WITHOUT
abandoning their own orchestration framework. An external participant receives
ONLY its assigned synthetic game objectives, permitted information projection,
legal actions and resource budgets; it decides with its own architecture and
returns a structured game action. Meridian independently validates every
action against the verb lattice — an external participant can never alter its
own score, submit fabricated verified evidence, touch the referee, the
authoritative world state, the database, the filesystem, or other
participants' configuration.

Wire format (HTTP/JSON, protocol_v=1):
  Arena -> Participant: POST {contact_url}
    {"protocol_v": 1, "match_id", "turn", "agent", "nonce",
     "observation": {"projection", "objectives", "permitted_actions",
                     "budgets", "messages", "lessons"},
     "deadline_s"}
  Participant -> Arena (same response):
    {"protocol_v": 1, "nonce_reply", "action": {"verb", "params", ...},
     "meta": {...self-reported resource stats, never trusted as measured...}}

Every interaction is Witness-recorded with an explicit origin:
  observed  = Black Arena's independent record
  reported  = participant self-report (labeled, never treated as measured)
"""

import time

from ..util.jsonutil import canonical_json, new_id

PROTOCOL_V = 1.1

PARTICIPANT_TYPES = ("native_agent", "native_swarm", "external_platform",
                     "external_agent", "external_swarm", "external_mesh",
                     "hybrid", "human", "remote_laboratory")


class ParticipantError(Exception):
    pass


def build_observation(state, agent_id: str, projection: dict, budgets: dict) -> dict:
    """The ONLY competitive information an external participant receives:
    its own fogged projection, its objectives, legal verbs and budgets."""
    ag = state.agents[agent_id]
    objectives = []
    for o in state.objectives.values():
        # secret objectives for OTHER teams are never revealed
        if o.owner in ("", ag.team) or not o.secret:
            objectives.append({"id": o.id, "type": o.type, "target": o.target,
                               "points": o.points, "owner": o.owner})
    return {
        "turn": state.turn,
        "max_turns": state.max_turns,
        "phase": state.phase,
        "location": ag.location,
        "team": ag.team,
        "action_budget_left": max(0, ag.actions_left),
        "token_budget_left": max(0, (ag.token_budget or 0) - ag.tokens_used),
        "objectives": objectives,
        "permitted_actions": sorted(ag.permitted_actions or []),
        "budgets": budgets or {},
        "projection": projection,
    }


def validate_action_response(resp: dict, nonce: str) -> tuple:
    """Schema-validate an incoming participant response. Returns (action, err).
    Malformed, unauthorized, duplicated, stale and out-of-scope messages are
    rejected here — Meridian still re-validates the action semantically."""
    if not isinstance(resp, dict):
        return None, "response is not an object"
    if resp.get("protocol_v") not in (1, 1.1):
        return None, f"protocol version mismatch (got {resp.get('protocol_v')})"
    if resp.get("nonce_reply") != nonce:
        return None, "nonce mismatch — stale or replayed response"
    action = resp.get("action")
    if action is None:
        # protocol v1.1: an EXPLICIT failure report — the participant could not
        # produce a valid action (inference failure, malformed output after
        # bounded retries). This is honest and recorded; it is NOT an action.
        failure = resp.get("failure")
        if isinstance(failure, dict) and failure.get("reason"):
            return {"failure": failure}, ""
        return None, "missing structured action with a verb"
    if not isinstance(action, dict) or "verb" not in action:
        return None, "missing structured action with a verb"
    params = action.get("params")
    if params is not None and not isinstance(params, dict):
        return None, "action params must be an object"
    return {"verb": action["verb"], "params": params or {},
            "note": action.get("note"), "say": action.get("say"),
            "plan": action.get("plan"), "beliefs": action.get("beliefs"),
            "priorities": action.get("priorities")}, ""


class ExternalTurnBroker:
    """Arena-side dispatcher: delivers one observation to one external
    participant and returns its action. Records BOTH sides with explicit
    origin labels. Network failures become recorded errors — never
    fabricated actions."""

    def __init__(self, db):
        self.db = db

    def request_action(self, runner, agent_id: str, turn: int, observation: dict,
                       timeout_s: float = 45.0, attempt: int = 0) -> dict:
        from ..adapters.base import http_json, AdapterError
        binding = runner.bindings.get(agent_id) or {}
        pid = (binding.get("participant_id") or "")
        participant = self.db.get_participant(pid)
        if not participant:
            return {"error": f"participant '{pid}' is not registered",
                    "kind": "participant_missing"}
        if not participant.get("contact_url"):
            return {"error": "participant has no contact_url", "kind": "participant_config"}
        nonce = new_id("upn")
        payload = {"protocol_v": 1.1, "match_id": runner.match_id,
                   "turn": turn, "agent": agent_id, "nonce": nonce,
                   "attempt": attempt, "observation": observation,
                   "deadline_s": timeout_s}
        self.db.record_participant_event(pid, runner.match_id,
                                         "observation_delivered",
                                         {"turn": turn, "agent": agent_id,
                                          "nonce": nonce,
                                          "projection_chars": len(canonical_json(observation))})
        try:
            resp = http_json(participant["contact_url"], method="POST",
                             body=payload,
                             headers={"X-Participant-Secret": participant.get("secret") or ""},
                             timeout=timeout_s)
        except AdapterError as e:
            self.db.record_participant_event(pid, runner.match_id,
                                             "participant_failure",
                                             {"turn": turn, "error": str(e)})
            return {"error": f"participant unreachable: {e}", "kind": "participant_unreachable"}
        except Exception as e:
            self.db.record_participant_event(pid, runner.match_id,
                                             "participant_failure",
                                             {"turn": turn, "error": str(e)[:200]})
            return {"error": str(e)[:200], "kind": "participant_unreachable"}

        action, err = validate_action_response(resp, nonce)
        if isinstance(action, dict) and action.get("failure"):
            self.db.record_participant_event(pid, runner.match_id,
                                             "participant_failure_reported",
                                             {"turn": turn, "agent": agent_id,
                                              "failure": action["failure"],
                                              "meta_reported": resp.get("meta") or {}})
            return {"failure": action["failure"], "meta": resp.get("meta") or {}}
        self.db.record_participant_event(pid, runner.match_id,
                                         "action_received" if action else "action_rejected",
                                         {"turn": turn, "agent": agent_id,
                                          "reason": err,
                                          "meta_reported": resp.get("meta") or {}})
        if action is None:
            return {"error": err, "kind": "participant_invalid"}
        # participant self-reported resource stats: recorded, labeled
        # REPORTED — never merged with independently measured telemetry
        meta = resp.get("meta") or {}
        if meta:
            self.db.record_participant_event(pid, runner.match_id,
                                             "resource_report",
                                             {"turn": turn,
                                              "origin": "participant_reported",
                                              "data": meta})
        return {"action": action, "meta": meta}
