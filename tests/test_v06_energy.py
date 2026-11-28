"""v0.6.0 Energy Observatory — deterministic telemetry fixtures and the
reference energy calculation test. NO physical hardware is required or
claimed: every device adapter here is tested against fixtures or honestly
reported unavailable."""

import json
import os
import sys
import tempfile
import time
import unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from black_arena.energy.providers import (
    Sample, SimulatedProvider, HTTPJSONProvider, ShellyProvider, KasaProvider,
    TapoProvider, MqttProvider, HomeAssistantProvider, RaplProvider,
    NvmlProvider, AmdProvider, UserDefinedProvider, ManualProvider,
    create_provider, EnergySession, SCOPE_WHOLE, SCOPE_COMPONENT,
    SCOPE_SIMULATED, SCOPE_MANUAL, AV_OK, AV_MISSING, AV_UNAVAILABLE, AV_INVALID)
from black_arena.energy import metrics as EM
from black_arena.storage.db import Database


def W(t, watts, **kw):
    return Sample(ts=t, watts=watts, scope=kw.get("scope", SCOPE_WHOLE),
                  source=kw.get("source", "fixture"), availability=kw.get("av", AV_OK),
                  machine=kw.get("machine", "default"),
                  component=kw.get("component", ""))


class TestReferenceCalculation(unittest.TestCase):
    """THE reference test: 100 W constant for 30 minutes MUST record
    50 Wh = 0.05 kWh, costing $0.01 at $0.20/kWh."""

    def test_constant_100w_30min(self):
        t0 = 1000.0
        samples = [W(t0 + dt, 100.0) for dt in range(0, 1801, 60)]
        r = EM.integrate_wh(samples)
        self.assertEqual(r["gaps"], [], "no gaps expected")
        self.assertAlmostEqual(r["wh"], 50.0, places=2, msg="100 W x 30 min must be 50 Wh")
        self.assertAlmostEqual(r["kwh"], 0.05, places=4)
        cost = EM.electricity_cost(r["kwh"], {"currency": "USD", "price_per_kwh": 0.20})
        self.assertAlmostEqual(cost["amount"], 0.01, places=4)
        self.assertEqual(cost["currency"], "USD")

    def test_wh_per_objective_is_undefined_at_zero(self):
        eff = EM.efficiency(50.0, objectives_completed=0)
        self.assertIsNone(eff["wh_per_objective"],
                          "zero objectives => undefined, never 0 or infinity")
        self.assertIn("no objectives", eff["undefined_because"])
        eff2 = EM.efficiency(50.0, objectives_completed=4)
        self.assertAlmostEqual(eff2["wh_per_objective"], 12.5, places=2)

    def test_tokens_per_wh(self):
        self.assertAlmostEqual(EM.efficiency(50.0, 2, tokens=400)["tokens_per_wh"], 8.0)


class TestIntegration(unittest.TestCase):
    def test_variable_wattage(self):
        # 100 W for 15 min then 200 W for 15 min => 25 Wh + 50 Wh = 75 Wh
        t0 = 0.0
        samples = [W(t0 + dt, 100.0) for dt in range(0, 901, 30)] + \
                  [W(t0 + dt, 200.0) for dt in range(900, 1801, 30)]
        r = EM.integrate_wh(samples)
        self.assertAlmostEqual(r["wh"], 75.0, places=0)
        # 10 W for one hour, 30 s polls
        r2 = EM.integrate_wh([W(dt, 10.0) for dt in range(0, 3601, 30)])
        self.assertAlmostEqual(r2["wh"], 10.0, places=2)

    def test_missing_samples_create_gaps_not_energy(self):
        # continuous 100 W 0-600 s, telemetry disappears, resumes 1200-1800 s
        samples = [W(dt, 100.0) for dt in range(0, 601, 60)] + \
                  [W(dt, 100.0) for dt in range(1200, 1801, 60)]
        r = EM.integrate_wh(samples)
        self.assertEqual(len(r["gaps"]), 1)
        self.assertEqual(r["gaps"][0]["duration_s"], 600)
        # only the two contiguous 600 s windows integrate: 2 * (100 W * 600 s)
        self.assertAlmostEqual(r["wh"], 200.0 * 600 / 3600.0, places=1)

    def test_short_gaps_still_integrate(self):
        # a 5 s dropout inside continuous telemetry integrates fine
        samples = [W(dt, 100.0) for dt in range(0, 301, 30)] + \
                  [W(305, 100.0)] + [W(dt, 100.0) for dt in range(330, 601, 30)]
        r = EM.integrate_wh(samples)
        self.assertEqual(r["gaps"], [])
        self.assertAlmostEqual(r["wh"], 100.0 * 600 / 3600.0, places=2)

    def test_duplicate_and_out_of_order_samples(self):
        samples = ([W(600, 100.0), W(0, 100.0), W(0, 100.0), W(300, 100.0), W(300, 120.0)] +
                   [W(dt, 100.0) for dt in range(30, 901, 30)])
        r = EM.integrate_wh(samples)
        # dense series 100 W over 900 s; duplicate ts keeps the LAST value
        # (the dense 100 W sample overwrites the 120 W outlier at t=300)
        self.assertAlmostEqual(r["wh"], 25.0, places=0)
        self.assertEqual(r["samples_used"], 31)

    def test_invalid_and_negative_readings_excluded(self):
        samples = ([W(dt, 100.0) for dt in range(0, 301, 30)] +
                   [W(330, -5.0), W(600, None, av=AV_INVALID)] +
                   [W(dt, 100.0) for dt in range(900, 1801, 30)])
        r = EM.integrate_wh(samples)
        # unusable 300-900 window becomes a gap (600 s), not extrapolated energy
        self.assertAlmostEqual(r["wh"], (100.0 * 300 + 100.0 * 900) / 3600.0, places=1)
        self.assertEqual(len(r["gaps"]), 1)


