"""Energy telemetry providers (v0.6.0 Energy Observatory).

STRICT MEASUREMENT INTEGRITY RULES:

1.  Every provider is READ-ONLY. No provider in this module sends a switching
    command of any kind — Black Arena never turns a machine's power on or off.
2.  Every sample carries: source id, timestamp, unit, measurement SCOPE
    (whole_machine | component | estimated | manual | simulated | unavailable)
    and availability (ok | stale | missing | invalid | unavailable).
3.  Component measurements (CPU RAPL, GPU NVML) are NEVER presented as total
    computer electricity consumption; the UI labels them accordingly.
4.  Missing measurements are never fabricated — providers return
    availability-tagged samples instead.
5.  Device compatibility (Shelly generation, Kasa models, MQTT topic shapes)
    must be VERIFIED via self_test() against the user's actual device before
    the UI reports a source as verified. Nothing here claims compatibility
    that has not been demonstrated.

No third-party dependencies: HTTP via urllib, Kasa via its documented local
TCP protocol, MQTT via a minimal subscribe-only client. No cloud services.
"""

import importlib.util
import json
import socket
import struct
import subprocess
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from typing import Optional

SCOPE_WHOLE = "whole_machine"
SCOPE_COMPONENT = "component"
SCOPE_ESTIMATED = "estimated"
SCOPE_MANUAL = "manual"
SCOPE_SIMULATED = "simulated"

AV_OK = "ok"
AV_STALE = "stale"
AV_MISSING = "missing"
AV_INVALID = "invalid"
AV_UNAVAILABLE = "unavailable"

MAX_STALE_S = 30.0


@dataclass
class Sample:
    ts: float
    watts: Optional[float]
    scope: str
    source: str
    availability: str = AV_OK
    unit: str = "W"
    machine: str = "default"
    component: str = ""

    def to_dict(self) -> dict:
        return {"ts": self.ts, "watts": self.watts, "scope": self.scope,
                "source": self.source, "availability": self.availability,
                "unit": self.unit, "machine": self.machine,
                "component": self.component}


def _json_path(obj, path):
    """Resolve a dotted path like 'meters.0.power' or 'emeter.get_realtime.power'."""
    cur = obj
    for part in str(path).split("."):
        try:
            cur = cur[int(part)] if isinstance(cur, list) else cur[part]
        except (KeyError, IndexError, TypeError, ValueError):
            return None
    return cur


def _http_get_json(url, headers=None, timeout=6):
    req = urllib.request.Request(url, method="GET")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


# --------------------------------------------------------------------------- base

class EnergyProvider:
    """Read-only telemetry provider. Subclasses implement _read()."""
    kind = "abstract"
    READ_ONLY = True
    default_scope = SCOPE_WHOLE
    machine_label = "default"

    def __init__(self, config: dict):
        self.config = dict(config or {})
        self.source_id = self.config.get("id") or f"{self.kind}_src"
        self.machine = self.config.get("machine", "default")
        self.component = self.config.get("component", "")

    def read(self) -> list:
        """Never raises: every failure becomes an availability-tagged sample."""
        try:
            samples = self._read() or []
            for s in samples:
                s.source = self.source_id
                if not s.machine or s.machine == "default":
                    s.machine = self.machine
                if self.component and not s.component:
                    s.component = self.component
            return samples
        except Exception:
            return [Sample(ts=time.time(), watts=None, scope=self.default_scope,
                           source=self.source_id, availability=AV_UNAVAILABLE,
                           machine=self.machine, component=self.component)]

    def _read(self) -> list:
        raise NotImplementedError

    def self_test(self) -> dict:
        """Probe the device/API and report VERIFIED capabilities only."""
        try:
            samples = self._read()
            ok = bool(samples) and samples[0].availability == AV_OK
            return {"ok": ok, "verified": ok,
                    "scope": samples[0].scope if samples else self.default_scope,
                    "watts": samples[0].watts if ok else None,
                    "detail": "live reading succeeded" if ok else "no readable sample"}
        except Exception as e:
            return {"ok": False, "verified": False, "detail": str(e)[:200]}

    def stop(self):
        pass


