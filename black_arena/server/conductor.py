"""Match conductor.

One conductor per running match. The pure reducer holds the board; the
conductor feeds each agent cell its fogged projection, calls the model adapter
(the only HTTP client), validates the returned verb, and hands the result to
the reducer. Everything observable is emitted to the Witness.

Controls: start / pause / resume / terminate / reset.
"""

import json
from types import SimpleNamespace
import threading
import time
import concurrent.futures
from concurrent.futures import ThreadPoolExecutor
from typing import Optional, Callable

from ..engine import actions as ACT
from .scheduler import InferenceScheduler, get_scheduler, SchedulerFull
from ..engine import events as E
from ..engine import modes
from ..engine import scoring
from ..engine.scenario import (build_initial_state, resolve_effective_scenario,
                               apply_role_reversal,
                               validate_scenario, ScenarioError)
from ..engine.state import ArenaState, AgentState
from ..agents.parser import answer_text, parse_action
from ..agents.protocols import parse_with_protocol, corrective_retry_for, protocol_instruction
from ..engine import identifiers as ID
from ..engine.events import E_PROTOCOL_PARSE
from ..agents.memory import MemoryPolicy, append_note, effective_lessons
from ..agents.prompt import build_prompt
from ..engine.projection import build_projection
from ..util.jsonutil import canonical_json
from ..adapters import get_adapter, AdapterError
from ..adapters.base import PendingRequest
from ..witness.recorder import WitnessRecorder
from ..util.jsonutil import now_iso, canonical_hash, truncate


def _classify_model_identity(configured: str, served: str):
    """Distinguish exact configured-vs-served identity without silent substitution."""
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


def _action_response_text(result: dict, protocol: str) -> str:
    calls = result.get("tool_calls")
    if calls and protocol in ("auto", "openai_tool_calls"):
        return canonical_json({"tool_calls": calls})
    return result.get("text", "")


MAX_CONSECUTIVE_ERRORS = 3

# D1 (v0.8.5): fault-domain classification. AdapterError kinds describe the
# transport, adapter layer, configuration or scheduling — NOT the competitor.
# A model that answers unusably is rejected through the action parser
# (action_rejected), never through the model-error path. Adapter faults are
# counted separately (endpoint_failures) and suspend with an honest reason;
# they never increment a model's consecutive-error counter. Adapters that one
# day report a genuine model-level failure may add that kind here.
MODEL_FAULT_KINDS: set = set()
# per-request generation-limit parameter per adapter kind (D15): constrains
# ONE generation to the remaining competition budget without touching the
# endpoint's stored inference parameters.
_GENERATION_LIMIT_PARAM = {
    "openai_compat": "max_tokens", "vllm": "max_tokens", "lmstudio": "max_tokens",
    "lemonade": "max_tokens", "ollama": "num_predict", "llamacpp": "n_predict",
}
MAX_ENDPOINT_FAILURES = 6


def classify_execution(bindings: dict, db) -> dict:
    """v0.8 execution-classification: WHAT actually ran, recorded with the
    evidence that supports it. HTTP alone never implies genuine AI — a mock
    fixture endpoint or a programmed participant is a fixture; declared-real
    inference is labeled DECLARED/UNVERIFIED unless independently observable
    evidence exists. Never silently upgraded."""
    per_agent = {}
    for aid, b in (bindings or {}).items():
        if b.get("endpoint_kind") == "human":
            per_agent[aid] = {"inference": "human_participant", "verification": "operator_recorded"}
        elif b.get("endpoint_kind") == "mock":
            per_agent[aid] = {"inference": "mock_inference_fixture",
                              "verification": "fixture_independently_labeled"}
        elif b.get("participant_id"):
            pid = b.get("participant_id")
            part = db.get_participant(pid) if db else None
            caps = (part or {}).get("capabilities") or {}
            declared = str(caps.get("inference_source") or caps.get("inference") or "undeclared")
            if "mock" in declared or "fixture" in declared:
                per_agent[aid] = {"inference": "mock_inference_fixture",
                                  "verification": "fixture_self_declared",
                                  "declared_by": "participant"}
            elif declared == "undeclared":
                per_agent[aid] = {"inference": "programmed_or_unknown",
                                  "verification": "no_inference_declaration",
                                  "declared_by": "participant"}
            else:
                per_agent[aid] = {"inference": "real_inference_declared",
                                  "verification": "declared_unverified",
                                  "declared_source": declared,
                                  "declared_by": "participant"}
        else:
            ep = db.get_endpoint(b.get("endpoint_id") or "") if db else None
            if ep and (ep.get("fixture") or (ep.get("kind") or "") == "mock"):
                per_agent[aid] = {"inference": "mock_inference_fixture",
                                  "verification": "fixture_independently_labeled"}
            else:
                per_agent[aid] = {"inference": "real_inference_declared",
                                  "verification": "declared_unverified",
                                  "declared_source": (ep or {}).get("base_url", "configured_endpoint")}
    kinds = {v["inference"] for v in per_agent.values()}
    if kinds <= {"human_participant"}:
        classification, verification = "human_participant", "operator_recorded"
    elif kinds <= {"mock_inference_fixture"}:
        classification, verification = "mock_inference_fixture", "fixture"
    elif kinds == {"programmed_or_unknown"}:
        classification, verification = "programmed_deterministic_fixture", "fixture"
    elif kinds <= {"real_inference_declared"}:
        classification, verification = "real_inference_declared", "declared_unverified"
    elif kinds <= {"real_inference_declared", "human_participant"}:
        classification, verification = "mixed_real_inference", "declared_unverified"
    elif kinds <= {"real_inference_declared", "mock_inference_fixture",
                   "programmed_or_unknown", "human_participant"}:
        classification, verification = "mixed_fixture_and_declared_real", "mixed"
    else:
        classification, verification = "mixed", "mixed"
    return {"classification": classification, "verification": verification,
            "agents": per_agent,
            "note": "declared_real is a researcher/participant declaration; the "
                    "arena records endpoint identity and timing but cannot "
                    "independently verify model authenticity"}


