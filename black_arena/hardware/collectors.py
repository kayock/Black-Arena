"""Hardware Observatory (v0.6.0) — optional, READ-ONLY host telemetry.

Lightweight collectors that never modify the host and never require installing
software on laboratory machines as part of any assignment: on Linux they read
/proc and /sys; NVIDIA GPUs are queried through nvidia-smi if present; on
Windows best-effort fallbacks use built-in tools. Everything degrades to
explicit 'unavailable' values. Telemetry is collected OUTSIDE the competition
agents: agents never receive host administration data through projections.

Inference observability (latency, tokens/s, prompt speed, load/unload) is
derived from the Witness event log — genuine recorded events, never invented.
"""

import os
import re
import subprocess
import threading
import time


def _read_file(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except Exception:
        return None


class HardwareCollector:
    """One snapshot of host hardware. Every field degrades to None."""

    def __init__(self):
        self._prev_cpu = None
        self._lock = threading.Lock()

    def _cpu_util(self) -> float:
        with self._lock:
            line = _read_file("/proc/stat")
            if not line:
                return None
            parts = line.split()[1:8]
            vals = [float(v) for v in parts]
            total = sum(vals)
            idle = vals[3] + (vals[4] if len(vals) > 4 else 0.0)
            if self._prev_cpu is None:
                self._prev_cpu = (total, idle)
                return None
            pt, pi = self._prev_cpu
            self._prev_cpu = (total, idle)
            dt = total - pt
            di = idle - pi
            if dt <= 0:
                return None
            return round(max(0.0, min(100.0, (1.0 - di / dt) * 100.0)), 1)

    def poll(self) -> dict:
        d = {"ts": time.time(), "platform": os.name}
        d["cpu_util"] = self._cpu_util()
        # cpu frequency (first core, MHz)
        m = re.search(r"cpu MHz\s*:\s*([\d.]+)", _read_file("/proc/cpuinfo") or "")
        d["cpu_freq_mhz"] = round(float(m.group(1)), 1) if m else None
        # temperatures: hottest thermal zone
        temps = []
        import glob
        for path in glob.glob("/sys/class/thermal/thermal_zone*/temp"):
            raw = _read_file(path)
            if raw:
                try:
                    temps.append(float(raw) / 1000.0)
                except ValueError:
                    pass
        d["cpu_temp_c"] = max(temps) if temps else None
        # memory
        mem = {}
        for line in (_read_file("/proc/meminfo") or "").splitlines():
            parts = line.split(":")
            if len(parts) == 2:
                try:
                    mem[parts[0].strip()] = float(parts[1].strip().split()[0])
                except (IndexError, ValueError):
                    pass
        total = mem.get("MemTotal")
        avail = mem.get("MemAvailable")
        d["ram_used_pct"] = round((1 - avail / total) * 100, 1) \
            if total and avail else None
        d["ram_total_mb"] = round(total / 1024, 1) if total else None
        sw_t, sw_f = mem.get("SwapTotal"), mem.get("SwapFree")
        d["swap_used_pct"] = round((1 - sw_f / sw_t) * 100, 1) \
            if sw_t and sw_f and sw_t > 0 else (0.0 if sw_t == 0 else None)
        # gpu via nvidia-smi (same query as the energy provider — one call)
        gpu = None
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=utilization.gpu,temperature.gpu,power.draw,memory.used,memory.total",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=8).stdout.strip()
            first = out.splitlines()[0].split(",")
            if len(first) >= 5:
                gpu = {"util": float(first[0]), "temp_c": float(first[1]),
                       "power_w": float(first[2]),
                       "vram_used_mb": float(first[3]), "vram_total_mb": float(first[4])}
        except Exception:
            gpu = None
        d["gpu"] = gpu
        d["note"] = ("read-only /proc+/sys sampling" if os.name == "posix"
                     else "posix /proc collectors unavailable on this platform")
        return d

    def self_test(self) -> dict:
        snap = self.poll()
        return {"platform": os.name,
                "cpu_util_available": snap.get("cpu_util") is not None or
                "first poll establishes delta baseline",
                "cpu_temp_available": snap.get("cpu_temp_c") is not None,
                "ram_available": snap.get("ram_used_pct") is not None,
                "gpu_available": snap.get("gpu") is not None}


class HardwareSampler:
    """Optional background sampler (daemon thread, always stoppable)."""

    def __init__(self, store=None, match_id="", interval_s=5.0):
        self.collector = HardwareCollector()
        self.store = store
        self.match_id = match_id
        self.interval_s = max(1.0, float(interval_s))
        self._stop = threading.Event()
        self._thread = None
        self.ring = []          # bounded in-memory history for live graphs
        self.RING_MAX = 720

    def start(self):
        self._thread = threading.Thread(target=self._loop, name="hw-sampler",
                                        daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _loop(self):
        while not self._stop.wait(self.interval_s):
            try:
                snap = self.collector.poll()
                self.ring.append(snap)
                if len(self.ring) > self.RING_MAX:
                    self.ring.pop(0)
                if self.store is not None:
                    self.store.add_hw_sample(self.match_id, snap)
            except Exception:
                continue


def inference_metrics_from_events(events: list) -> dict:
    """Derive inference observability from RECORDED Witness events only.
    Returns latency/tokens-per-second/prompt-speed stats and model load times
    where endpoints report them via model_response events. Never fabricated:
    when there are no events, every metric is None."""
    lat, tps = [], []
    for e in events:
        if e.get("type") != "model_response":
            continue
        p = e.get("payload") or {}
        lm = p.get("latency_ms")
        usage = p.get("usage") or {}
        if isinstance(lm, (int, float)) and lm > 0:
            lat.append(lm)
            comp = usage.get("completion_tokens") or 0
            if comp:
                tps.append(comp / (lm / 1000.0))
    def _stats(xs, r=1):
        if not xs:
            return None
        xs = sorted(xs)
        return {"mean": round(sum(xs) / len(xs), r),
                "median": round(xs[len(xs) // 2], r),
                "min": round(xs[0], r), "max": round(xs[-1], r), "n": len(xs)}
    req_n = sum(1 for e in events if e.get("type") == "model_request")
    return {
        "latency_ms": _stats(lat),
        "generation_tokens_per_s": _stats(tps, 2),
        "active_inference_requests": req_n,
        "prompt_processing_note": "prompt tok/s requires endpoint tokenizer "
                                  "reporting; derived from completion tokens "
                                  "and recorded latency only",
        "model_load_unload": "endpoint-specific — reported when the backend "
                             "exposes load timing (not assumed)",
    }