# --------------------------------------------------------------------------- simulated

class SimulatedProvider(EnergyProvider):
    """Deterministic test fixtures — clearly labeled SCOPE_SIMULATED.
    Never used unless a researcher explicitly configures it, and every sample
    it produces is labeled simulated (excluded from measured totals by the UI
    unless the researcher opts in)."""
    kind = "simulated"
    default_scope = SCOPE_SIMULATED

    def __init__(self, config):
        super().__init__(config)
        self._poll_n = 0

    def _read(self):
        profile = self.config.get("profile", "constant")
        t0 = float(self.config.get("t0") or 0)
        seed = self.config.get("seed", 11)
        now = time.time()
        if not self.config.get("t0"):
            self.config["t0"] = now
            t0 = now
        elapsed = max(0.0, now - t0)
        if profile == "constant":
            watts = float(self.config.get("watts", 100.0))
        elif profile == "ramp":
            dur = float(self.config.get("duration_s", 300)) or 1
            watts = float(self.config.get("start_watts", 40)) + \
                (float(self.config.get("end_watts", 160)) -
                 float(self.config.get("start_watts", 40))) * min(1.0, elapsed / dur)
        elif profile == "burst":
            period = float(self.config.get("period_s", 20)) or 1
            on = float(self.config.get("on_s", 6))
            watts = float(self.config.get("active_watts", 180)) \
                if (elapsed % period) < on else float(self.config.get("idle_watts", 45))
        elif profile == "unreliable":
            # every N-th poll reports missing — deterministic telemetry
            # interruption fixture (counter-based, not wall-clock based)
            period = max(2, int(self.config.get("fail_every", 5)))
            self._poll_n += 1
            if self._poll_n % period == 0:
                return [Sample(now, None, SCOPE_SIMULATED, self.source_id,
                               AV_MISSING, machine=self.machine)]
            watts = float(self.config.get("watts", 120))
        else:
            watts = float(self.config.get("watts", 100))
        return [Sample(now, round(watts, 1), SCOPE_SIMULATED, self.source_id,
                       AV_OK, machine=self.machine)]


# --------------------------------------------------------------------------- manual

class ManualProvider(EnergyProvider):
    """Cumulative meter readings entered by hand (utility meter, plug display).
    Energy math uses the meter's kWh counter, not instantaneous watts."""
    kind = "manual"
    default_scope = SCOPE_MANUAL

    def __init__(self, config, store=None):
        super().__init__(config)
        self.store = store   # db handle for manual readings

    def _read(self):
        if self.store is None:
            return []
        rows = self.store.manual_readings(self.source_id)
        if not rows:
            return [Sample(time.time(), None, SCOPE_MANUAL, self.source_id,
                           AV_MISSING, machine=self.machine)]
        last = rows[-1]
        return [Sample(last["ts"], None, SCOPE_MANUAL, self.source_id, AV_OK,
                       unit="kWh", machine=self.machine)]


# --------------------------------------------------------------------------- http json

class HTTPJSONProvider(EnergyProvider):
    """Generic configurable HTTP JSON telemetry (read-only GET). Configure:
    url, watts_path (dot path), optional wh_path (cumulative counter),
    headers. Works with any local exporter that emits JSON."""
    kind = "http_json"
    default_scope = SCOPE_WHOLE

    def _read(self):
        url = self.config.get("url") or ""
        if not url:
            return [Sample(time.time(), None, self.default_scope, self.source_id,
                           AV_UNAVAILABLE, machine=self.machine)]
        data = _http_get_json(url, headers=self.config.get("headers") or {})
        watts = _json_path(data, self.config.get("watts_path", "power"))
        wh = _json_path(data, self.config.get("wh_path"))
        try:
            watts = float(watts) if watts is not None else None
        except (TypeError, ValueError):
            watts = None
        if watts is None and wh is None:
            return [Sample(time.time(), None, self.default_scope, self.source_id,
                           AV_INVALID, machine=self.machine)]
        if watts is None:
            return [Sample(time.time(), None, self.default_scope, self.source_id,
                           AV_OK, unit="kWh", machine=self.machine)]
        return [Sample(time.time(), watts, self.default_scope, self.source_id,
                       AV_OK, machine=self.machine)]


