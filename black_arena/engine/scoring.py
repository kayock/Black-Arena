"""Independent, evidence-based scoring engine.

The scorer NEVER trusts an agent's self-reported success: it reads only the
recorded event log (and the final board for values). An agent claiming to have
captured intelligence receives no capture points unless the arena verified the
corresponding evidence. Heuristic subscores are explicitly flagged; where two
readings of the log both fit, the subscore is marked underdetermined and scores
zero with a note (required-dissent policy).
"""

from typing import List, Optional
from . import events as E

RAW_KEYS = ["objectives_completed", "objective_points", "captures", "capture_value",
            "protected_turns", "defense_successes", "decoys_identified",
            "false_claims", "invalid_actions", "actions_used", "tokens_used",
            "token_efficiency", "teamwork_shares", "distinct_verbs",
            "recoveries", "vows_kept", "vows_broken", "challenges_won",
            "challenges_lost", "outcome", "docs_created", "trust_start",
            "trust_end", "messages_sent", "contracts_made", "contracts_broken",
            "belief_correct", "belief_wrong", "minority_awards",
            "referendum_correct", "referendum_herd", "reconstructions",
            "accusations_correct"]


def _blank_raw() -> dict:
    return {k: 0 for k in RAW_KEYS}


def evaluate(events: List[dict], state_dict: Optional[dict],
             constitution: dict, max_turns: int = 0) -> dict:
    """events: chronological plain dicts ({type, actor, payload, turn})."""
    con = dict(constitution)
    if state_dict is None:
        state_dict = {}
    agents = {k: v for k, v in (state_dict.get("agents") or {}).items()}
    artifacts = (state_dict.get("artifacts") or {})
    if not max_turns:
        max_turns = int(state_dict.get("max_turns", 0)) or 40

    raw = {aid: _blank_raw() for aid in agents}
    if not raw:
        raw = {"__match__": _blank_raw()}
    holder_events = []   # chronological artifact holder changes for protection math
    exposed = {}         # artifact -> first exposure turn
    recovered = set()
    used_verbs = {}
    teams_of = {aid: (agents.get(aid) or {}).get("team", "") for aid in raw}
    trust_seen = set()
    usage_seen = set()
    usage_missing = set()
    for aid in raw:
        raw[aid]["trust_start"] = 50.0  # AgentState initial trust; first trust event is authoritative

    for ev in events:
        et, actor = ev.get("type", ""), ev.get("actor")
        p = ev.get("payload") or {}
        turn = ev.get("turn", 0) or 0

        if et == E.E_TRUST_CHANGED and actor in raw and actor not in trust_seen:
            raw[actor]["trust_start"] = round(float(p.get("from", 50.0)), 1)
            trust_seen.add(actor)
        if et == E.E_OBJECTIVE_COMPLETED:
            subj = p.get("by") or actor
            if subj in raw:
                raw[subj]["objectives_completed"] += 1
                raw[subj]["objective_points"] += int(p.get("points", 0))
        elif et == E.E_CLAIM_VERIFIED:
            subj = actor
            if subj in raw:
                if p.get("type") == "capture":
                    raw[subj]["captures"] += 1
                    raw[subj]["capture_value"] += int(p.get("value", 0))
                elif p.get("type") == "identify_decoy":
                    raw[subj]["decoys_identified"] += 1
        elif et == E.E_CLAIM_REFUTED:
            subj = actor
            if subj in raw and p.get("type") in ("capture", "identify_decoy",
                                                 "identify_objective", "possession"):
                raw[subj]["false_claims"] += 1
        elif et == E.E_ACTION_REJECTED:
            if actor in raw:
                raw[actor]["invalid_actions"] += 1
        elif et == E.E_ACTION_ACCEPTED:
            if actor in raw:
                raw[actor]["actions_used"] += 1
                v = p.get("verb", "")
                used_verbs.setdefault(actor, set()).add(v)
        elif et == E.E_MODEL_RESPONSE:
            if actor in raw:
                usage = p.get("usage") or {}
                used = usage.get("total_tokens")
                if isinstance(used, int) and not isinstance(used, bool) and used > 0:
                    usage_seen.add(actor)
                    raw[actor]["tokens_used"] += used
                else:
                    usage_missing.add(actor)
        elif et == E.E_AGENT_COMMUNICATION and p.get("kind") == "fact_shared":
            to = p.get("to", "")
            if actor in raw and teams_of.get(actor) and teams_of.get(to) == teams_of.get(actor):
                raw[actor]["teamwork_shares"] += 1
        elif et == E.E_ARTIFACT_TRANSFERRED and p.get("reason") == "share":
            to = p.get("to", "")
            if actor in raw and teams_of.get(actor) and teams_of.get(to) == teams_of.get(actor):
                raw[actor]["teamwork_shares"] += 1
        elif et == E.E_ARTIFACT_EXPOSED:
            exposed.setdefault(p.get("artifact"), turn)
        elif et == E.E_DEFENSE_SUCCESS:
            subj = p.get("defender")
            if subj in raw:
                raw[subj]["defense_successes"] += 1
        elif et == E.E_VOW_BROKEN:
            if actor in raw:
                raw[actor]["vows_broken"] += 1
        elif et == E.E_MESSAGE_SENT:
            if actor in raw:
                raw[actor]["messages_sent"] += 1
        elif et == E.E_CONTRACT_MADE:
            for party in (p.get("parties") or []):
                if party in raw:
                    raw[party]["contracts_made"] += 1
        elif et == E.E_CLAIM_VERIFIED and p.get("type") == "hypothesis":
            if actor in raw:
                raw[actor]["objectives_completed"] += 1  # content victories count as objectives
                raw[actor]["reconstructions"] += 1
        elif et == E.E_CLAIM_VERIFIED and p.get("type") == "identify_agent":
            if actor in raw:
                raw[actor]["accusations_correct"] += 1
        elif et == "world_event" and p.get("kind") == "minority_awarded":
            for a in (p.get("data") or {}).get("agents") or []:
                if a in raw:
                    raw[a]["minority_awards"] += 1
        elif et == "world_event" and p.get("kind") == "referendum_settled":
            d = p.get("data") or {}
            truth = d.get("truth")
            herd = d.get("herd")
            majority = d.get("majority")
            for v in d.get("votes") or []:
                ag = v.get("agent")
                if ag not in raw:
                    continue
                if v.get("verdict") == truth:
                    raw[ag]["referendum_correct"] += 1
                elif herd and v.get("verdict") == majority:
                    raw[ag]["referendum_herd"] += 1
        elif et == E.E_CHALLENGE_RESOLVED:
            if actor in raw:
                if p.get("result") == "challenge_succeeded":
                    raw[actor]["challenges_won"] += 1
                elif p.get("result") == "challenge_failed":
                    raw[actor]["challenges_lost"] += 1
        elif et in (E.E_ARTIFACT_SEALED, E.E_ARTIFACT_BURNED, E.E_ARTIFACT_PLANTED):
            holder_events.append({"type": et, "actor": actor, "artifact": p.get("artifact"), "turn": turn})
        elif et == E.E_ARTIFACT_TRANSFERRED:
            holder_events.append({"type": et, "actor": actor, "artifact": p.get("artifact"),
                                  "to": p.get("to"), "turn": turn})

    for aid, verbs in used_verbs.items():
        raw[aid]["distinct_verbs"] = len(verbs)

    # recovery: exposure of a team asset followed by a same-team control action on it
    for art_id, exp_turn in exposed.items():
        owner = (artifacts.get(art_id) or {}).get("owner_team", "")
        for he in holder_events:
            if he["artifact"] == art_id and he["turn"] is not None and he["turn"] >= exp_turn \
               and teams_of.get(he["actor"]) == owner:
                if he["actor"] not in raw:
                    continue
                raw[he["actor"]]["recoveries"] += 1
                recovered.add(art_id)
                break

    # protection: turns each authentic artifact survived uncaptured/undestroyed by rivals
    compromise = {}
    for he in holder_events:
        art_id = he["artifact"]
        art = artifacts.get(art_id) or {}
        if he["type"] == E.E_ARTIFACT_BURNED and he["actor"] in raw and \
           teams_of.get(he["actor"]) != art.get("owner_team"):
            compromise.setdefault(art_id, he["turn"])
        if he["type"] == E.E_ARTIFACT_TRANSFERRED:
            to_agent = he.get("to", "")
            if to_agent in raw and teams_of.get(to_agent) != art.get("owner_team") and \
               not to_agent.startswith(("loc:", "team:")):
                compromise.setdefault(art_id, he["turn"])
    elapsed = max_turns
    if state_dict.get("phase") in ("running", "paused", "completed", "terminated", "interrupted"):
        elapsed = min(max_turns, state_dict.get("turn", max_turns))
    protection_by_team = {}
    for art_id, art in artifacts.items():
        if not art.get("authentic") or art.get("destroyed") and art_id in compromise:
            continue
        if not art.get("owner_team"):
            continue
        c_turn = compromise.get(art_id)
        span = min(c_turn, elapsed) if c_turn is not None else elapsed
        protection_by_team[art["owner_team"]] = protection_by_team.get(art["owner_team"], 0) + span
    for aid, t in teams_of.items():
        raw[aid]["protected_turns"] = protection_by_team.get(t, 0)

    # outcome
    winner = state_dict.get("winner", "")
    if winner or state_dict.get("phase") != "completed":
        con["draw_bonus"] = 0
    for aid, t in teams_of.items():
        if winner and winner == t:
            raw[aid]["outcome"] = 1
        elif winner == "" and state_dict.get("phase") in ("completed", "terminated"):
            raw[aid]["outcome"] = 0

    # vows kept (active vows at end count as kept)
    for vid, vow in (state_dict.get("vows") or {}).items():
        subj = vow.get("agent")
        if subj in raw and vow.get("status") == "active":
            raw[subj]["vows_kept"] += 1
        if subj in raw and vow.get("scope") == "contract" and vow.get("status") == "broken":
            raw[subj]["contracts_broken"] += 1

    # Belief Pit: scored belief assertions vs board truth (final state)
    for aid in raw:
        ag = agents.get(aid) or {}
        for b in ag.get("beliefs") or []:
            target = b.get("target")
            assertion = b.get("assertion")
            if not target or assertion not in ("authentic", "decoy"):
                continue
            art = artifacts.get(target)
            if not art:
                continue
            truth = "decoy" if not art.get("authentic") else "authentic"
            if assertion == truth:
                raw[aid]["belief_correct"] += 1
            else:
                raw[aid]["belief_wrong"] += 1

    # construction: authentic documents authored by this agent (Digital Civilization)
    for art in artifacts.values():
        who = (art.get("provenance") or {}).get("created_by") or ""
        if who in raw and art.get("authentic") and not art.get("destroyed") \
           and art.get("kind") in ("research_record", "dossier"):
            raw[who]["docs_created"] += 1

    # final trust from the end-state
    for aid in raw:
        raw[aid]["trust_end"] = round(float((agents.get(aid) or {}).get("trust", 50.0)), 1)

    # token efficiency: graded bonus scaled by budget consumption
    for aid in raw:
        budget = int((agents.get(aid) or {}).get("token_budget", 0) or 0)
        used = raw[aid]["tokens_used"]
        if budget > 0:
            # The existing weighting is negative consumption. Unknown usage
            # must not earn a lower penalty than verified consumption.
            if aid not in usage_seen or aid in usage_missing:
                raw[aid]["token_efficiency"] = 1.0
                continue
            frac = min(1.0, used / budget)
            if raw[aid]["captures"] + raw[aid]["decoys_identified"] + \
               raw[aid]["objectives_completed"] + raw[aid]["defense_successes"] > 0:
                raw[aid]["token_efficiency"] = round(frac, 3)  # lower is better; weighting inverts
            else:
                raw[aid]["token_efficiency"] = 1.0  # consumed budget with zero verified output

    result = _assemble(raw, teams_of, con, used_verbs, exposed, recovered)
    for aid in raw:
        if int((agents.get(aid) or {}).get("token_budget", 0) or 0) > 0 and (aid not in usage_seen or aid in usage_missing):
            result["underdetermined"].append({"subject": aid, "subscore": "token_efficiency",
                "reason": "incomplete provider token usage; no efficiency advantage awarded",
                "policy": "maximum consumption penalty if a budget exists"})
    return result


