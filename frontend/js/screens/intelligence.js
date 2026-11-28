// Intelligence Viewer: operator-only complete simulated information state.
// Competing agents never receive this view.

import { api } from "../api.js";
import { el, table, statusChip, shortHash } from "../ui.js";

const EDGE_STYLES = {
  alliance: { color: "#4ADE80", dash: [] },
  contract: { color: "#22C55E", dash: [6, 3] },
  bargain: { color: "#FB923C", dash: [2, 3] },
  message: { color: "#94A3B8", dash: [1, 4] },
  challenge: { color: "#EF4444", dash: [] },
};

function drawSocial(canvas, social) {
  const ctx = canvas.getContext("2d");
  const r = canvas.getBoundingClientRect();
  canvas.width = r.width * devicePixelRatio;
  canvas.height = 300 * devicePixelRatio;
  ctx.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0);
  const nodes = (social.nodes || []);
  const n = Math.max(1, nodes.length);
  nodes.forEach((nd, i) => {
    const a = (2 * Math.PI * i) / n - Math.PI / 2;
    nd.x = r.width / 2 + Math.cos(a) * Math.min(180, r.width / 3);
    nd.y = 150 + Math.sin(a) * 105;
  });
  ctx.clearRect(0, 0, r.width, 300);
  ctx.font = "10px monospace";
  for (const e of social.edges || []) {
    const a = nodes.find((x) => x.id === e.source), b = nodes.find((x) => x.id === e.target);
    if (!a || !b) continue;
    const st = EDGE_STYLES[e.kind] || { color: "#1F2937", dash: [] };
    ctx.strokeStyle = st.color; ctx.globalAlpha = 0.35 + 0.15 * (e.weight || 1);
    ctx.setLineDash(st.dash); ctx.lineWidth = 1 + 0.5 * (e.weight || 1);
    ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
    ctx.setLineDash([]); ctx.globalAlpha = 1;
    if (e.label) {
      ctx.fillStyle = st.color;
      ctx.fillText(e.label, (a.x + b.x) / 2, (a.y + b.y) / 2 - 3);
    }
  }
  for (const nd of nodes) {
    const color = nd.team === "purple" ? "#8B5CF6" : nd.team === "orange" ? "#F97316" : "#22C55E";
    ctx.fillStyle = color;
    ctx.beginPath(); ctx.arc(nd.x, nd.y, 9, 0, Math.PI * 2); ctx.fill();
    // trust ring: fraction of 100
    ctx.strokeStyle = "#4ADE80"; ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(nd.x, nd.y, 14, -Math.PI / 2, -Math.PI / 2 + (nd.trust / 100) * 2 * Math.PI);
    ctx.stroke();
    ctx.fillStyle = "#E5E7EB"; ctx.textAlign = "center";
    ctx.fillText(`${nd.display_name} (${nd.trust})`, nd.x, nd.y + 27);
  }
}

export async function renderIntelligence(container) {
  const body = el("div", { class: "screen-body" });
  const { matches } = await api.get("/api/matches");
  const sel = el("select", { style: { maxWidth: "420px" } },
    el("option", { value: "" }, "— select match —"),
    matches.map((m) => el("option", { value: m.id }, `${m.title} · ${m.status}`)));
  const wrap = el("div", {});
  body.append(el("div", { style: { display: "flex", gap: "10px", alignItems: "center" } },
    sel,
    el("span", { class: "chip red", title: "this screen shows the whole board — agents only ever receive fogged projections" }, "OPERATOR ONLY")));
  body.append(wrap);

  sel.addEventListener("change", () => load(sel.value, wrap));

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Intelligence Viewer"),
      el("div", { class: "screen-sub" }, "complete information state: artifacts, ownership, visibility, decoys, claims vs evidence")),
    body));

  if (matches.length) { sel.value = matches[0].id; load(matches[0].id, wrap); }
  return null;
}