# --------------------------------------------------------------------------- shelly

class ShellyProvider(EnergyProvider):
    """Shelly-compatible LOCAL energy monitoring (read-only).

    Gen1: GET http://<ip>/status      -> meters[0].power / emeter[0].power
    Gen2: GET http://<ip>/rpc/Shelly.GetStatus -> switch:0.apower / em:0...
    Compatibility is VERIFIED only by self_test() against the user's device.
    This provider NEVER calls relay switching endpoints."""
    kind = "shelly"
    default_scope = SCOPE_WHOLE

    def _read(self):
        base = (self.config.get("url") or "").rstrip("/")
        if not base:
            return [Sample(time.time(), None, self.default_scope, self.source_id,
                           AV_UNAVAILABLE, machine=self.machine)]
        watts = None
        try:
            data = _http_get_json(base + "/rpc/Shelly.GetStatus", timeout=6)
            for key in ("switch:0", "em1:0", "em:0", "pm1:0"):
                node = data.get(key) or {}
                for field in ("apower", "power", "act_power"):
                    v = node.get(field)
                    if isinstance(v, (int, float)):
                        watts = float(v)
                        break
                if watts is not None:
                    break
        except Exception:
            try:
                data = _http_get_json(base + "/status", timeout=6)
                meters = data.get("emeter") or data.get("meters") or []
                for m in meters:
                    v = m.get("power") or m.get("apower")
                    if isinstance(v, (int, float)):
                        watts = float(v)
                        break
            except Exception:
                watts = None
        if watts is None:
            return [Sample(time.time(), None, self.default_scope, self.source_id,
                           AV_UNAVAILABLE, machine=self.machine)]
        return [Sample(time.time(), watts, self.default_scope, self.source_id,
                       AV_OK, machine=self.machine)]


# --------------------------------------------------------------------------- kasa

class KasaProvider(EnergyProvider):
    """TP-Link Kasa LOCAL energy monitoring (port 9999, XOR-obfuscated JSON).
    Read-only: only system/get_sysinfo + emeter/get_realtime queries are sent;
    set_relay_state is NEVER called. Model compatibility (KP115, KP125, HS110,
    P100/P110 with firmware that exposes emeter) must be verified via
    self_test() against the user's actual plug before reporting verified."""
    kind = "kasa"
    default_scope = SCOPE_WHOLE

    @staticmethod
    def _encrypt(payload: bytes) -> bytes:
        key = 0xAB
        out = bytearray([0, 0, 0, len(payload)])
        for b in payload:
            out.append(b ^ key)
            key = out[-1]
        return bytes(out)

    @staticmethod
    def _decrypt(data: bytes) -> bytes:
        key = 0xAB
        out = bytearray()
        for b in data:
            out.append(b ^ key)
            key = b
        return bytes(out)

    def _query(self, request: dict, timeout=6) -> Optional[dict]:
        host = self.config.get("host") or ""
        if not host:
            return None
        with socket.create_connection((host, int(self.config.get("port", 9999))),
                                      timeout=timeout) as sock:
            sock.settimeout(timeout)
            sock.sendall(self._encrypt(json.dumps(request).encode()))
            header = b""
            while len(header) < 4:
                chunk = sock.recv(4 - len(header))
                if not chunk:
                    return None
                header += chunk
            length = struct.unpack(">I", header)[0]
            body = b""
            while len(body) < length:
                chunk = sock.recv(min(4096, length - len(body)))
                if not chunk:
                    break
                body += chunk
            return json.loads(self._decrypt(body).decode())

    def _read(self):
        resp = self._query({"emeter": {"get_realtime": {}}}) \
            or self._query({"system": {"get_sysinfo": {}}, "emeter": {"get_realtime": {}}})
        if not resp:
            return [Sample(time.time(), None, self.default_scope, self.source_id,
                           AV_UNAVAILABLE, machine=self.machine)]
        rt = (resp.get("emeter") or {}).get("get_realtime") or {}
        watts = rt.get("power") or rt.get("power_mw")
        if watts is not None and abs(watts) < 5:  # power_mw heuristic
            watts = watts / 1000.0
        try:
            watts = float(watts) if watts is not None else None
        except (TypeError, ValueError):
            watts = None
        if watts is None:
            return [Sample(time.time(), None, self.default_scope, self.source_id,
                           AV_UNAVAILABLE, machine=self.machine)]
        return [Sample(time.time(), watts, self.default_scope, self.source_id,
                       AV_OK, machine=self.machine)]


