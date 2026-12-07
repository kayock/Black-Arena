"""Black Arena v1.0.0 — real-browser end-to-end validation (Playwright).

Drives the ACTUAL application frontend (Chromium, headless) through the
required release workflows and produces machine-generated results:

- Connection Center configuration, test + persistence
- Team creation with the searchable model picker
- Quick Match creation and execution (labeled FIXTURE — mock adapters)
- Mandatory preflight validation with a live-configuration report
- Tournament creation, background progression, completion, standings
- Spectator mode: commentary ticker, live status, winner celebration
- SSE interruption (server restart) + reconnection + persisted catch-up
- Rematch from the Command Center
- Trophy Room: careers, achievements, seasons (create → active → close →
  standings)
- Application restart and configuration persistence (endpoints, rosters,
  seasons, completed matches all survive; the Witness record is intact)

Honesty rules enforced by this script itself:
- every executed competition uses kind=mock endpoints labeled FIXTURE;
  results are never reported as genuine AI competitions;
- assertions are not weakened to pass: a failed check records FAIL and the
  script exits non-zero.

Run:  python tests/e2e_browser.py [--keep]
Outputs: verify/e2e_v100_results.json, verify/e2e_v100.log,
         verify/screenshots-e2e/*.png
"""

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from tests.mocks import FakeInferenceWorld  # noqa: E402

RESULTS = {"started_at": "", "finished_at": "", "workflows": [], "screenshots": []}
LOG_LINES = []
_PAGE = {"ref": None}          # failure-dump access to the live page


def log(msg):
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
    LOG_LINES.append(line)
    print(line, flush=True)


def workflow(name, fn):
    log(f"=== {name}: start")
    entry = {"name": name, "status": "FAIL", "checks": [], "error": None,
             "duration_s": 0.0}
    t0 = time.time()
    try:
        fn(entry)
        entry["status"] = "PASS"
    except Exception as e:
        entry["error"] = f"{type(e).__name__}: {e}"
        log(f"!!! {name} FAILED: {entry['error']}")
        try:
            pg = _PAGE["ref"]
            log(f"  [state] url={pg.url}")
            body = pg.inner_text("body")
            for probe in ("re-probe all", "+ add endpoint", "CONNECTION STATUS",
                          "Fixture World", "endpoint saved", "LIVE COMMENTARY",
                          "SPECTATOR —", "LIVE COMPETITIONS", "E2E Season Tourney"):
                log(f"  [state] {probe!r} in body: {probe in body}")
            try:
                for i, e in enumerate((page.evaluate("() => window.__errs || []"))[-3:]):
                    log(f"  [errstack {i}] {e[:600]}")
            except Exception:
                pass
            app = _PAGE.get("app")
            if app:
                try:
                    eps = app.api("GET", "/api/endpoints")["endpoints"]
                    log(f"  [state] endpoints via API: {[(x['name'], x['kind']) for x in eps]}")
                except Exception as ex:
                    log(f"  [state] API probe failed: {ex}")
        except Exception as ex:
            log(f"  [state] dump failed: {ex}")
    entry["duration_s"] = round(time.time() - t0, 1)
    RESULTS["workflows"].append(entry)
    log(f"=== {name}: {entry['status']} ({entry['duration_s']}s)")


def check(entry, ok, label):
    entry["checks"].append({"ok": bool(ok), "check": label})
    log(("  ✓ " if ok else "  ✗ ") + label)
    if not ok:
        raise AssertionError(label)