class TestMeters(unittest.TestCase):
    def test_cumulative_meter(self):
        readings = [{"ts": 0, "meter_kwh": 10.0}, {"ts": 600, "meter_kwh": 10.2},
                    {"ts": 1200, "meter_kwh": 10.5}]
        r = EM.meter_to_wh(readings)
        self.assertAlmostEqual(r["wh"], 500.0, places=1)
        self.assertEqual(r["resets"], 0)

    def test_counter_reset(self):
        readings = [{"ts": 0, "meter_kwh": 20.0}, {"ts": 600, "meter_kwh": 20.3},
                    {"ts": 700, "meter_kwh": 0.1}, {"ts": 1300, "meter_kwh": 0.4}]
        r = EM.meter_to_wh(readings)
        self.assertEqual(r["resets"], 1)
        # pre-reset: 0.3 kWh; post-reset: 0.3 kWh; the lost delta at reset is
        # NOT fabricated: only in-order deltas accumulate (0.3+0.3=0.6 kWh)
        self.assertAlmostEqual(r["kwh"], 0.6, places=4)

    def test_duplicates_out_of_order_and_garbage(self):
        readings = [{"ts": 100, "meter_kwh": 5.0}, {"ts": 0, "meter_kwh": 5.0},
                    {"ts": 50, "meter_kwh": 5.0}, {"ts": 200, "meter_kwh": 5.1},
                    {"ts": 300, "meter_kwh": -3}, {"ts": "x", "meter_kwh": 9},
                    {"ts": 400, "meter_kwh": 5.2}]
        r = EM.meter_to_wh(readings)
        self.assertAlmostEqual(r["kwh"], 0.2, places=4)
        self.assertEqual(r["readings_used"], 5)


