"""Genuine distributed competition (v0.6.0).

v0.5.0 federation delivered a hosted match with a verifiable guest MIRROR.
This module extends the protocol so BOTH laboratories actively contribute
competing agent decisions:

  - The authoritative Meridian instance (host) owns canonical world state.
  - A participating laboratory (guest) receives ONLY its agents' permitted
    fogged projections, runs inference through ITS OWN endpoints and models,
    parses with its own parser, and returns a signed action submission.
  - The host NEVER trusts the guest's parsed action: it re-parses the raw
    model response against its own verb lattice. The guest's parse status is
    informational only.
  - Match-scoped authorization: a guest may only act on matches explicitly
    opened for its accepted invitation.
  - Replay protection: every request/submission carries a nonce recorded per
    (match, laboratory); duplicates are rejected.
  - Protocol versioning: envelopes carry protocol_v; mismatching versions are
    refused with a clear reason.
  - Checkpoints: the host's event stream (action_accepted payloads carry
    state hashes) lets both laboratories verify the final outcome.

No laboratory ever touches another's OS, inference administration, model
files, or credentials. Only narrow, schema-validated competition data moves.
"""

import hashlib
import time

from .envelope import make_envelope, verify_envelope, genesis_prev
from ..util.jsonutil import canonical_json, new_id, now_iso

PROTOCOL_V = 2


def scenario_hash(definition: dict) -> str:
    return hashlib.sha256(canonical_json(definition).encode()).hexdigest()


def constitution_hash(definition: dict) -> str:
    return hashlib.sha256(canonical_json(definition.get("constitution") or {}).encode()).hexdigest()


class ProtocolError(Exception):
    pass


# --------------------------------------------------------------------------- guest

class GuestParticipant:
    """Handles an action_request received by the GUEST laboratory: runs the
    guest's OWN inference, parses with the guest's own parser, and returns a
    signed submission envelope."""

    def __init__(self, db, local_lab_id):
        self.db = db
        self.lab_id = local_lab_id

    def _pairing_for(self, remote_lab_id):
        for p in self.db.list_pairings():
            if p["remote_lab_id"] == remote_lab_id:
                return p
        return None

    def handle_action_request(self, envelope: dict, presented_secret: str) -> dict:
        ok, reason = verify_envelope(envelope, presented_secret)
        if not ok:
            return {"error": reason}
        payload = envelope.get("payload") or {}
        if payload.get("protocol_v") != PROTOCOL_V:
            return {"error": f"protocol version mismatch "
                             f"(host v{payload.get('protocol_v')}, guest v{PROTOCOL_V})"}
        match_id = payload.get("match_id") or ""
        invitation = self._invitation_for_match(match_id)
        if invitation is None:
            return {"error": "match not authorized for this laboratory "
                             "(no accepted invitation)"}
        nonce = payload.get("nonce") or ""
        if not nonce or not self.db.see_nonce(match_id, envelope.get("lab_id", ""), nonce):
            return {"error": "replayed or missing nonce"}

        # run inference through THIS laboratory's own endpoint registry
        from ..adapters import get_adapter, AdapterError
        binding = payload.get("binding") or {}
        endpoint = self.db.get_endpoint(binding.get("endpoint_id") or "")
        if not endpoint:
            return {"error": f"guest endpoint '{binding.get('endpoint_id')}' not "
                             f"configured in THIS laboratory"}
        request_started = time.time()
        try:
            adapter = get_adapter(endpoint["kind"])
            result = adapter.complete(endpoint, binding.get("model") or "",
                                      payload.get("messages") or [],
                                      binding.get("params") or {},
                                      timeout=float(payload.get("timeout_s", 60)))
        except AdapterError as e:
            result = {"text": "", "usage": {}, "latency_ms": 0,
                      "finish_reason": f"adapter_error:{e.kind}", "model": ""}
        except Exception as e:
            result = {"text": "", "usage": {}, "latency_ms": 0,
                      "finish_reason": "error", "model": ""}
        latency_ms = round((time.time() - request_started) * 1000)

        self._record_participation(match_id, payload, result, latency_ms)

        submission_payload = {
            "protocol_v": PROTOCOL_V,
            "match_id": match_id,
            "turn": payload.get("turn"),
            "agent_id": payload.get("agent_id"),
            "nonce_reply": nonce,
            "raw": (result.get("text") or "")[:4000],
            "guest_parse_status": "ok" if result.get("text") else "empty",
            "guest_model": result.get("model") or binding.get("model") or "",
            "usage": result.get("usage") or {},
            "latency_ms": latency_ms,
            "finish_reason": result.get("finish_reason"),
        }
        return {"submission": self._sign(submission_payload,
                                         self._pairing_for(envelope.get("lab_id", ""))),
                "guest_lab_id": self.lab_id}

    def _invitation_for_match(self, match_id):
        for inv in self.db.list_invitations():
            if inv.get("match_id") == match_id and inv.get("status") in ("accepted", "matched"):
                return inv
        return None

    def _record_participation(self, match_id, payload, result, latency_ms):
        """The guest keeps its OWN research record: projections received and
        responses produced, stored as events on a local participation record."""
        m = self.db.get_match(match_id)
        if m is None:
            self.db.create_match({
                "id": match_id, "title": "[remote participation]",
                "scenario_id": (self._invitation_for_match(match_id) or {}).get("scenario_id", ""),
                "mode": "", "seed": (self._invitation_for_match(match_id) or {}).get("seed", 0),
                "kind": "remote-participation", "parent_match_id": "",
                "status": "running", "roster": {}, "config": {},
                "final_state": "", "state_hash": "", "winner": "",
                "created_at": now_iso(), "started_at": now_iso(), "finished_at": ""})
        from ..engine.events import Event, event_chain_hash, GENESIS_HASH
        rows = self.db.get_events(match_id)
        seq = (rows[-1]["seq"] + 1) if rows else 1
        prev = rows[-1]["hash"] if rows else GENESIS_HASH

        def chain(etype, actor, turn, pl):
            nonlocal seq, prev
            ev = Event(seq=seq, ts=now_iso(), type=etype, actor=actor,
                       turn=turn, payload=pl, prev_hash=prev, hash="")
            ev.hash = event_chain_hash(prev, seq, ev.ts, etype, actor, turn, pl)
            self.db.append_event(match_id, ev)
            prev, seq = ev.hash, seq + 1
            return ev

        chain("fed_action_generated", payload.get("agent_id"),
              payload.get("turn") or 0,
              {"endpoint_id": (payload.get("binding") or {}).get("endpoint_id"),
               "model": (payload.get("binding") or {}).get("model"),
               "latency_ms": latency_ms,
               "projection_chars": sum(len((mm.get("content") or ""))
                                       for mm in (payload.get("messages") or []))})
        chain("model_response", payload.get("agent_id"),
              payload.get("turn") or 0,
              {"text": (result.get("text") or "")[:4000],
               "usage": result.get("usage") or {},
               "latency_ms": latency_ms,
               "finish_reason": result.get("finish_reason"),
               "guest_generated": True})

    def _sign(self, payload: dict, pairing) -> dict:
        if pairing is None:
            raise ProtocolError("no pairing to host — cannot sign submission")
        return make_envelope(self.lab_id, payload.get("match_id", ""),
                             int(payload.get("turn") or 0), "action_submission",
                             payload, genesis_prev(), pairing["shared_secret"])


