// First-competition setup assistant (v0.8): guided preflight for a genuine match.
// v0.8.1: append the form panel; clone option nodes per select; expose mode,
// token/action budgets, and optional energy telemetry using existing APIs.
import { api } from "../api.js";
import { el } from "../ui.js";

function optionList(items, mapFn) {
  return items.map(mapFn);
}

export async function renderSetup(container) {
  const [{ endpoints }, { scenarios }, { agents }, meta] = await Promise.all([
    api.get("/api/endpoints"),
    api.get("/api/scenarios"),
    api.get("/api/agents"),
    api.get("/api/meta"),
  ]);
  const modes = meta.modes || [];
  const body = el("div", { class: "screen-body" });

  const epLabel = (e) =>
    `${e.name} · ${e.kind}${e.fixture || /mock|fixture/i.test(e.name || "") ? " · FIXTURE" : ""}`;
  const epOptions = () => optionList(endpoints, (e) => el("option", { value: e.id }, epLabel(e)));
  const roleOptions = () => optionList(agents, (a) => el("option", { value: a.id }, `${a.id} · ${a.role_id || a.name || ""}`));

  const scenarioSelect = el("select", { id: "su-scenario", class: "input" });
  const modeSelect = el("select", { id: "su-mode", class: "input" },
    [el("option", { value: "" }, "all modes"),
     ...modes.map((m) => el("option", { value: m.id }, `${m.id} — ${m.name || m.id}`))]);

  function fillScenarios(modeId) {
    scenarioSelect.innerHTML = "";
    const list = modeId
      ? scenarios.filter((s) => (s.mode || "") === modeId)
      : scenarios.slice();
    if (!list.length) {
      scenarioSelect.append(el("option", { value: "" }, "(no scenarios for this mode)"));
      return;
    }
    for (const s of list) {
      scenarioSelect.append(el("option", { value: s.id },
        `${s.id}${s.mode ? ` · ${s.mode}` : ""}`));
    }
  }
  fillScenarios("");
  modeSelect.addEventListener("change", () => fillScenarios(modeSelect.value));

  const energyNote = el("div", { id: "su-energy-note", class: "muted",
    style: { fontSize: "11px", marginTop: "6px" } },
    "Energy telemetry is optional. Leave unchecked unless a physical measurement source is configured — otherwise matches report UNAVAILABLE honestly.");

  const panel = el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "FIRST LIVE MATCH — Hunter vs Guardian preset"),
    el("div", { class: "panel-body" },
      el("div", { class: "field-row" },
        el("label", { class: "mono", style: { fontSize: "11px", minWidth: "70px" } }, "purple ep"),
        el("select", { id: "su-purple-ep", class: "input" }, epOptions()),
        el("label", { class: "mono", style: { fontSize: "11px", minWidth: "70px" } }, "orange ep"),
        el("select", { id: "su-orange-ep", class: "input" }, epOptions())),
      el("div", { class: "field-row", style: { marginTop: "8px" } },
        el("input", { id: "su-purple-model", placeholder: "purple model tag", class: "input" }),
        el("input", { id: "su-orange-model", placeholder: "orange model tag", class: "input" })),
      el("div", { class: "field-row", style: { marginTop: "8px" } },
        el("label", { class: "mono", style: { fontSize: "11px", minWidth: "70px" } }, "mode"),
        modeSelect,
        el("label", { class: "mono", style: { fontSize: "11px", minWidth: "70px" } }, "scenario"),
        scenarioSelect,
        el("input", { id: "su-seed", type: "number", value: 42, class: "input",
                      style: { width: "90px" }, title: "deterministic scenario seed" })),
      el("div", { class: "field-row", style: { marginTop: "8px" } },
        el("label", { class: "mono", style: { fontSize: "11px", minWidth: "70px" } }, "purple role"),
        el("select", { id: "su-purple-role", class: "input" }, roleOptions()),
        el("label", { class: "mono", style: { fontSize: "11px", minWidth: "70px" } }, "orange role"),
        el("select", { id: "su-orange-role", class: "input" }, roleOptions())),
      el("div", { class: "field-row", style: { marginTop: "8px" } },
        el("input", { id: "su-actions", type: "number", value: 120, class: "input",
                      style: { width: "130px" }, title: "action budget per agent",
                      placeholder: "actions" }),
        el("span", { class: "muted mono", style: { fontSize: "11px" } }, "actions"),
        el("input", { id: "su-tokens", type: "number", value: 40000, class: "input",
                      style: { width: "140px" }, title: "token budget per agent",
                      placeholder: "tokens" }),
        el("span", { class: "muted mono", style: { fontSize: "11px" } }, "tokens")),
      el("div", { class: "field-row", style: { marginTop: "8px", alignItems: "center" } },
        el("label", { class: "mono", style: { fontSize: "12px" } },
          el("input", { type: "checkbox", id: "su-energy" }),
          " optional energy telemetry (requires configured measurement source)"),
        energyNote),
      el("div", { style: { marginTop: "10px" } },
        el("button", { class: "btn primary", onclick: preflight }, "run preflight validation"),
        el("button", { class: "btn", id: "su-start", disabled: true,
                      onclick: startMatch }, "start competition"),
        el("div", { id: "su-preflight", class: "log-code",
                    style: { marginTop: "10px", minHeight: "40px" } },
          el("span", { class: "muted" },
            "preflight will check endpoints, models, scenario and configuration")))));

  // Root cause fix: the panel was built but never attached to the screen body.
  body.append(panel);

  async function preflight() {
    const out = document.getElementById("su-preflight");
    out.innerHTML = "";
    const payload = {
      endpoint_ids: [document.getElementById("su-purple-ep").value,
                     document.getElementById("su-orange-ep").value],
      scenario_id: document.getElementById("su-scenario").value,
    };
    if (document.getElementById("su-energy").checked) payload.energy = true;
    const res = await api.post("/api/preflight", payload);
    for (const c of res.checks) {
      out.append(el("div", { class: "mono", style: { fontSize: "12px" } },
        el("span", { style: { color: c.ok ? "#4ADE80" : "#EF4444" } }, c.ok ? "✓" : "✗"),
        ` ${c.check} — ${c.detail}`));
    }
    out.append(el("div", { class: "mono", style: { fontSize: "12px", marginTop: "6px" } },
      res.ready ? el("span", { style: { color: "#4ADE80" } },
        "READY — fixture endpoints are usable but the match will carry a fixture badge")
                : el("span", { style: { color: "#EF4444" } }, "NOT READY — resolve the failed checks")));
    document.getElementById("su-start").disabled = !res.ready;
  }

  async function startMatch() {
    const actions = parseInt(document.getElementById("su-actions").value, 10) || 120;
    const tokens = parseInt(document.getElementById("su-tokens").value, 10) || 40000;
    const budget = { actions, tokens };
    const roster = {
      purple: { agents: [{ template_id: document.getElementById("su-purple-role").value,
                           id: "p1", endpoint_id: document.getElementById("su-purple-ep").value,
                           model: document.getElementById("su-purple-model").value,
                           budget }] },
      orange: { agents: [{ template_id: document.getElementById("su-orange-role").value,
                           id: "o1", endpoint_id: document.getElementById("su-orange-ep").value,
                           model: document.getElementById("su-orange-model").value,
                           budget }] },
    };
    const config = {};
    // Energy remains optional: only request it when the operator explicitly opts in.
    // With no measurement source configured the observatory still reports UNAVAILABLE.
    if (document.getElementById("su-energy").checked) {
      config.energy_sources = [];
    }
    const res = await api.post("/api/matches", {
      scenario_id: document.getElementById("su-scenario").value,
      title: "First live match (setup assistant)",
      roster, seed: parseInt(document.getElementById("su-seed").value, 10) || 42,
      config,
    });
    await api.post(`/api/matches/${res.match.id}/start`, {});
    location.hash = "#/spectator";
  }

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "First-Competition Setup"),
      el("div", { class: "screen-sub" },
        "endpoints → models → roles → seed → preflight → genuine competition")),
    body));
}
