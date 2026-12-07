"""Tournament scheduling and resumable progression (v0.8.5, D8/D9).

Deterministic bracket generation for implemented formats plus asynchronous,
resumable progression: a tournament runs in a background worker thread, one
match at a time, and the HTTP API only starts/resumes/observes it. No
tournament operation blocks an HTTP request while competitions run.

Integrity (D12): every tournament match is created through the SAME shared
validation path as every other competition (validate_competition_config +
fingerprint). A tournament cannot offer an alternate path around preflight,
fixture prohibition in LIVE mode, or budget validation.

Winners (D8): a round is marked complete only after its match reaches an
authoritative terminal state, and the winner comes from the match record
(match.winner — the reducer-verified team id) mapped back to the bracket side.
Score sums are displayed in standings but never decide advancement.

Deterministic scheduling: given the same competitor order and base seed, the
generated rounds are identical every time. Per-match seeds derive as
base_seed + 1000 * round_no + seq, and role_reversal legs flip the base seed
by XOR 0x5A5A (documented, stable).

Honest labeling (D9): SUPPORTED_FORMATS is the authoritative registry. A
format that is not implemented must not be advertised as functional.
"""

import json
import threading
import time

SUPPORTED_FORMATS = [
    {"id": "round_robin", "name": "Round robin", "implemented": True,
     "description": "every competitor meets every other exactly once"},
    {"id": "elimination", "name": "Single elimination", "implemented": True,
     "description": "seeded bracket; later rounds generated as winners advance; "
                    "byes advance automatically"},
    {"id": "repeated_seeded", "name": "Repeated seeded competitions", "implemented": True,
     "description": "each pair meets `repeats` times with derived deterministic seeds"},
    {"id": "role_reversal", "name": "Role reversal", "implemented": True,
     "description": "each pair meets twice — second leg with deliberate role reversal"},
    {"id": "energy_budgeted", "name": "Energy-budgeted competitions", "implemented": True,
     "description": "round robin; every match carries the configured energy budget "
                    "(energy_budget_wh in tournament config)"},
    {"id": "architecture", "name": "Architecture comparison", "implemented": True,
     "description": "repeated seeded + role reversal — the full controlled-trial "
                    "research protocol (identical seeds, equal budgets, both legs)"},
]

SUPPORTED_FORMAT_IDS = tuple(f["id"] for f in SUPPORTED_FORMATS)

_REVERSAL_SEED_FLIP = 0x5A5A
_TERMINAL_MATCH_STATES = ("completed", "terminated", "failed", "cancelled", "interrupted")


def generate_rounds(fmt: str, competitors: list, seed: int = 1847,
                    repeats: int = 3) -> list:
    """Deterministically generate the bracket for a format.

    Returns a list of round specs:
    {round_no, seq, side_a, side_b, seed, role_reversal, phase, label}
    side_a/side_b are competitor ids, or "winner:<round_no>:<seq>" placeholders
    for elimination brackets, or "" for a bye."""
    competitors = [str(c) for c in competitors if c]
    if len(competitors) < 2 and fmt != "elimination":
        raise ValueError("at least 2 competitors are required")
    rounds = []
    if fmt == "round_robin" or fmt == "energy_budgeted":
        for i, (a, b) in enumerate(_circle_pairs(competitors)):
            rounds.append(_spec(len(rounds) + 1, i, a, b, seed, False, "league"))
    elif fmt == "repeated_seeded":
        n = max(1, min(int(repeats), 20))
        for r in range(n):
            for i, (a, b) in enumerate(_circle_pairs(competitors)):
                s = seed + 1000 * (r + 1) + i
                rounds.append(_spec(len(rounds) + 1, i, a, b, s, False,
                                    f"replay {r + 1}/{n}"))
    elif fmt == "role_reversal":
        legs = []
        for i, (a, b) in enumerate(_circle_pairs(competitors)):
            legs.append((a, b, seed + 1000 + i, False))
            legs.append((b, a, (seed + 1000 + i) ^ _REVERSAL_SEED_FLIP, True))
        for k, (a, b, s, rev) in enumerate(legs):
            rounds.append(_spec(len(rounds) + 1, k, a, b, s, rev,
                                "reversal leg 2" if rev else "reversal leg 1"))
    elif fmt == "architecture":
        n = max(1, min(int(repeats), 20))
        legs = []
        for r in range(n):
            for i, (a, b) in enumerate(_circle_pairs(competitors)):
                s = seed + 10000 * (r + 1) + i
                legs.append((a, b, s, False))
                legs.append((b, a, s ^ _REVERSAL_SEED_FLIP, True))
        for k, (a, b, s, rev) in enumerate(legs):
            rounds.append(_spec(len(rounds) + 1, k, a, b, s, rev,
                                f"trial {r + 1}/{n} leg {2 if rev else 1}"))
    elif fmt == "elimination":
        rounds = _elimination_bracket(competitors, seed)
    else:
        raise ValueError(f"unknown or unimplemented tournament format '{fmt}'")
    return rounds


