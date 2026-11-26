// Architecture Arena (v0.8): live organizational topology per faction.
// Layouts derive from the match roster's declared swarm configs; external
// participants that expose no internal topology are shown as opaque nodes.
import { api } from "../api.js";
import { el } from "../ui.js";

function layoutPositions(team, kind, n) {
  const pos = [];
  if (kind === "hierarchical" || kind === "commander") {
    pos.push({ x: 50, y: 14, label: "commander" });
    for (let i = 1; i < n; i++)
      pos.push({ x: 12 + (66 / Math.max(1, n - 1)) * (i - 1), y: 62, label: "specialist" });
  } else if (kind === "council") {
    for (let i = 0; i < n; i++) {
      const a = (2 * Math.PI * i) / Math.max(1, n) - Math.PI / 2;
      pos.push({ x: 50 + 34 * Math.cos(a), y: 50 + 30 * Math.sin(a), label: "member" });
    }
  } else if (kind === "decentralized" || kind === "mesh") {
    for (let i = 0; i < n; i++) {
      const a = (2 * Math.PI * i) / Math.max(1, n);
      pos.push({ x: 50 + 30 * Math.cos(a), y: 50 + 26 * Math.sin(a), label: "node" });
    }
  } else {
    for (let i = 0; i < n; i++)
      pos.push({ x: 14 + (72 / Math.max(1, n)) * i + 6, y: 50, label: "agent" });
  }
  return pos;
}

export async function renderArchitecture(container) {
  const { matches } = await api.get("/api/matches");
  const body = el("div", { class: "screen-body" });
  const recent = matches.slice(0, 30);
  const sel = el("select", { class: "input" },
    recent.map((m) => el("option", { value: m.id },
      `${m.id.slice(0, 10)} · ${m.title || m.scenario_id} · ${m.status}`)));
  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "SELECT COMPETITION"),
    el("div", { class: "panel-body field-row" }, sel,
      el("button", { class: "btn primary", onclick: draw }, "view topology"))));

  const stage = el("div", { id: "arch-stage" });
  body.append(stage);

  async function draw() {
    const mid = sel.value;
    const { match } = await api.get(`/api/matches/${mid}`);
    const { events } = await api.get(`/api/matches/${mid}/events`);
    const prov = await api.get(`/api/matches/${mid}/provenance`).catch(() => null);
    stage.innerHTML = "";
    const roster = match.roster || {};
    const cols = [];
    for (const [team, color] of [["purple", "#8B5CF6"], ["orange", "#F97316"]]) {
      const side = roster[team] || { agents: [] };
      const agents = side.agents || [];
      const swarm = side.swarm || {};
      const kind = agents.some((a) => a.participant_id)
        ? "external" : (swarm.topology || "individual");
      const pos = layoutPositions(team, kind === "external" ? "mesh" : kind, agents.length);
      // real observed activity per agent from the Witness log
      const activity = {};
      for (const a of agents) {
        activity[a.id] = {
          actions: events.filter((e) => e.type === "action_accepted" && e.actor === a.id).length,
          rejected: events.filter((e) => e.type === "action_rejected" && e.actor === a.id).length,
          inference: events.filter((e) => e.type === "model_response" && e.actor === a.id).length,
          suspended: events.some((e) => e.type === "agent_suspended" && e.actor === a.id),
        };
      }
      const box = el("div", { class: "panel", style: { flex: "1", minWidth: "300px" } },
        el("div", { class: "panel-title" },
          `${team.toUpperCase()} — ${kind}${agents.length ? " · " + agents.length + " agents" : ""}`,
          prov && prov.agents && agents.some((a) => prov.agents[a.id]
            && prov.agents[a.id].inference === "mock_inference_fixture")
            ? el("span", { class: "chip orange" }, "fixture") : null),
        el("div", { class: "panel-body" },
          el("div", { style: { position: "relative", height: "220px",
              background: "radial-gradient(circle at 50% 40%, #11161D, #05070A)" } },
            agents.map((a, i) => {
              const p = pos[i] || { x: 50, y: 50 };
              const act = activity[a.id] || {};
              return el("div", { title: `${a.id} · actions ${act.actions} · rejected ${act.rejected} · inference ${act.inference}`,
                style: { position: "absolute", left: p.x + "%", top: p.y + "%",
                  transform: "translate(-50%,-50%)", textAlign: "center" } },
                el("div", { class: "chip " + (act.suspended ? "" : color === "#8B5CF6" ? "purple" : "orange"),
                  style: { boxShadow: act.actions ? `0 0 14px ${color}` : "none" } },
                  a.id.slice(0, 10)),
                el("div", { class: "mono muted", style: { fontSize: "10px" } },
                  `${act.actions}✓ ${act.rejected}✗`));
            }))));
      cols.push(box);
    }
    stage.append(el("div", { style: { display: "flex", gap: "14px", flexWrap: "wrap" } }, cols));
    const box = el("div", { class: "panel-body log-code",
                            style: { maxHeight: "200px", overflow: "auto" } });
    const coordEvents = events.filter((e) => e.type === "world_event" &&
      ["task_assigned", "task_accepted", "task_completed", "council_vote",
       "assistance_requested", "strategy_revision", "coordination_rejected",
       "execution_classification"].includes((e.payload || {}).kind));
    for (const e of coordEvents.slice(-25).reverse()) {
      box.append(el("div", { class: "mono", style: { fontSize: "11px" } },
        `t${e.turn} ${(e.payload.kind || "").toUpperCase()} `,
        el("span", { class: "muted" }, JSON.stringify(e.payload.data || {}).slice(0, 110))));
    }
    if (!coordEvents.some((e) => (e.payload || {}).kind === "task_assigned")) {
      box.append(el("div", { class: "muted", style: { fontSize: "11px" } },
        "no coordination events recorded — individual-agent competition or opaque external topology"));
    }
    stage.append(el("div", { class: "panel" },
      el("div", { class: "panel-title" }, "COORDINATION EVENTS (Witness-recorded)"), box));
  }

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Architecture Arena"),
      el("div", { class: "screen-sub" }, "competing organizations: hierarchies, meshes, councils — from real Witness events only")),
    body));
}