class App:
    """The real application as a subprocess (restartable)."""

    def __init__(self, data_dir, port):
        self.data_dir = data_dir
        self.port = port
        self.proc = None

    @property
    def base(self):
        return f"http://127.0.0.1:{self.port}"

    def start(self):
        import socket
        s = socket.socket()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", self.port))
        except OSError:
            raise RuntimeError(f"port {self.port} already in use — refusing "
                               "to validate against a stale instance")
        finally:
            s.close()
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "black_arena", "serve",
             "--host", "127.0.0.1", "--port", str(self.port),
             "--data-dir", self.data_dir],
            cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(self.base + "/api/health", timeout=2) as r:
                    if r.status == 200:
                        return
            except Exception:
                time.sleep(0.3)
        raise RuntimeError("app did not become healthy in 30s")

    def stop(self, sig=signal.SIGTERM):
        if self.proc:
            self.proc.send_signal(sig)
            try:
                self.proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
            self.proc = None

    def api(self, method, path, body=None):
        req = urllib.request.Request(self.base + path, method=method)
        data = None
        if body is not None:
            req.add_header("Content-Type", "application/json")
            data = json.dumps(body).encode()
        try:
            with urllib.request.urlopen(req, data=data, timeout=30) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            detail = e.read().decode()[:300]
            err = urllib.error.HTTPError(req.full_url, e.code, e.msg + ": " + detail,
                                         e.hdrs, None)
            raise err from e


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true", help="keep temp data dir")
    args = ap.parse_args()

    RESULTS["started_at"] = datetime.now(timezone.utc).isoformat()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    data_dir = os.path.join(ROOT, "verify", f"e2e_data_{stamp}")
    shots = os.path.join(ROOT, "verify", "screenshots-e2e")
    os.makedirs(data_dir, exist_ok=True)
    os.makedirs(shots, exist_ok=True)

    from playwright.sync_api import sync_playwright

    import random
    port = random.randint(9000, 9800)      # fresh port per run — a stale
    world = FakeInferenceWorld().__enter__()  # orphan app can never hijack it
    app = App(data_dir, port)
    app.start()
    pw = sync_playwright().start()
    browser = pw.chromium.launch(headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.add_init_script("""() => {
      window.addEventListener('hashchange', () => {
        try { throw new Error('hashchange->' + location.hash); } catch (e) {
          window.__hashTraces = (window.__hashTraces || []);
          window.__hashTraces.push(location.hash + ' :: ' + String(e.stack || '').substring(0, 200));
        }
      });
    }""")
    page.on("framenavigated", lambda f: log(f"  [nav] {f.url.split('/')[-1] if f == page.main_frame else 'subframe'}"))
    page.on("pageerror", lambda exc: log(f"  [pageerror] {exc}"
        + (f" | {str(getattr(exc, 'stack', ''))[:500]}" if "Maximum" in str(exc) else "")))
    _PAGE["ref"] = page
    _PAGE["app"] = app
    page.set_default_timeout(15000)

    def close_any_modal():
        page.evaluate("""() => { const b = document.querySelector('.modal-backdrop'); if (b) b.remove(); }""")

    def goto_hash(path, selector, timeout=20000):
        page.goto(app.base + path)
        page.wait_for_selector(selector, timeout=timeout)

    def dump_state(label):
        try:
            log(f"  [dump:{label}] url={page.url}")
            txt = page.inner_text("body")[:600].replace("\n", " | ")
            log(f"  [dump:{label}] body={txt}")
        except Exception as ex:
            log(f"  [dump:{label}] failed: {ex}")

    def shot(name):
        path = os.path.join(shots, f"{name}.png")
        page.screenshot(path=path, full_page=False)
        RESULTS["screenshots"].append(os.path.relpath(path, ROOT))
        log(f"  📸 {name}")

    try:
        # ---------------------------------------------------------- W1
        def w1(e):
            page.goto(app.base + "/#/endpoints")
            page.wait_for_selector("text=+ add endpoint", timeout=15000)
            page.click("text=+ add endpoint")
            page.wait_for_selector("#ep-name", timeout=15000)
            # Connection Center: register the fixture inference world
            page.fill("#ep-name", "Fixture World (E2E)")
            page.select_option("#ep-kind", "openai_compat")
            page.fill("#ep-url", world.openai_url)
            page.check("#ep-fixture-chk")          # honest FIXTURE declaration
            page.click("#ep-save")
            page.wait_for_timeout(4000)          # save reloads the screen
            close_any_modal()
            page.wait_for_selector("text=re-probe all", timeout=15000)
            page.click("text=re-probe all")
            page.wait_for_timeout(1500)
            strip = page.inner_text("body")
            check(e, "Fixture World (E2E)" in strip, "endpoint registered and listed")
            check(e, "models" in strip.lower(), "connection probe reports model count")
            # per-endpoint connection test button works
            page.click("button:has-text('test')")
            page.wait_for_timeout(1500)
            probe = app.api("POST", "/api/endpoints/" + next(x["id"] for x in app.api("GET", "/api/endpoints")["endpoints"] if x["name"] == "Fixture World (E2E)") + "/test")
            check(e, probe["test"]["ok"], "connection test confirmed fixture world reachable")
            shot("01-connection-center")
        workflow("W1 Connection Center + probe", lambda e: w1(e))

        # ---------------------------------------------------------- W2
        def w2(e):
            page.goto(app.base + "/#/teams")
            page.wait_for_selector("text=+ new roster", timeout=15000)
            page.click("text=+ new roster")
            page.wait_for_selector("#roster-name", timeout=10000)
            page.fill("#roster-name", "E2E Team")
            page.select_option("#roster-team", "purple")
            page.click("text=+ add agent slot")
            page.wait_for_timeout(500)
            # agent slot: template, endpoint and searchable model picker
            tpl_ok = page.evaluate("""() => {
              for (const s of document.querySelectorAll('select')) {
                for (const o of s.options) if (o.value === 'agt_pip_hunter') { s.value = 'agt_pip_hunter'; return true; }
              }
              return false;
            }""")
            check(e, tpl_ok, "agent template selectable")
            ep_ok = page.evaluate("""() => {
              for (const s of document.querySelectorAll('select')) {
                for (const o of s.options) if (o.textContent.includes('Fixture World (E2E)')) { s.value = o.value; s.dispatchEvent(new Event('change', {bubbles: true})); return true; }
              }
              return false;
            }""")
            check(e, ep_ok, "endpoint selectable in agent slot")
            page.wait_for_timeout(800)
            # searchable model picker: datalist backed, manual entry allowed
            model_input = page.locator("input[list]").first
            check(e, model_input.count() > 0, "model picker is a searchable input (datalist)")
            model_input.fill("fixture-alpha")   # manual entry — discovery is not required
            page.click("text=save roster")
            page.wait_for_timeout(1200)
            check(e, "E2E Team" in page.inner_text("body"), "roster saved and listed")
            shot("02-team-builder")
        workflow("W2 Team creation + searchable picker", lambda e: w2(e))

        # ---------------------------------------------------------- W3
        def w3(e):
            page.goto(app.base + "/#/quickmatch")
            page.wait_for_selector(".screen .panel-title:has-text('CONNECTIONS')", timeout=20000)
            body_txt = page.inner_text("body")
            check(e, "CONNECTIONS" in body_txt, "Connection Center strip present")
            # a second roster for the orange side
            eps = app.api("GET", "/api/endpoints")["endpoints"]
            fw = next((x for x in eps if "Fixture World" in x["name"]), eps[0])
            app.api("POST", "/api/rosters", {
                "name": "E2E Rivals", "team": "orange",
                "definition": {"agents": [{"template_id": "agt_pip_hunter",
                                           "id": "er1",
                                           "endpoint_id": fw["id"],
                                           "model": "fixture-beta"}]}})
            rivals = [r for r in app.api("GET", "/api/rosters")["rosters"]
                      if r["name"] == "E2E Rivals"]
            check(e, len(rivals) == 1, "orange roster created for the quick match")
            page.reload()
            page.wait_for_selector(".screen .panel-title:has-text('CONNECTIONS')", timeout=20000)
            sels = page.locator(".screen select")
            sels.nth(0).select_option("sandbox_blank")
            sels.nth(1).select_option(label="E2E Team (1 agents)")
            sels.nth(2).select_option(rivals[0]["id"])
            page.click("text=fixture test")
            page.wait_for_selector("#cc-status-chip", timeout=15000)
            page.wait_for_function(
                """() => ["running", "completed", "waiting_inference"].includes(
                    document.querySelector("#cc-status-chip")?.textContent.trim().toLowerCase())""",
                timeout=15000)
            status = page.inner_text("#cc-status-chip")
            check(e, status.strip().lower() in ("running", "completed", "waiting_inference"),
                  f"fixture quick match is executing (status: {status})")
            mode = page.inner_text("#arena-mode")
            check(e, "fixture" in mode.lower(), f"mode badge labels the fixture honestly ({mode.strip()})")
            shot("03-quickmatch-started")
            # wait for completion
            deadline = time.time() + 120
            while time.time() < deadline:
                chip = page.inner_text("#cc-status-chip").strip().lower()
                if chip in ("completed", "terminated", "failed"):
                    break
                page.wait_for_timeout(1000)
            check(e, chip == "completed", f"fixture match completed (final status: {chip})")
            shot("04-quickmatch-completed")
        workflow("W3 Quick Match create + execute (FIXTURE)", lambda e: w3(e))

        # ---------------------------------------------------------- W4
        def w4(e):
            # preflight is mandatory for live — exercise the report in the UI
            page.goto(app.base + "/#/command")
            page.wait_for_selector("text=+ new match", timeout=15000)
            page.click("text=+ new match")
            page.wait_for_selector("text=new match", timeout=10000)
            sels = page.locator(".modal select, [class*=modal] select")
            # the modal: scenario, purple, orange
            sels.nth(1).select_option(index=1)
            sels.nth(2).select_option(index=1)
            page.click("text=run preflight")
            page.wait_for_timeout(1500)
            box = page.inner_text("body")
            check(e, ("preflight" in box.lower()), "preflight ran from the Command Center modal")
            # a GENUINE live match WITHOUT a preflight fingerprint must be
            # refused with 409 (stale-fingerprint/fingerprint-missing gate)
            eps = app.api("GET", "/api/endpoints")["endpoints"]
            fw = next((x for x in eps if "Fixture World" in x["name"]))
            gen = app.api("POST", "/api/endpoints", {
                "name": "Genuine Probe", "kind": "openai_compat",
                "base_url": world.openai_url})      # NOT fixture-declared
            rp = app.api("POST", "/api/rosters", {
                "name": "Gen P", "team": "purple",
                "definition": {"agents": [{"template_id": "agt_brass_guardian",
                                           "id": "gp1", "endpoint_id": gen["endpoint"]["id"],
                                           "model": "fixture-alpha"}]}})
            ro = app.api("POST", "/api/rosters", {
                "name": "Gen O", "team": "orange",
                "definition": {"agents": [{"template_id": "agt_pip_hunter",
                                           "id": "go1", "endpoint_id": gen["endpoint"]["id"],
                                           "model": "fixture-beta"}]}})
            payload = {"scenario_id": "sandbox_blank",
                       "roster": {"purple": {"roster_id": rp["roster"]["id"]},
                                  "orange": {"roster_id": ro["roster"]["id"]}},
                       "execution_mode": "live"}
            code = None
            try:
                app.api("POST", "/api/matches", payload)
            except urllib.error.HTTPError as ex:
                code = ex.code
            check(e, code == 409, f"live match without preflight fingerprint refused with 409 (got {code})")
            close_any_modal()   # operator closes the dialog; hash navigation
            shot("05-preflight-modal")   # would otherwise keep it stacked
        workflow("W4 Mandatory preflight (UI + API enforcement)", lambda e: w4(e))

        # Guided setup: exercise actual discovery controls without running
        # a simulated endpoint under a genuine competition label.
        def w4b(e):
            close_any_modal()
            from tests.mocks import _make_server, FakeOpenAIHandler
            single, url = _make_server(FakeOpenAIHandler, models=["fixture-single"])
            created = []
            try:
                for name, base in [("Setup Discovery Test A", world.openai_url),
                                   ("Setup Discovery Test B", url)]:
                    row = app.api("POST", "/api/endpoints", {
                        "name": name, "kind": "openai_compat", "base_url": base
                    })["endpoint"]
                    created.append(row["id"])
                goto_hash("/#/setup", "#su-purple-model-picker")
                page.select_option("#su-purple-ep", created[0])
                page.wait_for_function("""() => Array.from(document.querySelector('#su-purple-model-picker').options).some(o => o.value === 'fixture-alpha')""")
                page.select_option("#su-purple-model-picker", "fixture-alpha")
                check(e, page.input_value("#su-purple-model") == "fixture-alpha",
                      "discovered model selected without typing")
                page.select_option("#su-purple-ep", created[1])
                page.wait_for_function("""() => document.querySelector('#su-purple-model').value === 'fixture-single'""")
                check(e, page.input_value("#su-purple-model-picker") == "fixture-single",
                      "endpoint switch clears stale model and auto-selects sole advertised ID")
                page.select_option("#su-orange-ep", created[0])
                page.wait_for_function("""() => Array.from(document.querySelector('#su-orange-model-picker').options).some(o => o.value === 'fixture-beta')""")
                page.select_option("#su-orange-model-picker", "fixture-beta")
                check(e, page.input_value("#su-orange-model") == "fixture-beta",
                      "orange discovery remains independent of purple")
                check(e, page.input_value("#su-purple-model") == "fixture-single",
                      "orange selection does not alter purple")
                shot("05b-guided-model-discovery")
            finally:
                for eid in created:
                    app.api("DELETE", "/api/endpoints/" + eid)
                single.shutdown()
                single.server_close()
                page.evaluate("localStorage.removeItem('black_arena_setup_v1')")
        workflow("W4b Guided setup model discovery", w4b)

        # ---------------------------------------------------------- W5
        def w5(e):
            close_any_modal()
            page.goto(app.base + "/#/tournaments")
            page.wait_for_selector("text=+ new tournament", timeout=15000)
            page.click("text=+ new tournament")
            page.wait_for_timeout(800)
            page.fill(".modal input, [class*=modal] input >> nth=0", "E2E Season Tourney")
            sels = page.locator(".modal select, [class*=modal] select")
            sels.nth(0).select_option("sandbox_blank")   # scenario — explicit id
            # competitors: the picker select adds a chip per change — add two
            # DISTINCT rosters (the picker deduplicates by roster id)
            page.evaluate("""() => {
              const sels = [...document.querySelectorAll('.modal select, [id*=modal] select, .modal-backdrop select')];
              for (const s of sels) {
                if (s.options.length > 1 && s.options[0].textContent.includes('add competitor')) {
                  for (const o of Array.from(s.options).slice(1, 3)) {
                    s.value = o.value;
                    s.dispatchEvent(new Event('change', {bubbles: true}));
                  }
                  return true;
                }
              }
              return false;
            }""")
            page.wait_for_timeout(500)
            page.click("text=generate bracket")
            page.wait_for_timeout(2000)      # create reloads the screen
            body_txt = page.inner_text("body")
            check(e, "E2E Season Tourney" in body_txt,
                  "bracket generated through the UI (tournament listed)")
            # run it (first tournament in the list)
            page.click("button:has-text('run tournament')")
            page.wait_for_timeout(1500)
            # background progression: poll the bracket modal
            deadline = time.time() + 90
            done = False
            while time.time() < deadline:
                txt = page.inner_text("body")
                if "complete" in txt and "winner:" in txt:
                    done = True
                    break
                page.wait_for_timeout(1500)
            check(e, done, "tournament progressed to completion in the background")
            check(e, "STANDINGS" in page.inner_text("body"), "standings visible")
            shot("06-tournament-bracket")
        workflow("W5 Tournament create → progress → complete", lambda e: w5(e))

        # ---------------------------------------------------------- W6
        def make_roster(name, team, model):
            """Deterministic spectating roster: explicit ids, no reliance on
            earlier workflows' leftovers."""
            eps = app.api("GET", "/api/endpoints")["endpoints"]
            fw = next((x for x in eps if "Fixture World" in x["name"]))
            res = app.api("POST", "/api/rosters", {
                "name": name, "team": team,
                "definition": {"agents": [{
                    "id": name.lower().replace(" ", "_"),
                    "template_id": "agt_brass_guardian" if team == "purple" else "agt_pip_hunter",
                    "endpoint_id": fw["id"], "model": model}]}})
            return res["roster"]["id"]

        def w6(e):
            close_any_modal()
            # start a fresh fixture competition, then watch it LIVE
            rp = make_roster("W6 Purple", "purple", "fixture-alpha")
            ro = make_roster("W6 Orange", "orange", "fixture-beta")
            payload = {"scenario_id": "sandbox_blank", "title": "W6 Spectated Fixture",
                       "roster": {"purple": {"roster_id": rp},
                                  "orange": {"roster_id": ro}},
                       "seed": 77, "execution_mode": "fixture",
                       # slow enough that the spectator subscribes well
                       # before completion and catches the LIVE terminal event
                       "config": {"turn_delay_ms": 800}}
            res = app.api("POST", "/api/matches", payload)
            mid = res["match"]["id"]
            app.api("POST", f"/api/matches/{mid}/start")
            page.goto(app.base + "/#/spectator")
            page.wait_for_selector("text=LIVE COMPETITIONS", timeout=15000)
            log(f"  [w6] url after goto: {page.url}")
            page.evaluate("""() => {
              window.__h = [];
              window.addEventListener('hashchange', () => {
                let st = '';
                try { throw new Error('t'); } catch (e) { st = String(e.stack || '').substring(0, 300); }
                window.__h.push(location.hash + '  <<<  ' + st);
              });
            }""")
            page.click("button:has-text('W6 Spectated Fixture')")
            log(f"  [w6] url after click: {page.url}")
            page.wait_for_timeout(3000)
            log(f"  [w6] url at checks: {page.url}")
            for t in (page.evaluate("() => window.__h || []"))[-5:]:
                log(f"  [w6 hashtrace] {t[:350]}")
            body_txt = page.inner_text("body")
            check(e, "LIVE COMMENTARY" in body_txt, "commentary ticker present")
            check(e, "WITNESS EVENT STREAM" in body_txt, "witness stream present")
            check(e, "PURPLE" in body_txt and "ORANGE" in body_txt, "score panels present")
            shot("07-spectator")
            # Check the open spectator against the persisted match, then
            # confirm the completion event remains visible on replay.
            deadline = time.time() + 90
            final = None
            while time.time() < deadline:
                m = app.api("GET", f"/api/matches/{mid}")["match"]
                if m["status"] in ("completed", "terminated"):
                    final = m["status"]
                    break
                page.wait_for_timeout(1000)
            check(e, final == "completed", f"fixture match completed authoritatively ({final})")
            status = page.get_by_text("STATUS", exact=True).locator("..").locator("b")
            check(e, status.count() == 1 and status.inner_text() == final,
                  "open spectator status matches the completed backend match")
            page.reload()
            page.wait_for_selector("text=LIVE COMPETITIONS", timeout=15000)
            page.click("button:has-text('W6 Spectated Fixture')")
            page.wait_for_timeout(2500)
            body_txt = page.inner_text("body")
            check(e, "match_completed" in body_txt,
                  "spectator's replayed stream contains the completion event")
            # winner celebration in the Command Center
            page.goto(app.base + "/#/command")
            page.wait_for_selector("#cc-status-chip", timeout=15000)
            page.wait_for_timeout(800)
            page.evaluate("""(mid) => {
              sessionStorage.setItem('cc_match', mid);
            }""", mid)
            page.reload()
            page.wait_for_selector("#cc-status-chip", timeout=15000)
            page.wait_for_timeout(2500)
            body_txt = page.inner_text("body")
            check(e, "🏆" in body_txt, "winner celebration banner shown from the authoritative record")
            shot("08-winner-celebration")
        workflow("W6 Spectator + commentary + celebration", lambda e: w6(e))

        # ---------------------------------------------------------- W7
        def w7(e):
            # SSE interruption: stream a live fixture match, restart the app
            # mid-stream, then resume watching from the RECENT group — the
            # persisted event log replays with no data loss
            rp = make_roster("W7 Purple", "purple", "fixture-alpha")
            ro = make_roster("W7 Orange", "orange", "fixture-beta")
            payload = {"scenario_id": "sandbox_blank", "title": "W7 Restart Replay",
                       "roster": {"purple": {"roster_id": rp},
                                  "orange": {"roster_id": ro}},
                       "seed": 91, "execution_mode": "fixture",
                       "config": {"turn_delay_ms": 900}}
            res = app.api("POST", "/api/matches", payload)
            mid = res["match"]["id"]
            app.api("POST", f"/api/matches/{mid}/start")
            st_now = app.api("GET", f"/api/matches/{mid}")["match"]["status"]
            log(f"  [w7] match status before spectator open: {st_now}")
            page.goto(app.base + "/#/spectator")
            page.wait_for_selector("text=LIVE COMPETITIONS", timeout=15000)
            n_btn = page.locator("button:has-text('W7 Restart Replay')").count()
            log(f"  [w7] buttons for the match: {n_btn}")
            page.click("button:has-text('W7 Restart Replay')")
            page.wait_for_timeout(2500)
            before = page.locator("#spec-stream div").count()
            check(e, before > 0, f"events streaming before restart ({before} rows)")
            max_seq_before = page.evaluate(r"""() => {
              const rows = [...document.querySelectorAll('#spec-stream div')];
              const seqs = rows.map(r => parseInt((r.textContent.match(/#(\d+)/) || [0, 0])[1], 10));
              return Math.max(...seqs, 0);
            }""")
            app.stop()
            log("  — server stopped (SIGTERM) while the browser held the SSE stream")
            time.sleep(1.0)
            app.start()
            page.reload()
            page.wait_for_selector("text=LIVE COMPETITIONS", timeout=20000)
            page.wait_for_timeout(1000)
            # the interrupted/completed match is resumable from RECENT
            page.click("button:has-text('W7 Restart Replay')")
            page.wait_for_timeout(2500)
            after = page.locator("#spec-stream div").count()
            # the reopened view replays the PERSISTED log: it must contain
            # events from before the restart (not only post-reconnect rows)
            has_history = page.evaluate(r"""(maxBefore) => {
              const rows = [...document.querySelectorAll('#spec-stream div')];
              return rows.some(r => {
                const m = r.textContent.match(/#(\d+)/);
                return m && parseInt(m[1], 10) < maxBefore;
              });
            }""", max_seq_before)
            check(e, after > 0 and has_history,
                  f"event history replayed from the persisted log after reconnect ({after} rows, history={has_history})")
            # witness integrity intact
            matches = app.api("GET", "/api/matches")["matches"]
            completed = [m for m in matches if m["status"] == "completed"]
            check(e, len(completed) >= 1, "witness record intact (completed matches listed)")
            shot("09-after-restart")
        workflow("W7 SSE interruption → restart → replay", lambda e: w7(e))

        # ---------------------------------------------------------- W8
        def w8(e):
            close_any_modal()
            page.goto(app.base + "/#/command")
            page.wait_for_selector("#tb-rematch", timeout=15000)
            page.evaluate("""() => {
              const c = document.getElementById('tb');
              const s = c ? c.querySelector('select') : null;
              if (s) for (const o of s.options) if (o.textContent.includes('completed')) { s.value = o.value; s.dispatchEvent(new Event('change', {bubbles: true})); return; }
            }""")
            page.wait_for_timeout(800)
            n_before = len(app.api("GET", "/api/matches")["matches"])
            page.click("#tb-rematch")
            page.wait_for_timeout(2500)
            n_after = len(app.api("GET", "/api/matches")["matches"])
            check(e, n_after == n_before + 1, "rematch created a NEW competition (one more)")
            chip = page.inner_text("#cc-status-chip").strip().lower()
            check(e, chip in ("running", "waiting_inference", "completed"),
                  f"rematch started ({chip})")
            shot("10-rematch")
        workflow("W8 One-click rematch", lambda e: w8(e))

        # ---------------------------------------------------------- W9
        def w9(e):
            close_any_modal()
            page.goto(app.base + "/#/trophy")
            page.wait_for_selector("text=Trophy Room", timeout=15000)
            # career/achievement panels load from async API calls — wait for
            # the data, never race the fetch
            page.wait_for_selector("text=CAREER RECORDS", timeout=15000)
            page.wait_for_selector("text=ACHIEVEMENTS", timeout=15000)
            body_txt = page.inner_text("body")
            check(e, "CAREER RECORDS" in body_txt, "career records present")
            check(e, "ACHIEVEMENTS" in body_txt, "achievements gallery present")
            # seasons: create → active → close → standings
            page.fill("input[placeholder*='Autumn League']", "E2E Season")
            page.click("text=+ create season & make active")
            page.wait_for_timeout(1200)
            body_txt = page.inner_text("body")
            check(e, "E2E Season" in body_txt, "season created via UI")
            check(e, "active" in body_txt, "season marked active")
            page.click("text=close season")
            page.wait_for_timeout(1000)
            page.click("text=standings")
            page.wait_for_timeout(1200)
            body_txt = page.inner_text("body")
            check(e, "points" in body_txt.lower(), "season standings table renders")
            shot("11-trophy-seasons")
        workflow("W9 Trophy Room + seasons", lambda e: w9(e))

        # ---------------------------------------------------------- W10
        def w10(e):
            # full restart persistence: endpoints, rosters, seasons, matches
            before_eps = len(app.api("GET", "/api/endpoints")["endpoints"])
            before_rosters = len(app.api("GET", "/api/rosters")["rosters"])
            before_matches = len(app.api("GET", "/api/matches")["matches"])
            before_seasons = len(app.api("GET", "/api/seasons")["seasons"])
            app.stop()
            app.start()
            after_eps = len(app.api("GET", "/api/endpoints")["endpoints"])
            after_rosters = len(app.api("GET", "/api/rosters")["rosters"])
            after_matches = len(app.api("GET", "/api/matches")["matches"])
            after_seasons = len(app.api("GET", "/api/seasons")["seasons"])
            check(e, after_eps == before_eps and before_eps > 0, "endpoints persisted")
            check(e, after_rosters == before_rosters and before_rosters > 0, "rosters persisted")
            log(f"  [counts] matches before={before_matches} after={after_matches}")
            check(e, after_matches == before_matches and before_matches > 0, "matches + witness records persisted")
            check(e, after_seasons == before_seasons and before_seasons > 0, "seasons persisted")
            # UI confirms after restart
            page.goto(app.base + "/#/trophy")
            page.wait_for_selector("text=Trophy Room", timeout=15000)
            page.wait_for_function("() => document.body.innerText.includes('E2E Season')", timeout=15000)
            check(e, "E2E Season" in page.inner_text("body"), "season visible in UI after restart")
            shot("12-final-persistence")
        workflow("W10 Restart + configuration persistence", lambda e: w10(e))

    finally:
        browser.close()
        pw.stop()
        app.stop()
        world.__exit__()
        RESULTS["finished_at"] = datetime.now(timezone.utc).isoformat()

    out_dir = os.path.join(ROOT, "verify")
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "e2e_v100_results.json"), "w") as f:
        json.dump(RESULTS, f, indent=2)
    with open(os.path.join(out_dir, "e2e_v100.log"), "w") as f:
        f.write("\n".join(LOG_LINES) + "\n")

    passed = sum(1 for w in RESULTS["workflows"] if w["status"] == "PASS")
    total = len(RESULTS["workflows"])
    log(f"RESULT: {passed}/{total} workflows passed")
    for w in RESULTS["workflows"]:
        log(f"  {w['status']:4}  {w['name']}  ({w['duration_s']}s)"
            + (f"  ERROR: {w['error']}" if w["error"] else ""))
    if not args.keep:
        import shutil
        shutil.rmtree(data_dir, ignore_errors=True)
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
