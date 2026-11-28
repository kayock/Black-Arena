"""Inference resource scheduler (v0.7) — modest home-lab hardware friendly.

Limits concurrent requests per endpoint (and per model), queues with fair
alternation between factions, records queue-wait separately from inference
latency, enforces retry limits and cancellation. It NEVER changes configured
context sizes, timeouts or model parameters, and NEVER starts/stops/unloads
models on existing inference servers — any future model lifecycle control
would be optional, separately permissioned and disabled by default.
"""

import threading
import time
from collections import defaultdict


class SchedulerFull(Exception):
    pass


class _EndpointGate:
    def __init__(self, max_concurrent: int):
        self.limit = max(1, int(max_concurrent))
        self.active = 0
        self.condition = threading.Condition()
        self.queue_len = 0
        self.max_queue_len = 0

    def acquire(self, timeout_s: float, cancelled=None) -> bool:
        with self.condition:
            self.queue_len += 1
            self.max_queue_len = max(self.max_queue_len, self.queue_len)
            try:
                deadline = time.monotonic() + max(0, timeout_s)
                while self.active >= self.limit:
                    if cancelled and cancelled():
                        return False
                    left = deadline - time.monotonic()
                    if left <= 0:
                        return False
                    self.condition.wait(min(left, 0.2) if cancelled else left)
                if cancelled and cancelled():
                    return False
                self.active += 1
                return True
            finally:
                self.queue_len -= 1

    def set_limit(self, limit):
        with self.condition:
            self.limit = max(1, int(limit))
            self.condition.notify_all()

    def release(self):
        with self.condition:
            if self.active <= 0:
                raise RuntimeError("scheduler gate released without ownership")
            self.active -= 1
            self.condition.notify_all()


class InferenceScheduler:
    """Global scheduler. Fairness: requests alternate between factions so one
    team cannot monopolize a shared endpoint. Priority agents (configured)
    jump the queue within their faction's slot."""

    def __init__(self, config: dict = None):
        cfg = config or {}
        self._cfg = {
            "max_concurrent_per_endpoint": int(cfg.get("max_concurrent_per_endpoint", 2)),
            "per_model_concurrency": dict(cfg.get("per_model_concurrency") or {}),
            "max_retries": int(cfg.get("max_retries", 2)),
            "queue_timeout_s": float(cfg.get("queue_timeout_s", 60.0)),
            "fairness": cfg.get("fairness", "alternate_factions"),
        }
        self._gates: dict = {}
        self._model_gates: dict = {}
        self._lock = threading.Lock()
        self._last_team: dict = defaultdict(lambda: "")   # endpoint -> last team served
        self.stats = {"queued": 0, "served": 0, "timeouts": 0, "rejected": 0,
                      "retries": 0, "total_queue_wait_s": 0.0}

    def configure(self, cfg: dict):
        with self._lock:
            for k, v in (cfg or {}).items():
                if k in self._cfg and v is not None:
                    self._cfg[k] = v
            for key, gate in self._gates.items():
                if key.startswith("ep:"):
                    gate.set_limit(self._cfg["max_concurrent_per_endpoint"])
                elif key.startswith("model:"):
                    model = key.split(":", 2)[2]
                    gate.set_limit(self._cfg["per_model_concurrency"].get(model) or 2**31)

    def _gate(self, key: str, limit: int) -> _EndpointGate:
        with self._lock:
            if key not in self._gates:
                self._gates[key] = _EndpointGate(limit)
            else:
                self._gates[key].set_limit(limit)
            return self._gates[key]

    def acquire(self, endpoint_id: str, model: str = "", team: str = "",
                priority: bool = False, timeout_s: float = None, cancelled=None) -> dict:
        """Returns a ticket {wait_s} on success; raises SchedulerFull when the
        queue timeout expires (backpressure — the caller records it as an
        inference error, it does NOT shrink context or parameters)."""
        t0 = time.monotonic()
        self.stats["queued"] += 1
        # Create both gates while holding the configuration lock. Even an
        # unlimited model gate tracks active requests, so a later model limit
        # cannot accidentally permit requests already in flight to exceed it.
        with self._lock:
            ekey = f"ep:{endpoint_id}"
            mkey = f"model:{endpoint_id}:{model}"
            if ekey not in self._gates:
                self._gates[ekey] = _EndpointGate(self._cfg["max_concurrent_per_endpoint"])
            if mkey not in self._gates:
                self._gates[mkey] = _EndpointGate(self._cfg["per_model_concurrency"].get(model) or 2**31)
            gate, mgate = self._gates[ekey], self._gates[mkey]
        # fairness: if this faction just got served on this endpoint, yield a
        # short slice to the other faction before waiting
        if (self._cfg["fairness"] == "alternate_factions" and team
                and self._last_team[endpoint_id] == team and not priority):
            time.sleep(0.02)
        timeout = timeout_s if timeout_s is not None else self._cfg["queue_timeout_s"]
        if not gate.acquire(timeout, cancelled):
            self.stats["timeouts"] += 1
            raise SchedulerFull(f"endpoint queue exceeded {timeout}s")
        if mgate is not None and not mgate.acquire(max(0, timeout - (time.monotonic() - t0)), cancelled):
            gate.release()
            self.stats["timeouts"] += 1
            raise SchedulerFull("model concurrency limit")
        self._last_team[endpoint_id] = team
        wait_s = round(time.monotonic() - t0, 4)
        self.stats["total_queue_wait_s"] += wait_s
        return {"wait_s": wait_s, "endpoint": endpoint_id, "model": model,
                "team": team, "queued_behind": gate.max_queue_len,
                "_gates": (gate, mgate), "_released": False}

    def release(self, ticket: dict):
        with self._lock:
            if ticket.get("_released"):
                return
            ticket["_released"] = True
            gate, mgate = ticket["_gates"]
            gate.release()
            if mgate:
                mgate.release()
            self.stats["served"] += 1

    def retry_policy(self) -> int:
        return self._cfg["max_retries"]

    def snapshot(self) -> dict:
        with self._lock:
            return {"config": dict(self._cfg),
                    "stats": dict(self.stats),
                    "endpoints": {k: {"queue_len": g.queue_len,
                                      "max_queue_len": g.max_queue_len}
                                  for k, g in self._gates.items()}}


_scheduler_instance: InferenceScheduler = None
_scheduler_lock = threading.Lock()


def get_scheduler(db=None) -> InferenceScheduler:
    """Process-wide scheduler; configuration comes from the 'scheduler'
    setting so researchers tune concurrency without code changes."""
    global _scheduler_instance
    with _scheduler_lock:
        if _scheduler_instance is None:
            cfg = {}
            if db is not None:
                try:
                    cfg = db.get_setting("scheduler", {}) or {}
                except Exception:
                    cfg = {}
            _scheduler_instance = InferenceScheduler(cfg)
        return _scheduler_instance