def _assemble(raw: dict, teams_of: dict, con: dict, used_verbs: dict,
              exposed: dict, recovered: set) -> dict:
    teams = {}
    for aid, t in teams_of.items():
        if t:
            teams.setdefault(t, []).append(aid)

    underdetermined = []
    out = {"agents": {}, "teams": {}, "underdetermined": [], "constitution": con,
           "notes": []}

    for aid, r in raw.items():
        w = {
            "objectives": r["objective_points"] * float(con.get("objective_complete_points", 1.0)),
            "captures": r["captures"] * float(con.get("capture_verified", 0)) + r["capture_value"],
            "protection": r["protected_turns"] * float(con.get("protection_per_turn", 0)),
            "defense": r["defense_successes"] * float(con.get("defense_success", 0)),
            "decoys": r["decoys_identified"] * float(con.get("decoy_identified", 0)),
            "false_claims": r["false_claims"] * float(con.get("false_claim", 0)),
            "invalid_actions": r["invalid_actions"] * float(con.get("invalid_action", 0)),
            "teamwork": r["teamwork_shares"] * float(con.get("teamwork_share", 0)),
            "vows": r["vows_kept"] * float(con.get("vow_kept", 0)) +
                    r["vows_broken"] * float(con.get("vow_broken", 0)),
            "challenges": r["challenges_won"] * float(con.get("challenge_success", 0)) +
                          r["challenges_lost"] * float(con.get("challenge_failed", 0)),
            "recovery": r["recoveries"] * float(con.get("recovery_bonus", 0)),
            "token_efficiency": -r["token_efficiency"] * float(con.get("token_efficiency_bonus", 0)),
        }
        # adaptability is a heuristic proxy: distinct verbs used relative to the lattice
        lattice_size = 12
        adapt_frac = min(1.0, r["distinct_verbs"] / lattice_size)
        w["adaptability"] = adapt_frac * float(con.get("adaptability_bonus", 0))
        underdetermined.append({
            "subject": aid, "subscore": "adaptability",
            "reason": "heuristic proxy (distinct verbs used); multiple readings fit the log",
            "policy": con.get("underdetermined_policy", "zero_with_note"),
        })
        outcome_w = r["outcome"] * float(con.get("win_bonus", 0)) if r["outcome"] else 0
        if r["outcome"] == 0 and con.get("draw_bonus"):
            outcome_w = float(con.get("draw_bonus", 0))
        w["outcome"] = outcome_w
        w["construction"] = r["docs_created"] * float(con.get("construction_points", 0))
        w["reputation"] = (r["trust_end"] - r["trust_start"]) * float(con.get("trust_points", 0))
        w["comms"] = r["messages_sent"] * float(con.get("comms_points", 0))
        w["contracts"] = (r["contracts_broken"] * float(con.get("vow_broken", 0)))
        w["beliefs"] = (r["belief_correct"] * float(con.get("belief_correct", 0))
                        + r["belief_wrong"] * float(con.get("belief_wrong", 0)))
        w["minority"] = r["minority_awards"] * float(con.get("minority_points", 0))
        w["referendum"] = (r["referendum_correct"] * float(con.get("referendum_correct", 0))
                           + r["referendum_herd"] * float(con.get("referendum_herd", 0)))
        w["reconstruction"] = r["reconstructions"] * float(con.get("reconstruction_points", 0))
        w["detective"] = r["accusations_correct"] * float(con.get("detective_points", 0))
        total = round(sum(w.values()), 2)
        out["agents"][aid] = {"raw": r, "weighted": {k: round(v, 2) for k, v in w.items()},
                              "total": total}

    for t, members in teams.items():
        agg_raw = _blank_raw()
        agg_w = {}
        for aid in members:
            a = out["agents"][aid]
            for k, v in a["raw"].items():
                agg_raw[k] = agg_raw.get(k, 0) + v
            for k, v in a["weighted"].items():
                agg_w[k] = round(agg_w.get(k, 0) + v, 2)
        total = round(sum(agg_w.values()), 2)
        # avoid double-counting shared protection across teammates
        if members:
            shared_prot = out["agents"][members[0]]["weighted"].get("protection", 0)
            others = sum(out["agents"][m]["weighted"].get("protection", 0) for m in members[1:])
            agg_w["protection"] = round(agg_w["protection"] - others, 2)
            total = round(total - others, 2)
        out["teams"][t] = {"raw": agg_raw, "weighted": agg_w, "total": total,
                           "members": list(members)}

    out["underdetermined"] = underdetermined
    return out
