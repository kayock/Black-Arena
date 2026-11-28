// Match comparison (v0.7): side-by-side agents/actions/beliefs/evidence/
// tokens/latency/energy between two matches.
import { api } from "../api.js";
import { el } from "../ui.js";

export async function renderCompare(container) {
  const { matches } = await api.get("/api/matches");
  const body = el("div", { class: "screen-body" });
  const opts = matches.slice(0, 40).map((m) => el("option", { value: m.id },
    `${m.id.slice(0, 14)} · ${m.title || m.scenario_id} · ${m.status}`));

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "SELECT TWO MATCHES"),
    el("div", { class: "panel-body" },
      el("div", { class: "field-row" },
        el("select", { id: "cmp-a", class: "input" }, opts),
        el("select", { id: "cmp-b", class: "input" }, opts),
        el("button", { class: "btn primary", onclick: run }, "compare")),
      el("div", { id: "cmp-out", style: { marginTop: "12px" } }))));

  async function run() {
    const a = document.getElementById("cmp-a").value;
    const b = document.getElementById("cmp-b").value;
    const out = document.getElementById("cmp-out");
    const rows = [];
    for (const mid of [a, b]) {
      const { events } = await api.get(`/api/matches/${mid}/events`);
      const e = { match: mid, actions: 0, accepted: 0, rejected: 0, beliefs: 0,
                  claims: 0, falseClaims: 0, tokens: 0, latency: [], energyNote: "" };
      for (const x of events) {
        if (x.type === "action_submitted") e.actions++;
        if (x.type === "action_accepted") e.accepted++;
        if (x.type === "action_rejected") e.rejected++;
        if (x.type === "belief_updated") e.beliefs++;
        if (x.type === "claim_verified") e.claims++;
        if (x.type === "claim_refuted") e.falseClaims++;
        if (x.type === "model_response") {
          e.tokens += (x.payload.usage || {}).total_tokens || 0;
          if (x.payload.latency_ms) e.latency.push(x.payload.latency_ms);
        }
      }
      e.lat = e.latency.length
        ? Math.round(e.latency.reduce((s, v) => s + v, 0) / e.latency.length) : null;
      try {
        const en = await api.get(`/api/energy/match?match_id=${mid}`);
        if (en.sessions.length) {
          const rep = en.sessions[0].report || {};
          e.energyNote = `${rep.wh_total ?? "unavailable"} Wh · ${
            (rep.measurement || {}).label || ""} · cost ${
            rep.cost ? rep.cost.amount + " " + rep.cost.currency : "unknown"}`;
        } else e.energyNote = "no telemetry session";
      } catch { e.energyNote = "no telemetry session"; }
      rows.push(e);
    }
    const line = (k, f) => el("div", { class: "mono", style: { fontSize: "12px" } },
      el("span", { class: "muted", style: { display: "inline-block", width: "150px" } }, k),
      el("b", { style: { color: "#8B5CF6", width: "110px", display: "inline-block" } }, String(f(rows[0]))),
      el("b", { style: { color: "#F97316" } }, String(f(rows[1]))));
    out.innerHTML = "";
    out.append(el("div", { class: "agent-block" },
      el("div", { class: "mono muted", style: { fontSize: "11px" } }, "metric · match A (purple) · match B (orange)"),
      line("actions submitted", (r) => r.actions),
      line("actions accepted", (r) => r.accepted),
      line("actions rejected", (r) => r.rejected),
      line("beliefs recorded", (r) => r.beliefs),
      line("claims verified", (r) => r.claims),
      line("claims refuted", (r) => r.falseClaims),
      line("tokens", (r) => r.tokens),
      line("mean latency", (r) => (r.lat === null ? "unavailable" : r.lat + " ms")),
      line("energy", (r) => r.energyNote)));
  }

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Match Comparison"),
      el("div", { class: "screen-sub" }, "actions · intelligence · beliefs · evidence · tokens · latency · energy")),
    body));
}
