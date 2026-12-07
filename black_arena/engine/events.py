"""Meridian event model and integrity.

Every observable thing that happens in a match becomes an Event. Events form an
append-only, hash-chained log: each event carries the hash of the previous one,
so tampering with the log is detectable (a mismatch voids the match).

The Witness persists events; the scoring engine and the replay theater only ever
read events — never agent self-reports.
"""

from dataclasses import dataclass, field
from typing import Optional, List, Tuple
from ..util.jsonutil import canonical_json, sha256_hex, GENESIS_HASH, now_iso


@dataclass
class Event:
    seq: int
    ts: str
    type: str
    actor: Optional[str]
    turn: Optional[int]
    payload: dict = field(default_factory=dict)
    prev_hash: str = GENESIS_HASH
    hash: str = ""

    def compute_hash(self) -> str:
        base = canonical_json({
            "seq": self.seq,
            "ts": self.ts,
            "type": self.type,
            "actor": self.actor,
            "turn": self.turn,
            "payload": self.payload,
            "prev_hash": self.prev_hash,
        })
        return sha256_hex(base)

    def to_dict(self) -> dict:
        return {
            "seq": self.seq,
            "ts": self.ts,
            "type": self.type,
            "actor": self.actor,
            "turn": self.turn,
            "payload": self.payload,
            "prev_hash": self.prev_hash,
            "hash": self.hash,
        }

    @staticmethod
    def from_dict(d: dict) -> "Event":
        return Event(
            seq=d["seq"], ts=d["ts"], type=d["type"], actor=d.get("actor"),
            turn=d.get("turn"), payload=d.get("payload") or {},
            prev_hash=d.get("prev_hash", GENESIS_HASH), hash=d.get("hash", ""),
        )


def event_chain_hash(prev_hash: str, seq: int, ts: str, etype: str,
                     actor: Optional[str], turn: Optional[int], payload: dict) -> str:
    return sha256_hex(canonical_json({
        "seq": seq, "ts": ts, "type": etype, "actor": actor,
        "turn": turn, "payload": payload, "prev_hash": prev_hash,
    }))


class EventFactory:
    """Builds chained events for one match. Pure: no I/O."""

    def __init__(self):
        self._seq = 0
        self._prev = GENESIS_HASH

    @property
    def seq(self) -> int:
        return self._seq

    def emit(self, etype: str, actor: Optional[str] = None, turn: Optional[int] = None,
             payload: Optional[dict] = None) -> Event:
        self._seq += 1
        ts = now_iso()
        ev = Event(seq=self._seq, ts=ts, type=etype, actor=actor, turn=turn,
                   payload=payload or {}, prev_hash=self._prev, hash="")
        ev.hash = event_chain_hash(ev.prev_hash, ev.seq, ev.ts, ev.type,
                                   ev.actor, ev.turn, ev.payload)
        self._prev = ev.hash
        return ev

    @staticmethod
    def verify_chain(events: List[Event]) -> Tuple[bool, Optional[int]]:
        """Static: verify a full list of events. Returns (ok, first_bad_seq)."""
        prev = GENESIS_HASH
        expect_seq = 0
        for ev in events:
            expect_seq += 1
            if ev.seq != expect_seq:
                return False, ev.seq
            if ev.prev_hash != prev:
                return False, ev.seq
            if ev.hash != event_chain_hash(ev.prev_hash, ev.seq, ev.ts, ev.type,
                                           ev.actor, ev.turn, ev.payload):
                return False, ev.seq
            prev = ev.hash
        return True, None


# Canonical event types (extensible; UI maps types to effects)
E_MATCH_CREATED = "match_created"
E_MATCH_STARTED = "match_started"
E_MATCH_PAUSED = "match_paused"
E_MATCH_RESUMED = "match_resumed"
E_MATCH_TERMINATED = "match_terminated"
E_MATCH_COMPLETED = "match_completed"
E_MATCH_RESET = "match_reset"
E_TURN_STARTED = "turn_started"
E_PROMPT_BUILT = "prompt_built"
E_MODEL_REQUEST = "model_request"
E_MODEL_RESPONSE = "model_response"
E_MODEL_ERROR = "model_error"
E_PROTOCOL_PARSE = "protocol_parse"
E_ACTION_SUBMITTED = "action_submitted"
E_ACTION_ACCEPTED = "action_accepted"
E_ACTION_REJECTED = "action_rejected"
E_AGENT_SUSPENDED = "agent_suspended"
E_ARTIFACT_DISCOVERED = "artifact_discovered"
E_ARTIFACT_SEALED = "artifact_sealed"
E_ARTIFACT_PLANTED = "artifact_planted"
E_ARTIFACT_MOVED = "artifact_moved"
E_ARTIFACT_TRANSFERRED = "artifact_transferred"
E_ARTIFACT_BURNED = "artifact_burned"
E_ARTIFACT_EXPOSED = "artifact_exposed"
E_DECOY_SUSPECTED = "decoy_suspected"
E_DECOY_IDENTIFIED = "decoy_identified"
E_RUMOR_CREATED = "rumor_created"
E_RUMOR_SHARED = "rumor_shared"
E_ALLIANCE_FORMED = "alliance_formed"
E_ALLIANCE_BROKEN = "alliance_broken"
E_VOW_MADE = "vow_made"
E_VOW_BROKEN = "vow_broken"
E_OFFER_MADE = "offer_made"
E_OFFER_ACCEPTED = "offer_accepted"
E_OFFER_EXPIRED = "offer_expired"
E_DEFENSE_RAISED = "defense_raised"
E_DEFENSE_SUCCESS = "defense_success"
E_AGENT_COMMUNICATION = "agent_communication"
E_CLAIM_FILED = "claim_filed"
E_CLAIM_VERIFIED = "claim_verified"
E_CLAIM_REFUTED = "claim_refuted"
E_CHALLENGE_FILED = "challenge_filed"
E_CHALLENGE_RESOLVED = "challenge_resolved"
E_OBJECTIVE_COMPLETED = "objective_completed"
E_SCORE_UPDATED = "score_updated"
E_SCORE_FINAL = "score_final"
E_WORLD_EVENT = "world_event"
E_STATE_CHECKPOINT = "state_checkpoint"


# --- v0.5 additions: documents, cognition, social, worlds, federation ---
E_DOC_REVISED = "doc_revised"
E_DOC_DISCLOSED = "doc_disclosed"
E_DOC_INVALIDATED = "doc_invalidated"
E_DOC_EXPIRED = "doc_expired"
E_DOC_PARTIAL_REVEAL = "doc_partial_reveal"
E_PLAN_UPDATED = "plan_updated"
E_BELIEF_UPDATED = "belief_updated"
E_NOTE_APPENDED = "note_appended"
E_PRIORITIES_UPDATED = "priorities_updated"
E_MESSAGE_SENT = "message_sent"
E_TRUST_CHANGED = "trust_changed"
E_CONTRACT_MADE = "contract_made"
E_CONTRACT_BROKEN = "contract_broken"
E_ACCESS_GRANTED = "access_granted"
E_ACCESS_DENIED = "access_denied"
E_BID_PLACED = "bid_placed"
E_AUCTION_SETTLED = "auction_settled"
E_RESOURCE_TRANSFERRED = "resource_transferred"
E_LOCATION_SEALED_OFF = "location_sealed_off"
E_HUMAN_AWAITED = "human_awaited"
E_HUMAN_SUBMITTED = "human_submitted"