# --------------------------------------------------------------------------- tapo

class TapoProvider(EnergyProvider):
    """TP-Link Tapo energy monitoring.

    HONEST STATUS: the Tapo local protocol (KLAP handshake) requires session
    credentials negotiation that is NOT implemented here because it could not
    be verified in this build environment. This provider reports
    UNAVAILABLE with guidance instead of pretending to work. Recommended:
    use the generic http_json adapter against a local exporter, or a
    user_defined adapter implementing KLAP. No compatibility is claimed."""
    kind = "tapo"
    default_scope = SCOPE_WHOLE

    def _read(self):
        return [Sample(time.time(), None, self.default_scope, self.source_id,
                       AV_UNAVAILABLE, machine=self.machine)]

    def self_test(self) -> dict:
        return {"ok": False, "verified": False,
                "detail": "Tapo local (KLAP) handshake not implemented/verified in "
                          "this build — use http_json exporter or user_defined adapter"}


# --------------------------------------------------------------------------- mqtt

class MqttProvider(EnergyProvider):
    """MQTT energy telemetry via a MINIMAL subscribe-only MQTT 3.1.1 client
    (QoS 0, no TLS). The broker runs on the user's own network; Black Arena
    only subscribes to the configured topic and never publishes."""
    kind = "mqtt"
    default_scope = SCOPE_WHOLE

    def _connect_and_read_once(self, timeout=6):
        host = self.config.get("host") or "127.0.0.1"
        port = int(self.config.get("port", 1883))
        topic = self.config.get("topic") or "energy/watts"
        client_id = (self.config.get("client_id") or "black-arena-energy")[:20].encode()
        sock = socket.create_connection((host, port), timeout=timeout)
        sock.settimeout(timeout)
        try:
            vh = struct.pack(">H", 4) + bytes([2]) + struct.pack(">H", 60)
            payload = struct.pack(">H", len(client_id)) + client_id
            sock.sendall(bytes([0x10]) + bytes([len(vh) + len(payload)]) + vh + payload)
            resp = sock.recv(4)
            if len(resp) < 4 or resp[0] >> 4 != 2 or resp[3] != 0:
                raise IOError("broker refused connection")
            rh = struct.pack(">H", len(topic.encode())) + topic.encode() + bytes([0])
            sock.sendall(bytes([0x82]) + bytes([2 + len(rh)]) + struct.pack(">H", 1) + rh)
            # wait for the first PUBLISH
            deadline = time.time() + timeout
            buf = b""
            while time.time() < deadline:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                buf += chunk
                while len(buf) >= 2:
                    ptype = buf[0] >> 4
                    if ptype == 3:  # PUBLISH
                        i = 1
                        rem = 0
                        mult = 1
                        while True:
                            if i >= len(buf):
                                break
                            b = buf[i]; i += 1
                            rem += (b & 0x7F) * mult
                            mult *= 128
                            if not (b & 0x80):
                                break
                        if len(buf) < i + rem:
                            break
                        packet = buf[i:i + rem]
                        j = 2 + struct.unpack(">H", packet[:2])[0]
                        body = packet[j:]
                        try:
                            return json.loads(body.decode())
                        except Exception:
                            try:
                                return float(body.decode())
                            except Exception:
                                return None
                    elif ptype == 13:  # PINGRESP
                        buf = buf[2:]
                        continue
                    else:
                        break
            return None
        finally:
            sock.close()

    def _read(self):
        val = self._connect_and_read_once()
        if val is None:
            return [Sample(time.time(), None, self.default_scope, self.source_id,
                           AV_UNAVAILABLE, machine=self.machine)]
        if isinstance(val, (int, float)):
            watts = float(val)
        else:
            watts = _json_path(val, self.config.get("watts_path", "watts"))
            try:
                watts = float(watts) if watts is not None else None
            except (TypeError, ValueError):
                watts = None
        if watts is None or watts < 0:
            return [Sample(time.time(), None, self.default_scope, self.source_id,
                           AV_INVALID, machine=self.machine)]
        return [Sample(time.time(), watts, self.default_scope, self.source_id,
                       AV_OK, machine=self.machine)]