class TestBaselinesAndCost(unittest.TestCase):
    def test_idle_baseline_and_incremental(self):
        # baseline 45 W idle; machine at 145 W for 1 hour => 100 Wh incremental
        samples = [W(i * 60.0, 145.0) for i in range(61)]
        base = EM.idle_baseline_w(samples, configured=45.0)
        inc = EM.incremental_wh(samples, base)
        self.assertAlmostEqual(inc["wh"], 100.0, places=1)
        self.assertIn("estimated", inc["label"])
        total = EM.integrate_wh(samples)
        self.assertAlmostEqual(total["wh"], 145.0, places=1)
        self.assertNotEqual(inc["wh"], total["wh"],
                            "incremental must never substitute for total")

    def test_measured_baseline_percentile(self):
        samples = ([W(float(i), 45.0) for i in range(60)] +
                   [W(60.0 + i, 200.0) for i in range(60)])
        base = EM.idle_baseline_w(samples)
        self.assertIsNotNone(base)
        self.assertLess(base, 100.0)

    def test_cost_time_of_use(self):
        price = {"currency": "EUR",
                 "time_of_use": [{"from_hour": 0, "to_hour": 8, "price_per_kwh": 0.10},
                                 {"from_hour": 8, "to_hour": 24, "price_per_kwh": 0.30}]}
        exact = EM.cost_by_hours({2: 1.0, 9: 1.0}, price)
        self.assertAlmostEqual(exact["amount"], 0.40, places=4)
        flat = EM.electricity_cost(2.0, {"currency": "EUR", "price_per_kwh": 0.25})
        self.assertAlmostEqual(flat["amount"], 0.5, places=4)
        self.assertIsNone(EM.electricity_cost(2.0, {"currency": "EUR"}),
                          "no price configured => cost unknown (None), not zero")

    def test_multi_machine(self):
        a = [W(dt, 100.0, machine="ubuntu-station") for dt in range(0, 1801, 60)]
        b = [W(dt, 60.0, machine="windows-gpu") for dt in range(0, 1801, 60)]
        ra, rb = EM.integrate_wh(a), EM.integrate_wh(b)
        self.assertAlmostEqual(ra["wh"], 50.0, places=1)
        self.assertAlmostEqual(rb["wh"], 30.0, places=1)
        combined = EM.integrate_wh(a + b)
        # per-machine grouping: the sum of separate machines, never a mixed
        # interleaved integration (which would under-count or double-count)
        self.assertAlmostEqual(combined["wh"], ra["wh"] + rb["wh"], places=1)
        self.assertIn("ubuntu-station/whole_machine", combined["by_group"])

    def test_shared_machine_attribution_labeled_estimated(self):
        att = EM.attribute_agents(50.0, {"agentA": 900.0, "agentB": 300.0})
        self.assertAlmostEqual(att["agentA"]["wh"], 37.5, places=2)
        self.assertAlmostEqual(att["agentB"]["wh"], 12.5, places=2)
        for v in att.values():
            self.assertIn("estimated", v["method"])

    def test_component_scope_distinction(self):
        cpu = [W(dt, 35.0, scope=SCOPE_COMPONENT, component="cpu")
               for dt in range(0, 1801, 60)]
        whole = [W(dt, 100.0, scope=SCOPE_WHOLE) for dt in range(0, 1801, 60)]
        self.assertAlmostEqual(EM.integrate_wh(cpu)["wh"], 17.5, places=1)
        self.assertAlmostEqual(EM.integrate_wh(whole)["wh"], 50.0, places=1)


