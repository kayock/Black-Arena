"""Phase 8: Research Experiment Builder.

An experiment definition is a versioned JSON package: a scenario, two or more
"arms" (roster variants), and a trial count per arm. The runner executes real
matches sequentially (mock or live endpoints — never simulated results) and
aggregates honest statistics. A single competition is never treated as
conclusive evidence; reports always include variability and limitations.
"""

import json
import statistics
from typing import Optional

from ..util.jsonutil import now_iso, new_id
from ..engine.modes import MODES
from .conductor import MatchRunner


def default_definition() -> dict:
    return {
        "name": "New experiment",
        "scenario_id": "",
        "seed_base": 2000,
        "trials_per_arm": 2,
        "turn_delay_ms": 0,
        "notes": "",
        "arms": [],
    }


def validate_definition(defn: dict) -> Optional[str]:
    if not isinstance(defn, dict):
        return "definition must be an object"
    if not defn.get("scenario_id"):
        return "scenario_id required"
    if not isinstance(defn.get("arms"), list) or len(defn["arms"]) < 2:
        return "at least two arms are required for a comparison"
    for arm in defn["arms"]:
        if not isinstance(arm, dict) or not arm.get("label") or not isinstance(arm.get("roster"), dict):
            return "each arm needs a label and a roster object"
    t = defn.get("trials_per_arm", 1)
    if not isinstance(t, int) or not (1 <= t <= 20):
        return "trials_per_arm must be an integer in [1, 20]"
    return None


