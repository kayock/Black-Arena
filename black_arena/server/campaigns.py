"""Phase 14: Persistent Campaigns.

A campaign chains matches across sessions: reputation and resource credits
carry between rounds through campaign checkpoints, so a campaign can pause and
resume across application restarts. Individual short matches remain fully
available — campaigns are opt-in persistence, not a new gatekeeper.
"""

import json
from typing import Optional

from ..util.jsonutil import now_iso, new_id
from .conductor import MatchRunner


def default_definition() -> dict:
    return {
        "name": "New campaign",
        "scenario_id": "",
        "rounds": 3,
        "seed_base": 7000,
        "turn_delay_ms": 0,
        "carry": {"reputation": True, "action_bonus_for_winner": 4,
                  "resource_handicap_for_loser": 2},
        "notes": "",
        "sides": {},   # team -> roster (same shape as match rosters)
    }


def validate_definition(defn: dict, scenario_exists) -> Optional[str]:
    if not defn.get("scenario_id"):
        return "scenario_id required"
    if not scenario_exists(defn["scenario_id"]):
        return f"scenario '{defn['scenario_id']}' not found"
    if not isinstance(defn.get("sides"), dict) or len(defn["sides"]) < 2:
        return "at least two sides with rosters are required"
    for team, side in defn["sides"].items():
        if not isinstance(side, dict) or not (side.get("agents") or side.get("roster_id")):
            return f"side '{team}' needs agents or a roster_id"
    r = defn.get("rounds")
    if not isinstance(r, int) or not (1 <= r <= 64):
        return "rounds must be an integer in [1, 64]"
    return None


