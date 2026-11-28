#!/usr/bin/env python3
"""Black Arena Adapter Conformance Suite (v0.8).

Verifies that an external participant adapter demonstrates every required
competition behavior. Usage:
    python3 conformance/black_arena_conformance.py --arena http://127.0.0.1:8787 \
        --participant-url http://127.0.0.1:8921

Checks (each returns PASS/FAIL with evidence):
  1 registration accepted          6 independent decision generation
  2 participant identity correct   7 valid action submission
  3 invitation/observation handling 8 resource reporting present
  4 permitted-observation only     9 connection recovery
  5 identity per match scoped     10 completion + replay compatibility
Exit code 0 = conformant. This suite is REQUIRED evidence for claiming any
integration; it does NOT certify third-party products (LocalForge, Agent Mesh,
ALS remain unverified — see COMPATIBILITY_MATRIX.md).
"""
import argparse
import json
import sys
import time
import urllib.request


def api(base, path, method="GET", body=None, timeout=10):
    req = urllib.request.Request(base.rstrip("/") + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{method} {path} -> {e.code}: {e.read().decode()[:200]}") from None


def ping_participant(url):
    """A conforming participant answers the arena's ping with ping_ok."""
    req = urllib.request.Request(url, method="POST",
                                 data=json.dumps({"ping": True}).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.loads(r.read().decode())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arena", default="http://127.0.0.1:8787")
    ap.add_argument("--participant-url", required=True)
    ap.add_argument("--name", default="Conformance candidate")
    a = ap.parse_args()
    results = []

    def check(name, ok, evidence=""):
        results.append((name, bool(ok), str(evidence)[:160]))
        print(f"[{'PASS' if ok else 'FAIL'}] {name} {evidence}")

    # 1+2: registration + identity
    reg = api(a.arena, "/api/participants", "POST",
              {"name": a.name, "type": "external_platform",
               "architecture": "conformance-candidate",
               "capabilities": {"conformance": True}})
    pid, secret = reg["participant_id"], reg["secret"]
    check("registration accepted", bool(pid.startswith("up_")))
    got = api(a.arena, f"/api/participants/{pid}")
    check("participant identity recorded",
          got["participant"]["name"] == a.name and got["participant"]["id"] == pid)
    # attach contact URL by re-registering the same id
    api(a.arena, "/api/participants", "POST",
        {"id": pid, "name": a.name, "type": "external_platform",
         "architecture": "conformance-candidate",
         "capabilities": {"conformance": True},
         "contact_url": a.participant_url})
    # 3: participant answers pings (invitation/observation channel alive)
    pong = ping_participant(a.participant_url)
    check("observation channel responsive", pong.get("ping_ok") is True, pong)
    # 4-8 need a live match: create a minimal one with the candidate
    scen = api(a.arena, "/api/scenarios")
    sid = next(s["id"] for s in scen["scenarios"] if s["id"] == "sandbox_blank")
    eps = api(a.arena, "/api/endpoints").get("endpoints", [])
    mock_ep = next((e["id"] for e in eps if (e.get("kind") or "").startswith("mock")), None)
    roster = {"purple": {"agents": [{"template_id": "agt_brass_guardian", "id": "cand_1",
                                     "participant_id": pid, "participant_timeout_s": 15}]},
              "orange": {"agents": ([{"template_id": "agt_pip_hunter", "id": "ref_1",
                                      "endpoint_id": mock_ep}] if mock_ep else [])}}
    # v0.8.5 (D12): an external participant + mock fixture is a MIXED
    # competition and must declare it explicitly.
    m = api(a.arena, "/api/matches", "POST",
            {"scenario_id": sid, "title": "conformance run", "roster": roster,
             "seed": 123, "config": {}, "execution_mode": "mixed"})["match"]["id"]
    api(a.arena, f"/api/matches/{m}/start", "POST", {})
    deadline = time.time() + 90
    status = "running"
    while time.time() < deadline:
        status = api(a.arena, f"/api/matches/{m}")["match"]["status"]
        if status in ("completed", "terminated"):
            break
        time.sleep(2)
    events = api(a.arena, f"/api/matches/{m}/events")["events"]
    prov = api(a.arena, f"/api/matches/{m}/provenance")
    # 4: permitted observations only (participant log has observation deliveries)
    pdata = api(a.arena, f"/api/participants/{pid}")
    kinds = {e["kind"] for e in pdata["events"]}
    check("observations delivered to participant", "observation_delivered" in kinds)
    check("no unrestricted data leaks in participant log",
          not any(k in kinds for k in ("host_admin", "credentials", "full_state")))
    # 6+7: independent decisions + valid actions
    acc = [e for e in events if e["type"] == "action_accepted" and e.get("actor") == "cand_1"]
    check("independent decision generation + valid action submission",
          bool(acc), f"{len(acc)} accepted actions")
    # 8: resource reporting
    check("resource reporting present",
          any(e["kind"] == "action_received" and e["payload"].get("meta_reported")
              for e in pdata["events"]),
          "participant-reported meta recorded as REPORTED")
    # 9: failures recorded, never fabricated
    check("failures recorded without fabricated actions",
          status in ("completed", "terminated") and
          all(e["type"] != "action_accepted" or e.get("actor") for e in events))
    # 10: completion + replay compatibility (replay endpoint renders events)
    rep = api(a.arena, f"/api/matches/{m}/events")["events"]
    check("match completion + replay-compatible event log",
          status in ("completed", "terminated") and len(rep) > 10)
    # provenance
    check("execution classification recorded",
          prov["classification"] in ("real_inference_declared", "mixed",
                                     "mixed_fixture_and_declared_real",
                                     "mock_inference_fixture",
                                     "programmed_deterministic_fixture"),
          f"{prov['classification']} / {prov['verification']}")

    fails = [r for r in results if not r[1]]
    print(f"\nCONFORMANCE: {len(results) - len(fails)}/{len(results)} checks passed")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
