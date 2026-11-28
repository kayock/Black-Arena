"""Federation relay: outbox flusher, ingest validation, mirror matches,
and offline lab packages. Local-first: federation is OFF until a pairing is
created AND the ingest listener is explicitly enabled."""

import json
from typing import Optional

from .envelope import make_envelope, verify_envelope, genesis_prev
from ..util.jsonutil import now_iso, new_id, canonical_json
from ..engine.events import EventFactory, Event


class FederationNode:
    """Owns outbox/inbox behavior for one local laboratory instance."""

    def __init__(self, db, local_lab_id: str):
        self.db = db
        self.lab_id = local_lab_id

    # ------------------------------------------------------- outbox (send)
    def enqueue_event(self, pairings: list, match_id: str, event_dict: dict):
        for pairing in pairings:
            if pairing.get("direction") not in (None, "", "both", "send"):
                continue
            env = self._next_envelope(pairing, match_id, event_dict)
            self.db.queue_envelope(pairing["id"], match_id, int(event_dict["seq"]), env)

    def _next_envelope(self, pairing: dict, match_id: str, event_dict: dict) -> dict:
        # chain envelopes per (pairing, match)
        rows = self.db.query(
            "SELECT payload FROM fed_outbox WHERE pairing_id=? AND match_id=? "
            "ORDER BY seq DESC LIMIT 1", (pairing["id"], match_id))
        if rows:
            prev = json.loads(rows[0]["payload"]).get("env_hash", genesis_prev())
        else:
            prev = genesis_prev()
        return make_envelope(self.lab_id, match_id, int(event_dict["seq"]),
                             event_dict.get("type", "?"), event_dict,
                             prev, pairing["shared_secret"])

    def flush(self, pairing_id: str) -> dict:
        """Push pending envelopes to the remote lab. Disconnections are legal:
        failures stay pending and are retried on the next flush."""
        pairing = self.db.get_pairing(pairing_id)
        if not pairing:
            return {"error": "pairing not found"}
        sent, failed, detail = 0, 0, ""
        # drain the outbox: long matches exceed one batch
        for _round in range(100):
            batch = self.db.pending_envelopes(pairing_id, limit=100)
            if not batch:
                break
            for row in batch:
                ok, why = self._post(pairing, row["payload"])
                if ok:
                    self.db.mark_envelope(row["id"], "sent")
                    sent += 1
                else:
                    self.db.mark_envelope(row["id"], "failed")
                    failed += 1
                    detail = why
            if failed:
                break   # stop on first failing batch; retry on next flush
        return {"sent": sent, "failed": failed, "detail": detail if failed else ""}

    def _post(self, pairing: dict, envelope: dict) -> tuple:
        if not pairing.get("remote_url"):
            return False, "no remote url configured"
        from ..adapters.base import http_json, AdapterError
        try:
            resp = http_json(pairing["remote_url"].rstrip("/") + "/api/fed/ingest",
                             method="POST",
                             body={"envelope": envelope},
                             headers={"X-Lab-Secret": pairing["shared_secret"]},
                             timeout=10)
            if isinstance(resp, dict) and resp.get("accepted") is False:
                return False, str(resp.get("reason", "rejected by remote"))
            return True, ""
        except AdapterError as e:
            return False, f"{e.kind}: {e}"

    # ------------------------------------------------------- inbox (receive)
    def ingest(self, remote_lab_id: str, envelope: dict, presented_secret: str) -> dict:
        """Validate and accept one envelope. Strict order; duplicates rejected;
        signature mismatch rejected. Accepted events populate a mirror match."""
        pairing = None
        for p in self.db.list_pairings():
            if p["remote_lab_id"] == remote_lab_id:
                pairing = p
                break
        if pairing is None:
            return {"accepted": False, "reason": "unknown laboratory — no pairing"}
        if presented_secret != pairing["shared_secret"]:
            return {"accepted": False, "reason": "bad shared secret"}
        ok, reason = verify_envelope(envelope, pairing["shared_secret"])
        if not ok:
            self.db.record_inbox(remote_lab_id, envelope.get("match_id", ""),
                                 envelope.get("seq", -1), envelope, False, reason)
            return {"accepted": False, "reason": reason}

        match_id = envelope["match_id"]
        seq = int(envelope["seq"])
        seen = self.db.inbox_seen_seqs(remote_lab_id, match_id)
        if seq in seen:
            self.db.record_inbox(remote_lab_id, match_id, seq, envelope, False,
                                 "duplicate — already accepted")
            return {"accepted": False, "reason": "duplicate"}
        if seen and seq < max(seen):
            self.db.record_inbox(remote_lab_id, match_id, seq, envelope, False,
                                 "out-of-order — older than accepted sequence")
            return {"accepted": False, "reason": "out-of-order"}
        if seen and seq != max(seen) + 1:
            self.db.record_inbox(remote_lab_id, match_id, seq, envelope, False,
                                 f"gap — expected {max(seen) + 1}")
            return {"accepted": False, "reason": f"gap — expected {max(seen) + 1}"}

        event = envelope["payload"]
        self._mirror(match_id, event)
        self.db.record_inbox(remote_lab_id, match_id, seq, envelope, True, "")
        return {"accepted": True, "match_id": match_id, "seq": seq}

    def _mirror(self, match_id: str, event: dict):
        """Maintain a read-only mirror match fed by envelopes. The mirror stores
        the HOST's chained events verbatim, so integrity verification works."""
        mirror = self.db.get_match(match_id)
        if mirror is None:
            self.db.create_match({
                "id": match_id, "title": f"[mirror] {event.get('type', '?')} stream",
                "scenario_id": "", "mode": "", "seed": 0,
                "kind": "remote-mirror", "parent_match_id": "",
                "status": "running", "roster": {}, "config": {},
                "final_state": "", "state_hash": "", "winner": "",
                "created_at": now_iso(), "started_at": now_iso(), "finished_at": "",
            })
        try:
            ev = Event.from_dict(event)
            self.db.append_event(match_id, ev)
        except Exception:
            pass
        if event.get("type") in ("match_completed", "match_terminated"):
            self.db.update_match(match_id, {
                "status": event["type"].replace("match_", ""),
                "finished_at": now_iso(),
                "winner": (event.get("payload") or {}).get("winner", "")})

    # ------------------------------------------------------- offline packages
    def export_package(self, match_id: str, pairing_id: Optional[str] = None) -> dict:
        match = self.db.get_match(match_id)
        if not match:
            return {"error": "match not found"}
        scenario = self.db.get_scenario(match["scenario_id"]) if match["scenario_id"] else None
        events = self.db.get_events(match_id)
        integrity = EventFactory.verify_chain([Event.from_dict(e) for e in events])
        package = {
            "v": 1, "kind": "black-arena-lab-package",
            "lab_id": self.lab_id,
            "match": {k: v for k, v in match.items() if k != "final_state"},
            "scenario": scenario["definition"] if scenario else None,
            "events": events,
            "log_integrity": {"intact": integrity[0], "first_bad_seq": integrity[1]},
            "scores": self.db.get_scores(match_id),
            "exported_at": now_iso(),
        }
        if pairing_id:
            pairing = self.db.get_pairing(pairing_id)
            if pairing:
                package = make_envelope(self.lab_id, match_id, 0, "lab_package",
                                        package, genesis_prev(),
                                        pairing["shared_secret"])
        return package

    def import_package(self, package: dict, presented_secret: str = "",
                       pairing_id: Optional[str] = None) -> dict:
        if package.get("type") == "lab_package":
            pairing = self.db.get_pairing(pairing_id) if pairing_id else None
            secret = pairing["shared_secret"] if pairing else presented_secret
            ok, reason = verify_envelope(package, secret)
            if not ok:
                return {"error": f"package rejected: {reason}"}
            package = package["payload"]
        if package.get("kind") != "black-arena-lab-package":
            return {"error": "not a black-arena lab package"}
        # RE-VERIFY the chain ourselves: the exporter's recorded verdict is not trusted
        integrity = EventFactory.verify_chain(
            [Event.from_dict(e) for e in package.get("events") or []])
        if not integrity[0]:
            return {"error": f"hash mismatch — match voided; package rejected "
                             f"(first bad seq {integrity[1]})"}
        match = package["match"]
        if self.db.get_match(match["id"]):
            return {"error": "duplicate — match already exists locally", "match_id": match["id"]}
        if package.get("scenario"):
            sid = package["scenario"].get("id") or new_id("scen")
            if not self.db.get_scenario(sid):
                self.db.upsert_scenario({"id": sid,
                                         "name": package["scenario"].get("name", sid) + " [imported]",
                                         "mode": package["scenario"].get("mode", ""),
                                         "definition": package["scenario"], "builtin": 0,
                                         "created_at": now_iso(), "updated_at": now_iso()})
            match["scenario_id"] = sid
        match["kind"] = "imported"
        match["roster"] = match.get("roster") or {}
        match["config"] = match.get("config") or {}
        self.db.create_match(match)
        for ev in package["events"]:
            self.db.append_event(match["id"], Event.from_dict(ev))
        for sc in package.get("scores") or []:
            with self.db._lock:
                self.db._conn.execute(
                    "INSERT OR REPLACE INTO scores(match_id,subject,kind,raw,weighted,"
                    "underdetermined,computed_at) VALUES(?,?,?,?,?,?,?)",
                    (match["id"], sc.get("subject"), sc.get("kind", "agent"),
                     json.dumps(sc.get("raw") or {}), json.dumps(sc.get("weighted") or {}),
                     json.dumps(sc.get("underdetermined") or []),
                     sc.get("computed_at") or now_iso()))
            self.db._conn.commit()
        return {"imported": match["id"], "events": len(package["events"]),
                "integrity": integrity}
