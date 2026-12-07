"""Seasons (v1.0.0, M5): named competition periods with derived standings.

A season is a purely organizational record — it NEVER touches competition
validation, scoring, fingerprints or winner determination. Matches and
tournaments are stamped with the CURRENT season's id at creation time on
their row (outside the validated configuration, so preflight fingerprints
are unaffected). Existing rows keep season_id '' (unseasoned) and stay
fully compatible.

Standings are DERIVED AT QUERY TIME from the authoritative record with the
same semantics as careers (D6/D7):
- only completed, non-fixture competitions count;
- identities are stable model identifiers (exact, never merged, endpoint
  renames never split history);
- a match counts ONCE per model per competition, wins come from the match's
  authoritative winner — never score sums.

No LLM requests, no polling, no background workers: every value is computed
from stored rows on demand.
"""

from .career import _match_cfg, _match_is_fixture, model_careers


def list_seasons(db) -> list:
    """All seasons, oldest first, each with honest derived activity counts."""
    out = []
    for s in db.list_seasons():
        out.append({**s,
                    "matches": _season_match_stats(db, s["id"]),
                    "tournaments": _season_tournament_stats(db, s["id"])})
    return out


def create_season(db, body: dict) -> dict:
    from ..util.jsonutil import new_id, now_iso
    name = (body.get("name") or "").strip()
    if not name:
        raise ValueError("season name is required")
    sid = body.get("id") or new_id("season")
    row = {"id": sid, "name": name[:120],
           "note": (body.get("note") or "")[:400],
           "starts_at": body.get("starts_at") or _now(),
           "ends_at": body.get("ends_at") or "",
           "created_at": _now()}
    db.upsert_season(row)
    return row


def close_season(db, sid: str) -> dict:
    s = db.get_season(sid)
    if not s:
        raise ValueError(f"season '{sid}' not found")
    if s.get("ends_at"):
        return s                       # idempotent close
    s["ends_at"] = _now()
    db.upsert_season(s)
    return s


def current_season_id(db) -> str:
    """The season new competitions join: an explicitly selected current
    season, else the single OPEN season, else '' (unseasoned)."""
    cur = db.get_setting("current_season", "") or ""
    selected = db.get_season(cur) if cur else None
    if selected and not selected.get("ends_at"):
        return cur
    open_seasons = [s for s in db.list_seasons() if not s.get("ends_at")]
    return open_seasons[0]["id"] if len(open_seasons) == 1 else ""


def stamp_season(db, row: dict) -> dict:
    """Stamp the current season onto a freshly created match/tournament row
    (no-op when no season is active)."""
    sid = current_season_id(db)
    if sid:
        row["season_id"] = sid
    return row


def _now() -> str:
    from ..util.jsonutil import now_iso
    return now_iso()


def _season_match_stats(db, sid: str) -> dict:
    ms = [m for m in db.list_matches() if m.get("season_id") == sid]
    live = [m for m in ms if not _match_is_fixture(db, m)]
    return {"total": len(ms), "live": len(live),
            "fixtures": len(ms) - len(live),
            "completed": sum(1 for m in ms if m["status"] == "completed")}


def _season_tournament_stats(db, sid: str) -> dict:
    ts = [t for t in db.list_tournaments() if t.get("season_id") == sid]
    return {"total": len(ts),
            "completed": sum(1 for t in ts if t.get("status") == "done"),
            "partial": sum(1 for t in ts if t.get("status") == "partial")}


def _season_matches(db, sid):
    season = db.get_season(sid)
    if not season:
        raise ValueError(f"season '{sid}' not found")
    end = season.get("ends_at") or None
    return [m for m in db.list_matches() if m.get("season_id") == sid
            and (not end or (m.get("created_at") or "") <= end)]


def season_standings(db, sid: str) -> list:
    rows = model_careers(db, _season_matches(db, sid))
    out = [{**{k: v for k, v in row.items() if k != "endpoints"},
            "points": row["wins"] * 3 + row["draws"]} for row in rows]
    out.sort(key=lambda x: (-x["points"], -(x["win_rate"] or 0), x["model"]))
    return out


def career_filtered_by_season(db, sid: str) -> list:
    return model_careers(db, _season_matches(db, sid))
