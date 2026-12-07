"""Truthful competition progress, operational metrics, and trustworthiness reporting."""

from collections import Counter
from datetime import datetime
import json
from typing import Optional

from ..engine import modes as MODES_MOD
from ..engine import scoring as SCORING
from ..engine.state import ArenaState
from ..witness.recorder import replay_match


def _parse_iso_ts(s: str) -> Optional[float]:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def _safe_cfg(match_row: dict) -> dict:
    cfg = match_row.get("config") or {}
    if isinstance(cfg, str):
        try:
            cfg = json.loads(cfg or "{}")
        except Exception:
            cfg = {}
    return cfg if isinstance(cfg, dict) else {}


def _expected_rounds(db, match_row: dict, cfg: dict, state_dict: Optional[dict]) -> int:
    if state_dict and state_dict.get("max_turns"):
        try:
            return int(state_dict["max_turns"])
        except (TypeError, ValueError):
            pass
    if cfg.get("max_turns") is not None:
        try:
            return int(cfg["max_turns"])
        except (TypeError, ValueError):
            pass
    vcfg = cfg.get("validated_config") or {}
    if vcfg.get("max_turns") is not None:
        try:
            return int(vcfg["max_turns"])
        except (TypeError, ValueError):
            pass
    snap = cfg.get("scenario_snapshot")
    if isinstance(snap, dict) and snap.get("max_turns"):
        try:
            return int(snap["max_turns"])
        except (TypeError, ValueError):
            pass
    scen = db.get_scenario(match_row.get("scenario_id") or "")
    if scen and isinstance(scen.get("definition"), dict) and scen["definition"].get("max_turns"):
        try:
            return int(scen["definition"]["max_turns"])
        except (TypeError, ValueError):
            pass
    return 40


def _score_snapshot(db, match_row: dict, events: list, state_dict: Optional[dict],
                    runner=None, max_turns: int = 0) -> dict:
    if runner and runner.state:
        return runner.score_now()
    cfg = _safe_cfg(match_row)
    snap = cfg.get("scenario_snapshot")
    scen = {"definition": snap} if isinstance(snap, dict) else db.get_scenario(match_row.get("scenario_id") or "")
    mode_id = match_row.get("mode") or ""
    con = dict(MODES_MOD.MODES[mode_id].default_constitution) if mode_id in MODES_MOD.MODES else {}
    if scen and isinstance(scen.get("definition"), dict):
        con.update(scen["definition"].get("constitution") or {})
    con.update(cfg.get("constitution") or {})
    ev_slim = [{"type": e["type"], "actor": e["actor"], "turn": e["turn"], "payload": e["payload"]}
               for e in events]
    return SCORING.evaluate(ev_slim, state_dict or None, con, max_turns=max_turns)


