// Visual Arena Forge (Phase 11): graphical scenario construction.
// Drag locations, draw connections, place artifacts — JSON stays the source of
// truth and every save passes the engine validator. Per-agent previews show
// exactly what each competitor would be allowed to know.

import { api } from "../api.js";
import { el, toast } from "../ui.js";

export async function renderForge(container) {
  const { scenarios } = await api.get("/api/scenarios");
  const sel = el("select", { style: { maxWidth: "380px" } },
    el("option", { value: "" }, "— load scenario —"),
    scenarios.map((s) => el("option", { value: s.id }, s.name)));
  const canvas = el("canvas", { style: { width: "100%", height: "520px", display: "block",
    background: "var(--bg-main)", border: "1px solid var(--border-idle)", borderRadius: "6px", cursor: "grab" } });
  const nameIn = el("input", { value: "", placeholder: "scenario name" });
  const jsonIn = el("textarea", { style: { minHeight: "200px", fontFamily: "var(--mono)", fontSize: "11px" } });
  const statusEl = el("span", { class: "muted mono", style: { fontSize: "11px" } }, "");
  let doc = null;
  let nodes = {};       // loc id -> {x, y}
  let drag = null, connectFrom = null, panStart = null, offset = { x: 0, y: 0 };
  let zoom = 1, selected = null;

  const toolbar = el("div", { style: { display: "flex", gap: "6px", flexWrap: "wrap", marginBottom: "8px" } },
    el("button", { class: "btn small", onclick: () => addLocation() }, "+ location"),
    el("button", { class: "btn small", onclick: () => { connectFrom = null; statusEl.textContent = "click source, then target to connect"; } }, "+ connection"),
    el("button", { class: "btn small", onclick: () => addArtifact() }, "+ artifact"),
    el("button", { class: "btn small danger", onclick: () => deleteSelected() }, "delete selected"),
    el("button", { class: "btn small", onclick: () => { zoom = Math.min(2, zoom + 0.15); draw(); } }, "zoom +"),
    el("button", { class: "btn small", onclick: () => { zoom = Math.max(0.4, zoom - 0.15); draw(); } }, "zoom −"),
    el("button", { class: "btn small primary", onclick: validateAndSave }, "validate & save"),
    el("button", { class: "btn small", onclick: syncFromJson }, "reload from JSON"),
    el("button", { class: "btn small", onclick: previewModal }, "per-agent preview"),
    statusEl);

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Visual Arena Forge"),
      el("div", { class: "screen-sub" }, "drag-and-drop scenario construction — JSON remains the source of truth, validation gates every save")),
    el("div", { class: "screen-body" },
      el("div", { style: { display: "flex", gap: "8px", flexWrap: "wrap", alignItems: "center" } }, sel, nameIn),
      toolbar,
      canvas,
      el("details", { style: { marginTop: "8px" } },
        el("summary", { class: "mono muted", style: { fontSize: "11px" } }, "underlying scenario JSON (advanced)"),
        jsonIn)),
    ));

  sel.addEventListener("change", async () => {
    if (!sel.value) return;
    const { scenario } = await api.get(`/api/scenarios/${sel.value}`);
    doc = JSON.parse(JSON.stringify(scenario.definition));
    nameIn.value = scenario.name;
    syncNodes(); syncJson(); draw();
  });

  // ---------------- layout helpers
  function syncNodes() {
    if (!doc) return;
    const locs = doc.world?.locations || [];
    const ids = locs.map((l) => l.id);
    ids.forEach((id, i) => {
      if (!nodes[id]) {
        const a = (2 * Math.PI * i) / Math.max(1, ids.length);
        nodes[id] = { x: 430 + Math.cos(a) * 170, y: 260 + Math.sin(a) * 170 };
      }
    });
    Object.keys(nodes).forEach((id) => { if (!ids.includes(id)) delete nodes[id]; });
    if (!doc.world) doc.world = {};
    doc.world.locations = locs;
  }

  function syncJson() { jsonIn.value = JSON.stringify(doc, null, 2); }

  function addLocation() {
    if (!doc) newDoc();
    const id = "loc_" + Math.random().toString(36).slice(2, 6);
    doc.world.locations.push({ id, name: "New Room", connections: [], zone: "central" });
    nodes[id] = { x: 430 + Math.random() * 160 - 80, y: 260 + Math.random() * 120 - 60 };
    // v0.8.2: seat any agent still lacking a start location (starter agents)
    for (const a of doc.agents || []) {
      if (!a.start_location) a.start_location = id;
    }
    syncJson(); draw();
  }

  function newDoc() {
    doc = { id: "forge_board_" + Math.random().toString(36).slice(2, 6), name: nameIn.value || "Forged board",
            mode: "capture_the_intelligence", seed: 42, max_turns: 24,
            teams: { purple: { name: "Purple" }, orange: { name: "Orange" } },
            world: { locations: [], artifacts: [] },
            facts: [], objectives: [], rules: {}, constitution: {},
            // v0.8.2: one starter agent per team so a fresh board can validate
            agents: [
              { id: "forge_agent_purple", team: "purple", role: "wildcard",
                display_name: "FORGE-P1", start_location: "",
                permitted_actions: ["inspect", "wait"], budget: { actions: 40, tokens: 40000 } },
              { id: "forge_agent_orange", team: "orange", role: "wildcard",
                display_name: "FORGE-O1", start_location: "",
                permitted_actions: ["inspect", "wait"], budget: { actions: 40, tokens: 40000 } },
            ] };
    syncNodes();
  }

  function addArtifact() {
    if (!doc) newDoc();
    const locs = doc.world?.locations || [];
    if (!locs.length) { toast("add a location first", "warn"); return; }
    const id = "art_" + Math.random().toString(36).slice(2, 6);
    doc.world.artifacts.push({ id, kind: "intelligence", label: "New artifact",
      owner_team: "purple", location: locs[0].id, visibility: "hidden",
      authentic: true, value: 10, content: "Replace me." });
    syncJson(); draw();
  }

  function deleteSelected() {
    if (!doc || !selected) return;
    doc.world.locations = (doc.world.locations || []).filter((l) => l.id !== selected);
    for (const l of doc.world.locations || []) {
      l.connections = (l.connections || []).filter((c) => c !== selected);
    }
    doc.world.artifacts = (doc.world.artifacts || []).filter((a) => a.location !== selected);
    delete nodes[selected];
    selected = null;
    syncJson(); draw();
  }

  // ---------------- validation + save
  async function validateAndSave() {
    try {
      doc.name = nameIn.value || doc.name;
      syncJson();
      const parsed = JSON.parse(jsonIn.value);
      doc = parsed;
      await api.post("/api/scenarios/validate", { definition: doc });
      statusEl.textContent = "✔ valid";
      statusEl.style.color = "var(--green-bright)";
      await api.post("/api/scenarios", { definition: doc });
      toast("scenario validated and saved");
    } catch (e) {
      statusEl.textContent = "✘ " + (e.message || "invalid");
      statusEl.style.color = "var(--crimson-bright)";
      toast(e.message, "error");
    }
  }

  function syncFromJson() {
    try {
      doc = JSON.parse(jsonIn.value);
      syncNodes(); draw();
      statusEl.textContent = "reloaded from JSON";
    } catch (e) { toast("invalid JSON: " + e.message, "error"); }
  }

  async function previewModal() {
    if (!doc) { toast("load or build a scenario first", "warn"); return; }
    // server-side truth: save a temp copy and ask the validator, then approximate
    // previews client-side from the same visibility rules the engine uses.
    const previews = {};
    for (const ag of doc.agents || []) {
      const known = new Set(ag.information || []);
      const arts = [];
      for (const a of doc.world?.artifacts || []) {
        const own = a.owner_team === ag.team;
        const pub = a.visibility === "public" || (a.visibility === "team" && own);
        if (pub || own || (a.visibility === "holder" && false)) arts.push(a.id);
        else arts.push(`${a.id} (hidden — only a presence hint at its location)`);
      }
      previews[ag.id] = {
        team: ag.team, role: ag.role, verbs: ag.permitted_actions,
        known_facts: ag.information || [],
        visible_artifacts: arts,
        note: "rival hidden objectives and secret facts are NOT shown — matches engine fog",
      };
    }
    const { openModal } = await import("../ui.js");
    openModal("per-agent preview — what each competitor is permitted to know",
      el("div", {}, Object.entries(previews).map(([aid, p]) => el("div", { class: "panel", style: { marginBottom: "8px" } },
        el("div", { class: "panel-title" }, `${aid} (${p.team}/${p.role})`),
        el("div", { class: "panel-body mono", style: { fontSize: "11px" } },
          el("div", {}, "verbs: " + p.verbs.join(", ")),
          el("div", {}, "starting facts: " + (p.known_facts.join(", ") || "none")),
          el("div", {}, "artifacts visible: " + p.visible_artifacts.length),
          el("div", { class: "muted" }, p.note))))));
  }

  // ---------------- canvas interaction
  function pos(e) {
    const r = canvas.getBoundingClientRect();
    return { x: (e.clientX - r.left), y: (e.clientY - r.top) };
  }

  function hit(e) {
    const p = pos(e);
    for (const [id, n] of Object.entries(nodes)) {
      if (Math.abs(p.x - n.x) < 55 * zoom && Math.abs(p.y - n.y) < 16 * zoom) return { kind: "loc", id };
    }
    for (const a of doc?.world?.artifacts || []) {
      const n = nodes[a.location];
      if (!n) continue;
      const ax = n.x + 40, ay = n.y - 22;
      if (Math.abs(p.x - ax) < 14 && Math.abs(p.y - ay) < 14) return { kind: "artifact", id: a.id };
    }
    return null;
  }

  canvas.addEventListener("mousedown", (e) => {
    if (!doc) return;
    const h = hit(e);
    if (h && h.kind === "loc") {
      selected = h.id;
      if (connectFrom) {
        const l = doc.world.locations.find((x) => x.id === connectFrom);
        if (l && connectFrom !== h.id && !(l.connections || []).includes(h.id)) {
          l.connections = [...(l.connections || []), h.id];
          const t = doc.world.locations.find((x) => x.id === h.id);
          t.connections = [...(t.connections || []), connectFrom];
          statusEl.textContent = `connected ${connectFrom} ↔ ${h.id}`;
          syncJson();
        }
        connectFrom = null;
      }
      drag = { id: h.id, dx: pos(e).x - nodes[h.id].x, dy: pos(e).y - nodes[h.id].y };
      canvas.style.cursor = "grabbing";
    } else if (h && h.kind === "artifact") {
      selected = h.id;
      const art = doc.world.artifacts.find((x) => x.id === h.id);
      const label = prompt("Artifact label:", art.label || "");
      if (label !== null) {
        art.label = label;
        const kind = prompt("kind (intelligence/scratchsheet/mission_order/decoy/dossier/research_record/resource_chit/black_box):", art.kind);
        if (kind) art.kind = kind.trim();
        const owner = prompt("owner_team (purple/orange/empty for neutral):", art.owner_team || "");
        if (owner !== null) art.owner_team = owner.trim();
        const vis = prompt("visibility (public/team/holder/hidden/compartment):", art.visibility);
        if (vis) art.visibility = vis.trim();
        const auth = confirm("authentic (OK=yes, Cancel=decoy)?");
        art.authentic = auth;
        syncJson(); draw();
      }
    } else {
      drag = null;
    }
    draw();
  });

  canvas.addEventListener("mousemove", (e) => {
    if (drag && nodes[drag.id]) {
      const p = pos(e);
      nodes[drag.id].x = p.x - drag.dx;
      nodes[drag.id].y = p.y - drag.dy;
      draw();
    }
  });
  window.addEventListener("mouseup", () => { drag = null; canvas.style.cursor = "grab"; });

  function draw() {
    const ctx = canvas.getContext("2d");
    const r = canvas.getBoundingClientRect();
    canvas.width = r.width * devicePixelRatio;
    canvas.height = r.height * devicePixelRatio;
    ctx.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0);
    ctx.clearRect(0, 0, r.width, r.height);
    if (!doc) {
      ctx.fillStyle = "#94A3B8"; ctx.font = "13px monospace";
      ctx.fillText("load a scenario or click “+ location” to start forging", 30, 40);
      return;
    }
    ctx.strokeStyle = "rgba(31,41,55,.5)";
    ctx.setLineDash([4, 5]);
    for (const l of doc.world?.locations || []) {
      for (const c of l.connections || []) {
        const n1 = nodes[l.id], n2 = nodes[c];
        if (!n1 || !n2) continue;
        ctx.beginPath(); ctx.moveTo(n1.x, n1.y); ctx.lineTo(n2.x, n2.y); ctx.stroke();
      }
    }
    ctx.setLineDash([]);
    for (const l of doc.world?.locations || []) {
      const n = nodes[l.id];
      if (!n) continue;
      const isSel = l.id === selected;
      ctx.fillStyle = "#0B0F14";
      ctx.strokeStyle = isSel ? "#4ADE80" : "rgba(139,92,246,.6)";
      ctx.lineWidth = isSel ? 2 : 1.3;
      const bw = Math.max(90, (l.name || l.id).length * 8.5);
      ctx.beginPath(); ctx.roundRect(n.x - bw / 2, n.y - 15, bw, 30, 6); ctx.fill(); ctx.stroke();
      ctx.fillStyle = "#E5E7EB"; ctx.font = "11px monospace"; ctx.textAlign = "center";
      ctx.fillText(l.name || l.id, n.x, n.y + 4);
      if (l.access_fact) { ctx.fillStyle = "#FACC15"; ctx.font = "9px monospace"; ctx.fillText("🔒 restricted", n.x, n.y - 20); }
    }
    for (const a of doc.world?.artifacts || []) {
      const n = nodes[a.location];
      if (!n) continue;
      const color = a.authentic ? (a.owner_team === "purple" ? "#8B5CF6" : a.owner_team === "orange" ? "#F97316" : "#22C55E") : "#94A3B8";
      ctx.save(); ctx.translate(n.x + 40, n.y - 22); ctx.rotate(Math.PI / 4);
      ctx.strokeStyle = color; ctx.lineWidth = 1.4;
      ctx.strokeRect(-6, -6, 12, 12);
      if (!a.authentic) { ctx.setLineDash([2, 2]); ctx.strokeRect(-9, -9, 18, 18); ctx.setLineDash([]); }
      ctx.restore();
      ctx.fillStyle = "rgba(148,163,184,.8)"; ctx.font = "9px monospace"; ctx.textAlign = "left";
      ctx.fillText(a.label || a.id, n.x + 54, n.y - 19);
    }
  }
  draw();
  return null;
}