class CampaignRunner:
    def __init__(self, db, hub_broadcast, prompt_max_chars=24000, start_match=None, stopping=None):
        self.db = db
        self.broadcast = hub_broadcast
        self.prompt_max_chars = prompt_max_chars
        self.start_match = start_match or (lambda runner: runner.start())
        self.stopping = stopping or (lambda: False)

    def state(self, campaign_id: str) -> dict:
        c = self.db.get_campaign(campaign_id)
        return (c or {}).get("state") or {}

    def run_next_round(self, campaign_id: str, max_wait: float = 600.0) -> dict:
        import time as _time
        if self.stopping():
            return {"error": "application shutting down"}
        c = self.db.get_campaign(campaign_id)
        if not c:
            return {"error": "campaign not found"}
        defn = c["config"]
        state = c["state"] or {}
        if c["status"] in ("done",):
            return {"campaign_complete": True,
                    "rounds_played": int((c.get("state") or {}).get("round", 0)),
                    "checkpoint": c.get("state") or {}}
        err = validate_definition(defn, lambda sid: self.db.get_scenario(sid) is not None)
        if err:
            return {"error": err}
        round_no = int(state.get("round", 0)) + 1
        if round_no > int(defn.get("rounds", 1)):
            self.db.upsert_campaign({"id": campaign_id, "name": c["name"],
                                     "scenario_id": c["scenario_id"], "mode": c["mode"],
                                     "config": defn, "state": state,
                                     "status": "done", "current_round": round_no - 1})
            return {"campaign_complete": True, "rounds_played": round_no - 1}
        scenario = self.db.get_scenario(defn["scenario_id"])
        seed = int(defn.get("seed_base", 7000)) + round_no - 1

        # apply carry-over: reputation seeds agent trust, resources seed budgets
        reputation = state.get("reputation") or {}
        resources = state.get("resources") or {}
        carry = defn.get("carry") or {}
        roster = json.loads(json.dumps(defn["sides"]))
        for team, side in roster.items():
            if side.get("roster_id") and not side.get("agents"):
                saved = self.db.get_roster(side["roster_id"])
                if not saved:
                    return {"error": "campaign roster no longer exists"}
                side["agents"] = json.loads(json.dumps(saved["definition"].get("agents") or []))
                side.pop("roster_id")
            for ag in side.get("agents") or []:
                budget = ag.setdefault("budget", {})
                bonus = int(resources.get(team, 0))
                if bonus:
                    budget["actions"] = int(budget.get("actions", 40)) + bonus
        # The match row itself is the durable round reservation, including if
        # the process exits immediately after competition creation.
        candidates = [m for m in self.db.list_matches()
                      if m.get("kind") == "campaign" and
                      m.get("parent_match_id") == campaign_id and
                      (m.get("config") or {}).get("round") == round_no]
        if len(candidates) > 1:
            return {"error": "multiple matches for this campaign round; refusing ambiguous recovery"}
        if candidates:
            match_id = candidates[0]["id"]
        else:
            # D12 (v0.8.5): campaigns go through the SAME authoritative validation
            # path as every competition — no alternate route around validation.
            from .api import create_validated_competition
            try:
                match_row, _val = create_validated_competition(self.db, {
                    "scenario_id": defn["scenario_id"], "seed": seed,
                    "roster": roster,
                    "title": f"[campaign:{c['name']}] round {round_no}/{defn.get('rounds')}",
                    "kind": "campaign", "parent_match_id": campaign_id,
                    "config": {"campaign_id": campaign_id, "round": round_no,
                               "campaign_reputation": {team: float(reputation.get(team, 50.0))
                                                       for team in roster} if carry.get("reputation", True) else {}},
                }, require_operator_fingerprint=False)
                match_id = match_row["id"]
            except Exception as e:
                return {"error": str(getattr(e, "message", e))[:300]}

        m = self.db.get_match(match_id)
        runner = None
        if m["status"] in ("created", "ready", "interrupted"):
            runner = MatchRunner(match_id, self.db, broadcast=self.broadcast,
                                 turn_delay_ms=int(defn.get("turn_delay_ms", 0)),
                                 prompt_max_chars=self.prompt_max_chars)
            res = self.start_match(runner)
            if res.get("error"):
                return {"error": res["error"], "match_id": match_id}
        deadline = _time.monotonic() + max_wait
        while not self.stopping() and _time.monotonic() < deadline:
            m = self.db.get_match(match_id)
            if m["status"] not in ("running", "paused"):
                break
            _time.sleep(0.1)
        m = self.db.get_match(match_id)
        if m["status"] != "completed":
            if runner is not None and m["status"] in ("running", "paused"):
                runner.shutdown_drain()
                m = self.db.get_match(match_id)
            return {"error": "campaign round did not complete; checkpoint unchanged",
                    "match_id": match_id, "status": m["status"]}
        totals = {sc["subject"]: round(sum(v for v in (sc["weighted"] or {}).values()
                                          if isinstance(v, (int, float))), 2)
                  for sc in self.db.get_scores(match_id) if sc["kind"] == "team"}
        if not totals:
            return {"error": "completed round has no persisted team scores", "match_id": match_id}

        # update campaign state from this round's outcome
        winner = m.get("winner", "")
        reputation = state.setdefault("reputation", {})
        resources = state.setdefault("resources", {})
        for team in roster:
            before = float(reputation.get(team, 50.0))
            after = before
            if team == winner:
                after = min(100.0, after + 8)
                resources[team] = int(resources.get(team, 0)) + \
                    int(carry.get("action_bonus_for_winner", 0))
            elif winner and totals:
                after = max(0.0, after - 4)
                resources[team] = max(-20, int(resources.get(team, 0)) -
                                      int(carry.get("resource_handicap_for_loser", 0)))
            reputation[team] = round(after, 1)
        state["round"] = round_no
        state["history"] = (state.get("history") or []) + [{
            "round": round_no, "match_id": match_id, "winner": winner,
            "totals": totals, "status": m["status"]}]
        status = "running" if round_no < int(defn.get("rounds", 1)) else "done"
        self.db.commit_campaign_round(campaign_id, round_no - 1, state, status, match_id,
                                      {"winner": winner, "totals": totals, "status": m["status"]})
        return {"round": round_no, "match_id": match_id, "winner": winner,
                "totals": totals, "campaign_status": status,
                "checkpoint": state}