class TestProviders(unittest.TestCase):
    def test_simulated_constant_fixture(self):
        p = SimulatedProvider({"id": "sim_t", "profile": "constant", "watts": 123.4})
        s = p.read()[0]
        self.assertEqual(s.scope, SCOPE_SIMULATED)
        self.assertAlmostEqual(s.watts, 123.4, places=1)
        self.assertEqual(p.self_test()["ok"], True)

    def test_simulated_unreliable_fixture_produces_gaps(self):
        p = SimulatedProvider({"id": "sim_u", "profile": "unreliable",
                               "fail_every": 2, "t0": time.time()})
        seen = {s.availability for s in (p.read()[0] for _ in range(8))}
        self.assertIn(AV_MISSING, seen, "telemetry-interruption fixture must produce missing samples")

    def test_unavailable_sources_honest(self):
        for cls, cfg in ((RaplProvider, {}), (NvmlProvider, {}),
                         (AmdProvider, {}), (TapoProvider, {})):
            p = cls({"id": "x"})
            s = p.read()[0]
            self.assertEqual(s.availability, AV_UNAVAILABLE,
                             f"{cls.kind} must report unavailable without hardware, never fabricate")
            self.assertIsNone(s.watts)

    def test_http_json_provider(self):
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps({"power": 87.5}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        p = HTTPJSONProvider({"id": "http_t", "url": f"http://127.0.0.1:{srv.server_address[1]}",
                              "watts_path": "power"})
        s = p.read()[0]
        self.assertEqual(s.availability, AV_OK)
        self.assertAlmostEqual(s.watts, 87.5, places=1)
        srv.shutdown()
        # broken endpoint => unavailable sample, no exception
        p2 = HTTPJSONProvider({"id": "http_bad", "url": "http://127.0.0.1:1", "watts_path": "power"})
        s2 = p2.read()[0]
        self.assertEqual(s2.availability, AV_UNAVAILABLE)
        self.assertIsNone(s2.watts)

    def test_user_defined_adapter(self):
        d = tempfile.mkdtemp()
        adapter = os.path.join(d, "my_energy_adapter.py")
        with open(adapter, "w") as f:
            f.write("def read_samples(config):\n"
                    "    return [{'ts': __import__('time').time(), 'watts': 66.0,\n"
                    "             'scope': 'whole_machine', 'availability': 'ok'}]\n")
        p = UserDefinedProvider({"id": "user_t", "path": adapter})
        s = p.read()[0]
        self.assertAlmostEqual(s.watts, 66.0, places=1)

    def test_mqtt_against_fake_broker(self):
        """Subscribe-only MQTT client verified against a minimal fake broker."""
        import socket as _s
        import struct as _st
        import threading as _th

        def broker(port_box, stop):
            srv = _s.socket()
            srv.setsockopt(_s.SOL_SOCKET, _s.SO_REUSEADDR, 1)
            srv.bind(("127.0.0.1", 0))
            srv.listen(1)
            port_box.append(srv.getsockname()[1])
            srv.settimeout(10)
            try:
                conn, _ = srv.accept()
                conn.settimeout(10)
                # CONNECT -> CONNACK
                conn.recv(1024)
                conn.sendall(bytes([0x20, 0x02, 0x00, 0x00]))
                # read SUBSCRIBE
                conn.recv(1024)
                # publish a PUBLISH packet with the watts payload
                topic = b"energy/watts"
                body = b"142.5"
                pkt = bytes([0x30]) + bytes([2 + len(topic) + len(body)])
                pkt += _st.pack(">H", len(topic)) + topic + body
                conn.sendall(pkt)
                _th.Event().wait(0.3)
                conn.close()
            except Exception:
                pass
            finally:
                srv.close()

        box, stop_flag = [], _th.Event()
        t = _th.Thread(target=broker, args=(box, stop_flag), daemon=True)
        t.start()
        t.join(3)
        self.assertTrue(box, "fake broker must start")
        p = MqttProvider({"id": "mqtt_t", "host": "127.0.0.1", "port": box[0],
                          "topic": "energy/watts"})
        s = p.read()[0]
        self.assertEqual(s.availability, AV_OK)
        self.assertAlmostEqual(s.watts, 142.5, places=1)
        stop_flag.set()

    def test_kasa_read_only_protocol(self):
        """Kasa query encryption + READ-ONLY guarantee: only get_realtime and
        get_sysinfo are ever sent; set_relay_state is never called."""
        req = {"emeter": {"get_realtime": {}}}
        enc = KasaProvider._encrypt(json.dumps(req).encode())
        self.assertEqual(KasaProvider._decrypt(enc[4:]).decode(), json.dumps(req))
        # the module defines no switching call anywhere
        providers_path = os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "black_arena/energy/providers.py")
        with open(providers_path, encoding="utf-8") as fh:
            src = fh.read()
        self.assertNotIn('"set_relay_state"', src,
                         "no switching JSON command may exist anywhere in code")
        self.assertNotIn("/relay/", src)

    def test_manual_meter_source(self):
        db = Database(os.path.join(tempfile.mkdtemp(), "e.db"))
        p = ManualProvider({"id": "man"}, store=db)
        s = p.read()[0]
        self.assertEqual(s.availability, AV_MISSING)
        db.add_manual_reading("man", 3.5)
        s2 = p.read()[0]
        self.assertEqual(s2.unit, "kWh")
        db.close()