def build_match_progress(db, match_row: dict, runner=None) -> dict:
    mid = match_row["id"]
    cfg = _safe_cfg(match_row)
    state_dict = None
    if runner and runner.state:
        state_dict = runner.state.to_dict()
    elif match_row.get("final_state"):
        try:
            state_dict = json.loads(match_row["final_state"])
        except Exception:
            state_dict = None

    events = db.get_events(mid)
    max_turns = _expected_rounds(db, match_row, cfg, state_dict)
    turn = int((state_dict or {}).get("turn") or 0)
    if not turn:
        turn_starts = [int((e.get("payload") or {}).get("turn") or e.get("turn") or 0)
                       for e in events if e["type"] == "turn_started"]
        turn = max(turn_starts) if turn_starts else 0

    started_ts = _parse_iso_ts(match_row.get("started_at") or "")
    finished_ts = _parse_iso_ts(match_row.get("finished_at") or "")
    elapsed_s = None
    if started_ts is not None:
        end_ts = finished_ts if finished_ts is not None else __import__("time").time()
        elapsed_s = round(max(0.0, end_ts - started_ts), 2)

    agents_out = []
    agents_map = (state_dict or {}).get("agents") or {}
    if agents_map:
        for aid, a in agents_map.items():
            agents_out.append({
                "id": aid,
                "display_name": a.get("display_name", aid),
                "team": a.get("team", ""),
                "role": a.get("role", ""),
                "status": a.get("status", "active"),
                "location": a.get("location", ""),
                "actions_left": a.get("actions_left"),
                "tokens_used": a.get("tokens_used", 0),
                "token_budget": a.get("token_budget", 0),
                "consecutive_errors": a.get("consecutive_errors", 0),
            })
    else:
        for team, side in (match_row.get("roster") or {}).items():
            for a in (side.get("agents") or []):
                budget = a.get("budget") or {}
                agents_out.append({
                    "id": a.get("id", ""),
                    "display_name": a.get("display_name", a.get("id", "")),
                    "team": team,
                    "role": a.get("role", ""),
                    "status": "created",
                    "location": a.get("start_location", ""),
                    "actions_left": budget.get("actions"),
                    "tokens_used": 0,
                    "token_budget": budget.get("tokens"),
                    "consecutive_errors": 0,
                })

    active_n = sum(1 for a in agents_out if a.get("status") == "active")
    susp_n = sum(1 for a in agents_out if a.get("status") == "suspended")
    score_status = "final" if match_row.get("status") == "completed" else "provisional"
    scores = _score_snapshot(db, match_row, events, state_dict, runner=runner, max_turns=max_turns)

    progress_pct = round(min(100.0, (turn / max_turns) * 100.0), 1) if max_turns > 0 else 0.0
    return {
        "match_id": mid,
        "status": match_row.get("status", "created"),
        "phase": (state_dict or {}).get("phase") or match_row.get("status", "created"),
        "completion_reason": (state_dict or {}).get("completion_reason", ""),
        "winner": match_row.get("winner", ""),
        "turn": turn,
        "max_turns": max_turns,
        "progress_pct": progress_pct,
        "elapsed_s": elapsed_s,
        "event_count": len(events),
        "active_agents": active_n,
        "suspended_agents": susp_n,
        "agents": agents_out,
        "score_status": score_status,
        "scores": {
            "score_status": score_status,
            "teams": {t: v.get("total", 0.0) for t, v in (scores.get("teams") or {}).items()},
            "agents": {a: v.get("total", 0.0) for a, v in (scores.get("agents") or {}).items()},
        },
    }


def _classify_model_identity_fallback(configured: str, served: str) -> tuple:
    import os as _os
    cfg = (configured or "").strip()
    srv = (served or "").strip()
    if not cfg:
        return ("unconfigured", False)
    if not srv:
        return ("unreported", False)
    if srv == cfg:
        return ("exact_match", False)
    if srv == f"{cfg}:latest" or cfg == f"{srv}:latest":
        return ("equivalent_tag", False)
    cfg_stem = _os.path.basename(cfg).removesuffix(".gguf")
    srv_stem = _os.path.basename(srv).removesuffix(".gguf")
    if cfg_stem and srv_stem and cfg_stem == srv_stem:
        return ("path_or_extension_variant", False)
    return ("mismatch", True)


