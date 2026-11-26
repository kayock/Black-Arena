// Spectator Command Center (v0.8): fullscreen competition viewing.
// Every animation is driven by actual Witness events (SSE) — nothing invented.
import { api } from "../api.js";
import { el } from "../ui.js";

export async function renderSpectator(container) {
  const { matches } = await api.get("/api/matches");
  const live = matches.filter((m) => m.status === "running");
  const body = el("div", { class: "screen-body" });

  const picker = el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "LIVE COMPETITIONS"),
    el("div", { class: "panel-body" },
      live.length
        ? live.map((m) => el("button", { class: "btn", onclick: () => openMatch(m.id) },
            `${m.title || m.scenario_id} · ${m.id.slice(0, 10)}`))
        : el("span", { class: "muted" }, "No live matches — start one from Setup or Matches.")));

  body.append(picker, el("div", { id: "spec-stage" }));

  async function openMatch(mid) {
    const stage = document.getElementById("spec-stage");
    stage.innerHTML = "";
    const { match } = await api.get(`/api/matches/${mid}`);
    const { events } = await api.get(`/api/matches/${mid}/events?limit=200`);
    const prov = await api.get(`/api/matches/${mid}/provenance`).catch(() => null);
    let energy = null;
    try { energy = (await api.get(`/api/energy/match?match_id=${mid}`)).sessions[0]; } catch {}

    const badge = prov && prov.verification === "fixture"
      ? el("span", { class: "chip orange", title: prov.note }, "FIXTURE EXECUTION")
      : prov ? el("span", { class: "chip green", title: prov.note },
          prov.classification.replace(/_/g, " ")) : null;

    const scores = {};
    for (const e of events) {
      if (e.type === "score_updated" && e.payload.kind === "team") {
        scores[e.payload.subject] = e.payload.total;
      }
    }
    const last = events[events.length - 1] || {};
    const modelActive = events.filter((e) => e.type === "model_request").length
      - events.filter((e) => e.type === "model_response" || e.type === "model_error").length;

    stage.append(el("div", { class: "panel" },
      el("div", { class: "panel-title" },
        `SPECTATOR — ${match.title || match.scenario_id}`,
        badge),
      el("div", { class: "panel-body" },
        el("div", { class: "stat-grid", style: { display: "flex", flexWrap: "wrap", gap: "18px" } },
          el("div", {}, el("div", { class: "muted", style: { fontSize: "11px" } }, "TURN"),
            el("b", { style: { fontSize: "22px", color: "#4ADE80" } }, String(match.turn ?? last.turn ?? 0))),
          el("div", {}, el("div", { class: "muted", style: { fontSize: "11px" } }, "PURPLE"),
            el("b", { style: { fontSize: "22px", color: "#A78BFA" } }, String(scores.purple ?? 0))),
          el("div", {}, el("div", { class: "muted", style: { fontSize: "11px" } }, "ORANGE"),
            el("b", { style: { fontSize: "22px", color: "#FB923C" } }, String(scores.orange ?? 0))),
          el("div", {}, el("div", { class: "muted", style: { fontSize: "11px" } }, "INFERENCE"),
            el("b", { style: { fontSize: "22px" } }, String(Math.max(0, modelActive)) + " in flight")),
          el("div", {}, el("div", { class: "muted", style: { fontSize: "11px" } }, "ENERGY"),
            el("b", { style: { fontSize: "18px" } },
              energy && energy.report ? `${energy.report.wh_total ?? "unavailable"} Wh` : "no telemetry")),
          el("div", {}, el("div", { class: "muted", style: { fontSize: "11px" } }, "STATUS"),
            el("b", { style: { fontSize: "18px" } }, match.status))))));

    const stream = el("div", { class: "panel" },
      el("div", { class: "panel-title" }, "WITNESS EVENT STREAM (independent record)"),
      el("div", { class: "panel-body log-code", id: "spec-stream",
                  style: { maxHeight: "320px", overflow: "auto" } },
        events.slice(-30).reverse().map((e) =>
          el("div", { class: "mono", style: { fontSize: "11px", marginBottom: "2px" } },
            el("span", { class: "muted" }, `t${e.turn} `),
            el("span", { style: { color: e.type.includes("accepted") || e.type.includes("verified")
              ? "#4ADE80" : e.type.includes("error") ? "#EF4444" : "#8B5CF6" } },
              e.type),
            " ",
            el("span", { class: "muted" }, e.actor || "")))));
    stage.append(stream);

    // live updates: SSE-driven, real events only
    const es = new EventSource(`/api/stream?match_id=${mid}`);
    const box = document.getElementById("spec-stream");
    es.onmessage = (ev) => {
      try {
        const e = JSON.parse(ev.data);
        const row = document.createElement("div");
        row.className = "mono";
        row.style.cssText = "font-size:11px;margin-bottom:2px;animation:ba-pulse .6s ease-out;";
        row.innerHTML = `<span class="muted">t${e.turn} </span><span>${e.type}</span> <span class="muted">${e.actor || ""}</span>`;
        box.prepend(row);
        while (box.children.length > 40) box.removeChild(box.lastChild);
      } catch {}
    };
    window.addEventListener("hashchange", () => es.close(), { once: true });
  }

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Spectator Command Center"),
      el("div", { class: "screen-sub" }, "watch entire organizations compete — animations reflect only recorded events"),
      el("button", { class: "btn", onclick: () => document.documentElement.requestFullscreen?.() },
        "fullscreen")),
    body));
}