class ExperimentRunner:
    """Executes trial matches sequentially and aggregates results."""

    def __init__(self, db, hub_broadcast, prompt_max_chars=24000, start_match=None, stopping=None):
        self.db = db
        self.broadcast = hub_broadcast
        self.prompt_max_chars = prompt_max_chars
        self.start_match = start_match or (lambda runner: runner.start())
        self.stopping = stopping or (lambda: False)

    def run(self, experiment_id: str, max_wait_per_match: float = 600.0) -> dict:
        exp = self.db.get_experiment(experiment_id)
        if not exp:
            return {"error": "experiment not found"}
        defn = exp["definition"]
        err = validate_definition(defn)
        if err:
            return {"error": err}
        scenario = self.db.get_scenario(defn["scenario_id"])
        if not scenario:
            return {"error": f"scenario '{defn['scenario_id']}' not found"}
        self.db.upsert_experiment({"id": experiment_id, "name": exp["name"],
                                   "definition": defn, "status": "running"})
        trials = []
        incomplete = False
        import time as _time
        for arm in defn["arms"]:
            for trial_no in range(1, int(defn.get("trials_per_arm", 1)) + 1):
                if self.stopping():
                    incomplete = True
                    break
                seed = int(defn.get("seed_base", 2000)) + trial_no - 1
                # D12 (v0.8.5): experiments go through the SAME authoritative
                # validation path as every competition — no alternate route
                # around validation and fingerprint stamping.
                from .api import create_validated_competition
                body = {
                    "scenario_id": defn["scenario_id"], "seed": seed,
                    "roster": arm["roster"],
                    "title": f"[exp:{exp['name']}] {arm['label']} trial {trial_no}",
                    "kind": "experiment", "parent_match_id": experiment_id,
                }
                try:
                    match_row, _val = create_validated_competition(
                        self.db, body, require_operator_fingerprint=False)
                    match_id = match_row["id"]
                except Exception as e:
                    trials.append({"arm": arm["label"], "trial": trial_no,
                                   "error": str(getattr(e, "message", e))[:300]})
                    continue
                runner = MatchRunner(match_id, self.db, broadcast=self.broadcast,
                                     turn_delay_ms=int(defn.get("turn_delay_ms", 0)),
                                     prompt_max_chars=self.prompt_max_chars)
                res = self.start_match(runner)
                if res.get("error"):
                    trials.append({"arm": arm["label"], "trial": trial_no,
                                   "match_id": match_id, "error": res["error"]})
                    continue
                deadline = _time.monotonic() + max_wait_per_match
                while not self.stopping() and _time.monotonic() < deadline:
                    m = self.db.get_match(match_id)
                    if m["status"] in ("completed", "terminated"):
                        break
                    _time.sleep(0.1)
                m = self.db.get_match(match_id)
                if m["status"] not in ("completed", "terminated"):
                    runner.shutdown_drain()
                    m = self.db.get_match(match_id)
                    trials.append({"arm": arm["label"], "trial": trial_no,
                                   "match_id": match_id, "status": m["status"],
                                   "error": "trial wait expired; remaining trials not started",
                                   "incomplete": True})
                    incomplete = True
                    break
                scores = self.db.get_scores(match_id)
                events = self.db.get_events(match_id)
                trials.append(self._summarize_trial(arm["label"], trial_no, match_id, m, scores, events))
            if incomplete:
                break
        report = self._aggregate(defn, trials)
        self.db.upsert_experiment({"id": experiment_id, "name": exp["name"],
                                   "definition": defn, "status": "partial" if incomplete or any(t.get("error") or t.get("status") != "completed" for t in trials) else "done",
                                   "report": report})
        return {"experiment_id": experiment_id, "report": report}

    def _summarize_trial(self, arm, trial_no, match_id, match, scores, events) -> dict:
        totals = {}
        agents = {}
        for sc in scores:
            if sc["kind"] == "team":
                totals[sc["subject"]] = round(sum(v for v in (sc["weighted"] or {}).values()
                                                  if isinstance(v, (int, float))), 2)
            else:
                agents[sc["subject"]] = {k: (sc["raw"] or {}).get(k) for k in
                                         ("captures", "false_claims", "invalid_actions",
                                          "tokens_used", "docs_created")}
        fail = {
            "model_errors": sum(1 for e in events if e["type"] == "model_error"),
            "rejected_actions": sum(1 for e in events if e["type"] == "action_rejected"),
            "suspensions": sum(1 for e in events if e["type"] == "agent_suspended"),
        }
        latencies = [e["payload"].get("latency_ms") for e in events
                     if e["type"] == "model_response" and e["payload"].get("latency_ms")]
        return {"arm": arm, "trial": trial_no, "match_id": match_id,
                "status": match["status"], "winner": match.get("winner", ""),
                "team_totals": totals, "agent_metrics": agents,
                "failures": fail,
                "latency_ms_mean": round(statistics.mean(latencies), 1) if latencies else None}

    def _aggregate(self, defn: dict, trials: list) -> dict:
        arms = {}
        for t in trials:
            arms.setdefault(t["arm"], []).append(t)
        arm_reports = []
        for label, ts in arms.items():
            completed = [t for t in ts if t.get("status") == "completed" and not t.get("incomplete") and not t.get("error")]
            wins = sum(1 for t in completed if t.get("winner"))
            totals = [v for t in completed for v in (t.get("team_totals") or {}).values()]
            captures = [m.get("captures") or 0 for t in completed for m in (t.get("agent_metrics") or {}).values()]
            false_claims = [m.get("false_claims") or 0 for t in completed for m in (t.get("agent_metrics") or {}).values()]
            invalid = [m.get("invalid_actions") or 0 for t in completed for m in (t.get("agent_metrics") or {}).values()]
            tokens = [m.get("tokens_used") or 0 for t in completed for m in (t.get("agent_metrics") or {}).values()]
            errors = sum((t.get("failures") or {}).get("model_errors", 0) for t in ts)
            rejected = sum((t.get("failures") or {}).get("rejected_actions", 0) for t in ts)
            susp = sum((t.get("failures") or {}).get("suspensions", 0) for t in ts)

            def _stats(xs):
                xs = [x for x in xs if x is not None]
                if not xs:
                    return {"mean": None, "stdev": None, "n": 0}
                return {"mean": round(statistics.mean(xs), 2),
                        "stdev": round(statistics.stdev(xs), 2) if len(xs) > 1 else 0.0,
                        "n": len(xs)}
            arm_reports.append({
                "arm": label, "trials": len(ts), "errors": errors,
                "completed": sum(1 for t in ts if t.get("status") == "completed"),
                "wins_decided": wins,
                "score": _stats(totals), "captures": _stats(captures),
                "false_claims": _stats(false_claims), "invalid_actions": _stats(invalid),
                "tokens_used": _stats(tokens),
                "suspensions": susp, "rejected_actions_total": rejected,
            })
        return {
            "generated_at": now_iso(),
            "arms": arm_reports,
            "trials": trials,
            "limitations": [
                "Small trial counts: treat every number as an observation, not a conclusion.",
                "Determinism applies to scenario setup; model behavior varies between trials.",
                "Failure classifications (model errors, suspensions) are part of the measurement.",
            ],
            "constitution_note": "Scores come from the evidence-based scoring engine only.",
        }


def report_to_markdown(exp: dict) -> str:
    rep = exp.get("report") or {}
    lines = [f"# Experiment — {exp.get('name')}", "",
             f"Definition id: `{exp.get('id')}` · status: {exp.get('status')}", ""]
    lines.append("| arm | trials | completed | wins | score mean ± stdev | captures | false claims | invalid actions | tokens | model errors |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for a in rep.get("arms") or []:
        s = a.get("score") or {}
        lines.append(f"| {a['arm']} | {a['trials']} | {a.get('completed')} | {a.get('wins_decided')} "
                     f"| {s.get('mean')} ± {s.get('stdev')} | {(a.get('captures') or {}).get('mean')} "
                     f"| {(a.get('false_claims') or {}).get('mean')} | {(a.get('invalid_actions') or {}).get('mean')} "
                     f"| {(a.get('tokens_used') or {}).get('mean')} | {a.get('errors')} |")
    lines.append("")
    for lim in rep.get("limitations") or []:
        lines.append(f"- {lim}")
    return "\n".join(lines) + "\n"