class MatchRunner:
    def __init__(self, match_id: str, db, broadcast=None, turn_delay_ms: int = 800,
                 prompt_max_chars: int = 24000, request_timeout: float = 1800.0,
                 energy_cfg: Optional[dict] = None):
        self.match_id = match_id
        self.db = db
        self.broadcast = broadcast or (lambda ev: None)
        self.turn_delay_ms = turn_delay_ms
        self.prompt_max_chars = prompt_max_chars
        self.request_timeout = request_timeout

        self._lock = threading.RLock()
        self._thread: Optional[threading.Thread] = None
        self._pause = threading.Event()
        self._pause_abort = threading.Event()
        self._stop = threading.Event()
        self._terminate = threading.Event()
        self._terminate_status = "terminated"
        self._terminate_reason = "terminated by operator"
        self._step_cv = threading.Condition()
        self._in_step = False
        self._active_pending: Optional[PendingRequest] = None
        self.human_inputs: dict = {}          # agent_id -> submitted JSON text (Phase 13)
        self.human_awaiting: set = set()      # agents currently waiting on the console
        self.human_timeout_s: float = 3600.0
        self.resume_from = False
        self.fed_hook: Optional[Callable[[dict], None]] = None   # federation outbox hook
        self.energy_cfg: dict = dict(energy_cfg or {})   # sources/price/baseline/boundary/budget
        self.energy_session = None
        self.hw_sampler = None
        self.fed_actions: dict = {}      # (agent_id, turn) -> verified submission payload
        self._fed_lab_id = "lab_local"
        self.scheduler = get_scheduler(self.db)
        self.protocol_metrics = {}   # agent_id -> protocol research metrics

        self.state: Optional[ArenaState] = None
        self.recorder: Optional[WitnessRecorder] = None
        self.effective_doc: Optional[dict] = None
        self.constitution: dict = {}
        self.bindings: dict = {}
        self.templates: dict = {}
        self.memories: dict = {}
        self.rotation: list = []
        # D1 (v0.8.5): endpoint/adapter fault counter per agent — deliberately
        # conductor-side so AgentState.to_dict (and therefore recorded state
        # hashes and replay integrity) is unchanged.
        self._endpoint_failures: dict = {}
        # D20 (v0.8.5): bounded inference-worker lifecycle registry.
        self._workers: list = []
        self._workers_lock = threading.Lock()
        self._worker_prefix = f"inference-{id(self):x}-"

    # ------------------------------------------------------------- lifecycle
    def start(self) -> dict:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return {"error": "match already running"}
            match = self.db.get_match(self.match_id)
            if not match:
                return {"error": "match not found"}
            if match["status"] in ("running", "paused"):
                return {"error": f"match is {match['status']}"}
            if match["status"] in ("cancelled", "completed", "terminated", "failed"):
                return {"error": f"cannot start match in terminal status '{match['status']}'"}
            snapshot = (match.get("config") or {}).get("scenario_snapshot")
            scenario = {"definition": snapshot} if snapshot is not None else self.db.get_scenario(match["scenario_id"])
            if not scenario:
                return {"error": f"scenario '{match['scenario_id']}' missing"}

            try:
                _defn = scenario["definition"]
                if ((match.get("config") or {}).get("role_reversal")):
                    _defn = apply_role_reversal(_defn)
                self.effective_doc = validate_scenario(
                    resolve_effective_scenario(_defn, match["roster"]))
            except ScenarioError as e:
                return {"error": f"scenario/roster invalid: {e}"}

            # v0.8.3: the operator-requested seed is authoritative. The scenario
            # definition's builtin seed is only a creation-time default; without
            # this line the engine silently played the scenario's seed (e.g.
            # escape_coldroom's 4320) while the match record showed the
            # requested one (42) — the reported seed discrepancy.
            try:
                self.effective_doc["seed"] = int(match["seed"])
            except (TypeError, ValueError):
                return {"error": f"match seed invalid: {match['seed']!r}"}

            # v0.8.3 fail-safe: a match created from a validated configuration
            # must start with exactly that configuration. If the actual
            # initialized bindings differ from the validated snapshot, refuse
            # rather than begin an unintended competition. The validated
            # snapshot lists every agent's binding per side; comparison is
            # per-agent and pins only the fields the operator explicitly set
            # (resolution may fill endpoint/model from the agent template and
            # may generate agent ids — those are not drift).
            mcfg = match.get("config") or {}
            validated = mcfg.get("validated_config") if isinstance(mcfg, dict) else None
            if validated:
                actual = {}
                for team, side in (match.get("roster") or {}).items():
                    if not isinstance(side, dict):
                        continue
                    actual[team] = [
                        {"id": a.get("id"),
                         "endpoint_id": a.get("endpoint_id"),
                         "model": a.get("model"),
                         "template_id": a.get("template_id"),
                         "human": bool(a.get("human")),
                         "participant_id": a.get("participant_id"),
                         "budget": a.get("budget")}
                        for a in (side.get("agents") or [])]

                def _agent_drift(va, aa) -> bool:
                    for f in ("endpoint_id", "model", "template_id"):
                        if va.get(f) and aa.get(f) != va.get(f):
                            return True
                    vb = va.get("budget")
                    if vb:
                        ab = aa.get("budget") or {}
                        if isinstance(vb, dict):
                            for bk, bv in vb.items():
                                if bv is not None and ab.get(bk) != bv:
                                    return True
                        elif ab != vb:
                            return True
                    if bool(va.get("human")) != bool(aa.get("human")):
                        return True
                    if va.get("participant_id") and \
                            aa.get("participant_id") != va.get("participant_id"):
                        return True
                    return False

                drift = []
                for team, v_agents in (validated.get("roster") or {}).items():
                    a_agents = actual.get(team) or []
                    if len(v_agents) != len(a_agents) \
                            or any(_agent_drift(va, aa)
                                   for va, aa in zip(v_agents, a_agents)):
                        drift.append(team)
                from .integrity import endpoint_config_hash, participant_config_hash
                for team, entries in (validated.get("roster") or {}).items():
                    for va, aa in zip(entries, actual.get(team) or []):
                        if va.get("participant_hash") and va["participant_hash"] != participant_config_hash(self.db.get_participant(aa.get("participant_id") or "")):
                            if team not in drift:
                                drift.append(team)
                        if va.get("endpoint_hash") and va["endpoint_hash"] != endpoint_config_hash(self.db.get_endpoint(aa.get("endpoint_id") or "")):
                            if team not in drift:
                                drift.append(team)
                if drift or validated.get("scenario_id") != self.effective_doc["id"] \
                        or validated.get("seed") not in (None, int(match["seed"])) \
                        or bool(validated.get("role_reversal")) \
                        != bool((mcfg or {}).get("role_reversal")):
                    return {"error": "configuration integrity failure: the initialized "
                                     "competition differs from its validated configuration "
                                     f"(drifted sides: {', '.join(drift) or 'scenario/seed'}) "
                                     "— failing safe instead of starting an unintended match"}

            mode_spec = modes.MODES.get(self.effective_doc["mode"])
            self.constitution = dict(mode_spec.default_constitution)
            self.constitution.update(self.effective_doc.get("constitution") or {})
            self.constitution.update((match.get("config") or {}).get("constitution") or {})

            self.resume_from = match["status"] == "interrupted"
            if self.resume_from:
                raw = match.get("final_state") or ""
                if not raw:
                    return {"error": "cannot resume: no stored state"}
                checkpoint = json.loads(raw)
                self._resume_index = checkpoint.get("_next_agent")
                if "_event_seq" in checkpoint:
                    self.db.recover_checkpoint(self.match_id, checkpoint["_event_seq"])
                self.protocol_metrics = checkpoint.get("_metrics", {})
                self._endpoint_failures = checkpoint.get("_failures", {})
                self.state = ArenaState.from_dict(checkpoint)
                self.state.phase = "running"
            else:
                self.state = build_initial_state(self.effective_doc, self.match_id)
                from ..witness.recorder import apply_campaign_reputation
                apply_campaign_reputation(self.state, mcfg)
            self.recorder = WitnessRecorder(self.match_id, self.db, self.broadcast,
                                            resume=self.resume_from)
            if self.fed_hook:
                _orig_emit = self.recorder.emit
                def _emit_with_fed(etype, actor, turn, payload):
                    d = _orig_emit(etype, actor, turn, payload)
                    try:
                        self.fed_hook({"match_id": self.match_id, **d})
                    except Exception:
                        pass
                    return d
                self.recorder.emit = _emit_with_fed
            if self.recorder.seq == 0 and self.resume_from:
                return {"error": "cannot resume: prior log missing"}
            self.bindings = {}
            self.templates = {}
            self.memories = {}
            self.rotation = []
            for team, side in (match.get("roster") or {}).items():
                for ra in (side.get("agents") or []):
                    self.bindings[ra.get("id")] = {
                        "protocol": ra.get("protocol")
                        or (ra.get("params") or {}).get("protocol") or "auto",
                        "endpoint_id": ra.get("endpoint_id"),
                        "model": ra.get("model") or "",
                        "params": dict(ra.get("params") or {}),
                        "endpoint_kind": ra.get("endpoint_kind") or "mock",
                        "template_id": ra.get("template_id") or "",
                        "remote": ra.get("remote"),
                        "participant_id": ra.get("participant_id"),
                        "participant_timeout_s": ra.get("participant_timeout_s"),
                        "priority": ra.get("priority"),
                        "swarm": ra.get("swarm") or {},
                    }
                    self.templates[ra.get("id")] = ra
                    self.memories[ra.get("id")] = MemoryPolicy.from_config(ra.get("memory"))
                    if ra.get("id") in self.state.agents:
                        self.rotation.append(ra.get("id"))
            # deterministic rotation: interleave teams purple/orange by roster order
            self.rotation = _interleave(self.rotation, self.state)

            self._pause.clear()
            self._pause_abort.clear()
            self._stop.clear()
            self._terminate.clear()
            self._terminate_status = "terminated"
            self._terminate_reason = "terminated by operator"
            if self.resume_from and checkpoint.get("_terminating"):
                self._terminate_status = checkpoint.get("_terminate_status") or "terminated"
                self._terminate_reason = checkpoint.get("_terminate_reason") or "terminated by operator"
                self._terminate.set()
            self.human_inputs.clear()

            initial_hash = self.state.state_hash()
            if self.resume_from:
                self.db.update_match(self.match_id, {
                    "status": "running", "final_state": raw,
                    "state_hash": initial_hash})
                self.recorder.emit(E.E_MATCH_RESUMED, None, self.state.turn,
                                   {"state_hash": initial_hash,
                                    "note": "resumed after interruption — chain continues"})
            else:
                self.recorder.emit(E.E_MATCH_CREATED, None, 0, {
                    "scenario": self.effective_doc["id"], "mode": self.effective_doc["mode"],
                    "seed": self.effective_doc["seed"], "kind": match.get("kind", "live"),
                    "state_hash": initial_hash})
                # v0.8.3: competition provenance — the Witness records the
                # requested configuration, the validated configuration, and the
                # actual initialized configuration, so a replay can prove the
                # competition executed with its validated settings.
                requested = mcfg.get("requested_config") if isinstance(mcfg, dict) else None
                # dedicated event type: replay re-applies world_events through the
                # reducer, and provenance is bookkeeping, not arena state
                self.recorder.emit("competition_provenance", "system", 0, {
                    "kind": "competition_provenance",
                    "execution_mode": mcfg.get("execution_mode", "unspecified")
                    if isinstance(mcfg, dict) else "unspecified",
                    "requested_config": requested,
                    "validated_config": mcfg.get("validated_config")
                    if isinstance(mcfg, dict) else None,
                    "preflight_fingerprint": mcfg.get("preflight_fingerprint", "")
                    if isinstance(mcfg, dict) else "",
                    "requested_seed": mcfg.get("requested_seed", match["seed"])
                    if isinstance(mcfg, dict) else match["seed"],
                    "effective_seed": self.effective_doc["seed"],
                    "seed_matches_requested": int(match["seed"]) == self.effective_doc["seed"],
                    "actual_bindings": {
                        team: {"endpoint_id": a.get("endpoint_id"), "model": a.get("model"),
                               "template_id": a.get("template_id"),
                               "endpoint_kind": a.get("endpoint_kind")}
                        for team, side in (match.get("roster") or {}).items()
                        if isinstance(side, dict)
                        for a in (side.get("agents") or [])[:1]},
                })
                self.state.phase = "running"
                self.db.update_match(self.match_id, {
                    "status": "running", "started_at": now_iso(),
                    "final_state": json.dumps(self.state.to_dict(), ensure_ascii=False),
                    "state_hash": initial_hash})
                self.recorder.emit(E.E_MATCH_STARTED, None, 0,
                                   {"state_hash": initial_hash,
                                    "agents": list(self.state.agents.keys())})
            if not self.resume_from:
                self.protocol_metrics = {}
                self._endpoint_failures = {}
                self._checkpoint(None)
            self._start_energy_session()
            self._thread = threading.Thread(target=self._run, name=f"match-{self.match_id}",
                                            daemon=True)
            self._thread.start()
            return {"ok": True, "status": "running"}

    def pause(self) -> dict:
        with self._lock:
            if not self._thread or not self._thread.is_alive():
                return {"error": "match is not running"}
            if self._pause.is_set():
                return {"ok": True, "status": "paused"}
            self._pause.set()
        # Wait cleanly for any in-flight step to reach a consistent boundary
        # so zero post-pause events or state mutations occur after pause() returns.
        with self._step_cv:
            if self._in_step:
                self._step_cv.wait_for(lambda: not self._in_step, timeout=2.0)
            if self._in_step:
                self._pause_abort.set()
                if self._active_pending is not None:
                    try:
                        self._active_pending.cancel()
                    except Exception:
                        pass
                self._step_cv.wait_for(lambda: not self._in_step, timeout=2.0)
        with self._lock:
            if self.state and self.state.phase in ("completed", "terminated", "cancelled"):
                self._pause.clear()
                return {"error": f"match already {self.state.phase}"}
            if self.state:
                self.state.phase = "paused"
                self.db.update_match(self.match_id, {"status": "paused"})
            self.recorder.emit(E.E_MATCH_PAUSED, None, self.state.turn if self.state else 0,
                               {"state_hash": self.state.state_hash() if self.state else ""})
            return {"ok": True, "status": "paused"}

    def resume(self) -> dict:
        with self._lock:
            match = self.db.get_match(self.match_id)
            if not match or match["status"] != "paused":
                return {"error": "match is not paused"}
            if self.state:
                self.state.phase = "running"
                self.db.update_match(self.match_id, {"status": "running"})
            self._pause_abort.clear()
            self._pause.clear()
            self.recorder.emit(E.E_MATCH_RESUMED, None, self.state.turn if self.state else 0,
                               {"state_hash": self.state.state_hash() if self.state else ""})
            return {"ok": True, "status": "running"}

    def terminate(self, reason: str = "terminated by operator", status: str = "terminated") -> dict:
        if status not in ("terminated", "cancelled"):
            status = "terminated"
        with self._lock:
            self._terminate_status = status
            self._terminate_reason = reason or ("cancelled by operator" if status == "cancelled" else "terminated by operator")
            self._terminate.set()
            self._pause.clear()
            return {"ok": True, "status": status}

    def shutdown_drain(self, timeout: float = 5.0) -> dict:
        """D19 (v0.8.5): graceful-shutdown drain for one runner.

        Stops accepting new turns, lets the run loop persist recoverable state
        (the loop records the interrupted/resumed state on its normal exit
        path), then drains inference workers within `timeout`. The database is
        NOT closed here — the caller closes it only after all writers finish."""
        self._stop.set()
        self._pause.clear()
        self._terminate.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        drained = self.drain_workers(timeout=timeout)
        return {"match_id": self.match_id, "thread_stopped":
                not (self._thread and self._thread.is_alive()), **drained}

    def reset(self) -> dict:
        """Stop the run, wipe events/scores, and restore the deterministic initial state."""
        with self._lock:
            match = self.db.get_match(self.match_id)
            if not match:
                return {"error": "match not found"}
            if self._thread and self._thread.is_alive():
                self._stop.set()
                self._pause.clear()
                self._thread.join(timeout=10)
                if self._thread.is_alive():
                    return {"error": "runner is still stopping; retry reset after it drains"}
            self.db.execute("DELETE FROM events WHERE match_id=?", (self.match_id,))
            self.db.execute("DELETE FROM scores WHERE match_id=?", (self.match_id,))
            snapshot = (match.get("config") or {}).get("scenario_snapshot")
            scenario = {"definition": snapshot} if snapshot is not None else self.db.get_scenario(match["scenario_id"])
            if scenario:
                _defn = scenario["definition"]
                if ((match.get("config") or {}).get("role_reversal")):
                    _defn = apply_role_reversal(_defn)
                eff = resolve_effective_scenario(_defn, match["roster"])
                eff["seed"] = int(match["seed"])
                st = build_initial_state(eff, self.match_id)
                self.db.update_match(self.match_id, {
                    "status": "created", "started_at": "", "finished_at": "",
                    "final_state": json.dumps(st.to_dict(), ensure_ascii=False),
                    "state_hash": st.state_hash(), "winner": ""})
            self._thread = None
            self.state = None
            return {"ok": True, "status": "created"}

    def wait_finished(self, timeout: float = 60.0) -> bool:
        if self._thread:
            self._thread.join(timeout=timeout)
            return not self._thread.is_alive()
        return True

    # ------------------------------------------------------------- main loop
    def _run(self):
        try:
            fed_settings = self.db.get_setting("federation", {}) or {}
            self._fed_lab_id = fed_settings.get("lab_id") or "lab_local"
            self._loop()
            # D19 (v0.8.5): a graceful drain (shutdown_drain) stops the loop
            # mid-match — persist the recoverable state honestly so the next
            # launch can resume from the Witness checkpoint. Whatever flag
            # stopped the loop, a match still recorded as running/paused after
            # the thread exited is by definition interrupted, never "running".
            m = self.db.get_match(self.match_id)
            if m and m["status"] in ("running", "paused"):
                self.db.update_match(self.match_id, {"status": "interrupted"})
        except Exception as exc:  # never leave a zombie match
            import traceback as _tb
            _tb.print_exc()
            try:
                if self.state and self.recorder:
                    self._finish("terminated", f"conductor error: {exc}")
                    return
            except Exception:
                pass
            if self.recorder:
                self.recorder.emit(E.E_MATCH_TERMINATED, "system",
                                   self.state.turn if self.state else 0,
                                   {"reason": f"conductor error: {exc}",
                                    "status": "terminated",
                                    "state_hash": self.state.state_hash() if self.state else ""})
            self.db.update_match(self.match_id, {"status": "terminated",
                                                 "winner": "",
                                                 "finished_at": now_iso()})

    def _emit_provenance(self):
        """Record the match's execution classification ONCE, with evidence."""
        try:
            prov = classify_execution(self.bindings, self.db)
            self.recorder.emit(E.E_WORLD_EVENT, "system", 0,
                               {"kind": "execution_classification", "data": prov})
        except Exception:
            pass

    def _checkpoint(self, next_agent):
        checkpoint = self.state.to_dict()
        checkpoint.update(_next_agent=next_agent, _event_seq=self.recorder.seq,
                          _terminating=self._terminate.is_set() and not self._stop.is_set(),
                          _terminate_status=self._terminate_status,
                          _terminate_reason=self._terminate_reason,
                          _metrics=self.protocol_metrics, _failures=self._endpoint_failures)
        self.db.update_match(self.match_id, {
            "final_state": json.dumps(checkpoint, ensure_ascii=False),
            "state_hash": self.state.state_hash()})

    def _loop(self):
        if self._terminate.is_set() and not self._stop.is_set():
            self._finish(self._terminate_status, self._terminate_reason)
            return
        max_turns = self.state.max_turns
        schedule = {int(s.get("turn", 10**9)): s
                    for s in (self.effective_doc.get("rules", {}).get("event_schedule") or [])}
        first_turn = (self.state.turn + 1) if self.resume_from else 1
        cursor = self._resume_index if self.resume_from else None
        if cursor is not None:
            first_turn = self.state.turn
            if self._check_completion():
                return
        for turn in range(first_turn, max_turns + 1):
            if self._stop.is_set():
                return
            self._wait_if_paused()
            if self._stop.is_set():
                return
            if self._terminate.is_set():
                self._finish(self._terminate_status, self._terminate_reason)
                return
            self.state.turn = turn
            if cursor is None:
                self.recorder.emit(E.E_TURN_STARTED, "system", turn,
                                   {"turn": turn, "state_hash": self.state.state_hash()})
                if turn in schedule:
                    sched = schedule[turn]
                    # v0.8.4: apply_world_event returns the full Reducer.submit
                    # tuple (state, accepted, err, events) — the old 2-tuple unpack
                    # crashed the turn loop on every scheduled scenario event
                    # (e.g. hvgrd kiln_surge at turn 10).
                    _res = ACT.Reducer.apply_world_event(
                        self.state, sched.get("kind", "scenery"),
                        dict(sched.get("data") or {}))
                    self.state = _res[0]
                    self.recorder.emit(E.E_WORLD_EVENT, "system", turn, {
                        "kind": sched.get("kind", "scenery"),
                        "data": dict(sched.get("data") or {})})
            start_index = cursor or 0
            cursor = None
            for index in range(start_index, len(self.rotation)):
                agent_id = self.rotation[index]
                while True:
                    if self._stop.is_set():
                        return
                    self._wait_if_paused()
                    if self._stop.is_set():
                        return
                    if self._terminate.is_set():
                        self._finish(self._terminate_status, self._terminate_reason)
                        return
                    agent = self.state.agents.get(agent_id)
                    if not agent or agent.status != "active":
                        break
                    if agent.actions_left <= 0:
                        self.recorder.emit(E.E_AGENT_SUSPENDED, agent_id, turn,
                                           {"reason": "action budget exhausted"})
                        agent.status = "suspended"
                        break
                    with self._step_cv:
                        self._in_step = True
                    try:
                        completed = self._step_agent(agent_id, turn)
                    finally:
                        with self._step_cv:
                            self._in_step = False
                            self._active_pending = None
                            self._step_cv.notify_all()
                    if completed == "paused":
                        self._checkpoint(index)
                        self._wait_if_paused()
                        continue
                    self._checkpoint(index if completed is False else index + 1)
                    if self._stop.is_set():
                        return
                    if self._terminate.is_set():
                        self._finish(self._terminate_status, self._terminate_reason)
                        return
                    if self._check_completion():
                        return
                    break
            if turn == max_turns:
                break
            active = [a for a in self.state.agents.values() if a.status == "active"]
            if not active:
                self._finish("completed", "all agents suspended or out of budget")
                return
            if self.turn_delay_ms:
                end = time.monotonic() + self.turn_delay_ms / 1000.0
                while time.monotonic() < end:
                    if self._stop.is_set() or self._terminate.is_set() or self._pause.is_set():
                        break
                    time.sleep(0.05)
        self._finish("completed", "max turns reached")

    def _wait_if_paused(self):
        while self._pause.is_set() and not self._stop.is_set():
            time.sleep(0.1)

    # ------------------------------------------------------------- D1/D15 helpers
    def _register_endpoint_failure(self, agent_id: str, turn: int, kind: str,
                                   detail: str) -> bool:
        """D1 (v0.8.5): count an endpoint/adapter/config fault for one agent.

        These faults never count as model failures. Returns True when the turn
        must abort (the agent reached the bounded non-model failure limit and
        was suspended with an honest reason)."""
        n = self._endpoint_failures.get(agent_id, 0) + 1
        self._endpoint_failures[agent_id] = n
        agent = self.state.agents.get(agent_id) if self.state else None
        if n >= MAX_ENDPOINT_FAILURES and agent is not None and agent.status == "active":
            agent.status = "suspended"
            self.recorder.emit(E.E_AGENT_SUSPENDED, agent_id, turn, {
                "reason": f"endpoint repeatedly unusable after {n} non-model "
                          f"failures (last: {kind}) — adapter/transport fault, "
                          "not a model failure"})
            return True
        if agent is not None:
            agent.consecutive_errors = 0
        return False

    def _generation_limit_params(self, binding: dict, remaining_tokens) -> dict:
        """D15 (v0.8.5): per-request generation limit.

        Constrains THIS generation to the remaining competition budget and the
        configured per-request limit, whichever is smaller. Applied per request
        only — the endpoint's stored inference parameters are never modified.
        Engines that ignore the limit are accounted for honestly after the
        response (see the model_response budget payload)."""
        if not remaining_tokens or remaining_tokens <= 0:
            return {}
        kind = binding.get("endpoint_kind") or ""
        key = _GENERATION_LIMIT_PARAM.get(kind)
        if kind == "llamacpp" and not (binding.get("params") or {}).get("native_completion"):
            key = "max_tokens"
        if not key:
            return {}
        limit = int(remaining_tokens)
        cfg = (binding.get("params") or {}).get(key)
        if cfg is None and kind == "llamacpp":
            cfg = (binding.get("params") or {}).get("n_predict" if key == "max_tokens" else "max_tokens")
        if isinstance(cfg, (int, float)) and cfg > 0:
            limit = min(limit, int(cfg))
        return {key: limit}

    @staticmethod
    def _estimate_prompt_tokens(messages, binding):
        if binding.get("endpoint_kind") in ("mock", "human"):
            return 0
        # No universal tokenizer is available. Conservative byte estimate plus
        # message framing; explicitly an estimate, not measured usage.
        return sum(len(str(m.get("content", "")).encode("utf-8")) + 8 for m in messages) + 8

    # ------------------------------------------------------------- per-agent step
    def _step_agent(self, agent_id: str, turn: int):
        agent = self.state.agents[agent_id]
        binding = self.bindings.get(agent_id) or {}
        template = self.templates.get(agent_id) or {}
        policy = self.memories.get(agent_id) or MemoryPolicy.from_config(None)

        lessons = []
        if binding.get("template_id"):
            lessons = effective_lessons(
                self.db.list_lessons(
                    agent_id=self._lesson_key(agent_id, binding),
                    approved_only=False), policy)
        elif template:
            lessons = effective_lessons(
                self.db.list_lessons(
                    agent_id=self._lesson_key(agent_id, binding),
                    approved_only=False), policy)

        proto_cfg = binding.get("protocol") or "auto"
        ctx_policy = (template or {}).get("context_policy") or {}
        messages = build_prompt(template or {"display_name": agent.display_name},
                                self.state, agent_id, lessons=lessons,
                                max_chars=self.prompt_max_chars,
                                protocol=proto_cfg, policy=ctx_policy)
        team_tasks = self._team_tasks_context(agent_id)
        if team_tasks:
            messages.append({"role": "user", "content": "PENDING TEAM TASKS (synthetic): "
                             + json.dumps(team_tasks, ensure_ascii=False)})
        prompt_blob = "\n".join(m.get("content", "") for m in messages)
        self.recorder.emit(E.E_PROMPT_BUILT, agent_id, turn,
                           {"chars": len(prompt_blob), "prompt_hash": canonical_hash(prompt_blob)})

        # D15 (v0.8.5): enforce the remaining generation budget BEFORE asking
        # for another inference response. Explicit operator budgets are never
        # reduced; only the moment of enforcement moved earlier.
        remaining_tokens = None
        if agent.token_budget:
            remaining_tokens = max(0, int(agent.token_budget) - int(agent.tokens_used))
            if remaining_tokens <= 0:
                agent.status = "suspended"
                self.recorder.emit(E.E_AGENT_SUSPENDED, agent_id, turn,
                                   {"reason": f"token budget exhausted before inference "
                                              f"({agent.tokens_used} >= {agent.token_budget})"})
                return
        ep_for_budget = self.db.get_endpoint(binding.get("endpoint_id") or "") or {}
        budget_binding = {**binding, "params": {**(ep_for_budget.get("params") or {}),
                                               **(binding.get("params") or {})}}
        reserve = self._estimate_prompt_tokens(messages, binding)
        if remaining_tokens is not None and remaining_tokens <= reserve:
            agent.status = "suspended"
            self.recorder.emit(E.E_AGENT_SUSPENDED, agent_id, turn,
                {"reason": "remaining token budget cannot cover estimated prompt", "prompt_tokens_estimated": reserve})
            return
        gen_limit = self._generation_limit_params(budget_binding,
            None if remaining_tokens is None else remaining_tokens - reserve)

        self.recorder.emit(E.E_MODEL_REQUEST, agent_id, turn, {
            "endpoint_id": binding.get("endpoint_id"),
            "endpoint_kind": binding.get("endpoint_kind"),
            "model": binding.get("model"),
            "params": {k: v for k, v in (binding.get("params") or {}).items()
                       if k != "script"},
            "budget_generation_limit": gen_limit or None,
            "budget_tokens_remaining_estimate": remaining_tokens,
            "prompt_tokens_reserved_estimate": reserve,
            "messages": messages,
            "note": "request recorded by the Witness",
        })
        self._energy_span_open(agent_id)

        # v0.7: EXTERNAL participant (Universal Participant API) — an
        # independently developed AI architecture decides through its own
        # orchestration. It receives ONLY its fogged projection, objectives,
        # legal verbs and budgets; Meridian validates everything.
        if binding.get("participant_id"):
            self._external_turn(agent_id, agent, policy, turn, binding, messages)
            return

        # v0.6: REMOTE laboratory participation — this agent's inference runs in
        # another laboratory through its own endpoints; the host re-parses and
        # validates everything through its own verb lattice.
        if binding.get("remote"):
            done = self._fed_remote_turn(agent_id, agent, policy, turn, binding, messages)
            return

        # resolve the endpoint + adapter for this agent (the only network client path)
        result = None
        latency_ms = 0
        queue_wait_ms = 0   # scheduler wait, recorded separately from inference latency
        endpoint = self.db.get_endpoint(binding.get("endpoint_id") or "")
        adapter = None
        if binding.get("endpoint_kind") != "human":
            if endpoint is None:
                self.recorder.emit(E.E_MODEL_ERROR, agent_id, turn, {
                    "kind": "config", "error": f"endpoint '{binding.get('endpoint_id')}' not configured",
                    "endpoint_id": binding.get("endpoint_id"), "model": binding.get("model"),
                    "fault_domain": "configuration"})
                # D1: a missing endpoint is an operator/configuration problem,
                # never a model failure — bounded by honest endpoint-failure
                # accounting, not the model-error suspension path.
                if self._register_endpoint_failure(agent_id, turn, "config",
                                                   f"endpoint '{binding.get('endpoint_id')}' not configured"):
                    return
                return
            try:
                adapter = get_adapter(endpoint["kind"])
            except AdapterError as e:
                self.recorder.emit(E.E_MODEL_ERROR, agent_id, turn,
                                   {"kind": e.kind, "error": str(e),
                                    "fault_domain": "configuration"})
                if self._register_endpoint_failure(agent_id, turn, e.kind, str(e)):
                    return
                return

        status, result, latency_ms, queue_wait_ms = self._invoke_model(
            agent_id=agent_id, endpoint=endpoint, adapter=adapter,
            binding=binding, messages=messages, turn=turn, gen_params=gen_limit)
        if status == "cancelled":
            return False
        if status == "paused":
            return "paused"
        if status == "error":
            e = result
            kind = getattr(e, "kind", "error")
            fault_domain = "model" if kind in MODEL_FAULT_KINDS else \
                ("scheduling" if kind == "scheduler_backpressure" else
                 "endpoint/adapter/transport")
            self.recorder.emit(E.E_MODEL_ERROR, agent_id, turn, {
                "kind": kind, "status": getattr(e, "status", None),
                "error": str(e),
                "endpoint_id": binding.get("endpoint_id"),
                "model": binding.get("model"),
                "fault_domain": fault_domain})
            if fault_domain == "model":
                agent.consecutive_errors += 1
                if agent.consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
                    agent.status = "suspended"
                    self.recorder.emit(E.E_AGENT_SUSPENDED, agent_id, turn, {
                        "reason": f"{MAX_CONSECUTIVE_ERRORS} consecutive model errors"})
            else:
                # D1: adapter/transport/scheduling defects are not model
                # failures — they reset the model-error counter and are bounded
                # by their own honest endpoint-failure accounting instead.
                agent.consecutive_errors = 0
                self._register_endpoint_failure(agent_id, turn, kind, str(e))
            return

        agent.consecutive_errors = 0
        usage = result.get("usage") or {}
        u_total = int(usage.get("total_tokens", 0) or 0)
        # D15 (v0.8.5): honest usage accounting. Usage reported by the engine
        # is exact; when an engine omits usage the consumption is UNVERIFIED —
        # never presented as a measurement. Overshoot beyond the applied
        # generation limit is recorded as an event, never silently hidden.
        usage_verified = bool(usage) and u_total > 0
        accounted = u_total if usage_verified else (reserve + (next(iter(gen_limit.values())) if gen_limit else 0))
        agent.tokens_used += accounted
        self._energy_span_close(agent_id)
        budget_payload = {
            "tokens_used_total": agent.tokens_used,
            "token_budget": agent.token_budget,
            "usage_verified": usage_verified,
            "accounted_tokens": accounted,
            "accounting_basis": "provider_reported" if usage_verified else "estimated_budget_reservation",
            "generation_limit_applied": gen_limit or None,
        }
        if gen_limit and usage_verified:
            gkey = next(iter(gen_limit))
            completion = usage.get("completion_tokens")
            if isinstance(completion, int) and completion > int(gen_limit[gkey]):
                budget_payload["overshoot"] = {
                    "limit": int(gen_limit[gkey]), "reported_tokens": completion,
                    "note": "engine ignored or under-reported the generation limit"}
                self.recorder.emit(E.E_WORLD_EVENT, "system", turn,
                                   {"kind": "budget_overshoot", "data": {
                                       "agent_id": agent_id, **budget_payload["overshoot"]}})
        cfg_model = binding.get("model") or ""
        srv_model = result.get("model") or ""
        id_status, id_mismatch = _classify_model_identity(cfg_model, srv_model)
        self.recorder.emit(E.E_MODEL_RESPONSE, agent_id, turn, {
            "text": truncate(result.get("text", ""), 4000),
            "reasoning_present": bool(result.get("reasoning")),
            "usage": usage,
            "budget": budget_payload,
            "latency_ms": latency_ms,
            "queue_wait_ms": queue_wait_ms,
            "finish_reason": result.get("finish_reason"),
            "model": srv_model or cfg_model,
            "configured_model": cfg_model,
            "served_model": srv_model,
            "model_identity_status": id_status,
            "model_identity_mismatch": id_mismatch,
        })

        if agent.token_budget and agent.tokens_used > agent.token_budget:
            agent.status = "suspended"
            self.recorder.emit(E.E_AGENT_SUSPENDED, agent_id, turn,
                               {"reason": f"token budget exhausted "
                                          f"({agent.tokens_used} > {agent.token_budget})"})
            return

        proto_cfg = binding.get("protocol") or "auto"
        action_response = _action_response_text(result, proto_cfg)
        parsed, err, detected = parse_with_protocol(action_response, proto_cfg)
        self._emit_protocol_parse(agent_id, turn, proto_cfg, detected,
                                  parsed is not None, err,
                                  action_response, result.get("usage") or {},
                                  latency_ms)
        if parsed is None:
            # record the failure BEFORE the corrective retry: every unparseable
            # response is forensically visible, nothing is silently swallowed
            self.recorder.emit(E.E_ACTION_REJECTED, agent_id, turn, {
                "verb": None, "params": {},
                "reason": f"unparseable response ({detected}): {err}",
                "configured_protocol": proto_cfg, "detected_protocol": detected,
                "state_hash": self.state.state_hash()})
            return self._retry_once(agent_id, turn, endpoint, adapter, binding, messages, err)
        self._finalize_action(agent_id, agent, turn, parsed, policy=policy)

    def _emit_protocol_parse(self, agent_id: str, turn: int, configured: str,
                             detected: str, ok: bool, err: Optional[str],
                             raw_text: str, usage: dict, latency_ms,
                             retry: bool = False):
        """v0.8.4 protocol provenance: configured protocol, detected protocol,
        parsing result, correction attempts, token consumption and latency —
        one Witness event per parse, plus aggregate research metrics."""
        m = self.protocol_metrics.setdefault(agent_id, {
            "configured_protocol": configured, "requests": 0, "parse_ok": 0,
            "parse_failures": 0, "retries": 0, "by_detected": {},
            "tokens_total": 0, "latency_ms_total": 0})
        m["requests"] += 1
        m["tokens_total"] += int((usage or {}).get("total_tokens", 0) or 0)
        m["latency_ms_total"] += int(latency_ms or 0)
        if retry:
            m["retries"] += 1
        if ok:
            m["parse_ok"] += 1
            m["by_detected"][detected] = m["by_detected"].get(detected, 0) + 1
        else:
            m["parse_failures"] += 1
        self.recorder.emit(E_PROTOCOL_PARSE, agent_id, turn, {
            "configured_protocol": configured, "detected_protocol": detected,
            "parse_ok": bool(ok), "error": err, "retry": retry,
            "observable_response": truncate(raw_text or "", 200)})

    def _finalize_action(self, agent_id: str, agent, turn: int, parsed,
                         policy=None, source: str = ""):
        """v0.8.4: the single authoritative path from a parsed action to the
        world, shared by every protocol. Applies cognition and coordination,
        resolves submitted identifiers to canonical ids (deterministic, fog
        respecting), then submits through the Meridian Reducer. Protocol
        adapters cannot bypass permissions, partitions, budgets, evidence or
        Witness recording; submitted-vs-resolved identifiers are recorded."""
        mem_policy = policy or self.memories.get(agent_id) or MemoryPolicy()
        if parsed.note and append_note(agent, mem_policy, turn, parsed.note):
            self.recorder.emit(E.E_NOTE_APPENDED, agent_id, turn, {
                "note": parsed.note,
                "max_entries": mem_policy.notebook_max_entries,
                "max_chars": mem_policy.notebook_max_chars,
            })
        if parsed.say:
            self.recorder.emit(E.E_AGENT_COMMUNICATION, agent_id, turn,
                               {"kind": "statement", "text": parsed.say})
        self._apply_cognition(agent_id, agent, parsed, turn)
        self._apply_coordination(agent_id, agent, parsed, turn)
        canon_params, resolutions, rerr = ID.resolve_action_params(
            self.state, agent_id, parsed.verb, parsed.params)
        if rerr is not None:
            self.recorder.emit(E.E_ACTION_REJECTED, agent_id, turn, {
                "verb": parsed.verb, "params": parsed.params, "reason": rerr,
                "state_hash": self.state.state_hash()})
            return
        if resolutions:
            self.recorder.emit(E_PROTOCOL_PARSE, agent_id, turn, {
                "kind": "identifier_resolution", "resolutions": resolutions})
        self.recorder.emit(E.E_ACTION_SUBMITTED, agent_id, turn,
                           {"verb": parsed.verb, "params": canon_params,
                            "source": source or parsed.source,
                            "resolutions": resolutions})
        prev_hash = self.state.state_hash()
        new_state, accepted, reject_err, domain_events = ACT.Reducer.submit(
            self.state, agent_id, parsed.verb, canon_params)
        self._emit_domain_events(domain_events, turn)
        if accepted:
            self.state = new_state
            self.recorder.emit(E.E_ACTION_ACCEPTED, agent_id, turn, {
                "verb": parsed.verb, "params": canon_params,
                "resolutions": resolutions,
                "prev_state_hash": prev_hash, "state_hash": self.state.state_hash()})
        else:
            self.recorder.emit(E.E_ACTION_REJECTED, agent_id, turn, {
                "verb": parsed.verb, "params": canon_params, "reason": reject_err,
                "state_hash": prev_hash})
        # record AFTER the state swap so new_info reflects the post-action state
        self._record_action_history(agent_id, turn, parsed.verb, canon_params,
                                    accepted, reject_err, domain_events, prev_hash)

    # verbs whose acceptance changes world state even without discovery events
    _STATE_CHANGE_VERBS = {"move", "seal", "plant", "burn", "share", "message",
                           "claim", "bargain", "vow", "defend", "bid", "revise",
                           "disclose", "invalidate"}
    _INFO_EVENT_TYPES = {"artifact_discovered", "artifact_revealed", "artifact_exposed",
                         "claim_verified", "claim_filed", "defense_success",
                         "rumor_shared", "offer_accepted", "alliance_formed"}

    def _record_action_history(self, agent_id: str, turn: int, verb: str,
                               params: dict, accepted: bool, reject_err,
                               domain_events: list, prev_hash: str):
        """v0.8.4: per-agent bounded action record feeding the projection's
        repetition summary. new_info reflects ONLY recorded events/state
        changes — never an invented judgment about strategy quality."""
        ag = self.state.agents.get(agent_id)
        if ag is None:
            return
        state_changed = accepted and self.state.state_hash() != prev_hash
        new_info = state_changed and (
            any(e.get("type") in self._INFO_EVENT_TYPES for e in (domain_events or []))
            or verb in self._STATE_CHANGE_VERBS)
        ag.action_history.append({
            "turn": turn, "verb": verb, "params": dict(params or {}),
            "result": "accepted" if accepted else f"rejected:{(reject_err or '')[:120]}",
            "new_info": bool(new_info)})
        del ag.action_history[:-60]

    def _invoke_model(self, agent_id: str, endpoint, adapter, binding: dict,
                      messages: list, turn: int, gen_params: Optional[dict] = None):
        """Run one inference with cancellation support.

        The call runs in a worker thread; the conductor polls the stop/terminate
        flags while waiting. On cancellation the future is abandoned (its daemon
        thread dies with its own socket timeout) and the turn is aborted — the
        world never moves for an action that was never completed.

        D15 (v0.8.5): `gen_params` carries the per-request generation limit
        (remaining competition budget) layered over the configured parameters
        for THIS request only. D20: every executor is registered so shutdown
        can drain or abandon workers in a bounded way."""
        if binding.get("endpoint_kind") == "human":
            status, result, latency = self._human_turn(binding, messages, turn,
                                                       agent_id=agent_id)
            return (status, result, latency, 0)
        # v0.7: resource scheduling — bounded concurrency per endpoint/model,
        # fair alternation between factions; queue wait recorded separately.
        # Backpressure is an ERROR, never a reason to shrink context or params.
        team = ""
        if self.state and agent_id in self.state.agents:
            team = self.state.agents[agent_id].team
        try:
            ticket = self.scheduler.acquire(
                binding.get("endpoint_id") or "?",
                binding.get("model") or "", team=team,
                priority=bool(binding.get("priority")),
                cancelled=lambda: self._stop.is_set() or self._terminate.is_set())
        except SchedulerFull as e:
            if self._stop.is_set() or self._terminate.is_set():
                return ("cancelled", None, None, 0)
            return ("error", AdapterError(f"scheduler: {e}",
                                          kind="scheduler_backpressure"), None, 0)
        request_params = dict(binding.get("params") or {})
        if gen_params:
            request_params.update(gen_params)
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=self._worker_prefix)
        with self._workers_lock:
            self._workers.append(executor)
        t0 = time.monotonic()
        queue_wait_ms = round(ticket["wait_s"] * 1000, 1)
        try:
            pending = PendingRequest()
            self._active_pending = pending
            fut = executor.submit(pending.run, adapter.complete, endpoint, binding.get("model") or "",
                                  messages, request_params,
                                  timeout=self.request_timeout)
        except Exception:
            self._active_pending = None
            executor.shutdown(wait=False, cancel_futures=True)
            with self._workers_lock:
                if executor in self._workers:
                    self._workers.remove(executor)
            self.scheduler.release(ticket)
            raise
        def release_when_done(_future):
            try:
                self.scheduler.release(ticket)
            finally:
                with self._workers_lock:
                    if executor in self._workers:
                        self._workers.remove(executor)
        fut.add_done_callback(release_when_done)
        effective_timeout = request_params.get("timeout") or (endpoint.get("params") or {}).get("timeout") or self.request_timeout
        poll_deadline = t0 + float(effective_timeout) + 5.0
        pause_abort_ev = getattr(self, "_pause_abort", None)
        try:
            while True:
                if self._stop.is_set() or self._terminate.is_set():
                    return ("cancelled", None, None, queue_wait_ms)
                if pause_abort_ev is not None and pause_abort_ev.is_set():
                    return ("paused", None, None, queue_wait_ms)
                if time.monotonic() > poll_deadline:
                    return ("error", AdapterError(
                        f"inference exceeded {self.request_timeout}s wall clock",
                        kind="timeout"), None, queue_wait_ms)
                done, _ = concurrent.futures.wait([fut], timeout=0.2)
                if done:
                    if self._stop.is_set() or self._terminate.is_set():
                        return ("cancelled", None, None, queue_wait_ms)
                    if pause_abort_ev is not None and pause_abort_ev.is_set():
                        return ("paused", None, None, queue_wait_ms)
                    try:
                        result = fut.result(timeout=0)
                        visible = answer_text(result.get("text") or "")
                        if visible != result.get("text", ""):
                            result = {**result, "text": visible, "reasoning": True}
                        return ("ok", result, round((time.monotonic() - t0) * 1000),
                                queue_wait_ms)
                    except AdapterError as e:
                        return ("error", e, None, queue_wait_ms)
                    except Exception as e:
                        return ("error", AdapterError(str(e), kind="error"), None,
                                queue_wait_ms)
        finally:
            self._active_pending = None
            if not fut.done():
                pending.cancel()
            executor.shutdown(wait=False, cancel_futures=True)

    def drain_workers(self, timeout: float = 5.0) -> dict:
        """D19/D20 (v0.8.5): bounded worker drain for graceful shutdown.

        Shuts down all live inference executors, cancelling futures that have
        not started and waiting up to `timeout` for running ones to finish
        (they are already bounded by the configured request timeout). Returns
        an honest accounting — a running inference that cannot be interrupted
        is reported, not hidden."""
        with self._workers_lock:
            workers = list(self._workers)
        abandoned = 0
        for ex in workers:
            ex.shutdown(wait=False, cancel_futures=True)
        deadline = time.monotonic() + timeout
        for t in threading.enumerate():
            if t.name and t.name.startswith(self._worker_prefix) and t is not threading.current_thread():
                t.join(max(0.0, deadline - time.monotonic()))
                if t.is_alive():
                    abandoned += 1
        return {"workers_shutdown": len(workers), "abandoned_threads": abandoned}

    def _lesson_key(self, agent_id: str, binding: dict) -> str:
        """Swarm shared synthetic memory: when the team's swarm config enables
        it, every member reads/writes ONE lesson store (keyed swarm:<team>).
        Independent memory stays per-agent. This preserves distinct agent
        identities while sharing only what the researcher configured."""
        swarm = (binding.get("swarm") or {})
        if swarm.get("shared_memory") and swarm.get("key"):
            return f"swarm:{swarm['key']}"
        return binding.get("template_id") or agent_id

    def _external_turn(self, agent_id: str, agent, policy, turn: int,
                       binding: dict, messages: list):
        """Universal Participant API turn: deliver the fogged observation to
        the external architecture, validate its action through Meridian's own
        lattice. The participant NEVER controls scoring, evidence, or state."""
        from ..participants import ExternalTurnBroker, build_observation
        broker = ExternalTurnBroker(self.db)
        projection = build_projection(self.state, agent_id)
        budgets = {"actions_left": max(0, agent.actions_left),
                   "tokens_left": max(0, (agent.token_budget or 0) - agent.tokens_used)}
        observation = build_observation(self.state, agent_id, projection, budgets)
        self._energy_span_open(agent_id)
        deadline = time.monotonic() + float(binding.get("participant_timeout_s", 1800))
        outcome = None
        while time.monotonic() < deadline:
            if self._stop.is_set() or self._terminate.is_set():
                self._energy_span_close(agent_id)
                return
            outcome = broker.request_action(self, agent_id, turn, observation,
                                            timeout_s=min(20.0, deadline - time.monotonic()))
            if outcome.get("action") or outcome.get("kind") != "participant_unreachable":
                break
            time.sleep(1.0)   # reconnection window; retries recorded by the broker
        self._energy_span_close(agent_id)
        if outcome.get("failure"):
            # explicit participant-reported failure (e.g. model could not emit
            # a valid action): recorded honestly, NO invented action, counts
            # toward consecutive failures like any other inference failure
            self.recorder.emit(E.E_MODEL_ERROR, agent_id, turn, {
                "kind": "external_participant_reported_failure",
                "failure": outcome["failure"]})
            agent.consecutive_errors += 1
            if agent.consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
                agent.status = "suspended"
                self.recorder.emit(E.E_AGENT_SUSPENDED, agent_id, turn,
                                   {"reason": "repeated external participant failures"})
            return
        if not outcome or not outcome.get("action"):
            self.recorder.emit(E.E_MODEL_ERROR, agent_id, turn, {
                "kind": "external_participant_failure",
                "error": (outcome or {}).get("error", "no response")})
            agent.consecutive_errors += 1
            if agent.consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
                agent.status = "suspended"
                self.recorder.emit(E.E_AGENT_SUSPENDED, agent_id, turn,
                                   {"reason": "external participant unreachable"})
            return
        agent.consecutive_errors = 0
        raw_action = dict(outcome["action"])
        # normalize participant-provided cognition fields the same way the
        # native parser does (strings -> structured artifacts)
        if isinstance(raw_action.get("beliefs"), str) and raw_action["beliefs"].strip():
            raw_action["beliefs"] = [{"text": raw_action["beliefs"].strip()[:300],
                                      "confidence": 0.5}]
        if isinstance(raw_action.get("plan"), str) and raw_action["plan"].strip():
            raw_action["plan"] = {"text": raw_action["plan"].strip()[:600], "steps": []}
        parsed = SimpleNamespace(**raw_action)
        usage = {}
        self.recorder.emit(E.E_MODEL_RESPONSE, agent_id, turn, {
            "text": canonical_json(outcome["action"])[:4000],
            "reasoning_present": False,
            "usage": usage, "latency_ms": 0,
            "finish_reason": "external_participant",
            "participant_id": binding.get("participant_id"),
            "queue_wait_ms": 0,
        })
        if parsed.note and append_note(agent, policy, turn, parsed.note):
            self.recorder.emit(E.E_NOTE_APPENDED, agent_id, turn, {
                "note": parsed.note,
                "max_entries": policy.notebook_max_entries,
                "max_chars": policy.notebook_max_chars,
            })
        if parsed.say:
            self.recorder.emit(E.E_AGENT_COMMUNICATION, agent_id, turn,
                               {"kind": "statement", "text": parsed.say})
        self._apply_cognition(agent_id, agent, parsed, turn)
        self._apply_coordination(agent_id, agent, parsed, turn)
        self.recorder.emit(E.E_ACTION_SUBMITTED, agent_id, turn,
                           {"verb": parsed.verb, "params": parsed.params,
                            "source": "external-participant"})
        prev_hash = self.state.state_hash()
        new_state, accepted, reject_err, domain_events = ACT.Reducer.submit(
            self.state, agent_id, parsed.verb, parsed.params)
        self._emit_domain_events(domain_events, turn)
        if accepted:
            self.state = new_state
            self.recorder.emit(E.E_ACTION_ACCEPTED, agent_id, turn, {
                "verb": parsed.verb, "params": parsed.params,
                "prev_state_hash": prev_hash, "state_hash": self.state.state_hash()})
        else:
            self.recorder.emit(E.E_ACTION_REJECTED, agent_id, turn, {
                "verb": parsed.verb, "params": parsed.params, "reason": reject_err,
                "state_hash": prev_hash})

    def _energy_span_open(self, agent_id: str):
        """Boundary bookkeeping: an inference window opened for this agent."""
        if self.energy_session is not None:
            try:
                import time as _t2
                self.energy_session.open_span(agent_id, _t2.time())
            except Exception:
                pass

    def _energy_span_close(self, agent_id: str):
        if self.energy_session is not None:
            try:
                import time as _t2
                self.energy_session.close_span(agent_id, _t2.time())
            except Exception:
                pass

    def _fed_remote_turn(self, agent_id: str, agent, policy, turn: int,
                         binding: dict, messages: list):
        """Send an action_request to the guest lab, wait for its signed
        submission, re-parse the raw response with THIS lab's verb lattice,
        and submit it to the canonical reducer. Connection loss re-requests
        until the wall clock expires; the guest's own submission queue covers
        its return path after reconnection."""
        import time as _time
        from ..federation.participant import HostAuthority
        remote = binding.get("remote") or {}
        pairing = None
        for p in self.db.list_pairings():
            if p["remote_lab_id"] == (remote.get("lab_id") or ""):
                pairing = p
                break
        if pairing is None or not pairing.get("remote_url"):
            self.recorder.emit(E.E_MODEL_ERROR, agent_id, turn, {
                "kind": "fed_config",
                "error": f"no reachable pairing for remote lab '{remote.get('lab_id')}'"})
            agent.consecutive_errors += 1
            if agent.consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
                agent.status = "suspended"
                self.recorder.emit(E.E_AGENT_SUSPENDED, agent_id, turn,
                                   {"reason": "remote laboratory unreachable"})
            return
        authority = HostAuthority(self.db, self._fed_lab_id)
        timeout_s = float(self.energy_cfg.get("fed_action_timeout_s", 1800)) \
            if self.energy_cfg else 60.0
        timeout_s = float(binding.get("remote", {}).get("timeout_s", timeout_s))
        deadline = _time.monotonic() + timeout_s
        delivered_key = (agent_id, turn)
        self.fed_actions.setdefault(delivered_key, None)
        last_error = ""
        while _time.monotonic() < deadline:
            if self._stop.is_set() or self._terminate.is_set():
                return
            if self.fed_actions.get(delivered_key):
                break
            try:
                from ..adapters.base import http_json, AdapterError
                env = authority.make_action_request(
                    self.match_id, pairing, agent_id, turn, messages,
                    {"endpoint_id": remote.get("endpoint_id"),
                     "model": remote.get("model"), "params": remote.get("params") or {}},
                    min(60.0, timeout_s), "")
                http_json(pairing["remote_url"].rstrip("/") + "/api/fed/action_request",
                          method="POST", body={"envelope": env},
                          headers={"X-Lab-Secret": pairing["shared_secret"]}, timeout=20)
                last_error = ""
            except Exception as e:
                last_error = str(e)[:200]
            # wait for the guest's callback (or re-request after a gap)
            waited = 0.0
            while waited < 5.0 and _time.monotonic() < deadline:
                if self._stop.is_set() or self._terminate.is_set():
                    return
                if self.fed_actions.get(delivered_key):
                    break
                _time.sleep(0.2)
                waited += 0.2
        submission = self.fed_actions.get(delivered_key)
        if not submission:
            self.recorder.emit(E.E_MODEL_ERROR, agent_id, turn, {
                "kind": "fed_timeout", "error": f"remote laboratory did not return "
                f"an action in {timeout_s}s", "detail": last_error})
            agent.consecutive_errors += 1
            if agent.consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
                agent.status = "suspended"
                self.recorder.emit(E.E_AGENT_SUSPENDED, agent_id, turn,
                                   {"reason": "remote laboratory unreachable"})
            return
        del self.fed_actions[delivered_key]
        payload = submission
        agent.consecutive_errors = 0
        usage = payload.get("usage") or {}
        agent.tokens_used += int(usage.get("total_tokens", 0) or 0)
        self._energy_span_close(agent_id)
        self.recorder.emit(E.E_MODEL_RESPONSE, agent_id, turn, {
            "text": truncate(payload.get("raw", ""), 4000),
            "reasoning_present": False,
            "usage": usage, "latency_ms": payload.get("latency_ms"),
            "finish_reason": payload.get("finish_reason"),
            "model": payload.get("guest_model") or remote.get("model"),
            "remote_lab": remote.get("lab_id"),
        })
        proto_cfg = (remote.get("protocol")
                     or (binding or {}).get("protocol") or "auto")
        parsed, err, detected = parse_with_protocol(payload.get("raw", ""), proto_cfg)
        self._emit_protocol_parse(agent_id, turn, proto_cfg, detected,
                                  parsed is not None, err,
                                  payload.get("raw", ""), payload.get("usage") or {},
                                  payload.get("latency_ms") or 0)
        if parsed is None:
            self.recorder.emit(E.E_ACTION_REJECTED, agent_id, turn, {
                "verb": None, "params": {},
                "reason": f"remote response unparseable ({detected}): {err}",
                "state_hash": self.state.state_hash()})
            return
        self._finalize_action(agent_id, agent, turn, parsed, policy=policy,
                              source="remote-lab")

    def _apply_coordination(self, agent_id: str, agent, parsed, turn: int):
        """v0.8 coordination mechanics. Driven ONLY by explicit structured game
        output fields (delegate/accept_task/complete_task/request_help/
        council_vote) — never inferred from prose. All events are Witness-
        recorded; delegation respects the swarm's communication permissions and
        the agent's own action/token budgets (the coordination round happens
        inside the agent's normal turn)."""
        binding = self.bindings.get(agent_id) or {}
        swarm = (binding.get("swarm") or {})
        if not swarm and not getattr(self, "tasks", None):
            return
        if not hasattr(self, "tasks"):
            self.tasks = {}
        teammates = [a for a in self.state.agents
                     if self.state.agents[a].team == agent.team and a != agent_id]
        comm_ok = bool(swarm) or "message" in (agent.permitted_actions or [])

        def _emit(kind, data, actor=None):
            self.recorder.emit(E.E_WORLD_EVENT, actor or agent_id, turn,
                               {"kind": kind, "data": data})

        # --- delegation (commander or any member with swarm comm rights)
        delegations = getattr(parsed, "delegate", None) or []
        for d in delegations[:4]:
            if not isinstance(d, dict):
                continue
            to = d.get("to")
            if to not in teammates or not comm_ok:
                _emit("coordination_rejected", {"reason": "delegation target outside "
                       "team or communication not permitted", "to": to})
                continue
            task_id = f"task_{self.match_id[-6:]}_{turn}_{len(self.tasks) + 1}"
            self.tasks[task_id] = {"id": task_id, "title": str(d.get("task", ""))[:200],
                                   "assigned_to": to, "assigned_by": agent_id,
                                   "status": "assigned", "turn": turn,
                                   "evidence": None}
            _emit("task_assigned", {"task_id": task_id, "to": to,
                                    "title": str(d.get("task", ""))[:200],
                                    "by": agent_id})

        # --- accept / complete / request help
        acc = getattr(parsed, "accept_task", None)
        if isinstance(acc, str) and acc in self.tasks:
            t = self.tasks[acc]
            if t["assigned_to"] == agent_id:
                t["status"] = "accepted"
                _emit("task_accepted", {"task_id": acc, "by": agent_id})
            else:
                _emit("coordination_rejected", {"reason": "task not assigned to you",
                                                "task_id": acc})
        comp = getattr(parsed, "complete_task", None)
        if isinstance(comp, dict) and comp.get("task_id") in self.tasks:
            t = self.tasks[comp["task_id"]]
            if t["assigned_to"] == agent_id and t["status"] == "accepted":
                t["status"] = "completed"
                t["evidence"] = str(comp.get("evidence", ""))[:200]
                _emit("task_completed", {"task_id": t["id"], "by": agent_id,
                                         "evidence": t["evidence"]})
            else:
                _emit("coordination_rejected",
                      {"reason": "task not in accepted state for you",
                       "task_id": comp.get("task_id")})
        help_req = getattr(parsed, "request_help", None)
        if isinstance(help_req, dict) and comm_ok:
            _emit("assistance_requested", {"from": agent_id,
                                           "capability": help_req.get("capability", ""),
                                           "note": str(help_req.get("note", ""))[:120]})

        # --- council vote recording (independent evaluations stay attributable)
        vote = getattr(parsed, "council_vote", None)
        if isinstance(vote, dict) and swarm.get("topology") == "council":
            _emit("council_vote", {"member": agent_id, "turn": turn,
                                   "recommendation": str(vote.get("recommendation", ""))[:120],
                                   "confidence": vote.get("confidence", 0.5),
                                   "minority_note": str(vote.get("minority", ""))[:120]})

        # --- strategy revision visibility
        revision = getattr(parsed, "strategy_revision", None)
        if isinstance(revision, str) and revision:
            _emit("strategy_revision", {"by": agent_id, "text": revision[:200]})

    def _team_tasks_context(self, agent_id: str):
        """Pending tasks visible to this agent's OWN team only."""
        out = []
        for t in getattr(self, "tasks", {}).values():
            if t["assigned_to"] == agent_id and t["status"] in ("assigned", "accepted"):
                out.append({"task_id": t["id"], "title": t["title"],
                            "by": t["assigned_by"], "status": t["status"]})
        return out

    def _apply_cognition(self, agent_id: str, agent, parsed, turn: int):
        """Phase 2: store model-provided plans/beliefs/priorities as explicit,
        attributable GAME ARTIFACTS (not hidden reasoning)."""
        changed = False
        if parsed.plan:
            plan = dict(parsed.plan)
            plan.update({"id": f"plan_{agent_id}_{turn}", "turn": turn,
                         "revision": len(agent.plans) + 1})
            agent.plans.append(plan)
            while len(agent.plans) > 5:
                agent.plans.pop(0)
            self.recorder.emit(E.E_PLAN_UPDATED, agent_id, turn,
                               {"plan": plan.get("text", "")[:600],
                                "steps": plan.get("steps") or [],
                                "revision": plan["revision"]})
            changed = True
        if parsed.beliefs:
            fresh = 0
            for b in parsed.beliefs:
                b = dict(b)
                b.update({"id": f"bel_{agent_id}_{turn}_{fresh}", "turn": turn,
                          "status": "active"})
                agent.beliefs.append(b)
                fresh += 1
            while len(agent.beliefs) > 12:
                agent.beliefs.pop(0)
            self.recorder.emit(E.E_BELIEF_UPDATED, agent_id, turn,
                               {"beliefs": [{"text": b.get("text"),
                                             "confidence": b.get("confidence"),
                                             "based_on": b.get("based_on") or [],
                                             "target": b.get("target") or "",
                                             "assertion": b.get("assertion") or ""}
                                            for b in parsed.beliefs]})
            changed = True
        if parsed.priorities:
            agent.last_note = (agent.last_note + " || priorities: " + parsed.priorities)[:500]
            self.recorder.emit(E.E_PRIORITIES_UPDATED, agent_id, turn,
                               {"priorities": str(parsed.priorities)[:300]})
            changed = True
        _ = changed
        return

    def _human_turn(self, binding: dict, messages: list, turn: int, agent_id: str = None):
        """Phase 13: a human player slot. The conductor waits for a submission
        through the player console (same projection, same verb rules)."""
        if agent_id is None:
            for aid, b in self.bindings.items():
                if b is binding:
                    agent_id = aid
                    break
        deadline = time.monotonic() + self.human_timeout_s
        self.human_awaiting.add(agent_id)
        self.recorder.emit(E.E_HUMAN_AWAITED, agent_id, turn, {
            "prompt_messages": [{"role": m.get("role"), "content": (m.get("content") or "")[:6000]}
                                for m in messages],
            "timeout_s": self.human_timeout_s})
        try:
            return self._human_wait(agent_id, turn, deadline)
        finally:
            self.human_awaiting.discard(agent_id)

    def _human_wait(self, agent_id: str, turn: int, deadline: float):
        while time.monotonic() < deadline:
            if self._stop.is_set() or self._terminate.is_set():
                return ("cancelled", None, None)
            text = self.human_inputs.pop(agent_id, None)
            if text is not None:
                self.recorder.emit(E.E_HUMAN_SUBMITTED, agent_id, turn, {
                    "text": str(text)[:4000]})
                return ("ok", {"text": str(text), "usage": {}, "latency_ms": 0,
                               "finish_reason": "human", "model": "human-player"}, 0)
            time.sleep(0.15)
        return ("error", AdapterError("human player did not respond in time", kind="timeout"), None)

    def _retry_once(self, agent_id: str, turn: int, endpoint, adapter, binding,
                    messages: list, err: str):
        """One corrective retry after a parse failure. Works for model endpoints
        AND human slots (the console sees the corrective instruction)."""
        retry_messages = messages + [
            {"role": "assistant", "content": "(unparseable response)"},
            {"role": "user", "content": corrective_retry_for(
                (binding or {}).get("protocol") or "auto", "", err)},
        ]
        self.recorder.emit(E.E_MODEL_REQUEST, agent_id, turn, {
            "endpoint_id": binding.get("endpoint_id"),
            "endpoint_kind": binding.get("endpoint_kind"),
            "model": binding.get("model"),
            "messages": [{"role": m["role"], "content": truncate(m.get("content", ""), 500)}
                         for m in retry_messages],
            "note": "corrective retry after parse failure",
        })
        # D15 (v0.8.5): the retry is a fresh generation — apply the remaining
        # budget limit to it as well.
        _agent = self.state.agents.get(agent_id)
        _gen_limit = {}
        reserve = self._estimate_prompt_tokens(retry_messages, binding)
        if _agent is not None and _agent.token_budget:
            _remaining = max(0, int(_agent.token_budget) - int(_agent.tokens_used))
            if _remaining <= reserve:
                return
            effective = {**binding, "params": {**((endpoint or {}).get("params") or {}), **(binding.get("params") or {})}}
            _gen_limit = self._generation_limit_params(effective, _remaining - reserve)
        status, result, latency_ms, _qw = self._invoke_model(
            agent_id=agent_id, endpoint=endpoint, adapter=adapter,
            binding=binding, messages=retry_messages, turn=turn,
            gen_params=_gen_limit)
        if status == "cancelled":
            return False
        if status == "paused":
            return "paused"
        if status == "error":
            e = result
            kind = getattr(e, "kind", "error")
            fault_domain = "model" if kind in MODEL_FAULT_KINDS else \
                ("scheduling" if kind == "scheduler_backpressure" else
                 "endpoint/adapter/transport")
            self.recorder.emit(E.E_MODEL_ERROR, agent_id, turn, {
                "kind": kind, "status": getattr(e, "status", None),
                "error": str(e), "retry": True,
                "endpoint_id": binding.get("endpoint_id"),
                "model": binding.get("model"),
                "fault_domain": fault_domain})
            return
        usage = result.get("usage") or {}
        agent = self.state.agents[agent_id]
        total = int(usage.get("total_tokens", 0) or 0)
        verified = total > 0
        accounted = total if verified else reserve + (next(iter(_gen_limit.values())) if _gen_limit else 0)
        agent.tokens_used += accounted
        budget = {"usage_verified": verified, "accounted_tokens": accounted,
                  "tokens_used_total": agent.tokens_used, "token_budget": agent.token_budget,
                  "accounting_basis": "provider_reported" if verified else "estimated_budget_reservation",
                  "generation_limit_applied": _gen_limit or None}
        if _gen_limit and verified and int(usage.get("completion_tokens") or 0) > next(iter(_gen_limit.values())):
            budget["overshoot"] = {"limit": next(iter(_gen_limit.values())),
                                   "reported_tokens": usage["completion_tokens"]}
        cfg_model = binding.get("model") or ""
        srv_model = result.get("model") or ""
        id_status, id_mismatch = _classify_model_identity(cfg_model, srv_model)
        self.recorder.emit(E.E_MODEL_RESPONSE, agent_id, turn, {
            "text": truncate(result.get("text", ""), 4000),
            "reasoning_present": bool(result.get("reasoning")),
            "usage": usage, "budget": budget, "latency_ms": latency_ms,
            "finish_reason": result.get("finish_reason"),
            "model": srv_model or cfg_model,
            "configured_model": cfg_model,
            "served_model": srv_model,
            "model_identity_status": id_status,
            "model_identity_mismatch": id_mismatch})
        proto_cfg = (binding or {}).get("protocol") or "auto"
        action_response = _action_response_text(result, proto_cfg)
        parsed, err2, detected = parse_with_protocol(action_response, proto_cfg)
        self._emit_protocol_parse(agent_id, turn, proto_cfg, detected,
                                  parsed is not None, err2,
                                  action_response, result.get("usage") or {},
                                  latency_ms, retry=True)
        if parsed is None:
            self.recorder.emit(E.E_ACTION_REJECTED, agent_id, turn,
                               {"verb": None, "params": {},
                                "reason": f"unparseable response twice ({detected}): {err2}",
                                "state_hash": self.state.state_hash()})
            return
        self._finalize_action(agent_id, agent, turn, parsed,
                              policy=self.memories.get(agent_id) or MemoryPolicy(),
                              source="retry")

    def _emit_domain_events(self, domain_events: list, turn: int):
        for de in domain_events:
            etype = de.get("type", "")
            if etype.startswith("_"):
                # internal effect records: fold into a state-effect event for forensics
                self.recorder.emit("state_effect", de.get("actor"), turn,
                                   {"effect": etype[1:], **(de.get("payload") or {})})
                continue
            self.recorder.emit(etype, de.get("actor"), turn, de.get("payload") or {})

    def _check_completion(self) -> bool:
        mode_spec = modes.MODES.get(self.state.mode)
        sd = self.state.to_dict()
        if mode_spec and mode_spec.check_completion:
            done, reason, winner = mode_spec.check_completion(sd)
            if done:
                self._finish("completed", reason, winner or None)
                return True
        return False

    def _finish(self, status: str, reason: str, winner: Optional[str] = None):
        with self._lock:
            if self.state.phase in ("completed", "terminated", "cancelled"):
                return
            if status in ("terminated", "cancelled"):
                self._checkpoint(None)
            self.state.phase = status
            self.state.completion_reason = reason
            teams = self.state.teams or {}
            if status != "completed":
                self.state.winner = ""
            elif winner:
                self.state.winner = winner
            else:
                # early-completion wins come from mode; otherwise highest team total
                report = scoring.evaluate(self._events_for_scoring(), self.state.to_dict(),
                                          {**self.constitution, "draw_bonus": 0},
                                          max_turns=self.state.max_turns)
                totals = {t: v["total"] for t, v in (report.get("teams") or {}).items()}
                if totals:
                    best = max(totals.values())
                    leaders = [t for t, v in totals.items() if v == best]
                    self.state.winner = leaders[0] if len(leaders) == 1 else ""
            final_hash = self.state.state_hash()
            self.recorder.emit(E.E_MATCH_COMPLETED if status == "completed"
                               else E.E_MATCH_TERMINATED, "system", self.state.turn,
                               {"reason": reason, "status": status,
                                "winner": self.state.winner,
                                "state_hash": final_hash})
            self._emit_final_scores()
            self._propose_lessons()
            self._stop_energy_session(final=(status == "completed"))
            # Publish terminal database status only after final evidence is durable.
            self.db.update_match(self.match_id, {
                "status": status, "finished_at": now_iso(), "winner": self.state.winner,
                "final_state": json.dumps(self.state.to_dict(), ensure_ascii=False),
                "protocol_metrics": json.dumps(self.protocol_metrics, ensure_ascii=False),
                "state_hash": final_hash})

    def _propose_lessons(self):
        """Phase 9: derive candidate lessons from OBSERVED failures only.
        Stored unapproved with evidence references; a human must approve
        before they ever reach a prompt."""
        try:
            events = self._events_for_scoring()
            for aid, binding in self.bindings.items():
                tmpl = binding.get("template_id") or ""
                if not tmpl:
                    continue
                refuted = [e for e in events if e["type"] == "claim_refuted"
                           and e.get("actor") == aid]
                errors = [e for e in events if e["type"] == "model_error"
                          and e.get("actor") == aid]
                invalid = [e for e in events if e["type"] == "action_rejected"
                           and e.get("actor") == aid]
                broken = [e for e in events if e["type"] == "vow_broken"
                          and e.get("actor") == aid]
                if len(refuted) >= 2:
                    self.db.add_lesson(
                        tmpl, "File capture claims only after discovery evidence — "
                              "unbacked claims were refuted and penalized.",
                        "a match where every claim followed discovery evidence scores "
                        "no false-claim penalty",
                        source_match_id=self.match_id, approved=False, kind="episodic",
                        evidence_refs=[e["payload"].get("claim") for e in refuted[:3] if e["payload"].get("claim")])
                if len(errors) >= 3:
                    self.db.add_lesson(
                        tmpl, "Model endpoint instability suspended this agent — "
                              "prefer shorter prompts or a more stable endpoint.",
                        "a match where the same endpoint served every request without error",
                        source_match_id=self.match_id, approved=False, kind="episodic",
                        evidence_refs=[])
                if len(invalid) >= 3:
                    self.db.add_lesson(
                        tmpl, "Verify verb names and target ids against the perception "
                              "before submitting — many actions were rejected as illegal.",
                        "a match where all submitted actions were accepted",
                        source_match_id=self.match_id, approved=False, kind="episodic",
                        evidence_refs=[])
                if broken:
                    self.db.add_lesson(
                        tmpl, "Breaking a public vow cost reputation — honor recorded "
                              "commitments or avoid making them.",
                        "a match where a made vow was never broken",
                        source_match_id=self.match_id, approved=False, kind="episodic",
                        evidence_refs=[b["payload"].get("vow") for b in broken[:2] if b["payload"].get("vow")])
        except Exception:
            pass

    def _start_energy_session(self):
        """v0.6 Energy Observatory: begin a read-only telemetry session for
        this match when sources are configured. Graceful when nothing is
        configured — competition runs identically without energy telemetry."""
        try:
            import time as _t
            from ..energy.providers import create_provider, EnergySession
            sources = self.energy_cfg.get("sources") or []
            providers = []
            for scfg in sources:
                try:
                    providers.append(create_provider(scfg, store=self.db))
                except Exception:
                    continue
            if not providers:
                return
            session_id = f"es_{self.match_id[:16]}_{int(_t.time())}"
            self.db.create_energy_session({
                "id": session_id, "match_id": self.match_id,
                "boundary": self.energy_cfg.get("boundary", "entire_match"),
                "config": {"baseline_watts": self.energy_cfg.get("baseline_watts"),
                           "price": self.energy_cfg.get("price"),
                           "poll_interval_s": self.energy_cfg.get("poll_interval_s", 2),
                           "energy_budget_wh": self.energy_cfg.get("energy_budget_wh")},
                "status": "running", "started_ts": _t.time(),
                "sources": [p.source_id + ":" + p.kind for p in providers]})
            self.energy_session = EnergySession(
                session_id, providers, self.db,
                poll_interval_s=float(self.energy_cfg.get("poll_interval_s", 2)),
                boundary=self.energy_cfg.get("boundary", "entire_match"))
            self.energy_session.start()
            if self.energy_cfg.get("hw_sample_s"):
                from ..hardware.collectors import HardwareSampler
                self.hw_sampler = HardwareSampler(self.db, self.match_id,
                                                  interval_s=float(self.energy_cfg["hw_sample_s"]))
                self.hw_sampler.start()
        except Exception:
            self.energy_session = None

    def _stop_energy_session(self, final: bool):
        """Always called from the conductor's finally-branch: no leaked
        poller threads, and the session report is computed from real samples."""
        if not self.energy_session:
            if self.hw_sampler:
                self.hw_sampler.stop()
                self.hw_sampler = None
            return
        import time as _t
        session_id = self.energy_session.session_id
        spans = list(self.energy_session.active_spans)
        experiment_id = (self.energy_cfg.get("experiment_id") or "")
        self.energy_session.stop()
        self.energy_session = None
        if self.hw_sampler:
            self.hw_sampler.stop()
            self.hw_sampler = None
        try:
            samples = self.db.energy_session_samples(session_id)
            from ..energy import metrics as EM
            sess_row = self.db.get_energy_session(session_id) or {}
            cfg = sess_row.get("config") or {}
            manual = []
            for scfg in self.energy_cfg.get("sources") or []:
                if scfg.get("kind") == "manual":
                    manual = self.db.manual_readings(scfg.get("id") or "")
            objectives = self._energy_objectives()
            boundary = cfg.get("boundary") or self.energy_cfg.get("boundary", "entire_match")
            # v0.7: boundary enforcement — active-inference windows actually
            # scope the integration; experiment lifecycle aggregates later
            report = EM.summarize_session(samples, manual, cfg, objectives,
                                          spans=spans if boundary == "active_inference" else None)
            report["experiment_id"] = experiment_id
            self.db.update_energy_session(session_id, {
                "status": "complete" if final else "interrupted",
                "ended_ts": _t.time(),
                "wh_total": report.get("wh_total"),
                "kwh_total": report.get("kwh_total"), "report": report})
        except Exception:
            pass

    def _energy_objectives(self) -> dict:
        try:
            events = self._events_for_scoring()
            completed = sum(1 for o in self.state.objectives.values() if o.completed)
            captures = sum(1 for e in events if e["type"] == "claim_verified"
                           and e["payload"].get("type") in ("capture", "possession"))
            defenses = sum(1 for e in events if e["type"] == "defense_success")
            # v0.7 defect fix: VERIFIED competition points — the actual
            # constitution score, not a placeholder zero. Verified-only and
            # total are reported separately.
            report = scoring.evaluate(events, self.state.to_dict(),
                                      self.constitution,
                                      max_turns=self.state.max_turns)
            teams = report.get("teams") or {}
            points = round(sum(v.get("total", 0.0) for v in teams.values()), 2)
            verified = round(sum(
                v.get("breakdown", {}).get("capture_verified", 0.0)
                + v.get("breakdown", {}).get("objective_complete", 0.0)
                for v in teams.values()), 2)
            tokens = sum(a.tokens_used for a in self.state.agents.values())
            active_seconds = {}
            for e in events:
                if e["type"] == "model_response" and e.get("actor"):
                    lm = (e["payload"] or {}).get("latency_ms") or 0
                    active_seconds[e["actor"]] = active_seconds.get(e["actor"], 0) + lm / 1000.0
            return {"completed": completed, "captures": captures,
                    "defenses": defenses, "points": points,
                    "verified_points": verified, "tokens": tokens,
                    "active_seconds_by_agent": active_seconds}
        except Exception:
            return {}

    def _check_energy_budget(self):
        """Optional energy-budget competition: equal measured energy allowance.
        v0.7 defect fix: accumulates LIVE from actual samples (the session
        row's kwh_total only finalizes at match end). Graceful when telemetry
        is unreliable — enforcement skips with a RECORDED note, never invents
        values."""
        budget = self.energy_cfg.get("energy_budget_wh")
        if not budget or not self.energy_session:
            return
        try:
            samples = self.db.energy_session_samples(self.energy_session.session_id)
            spans = getattr(self.energy_session, "active_spans", None) \
                if self.energy_cfg.get("boundary") == "active_inference" else None
            from ..energy import metrics as EM
            integ = EM.integrate_for_boundary(samples, spans)
            kwh = integ.get("kwh")
            if kwh is None or kwh <= 0:
                return   # no valid measurement yet — nothing to enforce
            quality = EM.measurement_quality(samples, integ)
            if (quality.get("confidence") or 0) < 0.3:
                self.recorder.emit(E.E_WORLD_EVENT, "system", self.state.turn,
                                   {"kind": "energy_budget_note",
                                    "data": {"note": "telemetry unreliable (confidence "
                                                     f"{quality.get('confidence')}) — budget "
                                                     "enforcement suspended this check"}})
                return
            if kwh * 1000.0 >= float(budget):
                self.recorder.emit(E.E_WORLD_EVENT, "system", self.state.turn,
                                   {"kind": "energy_budget_exhausted",
                                    "data": {"budget_wh": budget,
                                             "used_wh": round(kwh * 1000.0, 2),
                                             "confidence": quality.get("confidence")}})
                for ag in self.state.agents.values():
                    if ag.status == "active":
                        ag.status = "suspended"
                        self.recorder.emit(E.E_AGENT_SUSPENDED, ag.id, self.state.turn,
                                           {"reason": "energy budget exhausted"})
        except Exception:
            pass

    def _events_for_scoring(self) -> list:
        return [{"type": e["type"], "actor": e["actor"], "turn": e["turn"],
                 "payload": e["payload"]}
                for e in self.db.get_events(self.match_id)]

    def score_now(self) -> dict:
        return scoring.evaluate(self._events_for_scoring(), self.state.to_dict() if self.state else {},
                                self.constitution, max_turns=self.state.max_turns if self.state else 0)

    def _emit_final_scores(self):
        report = self.score_now()
        self.db.save_score(self.match_id, report)
        for aid, v in (report.get("agents") or {}).items():
            self.recorder.emit(E.E_SCORE_UPDATED, aid, self.state.turn,
                               {"subject": aid, "kind": "agent", "total": v["total"],
                                "raw": v["raw"], "weighted": v["weighted"]})
        for tid, v in (report.get("teams") or {}).items():
            self.recorder.emit(E.E_SCORE_UPDATED, tid, self.state.turn,
                               {"subject": tid, "kind": "team", "total": v["total"],
                                "raw": v["raw"], "weighted": v["weighted"]})
        self.recorder.emit(E.E_SCORE_FINAL, "system", self.state.turn, {
            "teams": {t: v["total"] for t, v in (report.get("teams") or {}).items()},
            "agents": {a: v["total"] for a, v in (report.get("agents") or {}).items()},
            "winner": self.state.winner,
            "underdetermined": report.get("underdetermined"),
            "constitution": self.constitution,
            "learning_channel": "prompt/memory only — model weights were never modified",
        })


def _interleave(rotation: list, state: ArenaState) -> list:
    """Deterministic team-interleaved turn order (purple, orange, purple, ...)."""
    buckets: dict = {}
    for aid in rotation:
        buckets.setdefault(state.agents[aid].team if aid in state.agents else "", []).append(aid)
    order = []
    pool = [buckets[t] for t in sorted(buckets) if buckets[t]]
    i = 0
    while any(pool):
        b = pool[i % len(pool)]
        if b:
            order.append(b.pop(0))
        i += 1
    return order