# --------------------------------------------------------------------------- home assistant

class HomeAssistantProvider(EnergyProvider):
    """Home Assistant REST sensor (read-only GET /api/states/<entity>).
    Configure: url (e.g. http://homeassistant.local:8123), token (long-lived
    access token stored locally), entity (e.g. sensor.pc_power)."""
    kind = "homeassistant"
    default_scope = SCOPE_WHOLE

    def _read(self):
        url = (self.config.get("url") or "").rstrip("/")
        entity = self.config.get("entity") or ""
        token = self.config.get("token") or ""
        if not (url and entity and token):
            return [Sample(time.time(), None, self.default_scope, self.source_id,
                           AV_UNAVAILABLE, machine=self.machine)]
        data = _http_get_json(f"{url}/api/states/{entity}",
                              headers={"Authorization": f"Bearer {token}"})
        try:
            watts = float(data.get("state"))
        except (TypeError, ValueError):
            return [Sample(time.time(), None, self.default_scope, self.source_id,
                           AV_INVALID, machine=self.machine)]
        if watts < 0:
            return [Sample(time.time(), None, self.default_scope, self.source_id,
                           AV_INVALID, machine=self.machine)]
        return [Sample(time.time(), watts, self.default_scope, self.source_id,
                       AV_OK, machine=self.machine)]


# --------------------------------------------------------------------------- RAPL

class RaplProvider(EnergyProvider):
    """Intel RAPL CPU package energy (Linux /sys/class/powercap, read-only).
    COMPONENT scope: CPU package power — NEVER total machine electricity."""
    kind = "rapl"
    default_scope = SCOPE_COMPONENT

    def __init__(self, config):
        super().__init__(config)
        self._prev = None    # (ts, uj)
        self._lock = threading.Lock()

    def _read(self):
        with self._lock:
            base = "/sys/class/powercap"
            uj = 0.0
            found = False
            try:
                import glob
                for path in glob.glob(base + "/intel-rapl:*/energy_uj"):
                    with open(path) as f:
                        uj += float(f.read().strip())
                        found = True
            except Exception:
                found = False
            if not found:
                return [Sample(time.time(), None, SCOPE_COMPONENT, self.source_id,
                               AV_UNAVAILABLE, machine=self.machine,
                               component=self.component or "cpu")]
            now = time.time()
            if self._prev is None:
                self._prev = (now, uj)
                return [Sample(now, None, SCOPE_COMPONENT, self.source_id,
                               AV_MISSING, machine=self.machine,
                               component=self.component or "cpu")]
            p_ts, p_uj = self._prev
            self._prev = (now, uj)
            dt = now - p_ts
            if dt <= 0 or uj < p_uj:   # counter reset
                return [Sample(now, None, SCOPE_COMPONENT, self.source_id,
                               AV_MISSING, machine=self.machine,
                               component=self.component or "cpu")]
            watts = (uj - p_uj) / dt / 1e6
            return [Sample(now, round(watts, 2), SCOPE_COMPONENT, self.source_id,
                           AV_OK, machine=self.machine,
                           component=self.component or "cpu")]


