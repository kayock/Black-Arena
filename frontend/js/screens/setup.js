// First-competition setup assistant (v0.8): guided preflight for a genuine match.
import { api } from "../api.js";
import { el } from "../ui.js";

export async function renderSetup(container) {
  const { endpoints } = await api.get("/api/endpoints");
  const { scenarios } = await api.get("/api/scenarios");
  const { agents } = await api.get("/api/agents");
  const body = el("div", { class: "screen-body" });

  const epOpts = endpoints.map((e) => el("option", { value: e.id },
    `${e.name} · ${e.kind}${e.fixture ? " · FIXTURE" : ""}`));

  const panel = el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "FIRST LIVE MATCH — Hunter vs Guardian preset"),
    el("div", { class: "panel-body" },
      el("div", { class: "field-row" },
        el("select", { id: "su-purple-ep", class: "input" }, epOpts),
        el("select", { id: "su-orange-ep", class: "input" }, epOpts)),
      el("div", { class: "field-row", style: { marginTop: "8px" } },
        el("input", { id: "su-purple-model", placeholder: "purple model tag", class: "input" }),
        el("input", { id: "su-orange-model", placeholder: "orange model tag", class: "input" }),
        el("select", { id: "su-scenario", class: "input" },
          scenarios.map((s) => el("option", { value: s.id }, s.id))),
        el("input", { id: "su-seed", type: "number", value: 42, class: "input",
                      style: { width: "90px" }, title: "deterministic scenario seed" })),
      el("div", { class: "field-row", style: { marginTop: "8px" } },
        el("select", { id: "su-purple-role", class: "input" },
          agents.map((a) => el("option", { value: a.id }, a.id))),
        el("select", { id: "su-orange-role", class: "input" },
          agents.map((a) => el("option", { value: a.id }, a.id))),
        el("input", { id: "su-actions", type: "number", value: 120, class: "input",
                      style: { width: "110px" }, title: "action budget per agent" })),
      el("div", { style: { marginTop: "10px" } },
        el("button", { class: "btn primary", onclick: preflight }, "run preflight validation"),
        el("button", { class: "btn", id: "su-start", disabled: true,
                      onclick: startMatch }, "start competition"),
        el("div", { id: "su-preflight", class: "log-code",
                    style: { marginTop: "10px", minHeight: "40px" } },
          el("span", { class: "muted" }, "preflight will check endpoints, models, scenario and configuration")))));

  async function preflight() {
    const out = document.getElementById("su-preflight");
    out.innerHTML = "";
    const res = await api.post("/api/preflight", {
      endpoint_ids: [document.getElementById("su-purple-ep").value,
                     document.getElementById("su-orange-ep").value],
      scenario_id: document.getElementById("su-scenario").value,
    });
    for (const c of res.checks) {
      out.append(el("div", { class: "mono", style: { fontSize: "12px" } },
        el("span", { style: { color: c.ok ? "#4ADE80" : "#EF4444" } }, c.ok ? "✓" : "✗"),
        ` ${c.check} — ${c.detail}`));
    }
    out.append(el("div", { class: "mono", style: { fontSize: "12px", marginTop: "6px" } },
      res.ready ? el("span", { style: { color: "#4ADE80" } }, "READY — fixture endpoints are usable but the match will carry a fixture badge")
                : el("span", { style: { color: "#EF4444" } }, "NOT READY — resolve the failed checks")));
    document.getElementById("su-start").disabled = !res.ready;
  }

  async function startMatch() {
    const roster = {
      purple: { agents: [{ template_id: document.getElementById("su-purple-role").value,
                           id: "p1", endpoint_id: document.getElementById("su-purple-ep").value,
                           model: document.getElementById("su-purple-model").value }] },
      orange: { agents: [{ template_id: document.getElementById("su-orange-role").value,
                           id: "o1", endpoint_id: document.getElementById("su-orange-ep").value,
                           model: document.getElementById("su-orange-model").value }] },
    };
    const res = await api.post("/api/matches", {
      scenario_id: document.getElementById("su-scenario").value,
      title: "First live match (setup assistant)",
      roster, seed: parseInt(document.getElementById("su-seed").value) || 42,
      config: {},
    });
    await api.post(`/api/matches/${res.match.id}/start`, {});
    location.hash = "#/spectator";
  }

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "First-Competition Setup"),
      el("div", { class: "screen-sub" }, "endpoints → models → roles → seed → preflight → genuine competition")),
    body));
}
