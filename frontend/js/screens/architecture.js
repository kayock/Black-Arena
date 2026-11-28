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

  // v0.8.4: interactive camera for substantial graphical topology views —
  // the same navigation model as the Command Center arena (drag pan,
  // cursor-centered wheel zoom, fit all, reset view, camera lock).
  let cam = { x: 0, y: 0, scale: 1, locked: false };
  let archWrap = null;
  function archApply() {
    if (!archWrap) return;
    archWrap.style.transform =
      `translate(${cam.x}px, ${cam.y}px) scale(${cam.scale})`;
  }
  function archFit() {
    if (!archWrap || !stage.clientWidth) return;
    const nodes = [...archWrap.querySelectorAll("[data-nx]")];
    if (!nodes.length) { cam = { x: 0, y: 0, scale: 1, locked: cam.locked }; archApply(); return; }
    let x0 = 1e9, x1 = -1e9, y0 = 1e9, y1 = -1e9;
    const w = stage.clientWidth, h = stage.clientHeight;
    for (const n of nodes) {
      const nx = parseFloat(n.dataset.nx) / 100, ny = parseFloat(n.dataset.ny) / 100;
      x0 = Math.min(x0, nx * w); x1 = Math.max(x1, nx * w);
      y0 = Math.min(y0, ny * h); y1 = Math.max(y1, ny * h);
    }
    const pad = 60;
    const s = Math.min(3, Math.max(0.4, Math.min((w - pad * 2) / Math.max(1, x1 - x0 + 1),
      (h - pad * 2) / Math.max(1, y1 - y0 + 1))));
    cam.scale = s;
    cam.x = w / 2 - ((x0 + x1) / 2) * s;
    cam.y = h / 2 - ((y0 + y1) / 2) * s;
    archApply();
  }
  function wireArchNav(container) {
    container.style.cursor = "grab";
    container.addEventListener("mousedown", (e) => {
      if (cam.locked) return;
      const sx = e.clientX, sy = e.clientY, ox = cam.x, oy = cam.y;
      const move = (ev) => { cam.x = ox + (ev.clientX - sx); cam.y = oy + (ev.clientY - sy); archApply(); };
      const up = () => { window.removeEventListener("mousemove", move); window.removeEventListener("mouseup", up); };
      window.addEventListener("mousemove", move);
      window.addEventListener("mouseup", up);
    });
    container.addEventListener("wheel", (e) => {
      e.preventDefault();
      if (cam.locked) return;
      const r = container.getBoundingClientRect();
      const cx = e.clientX - r.left, cy = e.clientY - r.top;
      const f = e.deltaY < 0 ? 1.12 : 1 / 1.12;
      const s = Math.min(4, Math.max(0.35, cam.scale * f));
      cam.x = cx - ((cx - cam.x) / cam.scale) * s;
      cam.y = cy - ((cy - cam.y) / cam.scale) * s;
      cam.scale = s;
      archApply();
    }, { passive: false });
  }
  function archControls() {
    const lock = el("button", { class: "btn small ghost-btn", title: "camera lock" }, "🔓 lock");
    lock.addEventListener("click", () => { cam.locked = !cam.locked; lock.textContent = cam.locked ? "🔒 locked" : "🔓 lock"; });
    return el("div", { style: { display: "flex", gap: "6px", flexWrap: "wrap", marginTop: "8px" } },
      el("button", { class: "btn small", onclick: () => { cam.scale = Math.min(4, cam.scale * 1.25); archApply(); } }, "＋ zoom in"),
      el("button", { class: "btn small", onclick: () => { cam.scale = Math.max(0.35, cam.scale / 1.25); archApply(); } }, "－ zoom out"),
      el("button", { class: "btn small", onclick: () => archFit() }, "⤢ fit all"),
      el("button", { class: "btn small", onclick: () => { cam = { x: 0, y: 0, scale: 1, locked: cam.locked }; archApply(); } }, "⟲ reset view"),
      lock,
      el("span", { class: "mono muted", style: { fontSize: "10px" } }, "drag to pan · wheel to zoom"));
  }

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
          el("div", { style: { position: "relative", height: "220px", overflow: "hidden",
              background: "radial-gradient(circle at 50% 40%, #11161D, #05070A)" } },
            el("div", { style: { position: "absolute", inset: "0", transformOrigin: "0 0",
                willChange: "transform" }, class: "arch-cam-wrap" },
              agents.map((a, i) => {
                const p = pos[i] || { x: 50, y: 50 };
                const act = activity[a.id] || {};
                return el("div", { "data-nx": String(p.x), "data-ny": String(p.y),
                  title: `${a.id} · actions ${act.actions} · rejected ${act.rejected} · inference ${act.inference}`,
                  style: { position: "absolute", left: p.x + "%", top: p.y + "%",
                    transform: "translate(-50%,-50%)", textAlign: "center" } },
                  el("div", { class: "chip " + (act.suspended ? "" : color === "#8B5CF6" ? "purple" : "orange"),
                    style: { boxShadow: act.actions ? `0 0 14px ${color}` : "none" } },
                    a.id.slice(0, 10)),
                  el("div", { class: "mono muted", style: { fontSize: "10px" } },
                    `${act.actions}✓ ${act.rejected}✗`));
              }))),
          archControls()));
      cols.push(box);
    }
    stage.append(el("div", { style: { display: "flex", gap: "14px", flexWrap: "wrap" } }, cols));
    // v0.8.4: wire camera navigation onto each topology stage
    for (const holder of stage.querySelectorAll("[style*='radial-gradient']")) {
      const wrapEl = holder.querySelector(".arch-cam-wrap");
      if (wrapEl) { archWrap = wrapEl; wireArchNav(holder); }
    }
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