def _spec(round_no, seq, a, b, seed, role_reversal, phase) -> dict:
    s = int(seed) ^ (_REVERSAL_SEED_FLIP if role_reversal else 0)
    return {"round_no": int(round_no), "seq": int(seq), "side_a": a or "",
            "side_b": b or "", "seed": s, "role_reversal": bool(role_reversal),
            "phase": phase}


def _circle_pairs(items: list) -> list:
    """Deterministic round-robin pairing (circle method), single leg."""
    xs = list(items)
    if len(xs) % 2:
        xs.append(None)          # None = bye
    n = len(xs)
    pairs = []
    for r in range(n - 1):
        for i in range(n // 2):
            a, b = xs[i], xs[n - 1 - i]
            if a is not None and b is not None:
                # alternate home/away by round for fairness
                pairs.append((a, b) if r % 2 == 0 else (b, a))
        xs = [xs[0]] + [xs[-1]] + xs[1:-1]
    return pairs


def _elimination_bracket(competitors: list, seed: int) -> list:
    """Single-elimination bracket. Head competitors get byes to the next round
    when the field is not a power of two; later rounds are generated
    immediately with winner placeholders that resolve as matches complete.
    Double-bye slots produce no phantom matches — their next-round slot is an
    explicit empty bye side."""
    import math
    n = len(competitors)
    if n < 2:
        raise ValueError("elimination needs at least 2 competitors")
    size = 2 ** math.ceil(math.log2(n))
    cur = list(competitors) + [""] * (size - n)   # byes at the tail
    total_rounds = math.ceil(math.log2(size))
    rounds = []
    round_no = 1
    while len(cur) > 1:
        nxt = []
        phase = "F" if round_no == total_rounds else \
            ("SF" if round_no == total_rounds - 1 else f"R{round_no}")
        seq = 0
        for i in range(0, len(cur), 2):
            a, b = cur[i], cur[i + 1]
            if not a and not b:
                nxt.append("")              # double bye — nobody advances
                continue
            rounds.append(_spec(round_no, seq, a, b, seed + 1000 * round_no + seq,
                                False, phase))
            nxt.append(f"winner:{round_no}:{seq}")
            seq += 1
        cur = nxt
        round_no += 1
    return rounds


def resolve_side(side: str, rounds: list) -> str:
    """Resolve a winner placeholder against completed rounds. Returns '' when
    the referenced match has not produced a winner yet."""
    if not side.startswith("winner:"):
        return side
    try:
        _, rn, sq = side.split(":")
        rn, sq = int(rn), int(sq)
    except ValueError:
        return ""
    for r in rounds:
        if r["round_no"] == rn and r["seq"] == sq:
            res = r.get("result") or {}
            return res.get("winner_side") or ""
    return ""


class TournamentProgressor:
    """Drives one tournament to completion in a background thread.

    Owned by the API layer via ctx.tournament_workers; one worker per
    tournament. Resumable: completed rounds are skipped, so an interrupted
    tournament continues where it stopped after an application restart."""

    def __init__(self, ctx, tid: str):
        self.ctx = ctx
        self.tid = tid
        self._stop = threading.Event()
        self._cancelled = threading.Event()
        self._cancel_reason = "cancelled by operator"
        self.thread = None

    # ------------------------------------------------------------ lifecycle
    def start(self) -> dict:
        if self.thread and self.thread.is_alive():
            return {"ok": True, "status": "already_running"}
        self._stop.clear()
        self._cancelled.clear()
        self.thread = threading.Thread(target=self._run, name=f"tournament-{self.tid[:8]}",
                                       daemon=True)
        self.thread.start()
        return {"ok": True, "status": "started"}

    def stop(self) -> dict:
        self._stop.set()
        return {"ok": True}

    def cancel(self, reason: str = "cancelled by operator") -> dict:
        self._cancel_reason = reason or "cancelled by operator"
        self._cancelled.set()
        self._stop.set()
        return {"ok": True, "status": "cancelling"}

    # ------------------------------------------------------------ progression
    def _run(self):
        ctx, db = self.ctx, self.ctx.db
        t = db.get_tournament(self.tid)
        if not t:
            return
        cfg = t.get("config") or {}
        db.upsert_tournament({"id": t["id"], "name": t["name"],
                              "scenario_id": t["scenario_id"],
                              "config": cfg, "status": "running",
                              "season_id": t.get("season_id") or ""})
        rounds = db.list_tournament_rounds(self.tid)
        try:
            # one pass over the pending rounds; byes and placeholders resolve
            # as earlier rounds complete, so loop until nothing is pending.
            # Rounds are RE-READ at the start of every pass AND updated in the
            # local list immediately — the bye path must never re-process a
            # stale row (that spun the worker forever marking the same bye).
            while not self._stop.is_set():
                progressed = False
                rounds = db.list_tournament_rounds(self.tid)
                for rnd in rounds:
                    if self._stop.is_set():
                        break
                    if rnd["status"] in ("done", "bye", "error", "cancelled"):
                        continue
                    a_raw, b_raw = rnd["side_a"], rnd["side_b"]
                    # resolve winner placeholders; an unresolved placeholder
                    # means an earlier match has not produced a winner yet
                    if a_raw.startswith("winner:"):
                        a = resolve_side(a_raw, rounds)
                        if not a:
                            continue
                    else:
                        a = a_raw
                    if b_raw.startswith("winner:"):
                        b = resolve_side(b_raw, rounds)
                        if not b:
                            continue
                    else:
                        b = b_raw
                    if not a and not b:
                        db.update_tournament_round(rnd["id"], {"status": "error",
                                                               "result": {"error": "no competitors resolved"}})
                        rnd["status"] = "error"
                        progressed = True
                        continue
                    if not a or not b:
                        # bye: the present side advances untouched — no match,
                        # no fabricated winner
                        db.update_tournament_round(rnd["id"], {
                            "status": "bye",
                            "result": {"bye": True, "winner_side": a or b}})
                        rnd["status"] = "bye"          # keep the local list truthy
                        progressed = True
                        continue
                    self._play_round(ctx, t, rnd, rounds)
                    if self._stop.is_set():
                        break
                    progressed = True
                    rnd["status"] = "done"
                    rounds = db.list_tournament_rounds(self.tid)   # refresh results
                if not progressed:
                    break
            if self._cancelled.is_set():
                return
            if self._stop.is_set():
                return
            rounds = db.list_tournament_rounds(self.tid)
            pending = [r for r in rounds if r["status"] in ("pending", "running")]
            errored = [r for r in rounds if r["status"] == "error"]
            if pending:
                # honest terminal state: unresolved rounds are visible, never
                # silently claimed complete
                status = "partial"
                db.set_setting(f"tournament_note:{self.tid}",
                               {"note": f"{len(pending)} round(s) could not resolve "
                                        "(an upstream match produced no winner)"})
            elif errored:
                status = "partial"
            else:
                status = "done"
            db.upsert_tournament({"id": t["id"], "name": t["name"],
                                  "scenario_id": t["scenario_id"],
                                  "config": cfg, "status": status,
                                  "season_id": t.get("season_id") or ""})
        except Exception as exc:                       # never leave a zombie worker
            import traceback
            traceback.print_exc()
            db.upsert_tournament({"id": t["id"], "name": t["name"],
                                  "scenario_id": t["scenario_id"],
                                  "config": cfg, "status": "failed",
                                  "season_id": t.get("season_id") or ""})
            db.set_setting(f"tournament_error:{self.tid}",
                           {"error": str(exc)[:400]})

    def _play_round(self, ctx, t, rnd, rounds):
        """Run one bracket match through the SHARED competition creation path
        and record the authoritative outcome."""
        db = ctx.db
        a = resolve_side(rnd["side_a"], rounds)
        b = resolve_side(rnd["side_b"], rounds)
        cfg = t.get("config") or {}
        spec = (rnd.get("result") or {}).get("spec") or {}
        db.update_tournament_round(rnd["id"], {"status": "running"})
        try:
            outcome = _run_tournament_match(ctx, t, rnd, a, b, spec=spec, stop=self._stop)
        except Exception as exc:
            db.update_tournament_round(rnd["id"], {
                "status": "error",
                "result": {"spec": spec, "error": str(exc)[:300]}})
            return
        # D8: the round is complete only when the match reached a terminal
        # state, and the winner is the match's authoritative winner mapped to
        # the bracket side — never a score comparison.
        status = outcome.get("status")
        if self._cancelled.is_set() or status == "cancelled":
            db.update_tournament_round(rnd["id"], {
                "status": "cancelled",
                "match_id": outcome.get("match_id", ""),
                "result": {"spec": spec or {},
                           "match_id": outcome.get("match_id", ""),
                           "status": "cancelled",
                           "note": self._cancel_reason}})
            self._stop.set()
            return
        if self._stop.is_set() or status == "interrupted" or status not in _TERMINAL_MATCH_STATES:
            db.update_tournament_round(rnd["id"], {"status": "running", "match_id": outcome.get("match_id", "")})
            self._stop.set()
            return
        winner_team = outcome.get("winner") or ""
        winner_side = ""
        if status == "completed":
            winner_side = {"purple": a, "orange": b}.get(winner_team, "")
        db.update_tournament_round(rnd["id"], {
            "status": "done",
            "match_id": outcome.get("match_id", ""),
            # the generated spec (phase/seed/role_reversal) is preserved with
            # the outcome — resumable brackets and the UI read it afterwards
            "result": {"spec": spec or {},
                       "match_id": outcome.get("match_id", ""),
                       "status": status, "winner_team": winner_team,
                       "winner_side": winner_side,
                       "totals": outcome.get("totals") or {},
                       "note": "" if status == "completed" else
                       f"match did not complete ({status}) — no winner awarded"}})


# ----------------------------------------------------------------- match creation

def _run_tournament_match(ctx, t, rnd, side_a, side_b, spec=None, stop=None) -> dict:
    """Create and run ONE tournament match through the shared validation path.

    Returns {match_id, status, winner, totals}."""
    from ..engine.scenario import resolve_effective_scenario
    from .integrity import validate_competition_config, DEFAULT_BUDGET

    db = ctx.db
    cfg = t.get("config") or {}
    mid = rnd.get("match_id") or ""
    if not mid:
        prior = [m for m in db.list_matches() if m.get("parent_match_id") == t["id"]
                 and (m.get("config") or {}).get("tournament_round_id") == rnd["id"]]
        if len(prior) > 1:
            raise ValueError("multiple recorded matches for tournament round; operator review required")
        if prior:
            mid = prior[0]["id"]
    if not mid:
        if stop is not None and stop.is_set():
            return {"match_id": "", "status": "interrupted"}
        s = db.get_scenario(t["scenario_id"])
        if not s:
            raise ValueError(f"scenario '{t['scenario_id']}' not found")
        cfg = t.get("config") or {}
        spec = spec or {}
        roster = {"purple": {"roster_id": side_a}, "orange": {"roster_id": side_b}}
        resolved = _resolve_roster_for_classification(ctx, s, roster)
        mode = (cfg.get("execution_mode") or _classify_roster_mode(ctx, resolved))
        body = {
            "execution_mode": mode,
            "scenario_id": t["scenario_id"],
            "seed": int(spec.get("seed", (cfg.get("seed") or 1847) + 1000 * rnd["round_no"] + rnd["seq"])),
            "budget": cfg.get("budget") or dict(DEFAULT_BUDGET),
            **({"max_turns": int(cfg["max_turns"])} if cfg.get("max_turns") is not None else {}),
            "energy": bool(cfg.get("energy")),
            "role_reversal": bool(spec.get("role_reversal")),
            "roster": roster,
            "title": f"{t['name']} {spec.get('phase', '')} R{rnd['round_no']}: "
                     f"{side_a} vs {side_b}".replace("  ", " "),
            "kind": "tournament",
            "parent_match_id": t["id"],
            "season_id": t.get("season_id") or "",
            "config": {"tournament_round_id": rnd["id"], **({"energy_sources": []} if cfg.get("energy") else {})},
        }
        # D12: the SAME authoritative validation every competition must pass —
        # live mode rejects fixtures, blank models, bad roles, bad budgets.
        val = validate_competition_config(ctx.db, body)
        if not val["ready"]:
            detail = "; ".join(c["detail"] for c in val["checks"] if not c["ok"])[:400]
            raise ValueError(f"tournament match rejected by shared validation: {detail}")
        body["preflight_fingerprint"] = val["fingerprint"]

        # create through the shared route handler (same enforcement as the GUI)
        from .api import _match_create
        res = _match_create(ctx, [], {}, body)   # (ctx, rest, query, body)
        mid = res[1]["match"]["id"]

    db.update_tournament_round(rnd["id"], {"status": "running", "match_id": mid})
    m = db.get_match(mid)
    if not m:
        raise ValueError("linked tournament match is missing; refusing to invent replacement history")
    if m["status"] not in ("completed", "terminated", "failed", "cancelled"):
        if stop is not None and stop.is_set():
            return {"match_id": mid, "status": "interrupted"}
        runner = _start_runner(ctx, mid, t)
        _wait_terminal(ctx, mid, runner, cfg, stop=stop)
    m = db.get_match(mid)
    scores = db.get_scores(mid)
    totals = {}
    for sc in scores:
        if sc["kind"] == "team":
            totals[sc["subject"]] = _team_total(sc)
    return {"match_id": mid, "status": m["status"], "winner": m.get("winner", ""),
            "totals": totals}


def _resolve_roster_for_classification(ctx, scenario, roster):
    """Resolve roster ids without persisting (used to classify the mode)."""
    from .api import _resolve_roster
    return _resolve_roster(ctx.db, scenario, roster)


def _classify_roster_mode(ctx, resolved) -> str:
    """Honest default execution mode from the actual roster composition."""
    from .integrity import participant_kind
    kinds = []
    for team, side in (resolved or {}).items():
        for ent in (side.get("agents") or []):
            ep = ctx.db.get_endpoint(ent.get("endpoint_id") or "") if ent.get("endpoint_id") else None
            kinds.append(participant_kind(ent, ep))
    if not kinds:
        raise ValueError("tournament roster has no agents")
    if all(k == "live" for k in kinds):
        return "live"
    if all(k == "fixture" for k in kinds):
        return "fixture"
    if all(k == "human" for k in kinds):
        return "human"
    raise ValueError(
        "mixed or human participation requires an explicitly selected execution "
        "mode in the tournament configuration (config.execution_mode)")


def _start_runner(ctx, mid: str, t) -> object:
    from .conductor import MatchRunner
    with ctx.runner_lock:
        if ctx.shutting_down.is_set():
            raise ValueError("application is shutting down")
        runner = ctx.runners.get(mid)
        if runner and runner._thread and runner._thread.is_alive():
            return runner
        cfg = {**(ctx.db.get_setting("server", {}) or {}), **(ctx.db.get_match(mid).get("config") or {})}
        runner = MatchRunner(mid, ctx.db, broadcast=ctx.hub.broadcast, turn_delay_ms=0,
                             prompt_max_chars=int(cfg.get("prompt_max_chars", 24000)),
                             request_timeout=float(cfg.get("request_timeout_s", 1800)))
        ctx.runners[mid] = runner
        res = runner.start()
        if res.get("error"):
            raise ValueError(res["error"])
        return runner


def _wait_terminal(ctx, mid: str, runner, cfg: dict, stop=None):
    """Wait for a terminal match state. Runs INSIDE the tournament worker
    thread, so nothing blocks an HTTP request. Inference timeouts are the
    configured ones (request_timeout); the safety cap is generous and honest —
    exceeding it marks the match terminated, never a fabricated winner."""
    max_hours = float(cfg.get("max_match_hours") or 8.0)
    deadline = time.monotonic() + max_hours * 3600
    while time.monotonic() < deadline:
        if stop is not None and stop.is_set():
            return
        m = ctx.db.get_match(mid)
        if (m or {}).get("status") in _TERMINAL_MATCH_STATES:
            if m["status"] in ("running", "paused"):   # defensive; not reachable
                continue
            # Match status is persisted before final scores and events. Wait
            # until the writer has finished before collecting round evidence.
            runner.wait_finished(timeout=1)
            if runner._thread and runner._thread.is_alive():
                continue
            return
        if not (runner._thread and runner._thread.is_alive()):
            m = ctx.db.get_match(mid)
            if (m or {}).get("status") not in _TERMINAL_MATCH_STATES:
                ctx.db.update_match(mid, {"status": "failed",
                                          "finished_at": m.get("finished_at") or ""})
            return
        time.sleep(0.5)
    # safety cap exceeded — stop the runner and record honestly
    runner.terminate("tournament safety cap exceeded")
    runner.wait_finished(timeout=30)
    # Never overwrite a still-running or already completed match's outcome.


def _team_total(sc_row) -> float:
    w = sc_row.get("weighted") or {}
    return round(sum(v for v in w.values() if isinstance(v, (int, float))), 2)


def standings(ctx, tid: str) -> list:
    """Standings from authoritative round results only (wins from the match
    winner mapped to a side; totals displayed, never deciding anything)."""
    db = ctx.db
    rounds = db.list_tournament_rounds(tid)
    table: dict = {}
    for rnd in rounds:
        res = rnd.get("result") or {}
        a, b = resolve_side(rnd["side_a"], rounds), resolve_side(rnd["side_b"], rounds)
        for side in (a, b):
            if side:
                table.setdefault(side, {"played": 0, "wins": 0, "draws": 0,
                                        "byes": 0, "points": 0.0})
        if rnd["status"] == "bye":
            side = a or b
            if side:
                table[side]["byes"] += 1
            continue
        if rnd["status"] != "done" or res.get("status") != "completed":
            continue
        if not a or not b:
            continue
        totals = res.get("totals") or {}
        table[a]["points"] += totals.get("purple", 0.0)
        table[b]["points"] += totals.get("orange", 0.0)
        ws = res.get("winner_side") or ""
        table[a]["played"] += 1
        table[b]["played"] += 1
        if not ws:
            table[a]["draws"] += 1
            table[b]["draws"] += 1
        elif ws == a:
            table[a]["wins"] += 1
        elif ws == b:
            table[b]["wins"] += 1
        else:
            # authoritative winner matches neither side (defensive) — record
            # the anomaly in the standings row
            table[a]["anomalies"] = table[a].get("anomalies", 0) + 1
    return sorted(([{"roster": k, **v} for k, v in table.items()]),
                  key=lambda r: (-r["wins"], -r["points"]))


def cancel_tournament(ctx, tid: str, reason: str = "cancelled by operator") -> dict:
    """Cancel a tournament, stop its worker, and cancel active/pending rounds."""
    db = ctx.db
    t = db.get_tournament(tid)
    if not t:
        return {"error": "tournament not found", "code": 404}
    if t.get("status") == "cancelled":
        return {"ok": True, "status": "cancelled", "already_cancelled": True}
    if t.get("status") in ("done", "partial", "failed"):
        return {"error": f"tournament already finished with status '{t.get('status')}'", "code": 409}

    with ctx.tournament_lock:
        worker = ctx.tournament_workers.get(tid)
        if worker:
            worker.cancel(reason)

    # Cancel any active runner belonging to this tournament
    active_runners = []
    with ctx.runner_lock:
        for mid, r in ctx.runners.items():
            m = db.get_match(mid)
            if m and m.get("parent_match_id") == tid and m.get("status") in ("running", "paused"):
                r.terminate(reason, status="cancelled")
                active_runners.append(r)
    for r in active_runners:
        r.wait_finished(timeout=5.0)
    if worker and worker.thread and worker.thread.is_alive():
        worker.thread.join(timeout=5.0)

    rounds = db.list_tournament_rounds(tid)
    for rnd in rounds:
        if rnd["status"] in ("pending", "running"):
            mid = rnd.get("match_id") or ""
            m_status = (db.get_match(mid) or {}).get("status") if mid else ""
            res = dict(rnd.get("result") or {})
            res.update({"status": m_status or "cancelled", "note": reason})
            db.update_tournament_round(rnd["id"], {"status": "cancelled", "result": res})

    db.upsert_tournament({
        "id": t["id"], "name": t["name"], "scenario_id": t["scenario_id"],
        "config": t.get("config") or {}, "status": "cancelled",
        "season_id": t.get("season_id") or "",
    })
    return {"ok": True, "tournament_id": tid, "status": "cancelled", "reason": reason}


def export_tournament(ctx, tid: str, fmt: str = "json") -> dict:
    from .reporting import build_match_metrics_and_results
    t = ctx.db.get_tournament(tid)
    if not t:
        return {"error": "tournament not found"}
    rounds = ctx.db.list_tournament_rounds(tid)
    st = standings(ctx, tid)
    enriched_rounds = []
    for rnd in rounds:
        spec = (rnd.get("result") or {}).get("spec") or {}
        entry = {**rnd, "phase": spec.get("phase", ""), "seed": spec.get("seed")}
        if rnd.get("match_id"):
            m = ctx.db.get_match(rnd["match_id"])
            if m:
                rep = build_match_metrics_and_results(ctx.db, m, runner=ctx.runner(m["id"]))
                entry["match_truth"] = {
                    "status": rep["status"],
                    "winner": rep["final_outcome"]["winner"],
                    "score_status": rep["score_status"],
                    "replay_verified": rep["replay_verification"]["replay_verified"],
                    "result_trustworthiness": rep["result_trustworthiness"],
                    "metrics": rep["metrics"],
                }
        enriched_rounds.append(entry)
    if fmt == "csv":
        import csv, io
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["tournament_id", "round_no", "seq", "phase", "side_a", "side_b",
                    "status", "match_id", "winner_side", "replay_verified", "trust_status"])
        for r in enriched_rounds:
            res = r.get("result") or {}
            mt = r.get("match_truth") or {}
            w.writerow([
                tid, r.get("round_no"), r.get("seq"), r.get("phase"),
                r.get("side_a"), r.get("side_b"), r.get("status"),
                r.get("match_id"), res.get("winner_side", ""),
                mt.get("replay_verified", ""), (mt.get("result_trustworthiness") or {}).get("status", ""),
            ])
        return {"tournament_id": tid, "format": "csv", "csv": out.getvalue()}
    return {"tournament": t, "standings": st, "rounds": enriched_rounds, "format": "json"}
