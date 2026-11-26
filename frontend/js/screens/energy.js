// Energy Observatory (v0.6.0): live wattage, cumulative energy, cost counters,
// efficiency rankings, telemetry status. Green = independent telemetry;
// purple/orange reserved for team comparisons. Never fabricates readings.

import { api } from "../api.js";
import { el } from "../ui.js";

export async function renderEnergy(container) {
  const { sources, configured, price, boundary } = await api.get("/api/energy/status");
  const { sessions } = await api.get("/api/energy/sessions");
  const { leaderboard } = await api.get("/api/energy/leaderboard");
  const body = el("div", { class: "screen-body" });

  if (!configured) {
    body.append(el("div", { class: "panel crimson-panel" },
      el("div", { class: "panel-title" }, "ENERGY TELEMETRY UNAVAILABLE"),
      el("div", { class: "panel-body muted" },
        "No measurement source is configured. Black Arena does not fabricate readings. ",
        "Configure a read-only source (local smart plug API, MQTT, Home Assistant sensor, ",
        "generic HTTP JSON, RAPL/NVML, manual meter, or a clearly labeled simulated fixture) ",
        "and the observatory will populate with genuine data.")));
  } else {
    body.append(el("div", { class: "panel green-panel" },
      el("div", { class: "panel-title" }, `TELEMETRY SOURCES — boundary: ${boundary}`),
      el("div", { class: "panel-body" }, sources.map((s) => el("div", { class: "mono", style: { fontSize: "11.5px" } },
        el("span", { class: "chip green" }, s.kind), ` ${s.id} · machine ${s.machine || "default"} `,
        s.kind === "simulated" ? el("span", { class: "chip" }, "SIMULATED — not a physical measurement") : null)))));
  }
  if (price && price.price_per_kwh !== undefined) {
    body.append(el("div", { class: "panel" },
      el("div", { class: "panel-title" }, "ELECTRICITY COST CONFIGURATION"),
      el("div", { class: "panel-body mono", style: { fontSize: "12px" } },
        `${price.price_per_kwh} ${price.currency || ""}/kWh`,
        price.time_of_use ? ` · time-of-use: ${JSON.stringify(price.time_of_use)}` : "")));
  }

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "ENERGY EFFICIENCY RANKINGS — Wh per completed objective (primary metric)"),
    leaderboard.length ? el("div", { class: "panel-body" }, leaderboard.slice(0, 12).map((e) =>
      el("div", { class: "mono", style: { fontSize: "11.5px", marginBottom: "4px" } },
        e.wh_per_objective === null || e.wh_per_objective === undefined
          ? el("span", { class: "chip" }, "undefined (no objectives completed)")
          : el("b", {}, `${e.wh_per_objective} Wh/objective`),
        ` · match ${e.match_id} · ${e.wh_total ?? "?"} Wh`,
        e.label && e.label.includes("simulated") ? el("span", { class: "chip" }, "SIM") : "",
        e.cost ? ` · cost ${e.cost.amount} ${e.cost.currency}` : "")))
    : el("div", { class: "panel-body muted" }, "no completed sessions yet")));

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "RECORDED SESSIONS"),
    sessions.length ? el("div", { class: "panel-body" }, sessions.slice(0, 12).map((s) =>
      el("div", { class: "agent-block mono", style: { fontSize: "11px" } },
        `${s.id} · match ${s.match_id || "—"} · ${s.status} · ${s.wh_total ?? "?"} Wh`,
        el("button", { class: "btn small", style: { marginLeft: "8px" }, onclick: async () => {
          const { session, samples, report } = await api.post("/api/energy/replay", { session_id: s.id });
          const rows = samples.slice(-200).map((x) => `${new Date(x.ts * 1000).toISOString().slice(11, 19)}  ${x.watts ?? "—"} W  [${x.scope}/${x.availability}] ${x.source}`);
          openModal(`replay — ${s.id} (no sensor contacted)`, el("div", {},
            el("pre", { class: "log-code", style: { maxHeight: "380px" } }, rows.join("\n") || "(no samples)"),
            el("div", { class: "muted", style: { fontSize: "11px" } },
              `total ${report.wh_total} Wh · completeness ${report.measurement?.completeness ?? "?"}`)));
        } }, "replay"))))
    : el("div", { class: "panel-body muted" }, "no sessions — start a match with telemetry configured")));

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Energy Observatory"),
      el("div", { class: "screen-sub" }, "how much useful intelligence per unit of energy — measured, labeled, never fabricated")),
    body));
  return null;

  function openModal(title, content) {
    import("../ui.js").then(({ openModal }) => openModal(title, content));
  }
}