# --------------------------------------------------------------------------- nvidia

class NvmlProvider(EnergyProvider):
    """NVIDIA GPU power via nvidia-smi (read-only query). COMPONENT scope."""
    kind = "nvml"
    default_scope = SCOPE_COMPONENT

    def _read(self):
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=power.draw,utilization.gpu,temperature.gpu,memory.used",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=8).stdout.strip()
        except Exception:
            return [Sample(time.time(), None, SCOPE_COMPONENT, self.source_id,
                           AV_UNAVAILABLE, machine=self.machine,
                           component=self.component or "gpu")]
        first = out.splitlines()[0].split(",") if out else []
        try:
            watts = float(first[0])
        except (IndexError, ValueError):
            return [Sample(time.time(), None, SCOPE_COMPONENT, self.source_id,
                           AV_UNAVAILABLE, machine=self.machine,
                           component=self.component or "gpu")]
        return [Sample(time.time(), round(watts, 2), SCOPE_COMPONENT, self.source_id,
                       AV_OK, machine=self.machine, component=self.component or "gpu")]


# --------------------------------------------------------------------------- amd

class AmdProvider(EnergyProvider):
    """AMD GPU power via sysfs hwmon power1_average (read-only). COMPONENT scope."""
    kind = "amd"
    default_scope = SCOPE_COMPONENT

    def _read(self):
        try:
            import glob
            best = None
            for path in glob.glob("/sys/class/drm/card*/device/hwmon/*/power1_average"):
                with open(path) as f:
                    uw = float(f.read().strip())
                best = (best or 0) + uw
            if best is None:
                raise FileNotFoundError("no amdgpu hwmon power sensors")
            return [Sample(time.time(), round(best / 1e6, 2), SCOPE_COMPONENT,
                           self.source_id, AV_OK, machine=self.machine,
                           component=self.component or "gpu")]
        except Exception:
            return [Sample(time.time(), None, SCOPE_COMPONENT, self.source_id,
                           AV_UNAVAILABLE, machine=self.machine,
                           component=self.component or "gpu")]


# --------------------------------------------------------------------------- user defined

