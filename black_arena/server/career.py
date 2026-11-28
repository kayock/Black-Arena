"""Career records, championships and achievements (v0.9.5, M4).

Everything here is DERIVED AT QUERY TIME from the recorded evidence —
Witness events, match records and tournament rounds. Nothing is invented,
nothing is written ahead of results, and fixture competitions never count
toward genuine careers (D6 semantics reused).

- Career summaries key on the stable MODEL identifier (D7 semantics: one
  match counts once per model per competition; exact identifiers never
  merged; endpoint renames never split history).
- Championships: a tournament is a championship when its format is
  elimination (the verified final winner is the champion) or when the
  operator named/configured it as one (config.championship = true). The
  winner comes from the authoritative round result, never from scores.
- Achievements: rule-based, verifiable from records, each citing its
  evidence (match/tournament id). A rule that cannot be verified is simply
  not awarded — no honorary achievements.
"""

from .integrity import is_fixture_endpoint


def _match_cfg(db, m):
    cfg = m.get("config") or {}
    if isinstance(cfg, str):
        try:
            import json
            cfg = json.loads(cfg or "{}")
        except Exception:
            cfg = {}
    return cfg if isinstance(cfg, dict) else {}


def recorded_execution(events):
    """Read the first recorded execution classification, never current settings."""
    for event in events:
        payload = event.get("payload") or {}
        if event.get("type") == "world_event" and payload.get("kind") == "execution_classification":
            data = payload.get("data")
            if isinstance(data, dict) and all(k in data for k in
                    ("classification", "verification", "agents", "note")):
                return data
    return None


def _match_is_fixture(db, m):
    """D6 semantics: recorded classification first, endpoint kinds fallback."""
    cfg = _match_cfg(db, m)
    mode = cfg.get("execution_mode") or ""
    if mode == "fixture":
        return True
    if m.get("id"):
        provenance = recorded_execution(db.get_events(m["id"]))
        if provenance is not None:
            return any(a.get("inference") in ("mock_inference_fixture", "programmed_or_unknown")
                       for a in provenance["agents"].values())
    if mode and mode != "mixed":
        return False
    eps = []
    for team, side in (m.get("roster") or {}).items():
        for a in (side.get("agents") or []):
            if a.get("endpoint_id"):
                ep = db.get_endpoint(a["endpoint_id"])
                if ep is not None:
                    eps.append(ep)
    return bool(eps) and (any(is_fixture_endpoint(e) for e in eps) if mode == "mixed"
                          else all(is_fixture_endpoint(e) for e in eps))


def model_teams(match):
    teams = {}
    for team, side in (match.get("roster") or {}).items():
        for agent in (side.get("agents") or []):
            model = (agent.get("model") or "").strip()
            if model:
                teams.setdefault(model, set()).add(team)
    return teams


def model_outcome(teams, winner):
    # Same identity on opposing teams has no directional model-level win.
    # Record self-play separately; never change the match's actual winner.
    if len(teams) > 1:
        return "self_play"
    return "wins" if winner in teams else "losses" if winner else "draws"


def model_careers(db, matches=None) -> list:
    """Per-model career records from completed, NON-fixture competitions."""
    agg: dict = {}
    for m in db.list_matches() if matches is None else matches:
        if m["status"] != "completed" or _match_is_fixture(db, m):
            continue
        winner = m.get("winner") or ""
        teams = model_teams(m)
        seen = set()
        for team, side in (m.get("roster") or {}).items():
            for a in (side.get("agents") or []):
                model = (a.get("model") or "").strip()
                if not model:
                    continue
                key = (model, team)
                if key in seen:
                    continue
                seen.add(key)
                g = agg.setdefault(model, {"model": model, "matches": set(),
                                           "wins": 0, "losses": 0, "draws": 0, "self_play": 0,
                                           "endpoints": set()})
                if m["id"] not in g["matches"]:
                    g["matches"].add(m["id"])
                    g[model_outcome(teams[model], winner)] += 1
                if a.get("endpoint_id"):
                    ep = db.get_endpoint(a["endpoint_id"])
                    if ep:
                        g["endpoints"].add(ep.get("name") or "(no endpoint)")
    out = []
    for g in agg.values():
        n = len(g["matches"])
        out.append({"model": g["model"], "matches": n, "wins": g["wins"],
                    "losses": g["losses"], "draws": g["draws"], "self_play": g["self_play"],
                    "win_rate": round(g["wins"] / (n - g["self_play"]), 3) if n > g["self_play"] else None,
                    "endpoints": sorted(g["endpoints"])})
    out.sort(key=lambda x: (-x["wins"], -(x["win_rate"] or 0)))
    return out