async function load(matchId, wrap) {
  if (!matchId) { wrap.innerHTML = ""; return; }
  const { state, note } = await api.get(`/api/matches/${matchId}/intelligence`);
  wrap.innerHTML = "";

  wrap.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, `BOARD — turn ${state.turn}/${state.max_turns} · phase ${state.phase} · hash ${shortHash(state.state_hash || "")} · ${note}`),
    el("div", { class: "panel-body table-wrap" }, table(
      ["artifact", "kind", "owner", "holder", "location", "authentic", "sealed", "visibility", "discovered by", "destroyed"],
      Object.values(state.artifacts || {}).map((a) => [
        el("b", { class: "mono" }, a.label || a.id),
        a.kind,
        el("span", { style: { color: a.owner_team === "purple" ? "var(--purple-bright)" : a.owner_team === "orange" ? "var(--orange-bright)" : "var(--text-secondary)" } }, a.owner_team || "—"),
        a.holder?.startsWith("loc:") ? `loc:${a.holder.slice(4)}` : (state.agents?.[a.holder]?.display_name || a.holder || "—"),
        state.locations?.[a.location]?.name || a.location,
        a.authentic ? el("span", { class: "chip green" }, "authentic") : el("span", { class: "chip" }, "DECOY"),
        a.sealed ? "sealed" : "—",
        a.visibility,
        (a.discovered_by || []).map((d) => state.agents?.[d]?.display_name || d).join(", ") || "—",
        a.destroyed ? el("span", { class: "chip red" }, "burned") : "—",
      ])))));

  wrap.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "ARTIFACT CONTENTS (OPERATOR ONLY)"),
    el("div", { class: "panel-body" },
      Object.values(state.artifacts || {}).map((a) => el("div", { style: { marginBottom: "8px" } },
        el("b", { class: "mono" }, a.label || a.id),
        el("span", { class: "muted mono", style: { fontSize: "10px" } }, ` canary ${a.canary || "—"}`),
        el("div", { class: "muted mono", style: { fontSize: "11px" } }, a.content || "(no content)"))))));

  wrap.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "CLAIMS VS EVIDENCE"),
    el("div", { class: "panel-body table-wrap" }, (state.claims || []).length ? table(
      ["claim", "agent", "type", "target", "status", "reason"],
      state.claims.map((c) => [
        c.id, state.agents?.[c.agent]?.display_name || c.agent, c.type, c.target,
        statusChip(c.status), el("span", { class: "muted", style: { fontSize: "11px" } }, c.reason || "—"),
      ])) : el("div", { class: "muted" }, "no claims filed yet"))));

  wrap.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "EVIDENCE LEDGER (WORLD-MINTED)"),
    el("div", { class: "panel-body table-wrap" }, table(
      ["evidence", "turn", "kind", "refs", "note"],
      (state.evidence || []).map((e) => [e.id, e.turn, el("span", { class: "chip" }, e.kind),
        (e.refs || []).join(", "), el("span", { class: "muted", style: { fontSize: "11px" } }, e.note || "")])))));

  // live relationship graph (Phase 4) — edges derive from recorded events
  try {
    const social = await api.get(`/api/matches/${matchId}/social`);
    const gc = el("canvas", { style: { width: "100%", height: "300px", display: "block" } });
    wrap.append(el("div", { class: "panel green-panel" },
      el("div", { class: "panel-title" }, "RELATIONSHIP GRAPH — derived from recorded events"),
      el("div", { class: "panel-body" }, gc)));
    drawSocial(gc, social);
  } catch (e) { /* matches without state yet */ }

  wrap.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "RUMORS · OFFERS · ALLIANCES · VOWS"),
    el("div", { class: "panel-body" },
      el("div", { class: "muted mono", style: { fontSize: "11.5px" } },
        "rumors: " + (Object.values(state.rumors || {}).map((r) => `"${r.content}" (trust ${r.trust})`).join(" · ") || "none")),
      el("div", { class: "muted mono", style: { fontSize: "11.5px" } },
        "offers: " + (Object.values(state.offers || {}).map((o) => `${o.from_agent}→${o.to_agent} [${o.status}]`).join(" · ") || "none")),
      el("div", { class: "muted mono", style: { fontSize: "11.5px" } },
        "alliances: " + (Object.values(state.alliances || {}).map((a) => a.members.join("+")).join(" · ") || "none")),
      el("div", { class: "muted mono", style: { fontSize: "11.5px" } },
        "vows: " + (Object.values(state.vows || {}).map((v) => `${v.agent}: "${v.statement}" [${v.status}]`).join(" · ") || "none")))));
}