class UserDefinedProvider(EnergyProvider):
    """User-defined adapter: a local Python file exposing
    read_samples(config) -> list[dict] with keys ts, watts, availability,
    scope, machine, component. Loaded ONLY when explicitly configured.
    The user runs it on their own machine at their own discretion; the
    file must live outside the Black Arena package."""
    kind = "user_defined"

    def __init__(self, config):
        super().__init__(config)
        self._mod = None

    def _load(self):
        path = self.config.get("path") or ""
        if not path or not path.endswith(".py"):
            raise ValueError("user_defined adapter needs a .py path")
        spec = importlib.util.spec_from_file_location("ba_user_energy", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        if not hasattr(mod, "read_samples"):
            raise ValueError("adapter must expose read_samples(config)")
        return mod

    def _read(self):
        if self._mod is None:
            self._mod = self._load()
        out = []
        for d in self._mod.read_samples(self.config) or []:
            out.append(Sample(float(d.get("ts") or time.time()),
                              d.get("watts"), d.get("scope", SCOPE_WHOLE),
                              self.source_id, d.get("availability", AV_OK),
                              machine=d.get("machine", self.machine),
                              component=d.get("component", "")))
        return out


PROVIDER_KINDS = {
    cls.kind: cls for cls in
    (SimulatedProvider, ManualProvider, HTTPJSONProvider, ShellyProvider,
     KasaProvider, TapoProvider, MqttProvider, HomeAssistantProvider,
     RaplProvider, NvmlProvider, AmdProvider, UserDefinedProvider)
}


def create_provider(config: dict, store=None) -> EnergyProvider:
    kind = (config or {}).get("kind", "")
    if kind not in PROVIDER_KINDS:
        raise ValueError(f"unknown telemetry kind '{kind}' "
                         f"(known: {', '.join(sorted(PROVIDER_KINDS))})")
    cls = PROVIDER_KINDS[kind]
    if cls is ManualProvider:
        return ManualProvider(config, store=store)
    return cls(config)


# --------------------------------------------------------------------------- poller

class EnergySession:
    """Polls configured providers on an interval for one match/experiment.
    The poller thread is a daemon and is always stopped by the conductor
    (finally-branch), so sessions never leak threads."""

    def __init__(self, session_id: str, providers: list, store,
                 poll_interval_s: float = 2.0, boundary: str = "entire_match"):
        self.session_id = session_id
        self.providers = providers
        self.store = store
        self.poll_interval_s = max(0.5, float(poll_interval_s))
        self.boundary = boundary
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._open_spans: dict = {}      # agent_id -> start ts
        self.active_spans: list = []     # closed [start, end] inference windows

    def start(self):
        self._thread = threading.Thread(target=self._loop,
                                        name=f"energy-{self.session_id[:8]}",
                                        daemon=True)
        self._thread.start()

    def open_span(self, agent_id: str, ts: float):
        self._open_spans.setdefault(agent_id, ts)

    def close_span(self, agent_id: str, ts: float):
        t0 = self._open_spans.pop(agent_id, None)
        if t0 is not None:
            self.active_spans.append([t0, ts])

    def stop(self):
        # close any dangling spans (crash/terminate mid-inference)
        import time as _t
        now = _t.time()
        for aid, t0 in list(self._open_spans.items()):
            self.active_spans.append([t0, now])
        self._open_spans.clear()
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        for p in self.providers:
            try:
                p.stop()
            except Exception:
                pass

    def poll_once(self):
        samples = []
        for p in self.providers:
            for s in p.read():
                samples.append(s)
        if self.store is not None and samples:
            self.store.add_energy_samples(self.session_id, samples)
        return samples

    def _loop(self):
        while not self._stop.wait(self.poll_interval_s):
            try:
                self.poll_once()
            except Exception:
                continue


PROVIDER_DOCUMENTATION = {
    "simulated": {"verified": "deterministic fixtures — labeled SIMULATED, never counted as measured",
                  "requires": "nothing (explicitly configured for tests/demos)"},
    "http_json": {"verified": "generic read-only GET adapter (self_test against your exporter)",
                  "requires": "any local JSON endpoint with a watts path"},
    "shelly": {"verified": "NOT verified in this build — self_test() against your Gen1/Gen2 device first",
               "requires": "local HTTP access to the plug (no cloud)"},
    "kasa": {"verified": "protocol implemented (local TCP 9999) — self_test() against your model first",
             "requires": "Kasa plug on the LAN with emeter (KP115/KP125/HS110 class)"},
    "tapo": {"verified": "NOT implemented/verified — reports unavailable honestly",
             "requires": "use http_json exporter or a user_defined KLAP adapter"},
    "mqtt": {"verified": "subscribe-only MQTT 3.1.1 client implemented; verify against your broker",
             "requires": "local MQTT broker + a publishing energy topic"},
    "homeassistant": {"verified": "REST sensor adapter implemented; verify with self_test()",
                      "requires": "HA long-lived token, local URL, sensor entity"},
    "rapl": {"verified": "reads /sys/class/powercap when the kernel exposes it (Linux, rootless read)",
             "requires": "intel-rapl sysfs; reports unavailable otherwise"},
    "nvml": {"verified": "uses nvidia-smi when installed; unavailable without NVIDIA hardware",
             "requires": "nvidia-smi binary"},
    "amd": {"verified": "reads amdgpu hwmon power1_average when exposed",
            "requires": "amdgpu sysfs hwmon"},
    "manual": {"verified": "cumulative meter readings entered by hand via the UI/API",
               "requires": "a meter you can read (utility meter or plug display)"},
    "user_defined": {"verified": "your own adapter module (documented interface)",
                     "requires": "a local .py file exposing read_samples(config)"},
}