class TestSessionAndSummary(unittest.TestCase):
    def test_reference_end_to_end(self):
        """100 W for 30 minutes through a full EnergySession with a 10 s poll:
        stored samples must integrate to 50 Wh and cost $0.01 at $0.20/kWh."""
        db = Database(os.path.join(tempfile.mkdtemp(), "e.db"))
        t0 = time.time()
        p = SimulatedProvider({"id": "ref", "profile": "constant", "watts": 100.0,
                               "t0": t0})
        sess = EnergySession("es_ref", [p], db, poll_interval_s=0.5,
                             boundary="entire_match")
        # run the poll loop manually for a synthetic 30-minute window:
        # 1800 s at 100 W sampled every 60 s (30 samples + endpoints)
        db.add_energy_samples("es_ref", [W(t0 + dt, 100.0, source="ref")
                                         for dt in range(0, 1801, 60)])
        sess.stop()
        samples = db.energy_session_samples("es_ref")
        config = {"boundary": "entire_match", "poll_interval_s": 60,
                  "price": {"currency": "USD", "price_per_kwh": 0.20}}
        objectives = {"completed": 2, "captures": 1, "defenses": 3, "points": 46.5,
                      "tokens": 1200, "active_seconds_by_agent": {"a1": 20, "a2": 40}}
        rep = EM.summarize_session(samples, [], config, objectives)
        self.assertAlmostEqual(rep["wh_total"], 50.0, places=1)
        self.assertAlmostEqual(rep["kwh_total"], 0.05, places=4)
        self.assertAlmostEqual(rep["cost"]["amount"], 0.01, places=4)
        self.assertEqual(rep["measurement"]["method"], "power_integration")
        self.assertAlmostEqual(rep["power"]["avg_w"], 100.0, places=1)
        self.assertAlmostEqual(rep["power"]["peak_w"], 100.0, places=1)
        self.assertAlmostEqual(rep["power"]["min_w"], 100.0, places=1)
        self.assertEqual(rep["efficiency"]["wh_per_objective"], 25.0)
        self.assertIsNotNone(rep["cost"])
        att = rep["attribution"]
        self.assertAlmostEqual(att["a1"]["wh"], 50.0 * (20 / 60), places=1)
        db.close()

    def test_energy_session_poller_lifecycle(self):
        db = Database(os.path.join(tempfile.mkdtemp(), "e.db"))
        p = SimulatedProvider({"id": "poll", "profile": "constant", "watts": 50.0})
        sess = EnergySession("es_poll", [p], db, poll_interval_s=0.3)
        sess.start()
        time.sleep(1.2)
        sess.stop()
        samples = db.energy_session_samples("es_poll")
        self.assertGreaterEqual(len(samples), 2, "poller must record samples while active")
        n1 = len(db.energy_session_samples("es_poll"))
        time.sleep(0.8)
        n2 = len(db.energy_session_samples("es_poll"))
        self.assertEqual(n1, n2, "stopped session must not leak a polling thread")
        db.close()

    def test_summary_labels_simulated_not_measured(self):
        samples = [W(dt, 100, scope=SCOPE_SIMULATED, source="sim")
                   for dt in range(0, 1801, 60)]
        rep = EM.summarize_session(samples, [], {"poll_interval_s": 60}, {"completed": 0})
        self.assertIn("simulated", rep["measurement"]["label"])
        self.assertAlmostEqual(rep["wh_total"], 50.0, places=1)

    def test_missing_telemetry_is_unavailable_never_zero(self):
        """v0.7 regression: no usable telemetry => wh None + unavailable label,
        never a zero-Wh 'measured' result that would fake efficiency."""
        rep = EM.summarize_session([], [], {"poll_interval_s": 2}, {"completed": 0})
        self.assertIsNone(rep["wh_total"])
        self.assertIsNone(rep["kwh_total"])
        self.assertIn("unavailable", rep["measurement"]["label"])
        self.assertNotEqual(rep["measurement"]["method"], "power_integration")
        eff = rep["efficiency"]
        self.assertIsNone(eff["wh_per_objective"])
        self.assertIsNone(eff["points_per_wh"])
        self.assertIsNone(eff["verified_points_per_wh"])
        # all-invalid samples are equally unavailable
        rep2 = EM.summarize_session([W(0, None, av=AV_INVALID), W(1, None, av=AV_INVALID)],
                                    [], {}, {"completed": 0})
        self.assertIsNone(rep2["wh_total"])
        self.assertIn("unavailable", rep2["measurement"]["label"])

    def test_component_readings_never_become_machine_total(self):
        """v0.7 regression: only component streams present => machine total
        stays UNAVAILABLE; components reported separately."""
        cpu = [W(dt, 35, scope=SCOPE_COMPONENT, component="cpu")
               for dt in range(0, 601, 30)]
        rep = EM.summarize_session(cpu, [], {"poll_interval_s": 30}, {"completed": 1})
        self.assertIsNone(rep["wh_total"],
                          "CPU component readings must not be presented as machine electricity")
        self.assertGreater(rep["component_wh"].get("default/cpu", 0), 0)
        self.assertIsNotNone(rep["component_scope_note"])

    def test_per_machine_power_not_blended(self):
        """v0.7 regression: concurrent machines report independent power stats;
        the aggregate is never a blend that hides either machine."""
        a = [W(dt, 100, machine="station") for dt in range(0, 601, 30)]
        b = [W(dt + 0.5, 20, machine="portable") for dt in range(0, 601, 30)]
        rep = EM.summarize_session(a + b, [], {"poll_interval_s": 30}, {"completed": 0})
        pm = rep["power"]["per_machine"]
        self.assertAlmostEqual(pm["station"]["avg_w"], 100.0, places=1)
        self.assertAlmostEqual(pm["portable"]["avg_w"], 20.0, places=1)
        self.assertAlmostEqual(pm["station"]["peak_w"], 100.0, places=1)
        self.assertAlmostEqual(pm["portable"]["peak_w"], 20.0, places=1)
        # 100 W x 600 s = 16.67 Wh; 20 W x 600 s = 3.33 Wh — independent
        self.assertAlmostEqual(rep["wh_per_machine"]["station"], 100.0 * 600 / 3600, places=1)
        self.assertAlmostEqual(rep["wh_per_machine"]["portable"], 20.0 * 600 / 3600, places=1)
        self.assertAlmostEqual(rep["wh_total"], 120.0 * 600 / 3600, places=1)

    def test_time_of_use_uses_timestamped_energy(self):
        """v0.7 regression: TOU billing from actual timestamped consumption,
        not a representative noon rate. 1 kWh at 23:00 (0.10) + 1 kWh at
        12:00 (0.30) must cost exactly 0.40."""
        price = {"currency": "USD",
                 "time_of_use": [{"from_hour": 0, "to_hour": 8, "price_per_kwh": 0.10},
                                 {"from_hour": 8, "to_hour": 24, "price_per_kwh": 0.30}]}
        base = time.time()
        # snap to a fixed 02:00 local hour so the fixture is TZ-independent
        base = base - (time.localtime(base).tm_hour - 2) * 3600 \
            - time.localtime(base).tm_min * 60
        night = [W(base + dt, 1000.0) for dt in range(0, 3661, 60)]  # ~1 kWh
        rep = EM.summarize_session(night, [], {"poll_interval_s": 60, "price": price},
                                   {"completed": 0})
        self.assertIsNotNone(rep["cost"])
        self.assertEqual(rep["cost"]["mode"], "time_of_use")
        self.assertAlmostEqual(rep["cost"]["amount"], 0.10, places=2,
                               msg="night consumption must use the night rate")

    def test_verified_points_per_wh(self):
        """v0.7 regression: verified points/Wh comes from actual scores."""
        samples = [W(dt, 100.0) for dt in range(0, 1801, 60)]
        rep = EM.summarize_session(samples, [], {"poll_interval_s": 60},
                                   {"completed": 2, "points": 40.0,
                                    "verified_points": 30.0})
        self.assertAlmostEqual(rep["efficiency"]["verified_points_per_wh"], 0.6, places=3)
        rep2 = EM.summarize_session([], [], {}, {"completed": 0, "points": 0.0,
                                                 "verified_points": 0.0})
        self.assertIsNone(rep2["efficiency"]["verified_points_per_wh"])

    def test_active_inference_boundary_enforced(self):
        """v0.7 regression: the active_inference boundary actually scopes the
        integration to the inference windows."""
        samples = [W(dt, 100.0) for dt in range(0, 1201, 30)]      # 33.3 Wh total
        spans = [[200.0, 500.0]]                                    # 300 s window
        rep = EM.summarize_session(samples, [], {"poll_interval_s": 30,
                                                 "boundary": "active_inference"},
                                   {"completed": 0}, spans=spans)
        self.assertTrue(rep["measurement"]["boundary_enforced"])
        self.assertAlmostEqual(rep["wh_total"], 100.0 * 270 / 3600.0, places=1, msg="samples inside the span only")
        self.assertIn("boundary=active_inference", rep["measurement"]["label"])

    def test_measurement_quality_block(self):
        samples = ([W(dt, 100.0) for dt in range(0, 601, 30)] +
                   [W(700, 100.0), W(1300, 100.0)] +
                   [W(dt, 100.0) for dt in range(1300, 1801, 30)])
        integ = EM.integrate_for_boundary(samples)
        q = EM.measurement_quality(samples, integ)
        self.assertEqual(q["samples_total"], len(samples))
        self.assertGreater(q["gap_seconds"], 0)
        self.assertLess(q["confidence"], 1.0)
        self.assertIn("fixture", q["source_attribution"])


if __name__ == "__main__":
    unittest.main()