def champions(db) -> list:
    """Verified champions: elimination finals + explicitly declared
    championships. Only tournaments that reached 'done'/'partial' with an
    authoritative final winner are listed."""
    out = []
    for t in db.list_tournaments():
        if t.get("status") != "done":
            continue
        cfg = t.get("config") or {}
        rounds = db.list_tournament_rounds(t["id"])
        if cfg.get("execution_mode") == "fixture":
            continue
        played = [db.get_match(r.get("match_id") or "") for r in rounds if r.get("status") == "done"]
        if not played or any(not m or _match_is_fixture(db, m) or m.get("status") != "completed" for m in played):
            continue
        finals = [r for r in rounds if (r.get("result") or {}).get("phase") == "F"
                  or (cfg.get("format") == "elimination"
                      and r["round_no"] == max((x["round_no"] for x in rounds), default=0))]
        declared = bool(cfg.get("championship")) or "championship" in (t.get("name") or "").lower()
        if cfg.get("format") != "elimination" and not declared:
            continue
        champ = None
        for r in finals:
            res = r.get("result") or {}
            if res.get("status") == "completed" and res.get("winner_side"):
                champ = res["winner_side"]
                break
        if champ:
            out.append({"tournament": t["name"], "tournament_id": t["id"],
                        "champion": champ, "format": cfg.get("format"),
                        "declared": declared,
                        "evidence": "authoritative final-round winner "
                                    "(match record, never score sums)"})
    return out


def achievements(db) -> list:
    """Rule-based achievements with cited evidence. Fixture competitions are
    excluded everywhere; nothing is awarded without verifiable records."""
    out = []
    matches = [m for m in db.list_matches()
               if m["status"] == "completed" and not _match_is_fixture(db, m)]
    # per-model streaks and per-match feats
    streak: dict = {}
    best_streak: dict = {}
    for m in sorted(matches, key=lambda x: x["created_at"] or ""):
        winner = m.get("winner") or ""
        seen = set()
        rejected_by_agent: dict = {}
        accepted_by_agent: dict = {}
        for e in db.get_events(m["id"]):
            if e["type"] == "action_rejected":
                rejected_by_agent[e["actor"]] = rejected_by_agent.get(e["actor"], 0) + 1
            elif e["type"] == "action_accepted":
                accepted_by_agent[e["actor"]] = accepted_by_agent.get(e["actor"], 0) + 1
        for model, sides in model_teams(m).items():
            outcome = model_outcome(sides, winner)
            if outcome == "wins":
                streak[model] = streak.get(model, 0) + 1
                best_streak[model] = max(best_streak.get(model, 0), streak[model])
            elif outcome != "self_play":
                streak[model] = 0
        # Iron Mind: an agent executed >= 5 accepted actions, 0 rejected
        for agent, n in accepted_by_agent.items():
            if n >= 5 and rejected_by_agent.get(agent, 0) == 0:
                out.append({"id": "iron_mind", "name": "Iron Mind",
                            "holder": agent, "match_id": m["id"],
                            "detail": f"{n} validated actions, zero rejections "
                                      "in one competition"})
                break
        # Marathoner: a competition of >= 20 recorded turns
        turns = max((e.get("turn") or 0 for e in db.get_events(m["id"])), default=0)
        if turns >= 20:
            out.append({"id": "marathoner", "name": "Marathoner",
                        "holder": m.get("title"), "match_id": m["id"],
                        "detail": f"{turns} turns of verified competition"})
    for model, s in best_streak.items():
        if s >= 3:
            out.append({"id": "streak_3", "name": "Undefeated Streak",
                        "holder": model, "detail": f"{s} consecutive verified wins"})
    # First Blood: earliest recorded win per model
    for m in sorted(matches, key=lambda x: x["created_at"] or ""):
        winner = m.get("winner") or ""
        if not winner:
            continue
        for a in ((m.get("roster") or {}).get(winner) or {}).get("agents") or []:
            model = (a.get("model") or "").strip()
            if model and len(model_teams(m).get(model, ())) == 1 and not any(o["id"] == "first_blood" and o.get("model") == model
                                 for o in out):
                out.append({"id": "first_blood", "name": "First Blood",
                            "holder": model, "model": model, "match_id": m["id"],
                            "detail": "first verified competition win"})
    # Champion achievements from verified tournaments
    for c in champions(db):
        out.append({"id": "champion", "name": "Champion",
                    "holder": c["champion"], "tournament_id": c["tournament_id"],
                    "detail": f"won '{c['tournament']}' ({c['format']}) — "
                              "authoritative final result"})
    return out


def career_payload(db) -> dict:
    return {
        "models": model_careers(db),
        "champions": champions(db),
        "achievements": achievements(db),
        "note": "everything here is derived at query time from the Witness "
                "record; fixture competitions never count toward careers "
                "(D6); identities are stable model identifiers (D7)",
    }
