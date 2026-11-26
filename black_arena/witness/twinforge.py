"""Twin Forge — paired reruns with fresh model decisions.

Twin Forge runs the same scenario (same seed, same board, same rosters) again
with LIVE model calls. It is explicitly a different kind of result from replay:
- Replay reads the recorded log and never calls models — deterministic
  reconstruction of the recorded match.
- Twin Forge RESAMPLES: fresh model decisions, new evidence. It is badged
  kind='twinforge' and never presented as a reproduction of model behavior.
"""

from ..util.jsonutil import now_iso, new_id


def plan_twin(db, match_id: str, title_suffix: str = "Twin Forge rerun") -> dict:
    """Create (not start) a twin match: same scenario, rosters, seed, bindings."""
    src = db.get_match(match_id)
    if not src:
        return {"error": f"unknown match '{match_id}'"}
    if src.get("status") in ("running", "paused"):
        return {"error": "cannot twin-forge a match that is still running"}
    twin_id = new_id("match")
    db.create_match({
        "id": twin_id,
        "title": f"{src.get('title') or src['scenario_id']} — {title_suffix}",
        "scenario_id": src["scenario_id"],
        "mode": src["mode"],
        "seed": src["seed"],
        "kind": "twinforge",
        "parent_match_id": match_id,
        "status": "created",
        "roster": src.get("roster") or {},
        "config": dict(src.get("config") or {}),
        "final_state": "", "state_hash": "", "winner": "",
        "created_at": now_iso(), "started_at": "", "finished_at": "",
    })
    return {"twin_match_id": twin_id, "parent_match_id": match_id,
            "note": "Twin Forge resamples model decisions; it is not a replay."}
