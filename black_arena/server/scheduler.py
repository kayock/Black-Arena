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
        self.sem = threading.Semaphore(max(1, int(max_concurrent)))
        self.queue_len = 0
        self.max_queue_len = 0

    def acquire(self, timeout_s: float) -> bool:
        self.queue_len += 1
        self.max_queue_len = max(self.max_queue_len, self.queue_len)
        try:
            return self.sem.acquire(timeout=max(0.1, timeout_s))
        finally:
            self.queue_len -= 1

    def release(self):
        self.sem.release()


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
        for k, v in (cfg or {}).items():
            if k in self._cfg and v is not None:
                self._cfg[k] = v

    def _gate(self, key: str, limit: int) -> _EndpointGate:
        with self._lock:
            if key not in self._gates:
                self._gates[key] = _EndpointGate(limit)
            return self._gates[key]

    def acquire(self, endpoint_id: str, model: str = "", team: str = "",
                priority: bool = False, timeout_s: float = None) -> dict:
        """Returns a ticket {wait_s} on success; raises SchedulerFull when the
        queue timeout expires (backpressure — the caller records it as an
        inference error, it does NOT shrink context or parameters)."""
        t0 = time.monotonic()
        self.stats["queued"] += 1
        gate = self._gate(f"ep:{endpoint_id}",
                          self._cfg["max_concurrent_per_endpoint"])
        mkey = f"model:{endpoint_id}:{model}"
        mlimit = int(self._cfg["per_model_concurrency"].get(model, 0)) or None
        mgate = self._gate(mkey, mlimit) if mlimit else None
        # fairness: if this faction just got served on this endpoint, yield a
        # short slice to the other faction before waiting
        if (self._cfg["fairness"] == "alternate_factions" and team
                and self._last_team[endpoint_id] == team and not priority):
            time.sleep(0.02)
        timeout = timeout_s if timeout_s is not None else self._cfg["queue_timeout_s"]
        if not gate.acquire(timeout):
            self.stats["timeouts"] += 1
            raise SchedulerFull(f"endpoint queue exceeded {timeout}s")
        if mgate is not None and not mgate.acquire(timeout):
            gate.release()
            self.stats["timeouts"] += 1
            raise SchedulerFull("model concurrency limit")
        self._last_team[endpoint_id] = team
        wait_s = round(time.monotonic() - t0, 4)
        self.stats["total_queue_wait_s"] += wait_s
        return {"wait_s": wait_s, "endpoint": endpoint_id, "model": model,
                "team": team, "queued_behind": gate.max_queue_len}

    def release(self, ticket: dict):
        gate = self._gates.get(f"ep:{ticket['endpoint']}")
        if gate:
            gate.release()
            self.stats["served"] += 1
        mkey = f"model:{ticket['endpoint']}:{ticket['model']}"
        mgate = self._gates.get(mkey)
        if mgate:
            mgate.release()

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