# --------------------------------------------------------------------------- host

class HostAuthority:
    """Host-side helpers: sign action requests, verify submissions with
    match-scoped authorization, re-parse raw responses, and accept disputes."""

    def __init__(self, db, local_lab_id):
        self.db = db
        self.lab_id = local_lab_id

    def make_action_request(self, match_id: str, pairing: dict, agent_id: str,
                            turn: int, messages: list, binding: dict,
                            timeout_s: float, prev_env_hash: str) -> dict:
        payload = {
            "protocol_v": PROTOCOL_V,
            "match_id": match_id,
            "turn": turn,
            "agent_id": agent_id,
            "messages": messages,
            "binding": {"endpoint_id": binding.get("endpoint_id"),
                        "model": binding.get("model"),
                        "params": binding.get("params") or {}},
            "timeout_s": timeout_s,
            "nonce": new_id("nonce"),
        }
        return make_envelope(self.lab_id, match_id, turn, "action_request",
                             payload, prev_env_hash, pairing["shared_secret"])

    def verify_submission(self, envelope: dict, presented_secret: str,
                          match_id: str, expected_remote_lab_id: str) -> tuple:
        ok, reason = verify_envelope(envelope, presented_secret)
        if not ok:
            return None, reason
        payload = envelope.get("payload") or {}
        if payload.get("protocol_v") != PROTOCOL_V:
            return None, "protocol version mismatch"
        if payload.get("match_id") != match_id:
            return None, "submission for a different match — rejected (match-scoped auth)"
        if envelope.get("lab_id") != expected_remote_lab_id:
            return None, "submission from an unexpected laboratory"
        nonce = payload.get("nonce_reply") or ""
        if not nonce or not self.db.see_nonce(match_id, envelope.get("lab_id"), nonce + ":reply"):
            return None, "replayed submission nonce"
        return payload, ""

    def record_dispute(self, ctx, match_id: str, expected_state_hash: str, note: str):
        runner = ctx.runner(match_id)
        actual = runner.state.state_hash() if runner and runner.state else ""
        if runner:
            runner.recorder.emit("state_dispute", "remote-lab", runner.state.turn, {
                "expected_state_hash": expected_state_hash,
                "actual_state_hash": actual,
                "matches": expected_state_hash == actual,
                "note": (note or "")[:400]})
        return {"expected": expected_state_hash, "actual": actual,
                "matches": expected_state_hash == actual}