def build_match_metrics_and_results(db, match_row: dict, runner=None) -> dict:
    mid = match_row["id"]
    cfg = _safe_cfg(match_row)
    status = (match_row.get("status") or "created").lower()
    events = db.get_events(mid)

    state_dict = None
    if runner and runner.state:
        state_dict = runner.state.to_dict()
    elif match_row.get("final_state"):
        try:
            state_dict = json.loads(match_row["final_state"])
        except Exception:
            state_dict = None

    expected_rounds = _expected_rounds(db, match_row, cfg, state_dict)
    turn_starts = [int((e.get("payload") or {}).get("turn") or e.get("turn") or 0)
                   for e in events if e["type"] == "turn_started"]
    actual_rounds = int((state_dict or {}).get("turn") or (max(turn_starts) if turn_starts else 0))

    roster = match_row.get("roster") or {}
    roster_agents = []
    for team, side in roster.items():
        if not isinstance(side, dict):
            continue
        for a in (side.get("agents") or []):
            roster_agents.append((team, a))
    agent_count = len(roster_agents)
    expected_actions = expected_rounds * agent_count
    expected_actions_actual_rounds = actual_rounds * agent_count

    accepted_ev = [e for e in events if e["type"] == "action_accepted"]
    rejected_ev = [e for e in events if e["type"] == "action_rejected"]
    submitted_ev = [e for e in events if e["type"] == "action_submitted"]
    req_ev = [e for e in events if e["type"] == "model_request"]
    resp_ev = [e for e in events if e["type"] == "model_response"]
    err_ev = [e for e in events if e["type"] == "model_error"]
    parse_ev = [e for e in events if e["type"] == "protocol_parse"
                and not (e.get("payload") or {}).get("kind")]
    susp_ev = [e for e in events if e["type"] == "agent_suspended"]

    # Duplicate turn-actor accepted actions (engine invariant: 0)
    turn_actor_counts = Counter((e.get("turn"), e.get("actor")) for e in accepted_ev)
    duplicate_actions = sum(max(0, c - 1) for c in turn_actor_counts.values())

    # Behavioral repeated identical action telemetry (separate from engine duplicate actions)
    last_sig_by_actor = {}
    repeated_identical_actions = 0
    for e in accepted_ev:
        actor = e.get("actor")
        p = e.get("payload") or {}
        sig = (p.get("verb"), json.dumps(p.get("params") or {}, sort_keys=True))
        if last_sig_by_actor.get(actor) == sig:
            repeated_identical_actions += 1
        last_sig_by_actor[actor] = sig

    parse_failures = sum(1 for e in parse_ev if not (e.get("payload") or {}).get("parse_ok"))
    retries = sum(1 for e in parse_ev if (e.get("payload") or {}).get("retry"))
    timeouts = sum(1 for e in err_ev
                   if (e.get("payload") or {}).get("kind") in ("timeout", "fed_timeout"))
    parse_rejected = sum(1 for e in rejected_ev
                         if (e.get("payload") or {}).get("verb") is None)
    rule_rejected = len(rejected_ev) - parse_rejected

    fault_domains = Counter(
        (e.get("payload") or {}).get("fault_domain") or "legacy_unspecified"
        for e in err_ev
    )
    error_kinds = Counter(
        (e.get("payload") or {}).get("kind") or "error"
        for e in err_ev
    )

    accepted_slots = {(e.get("turn"), e.get("actor")) for e in accepted_ev}
    failed_slots = set()
    for e in err_ev + rejected_ev:
        slot = (e.get("turn"), e.get("actor"))
        if e.get("turn") and e.get("actor") and slot not in accepted_slots:
            failed_slots.add(slot)

    # Model identities observed vs configured
    model_identities = {}
    for team, a in roster_agents:
        aid = a.get("id") or ""
        cfg_model = a.get("model") or ""
        ep_id = a.get("endpoint_id") or ""
        ep_kind = a.get("endpoint_kind") or ""
        my_resps = [e for e in resp_ev if e.get("actor") == aid]
        served_list = []
        statuses = []
        mismatch = False
        for re_ev in my_resps:
            pl = re_ev.get("payload") or {}
            srv = pl.get("served_model")
            if srv is None:
                srv = pl.get("model") or ""
            st_label = pl.get("model_identity_status")
            mm = pl.get("model_identity_mismatch")
            if st_label is None or mm is None:
                st_label, mm = _classify_model_identity_fallback(cfg_model, srv)
            if srv and srv not in served_list:
                served_list.append(srv)
            if st_label not in statuses:
                statuses.append(st_label)
            if mm:
                mismatch = True
        model_identities[aid] = {
            "agent_id": aid,
            "team": team,
            "endpoint_id": ep_id,
            "endpoint_kind": ep_kind,
            "configured_model": cfg_model,
            "served_models_observed": served_list,
            "identity_statuses": statuses,
            "model_identity_mismatch": mismatch,
        }
    any_model_mismatch = any(v["model_identity_mismatch"] for v in model_identities.values())

    # Replay verification
    replay = replay_match(db, mid, include_states=False)
    log_integrity = replay.get("log_integrity") or {"intact": False, "first_bad_seq": None}
    replay_integrity = replay.get("replay_integrity") or {"mismatches": [{"reason": replay.get("error", "replay failed")}], "verdict": "replay error"}
    mismatches = replay_integrity.get("mismatches") or []
    log_intact = bool(log_integrity.get("intact"))
    replay_verified = bool(log_intact and len(mismatches) == 0 and "error" not in replay)

    # Completion & suspension reasons
    completion_reason = (state_dict or {}).get("completion_reason", "")
    if not completion_reason:
        for e in reversed(events):
            if e["type"] in ("match_completed", "match_terminated"):
                completion_reason = (e.get("payload") or {}).get("reason", "")
                break
    suspension_reasons = [
        {"actor": e.get("actor"), "turn": e.get("turn"),
         "reason": (e.get("payload") or {}).get("reason", "")}
        for e in susp_ev
    ]
    error_suspensions = [
        s for s in suspension_reasons
        if any(tok in s["reason"].lower() for tok in ("error", "failure", "unusable", "unreachable", "timeout"))
    ]

    execution_mode = cfg.get("execution_mode") or "unspecified"
    is_fixture = execution_mode == "fixture" or all(
        (a.get("endpoint_kind") or "") == "mock" for _, a in roster_agents
    ) if roster_agents else False

    execution_completed = (status == "completed")
    zero_accepted_with_errors = bool(req_ev) and len(accepted_ev) == 0 and len(err_ev) > 0
    zero_accepted_parse_fail = bool(resp_ev) and len(accepted_ev) == 0 and parse_failures > 0
    high_provider_failure = bool(req_ev) and len(err_ev) > 0 and (len(err_ev) * 2 >= len(req_ev))
    all_expected_rounds_completed = bool(
        execution_completed
        and expected_rounds > 0
        and actual_rounds >= expected_rounds
        and not zero_accepted_with_errors
        and not error_suspensions
    )
    early_legitimate_termination = bool(
        execution_completed
        and expected_rounds > 0
        and actual_rounds < expected_rounds
        and not error_suspensions
        and not zero_accepted_with_errors
    )
    incomplete_competition = (
        (status != "completed")
        or bool(error_suspensions)
        or zero_accepted_with_errors
        or zero_accepted_parse_fail
        or high_provider_failure
    )

    score_status = "final" if (execution_completed and not incomplete_competition) else "provisional"
    raw_scores = _score_snapshot(db, match_row, events, state_dict, runner=runner, max_turns=expected_rounds)
    scores_out = {
        "score_status": score_status,
        "teams": raw_scores.get("teams") or {},
        "agents": raw_scores.get("agents") or {},
        "underdetermined": raw_scores.get("underdetermined") or [],
    }

    # Trustworthiness verdict
    trust_reasons = []
    warnings = []
    if not log_intact:
        trust_reasons.append(f"Witness event hash chain broken at seq {log_integrity.get('first_bad_seq')}")
    if not replay_verified:
        trust_reasons.append(f"Deterministic replay divergence ({len(mismatches)} mismatch(es))")
    if duplicate_actions > 0:
        trust_reasons.append(f"{duplicate_actions} duplicate turn-actor accepted action(s) detected")
    if any_model_mismatch:
        trust_reasons.append("Served model identity differed from configured model")
    if status in ("created", "running", "paused"):
        trust_reasons.append(f"Match has not completed (status={status}; scores are provisional)")
    elif status in ("terminated", "cancelled", "failed", "interrupted"):
        trust_reasons.append(f"Match ended incompletely (status={status}; scores are provisional)")
    if error_suspensions:
        trust_reasons.append("One or more agents were suspended due to model/endpoint errors")
    if zero_accepted_with_errors:
        trust_reasons.append("No actions were executed — inference attempts failed with provider errors")
    elif high_provider_failure:
        trust_reasons.append(f"High provider failure rate ({len(err_ev)}/{len(req_ev)} inference attempts failed)")
    if zero_accepted_parse_fail:
        trust_reasons.append("No valid actions were accepted — all model responses failed protocol parsing")

    if len(err_ev) > 0:
        warnings.append(f"{len(err_ev)} provider failure(s) recorded")
    if parse_failures > 0:
        warnings.append(f"{parse_failures} model parse failure(s) recorded")
    if len(rejected_ev) > 0:
        warnings.append(f"{len(rejected_ev)} rejected action(s) recorded")

    if (
        not log_intact
        or not replay_verified
        or duplicate_actions > 0
        or any_model_mismatch
        or zero_accepted_with_errors
        or zero_accepted_parse_fail
    ):
        trust_status = "untrusted"
        trustworthy = False
    elif status in ("created", "running", "paused"):
        trust_status = "provisional"
        trustworthy = False
    elif incomplete_competition:
        trust_status = "incomplete"
        trustworthy = False
    else:
        trust_status = "verified_fixture" if is_fixture else "verified"
        trustworthy = True

    if is_fixture and trustworthy:
        warnings.append("Fixture execution — deterministically verified test run, not genuine AI competition")

    return {
        "match_id": mid,
        "title": match_row.get("title", ""),
        "scenario_id": match_row.get("scenario_id", ""),
        "mode": match_row.get("mode", ""),
        "seed": match_row.get("seed"),
        "execution_mode": execution_mode,
        "is_fixture": is_fixture,
        "status": status,
        "execution_completed": execution_completed,
        "all_expected_rounds_completed": all_expected_rounds_completed,
        "early_legitimate_termination": early_legitimate_termination,
        "incomplete_competition": incomplete_competition,
        "provider_failure": len(err_ev) > 0,
        "has_invalid_model_responses": parse_failures > 0,
        "has_rejected_actions": len(rejected_ev) > 0,
        "score_status": score_status,
        "scores": scores_out,
        "metrics": {
            "expected_rounds": expected_rounds,
            "actual_rounds": actual_rounds,
            "expected_actions": expected_actions,
            "expected_actions_for_actual_rounds": expected_actions_actual_rounds,
            "submitted_actions": len(submitted_ev),
            "accepted_actions": len(accepted_ev),
            "rejected_actions": len(rejected_ev),
            "parse_rejected_actions": parse_rejected,
            "rule_rejected_actions": rule_rejected,
            "duplicate_actions": duplicate_actions,
            "repeated_identical_actions": repeated_identical_actions,
            "inference_attempts": len(req_ev),
            "model_responses": len(resp_ev),
            "provider_failures": len(err_ev),
            "provider_failures_by_domain": dict(fault_domains),
            "provider_failures_by_kind": dict(error_kinds),
            "parse_failures": parse_failures,
            "timeouts": timeouts,
            "retries": retries,
            "failed_agent_turns": len(failed_slots),
            "agent_suspensions": suspension_reasons,
        },
        "final_outcome": {
            "status": status,
            "winner": match_row.get("winner", "") if execution_completed else "",
            "reason": completion_reason,
            "team_totals": {t: v.get("total", 0.0) for t, v in (scores_out["teams"] or {}).items()},
            "score_status": score_status,
        },
        "model_identities": model_identities,
        "replay_verification": {
            "log_intact": log_intact,
            "events": len(events),
            "first_bad_seq": log_integrity.get("first_bad_seq"),
            "replay_verified": replay_verified,
            "mismatch_count": len(mismatches),
            "mismatches": mismatches,
            "verdict": replay_integrity.get("verdict"),
        },
        "result_trustworthiness": {
            "trustworthy": trustworthy,
            "status": trust_status,
            "reasons": trust_reasons,
            "warnings": warnings,
        },
    }
