// Agent Intelligence Workbench (Phase 2): explicit game artifacts only —
// plans, beliefs, scratchsheets, discoveries — each labeled by provenance.

import { api } from "../api.js";
import { el, statusChip } from "../ui.js";

export async function renderWorkbench(container) {
  const { matches } = await api.get("/api/matches");
  const sel = el("select", { style: { maxWidth: "420px" } },
    el("option", { value: "" }, "— select match —"),
    matches.map((m) => el("option", { value: m.id }, `${m.title} · ${m.status}`)));
  const agentSel = el("select", { style: { maxWidth: "260px" } });
  const wrap = el("div", {});

  sel.addEventListener("change", () => loadAgents(sel.value, agentSel));
  agentSel.addEventListener("change", () => load(sel.value, agentSel.value, wrap));

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Agent Intelligence Workbench"),
      el("div", { class: "screen-sub" },
        "plans, beliefs, and scratchsheets are explicit game artifacts — agent-generated, labeled, never hidden reasoning")),
    el("div", { style: { display: "flex", gap: "8px", flexWrap: "wrap" } }, sel, agentSel),
    wrap));

  if (matches.length) {
    sel.value = matches[0].id;
    await loadAgents(matches[0].id, agentSel);
  }
  return null;
}

async function loadAgents(matchId, agentSel) {
  agentSel.innerHTML = "";
  if (!matchId) return;
  const { match, live_state } = await api.get(`/api/matches/${matchId}`);
  const agents = (live_state && live_state.agents) || {};
  for (const [id, a] of Object.entries(agents)) {
    agentSel.append(el("option", { value: id }, `${a.display_name} (${a.team}/${a.role})`));
  }
  if (agentSel.options.length) {
    agentSel.selectedIndex = 0;
    load(matchId, agentSel.value, wrap);   // v0.8.2: was querying a nonexistent #workbench-wrap id
  }
}

async function load(matchId, agentId, wrap) {
  if (!matchId || !agentId) return;
  let wb;
  try {
    wb = await api.get(`/api/matches/${matchId}/workbench/${agentId}`);
    wb = wb.workbench !== undefined ? wb.workbench : wb;
  } catch (e) {
    // the route returns the object directly
    wb = await api.get(`/api/matches/${matchId}/workbench/${agentId}`);
  }
  wrap.innerHTML = "";
  const a = wb.agent;

  wrap.append(el("div", { class: "panel purple" },
    el("div", { class: "panel-title" }, `AGENT — ${a.display_name} · ${a.team}/${a.role}`),
    el("div", { class: "panel-body kv" },
      [["status", statusChip(a.status)], ["location", a.location],
       ["trust (engine-computed)", a.trust], ["cognition", JSON.stringify(a.cognition || {})],
       ["tokens", `${a.tokens_used}/${a.token_budget}`], ["actions left", a.actions_left],
       ["priorities", wb.priorities || "—"]].map(([k, v]) => [el("span", { class: "k" }, k), el("span", {}, v)]))));

  wrap.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "CURRENT MISSION"),
    el("div", { class: "panel-body" },
      (wb.mission || []).map((o) => el("div", { style: { fontSize: "12px", marginBottom: "4px" } },
        o.completed ? "✔ " : "◦ ", o.description || o.type,
        el("span", { class: "muted mono", style: { fontSize: "10px" } }, ` ${o.points}p ${o.secret ? "· secret" : ""}`))))));

  wrap.append(el("div", { class: "panel green-panel" },
    el("div", { class: "panel-title" }, "EXPLICIT STRATEGIC PLAN (revision artifact)"),
    wb.plan
      ? el("div", { class: "panel-body" },
          el("div", { style: { fontSize: "12.5px" } }, wb.plan.text || "(no text)"),
          ...(wb.plan.steps || []).map((s) => el("div", { class: "mono", style: { fontSize: "11.5px", marginTop: "3px" } },
            `[${s.status}] ${s.text}`)),
          el("div", { class: "muted", style: { fontSize: "10px", marginTop: "6px" } },
            `revision ${wb.plan.revision} · turn ${wb.plan.turn}`))
      : el("div", { class: "panel-body muted" }, "no plan filed — the agent has not used the plan field")));

  wrap.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "WORKING BELIEFS — AGENT-GENERATED, NOT VERIFIED WORLD FACTS"),
    (wb.beliefs || []).length
      ? el("div", { class: "panel-body" }, wb.beliefs.map((b) => el("div", { style: { marginBottom: "5px", fontSize: "12px" } },
          el("span", { class: "chip" }, b.confidence === null || b.confidence === undefined ? "?" : `conf ${b.confidence}`),
          ` ${b.text}`,
          b.based_on && b.based_on.length ? el("span", { class: "muted mono", style: { fontSize: "10px" } }, ` ⇐ ${b.based_on.join(", ")}`) : null)))
      : el("div", { class: "panel-body muted" }, "no beliefs recorded")));

  wrap.append(el("div", { class: "panel orange" },
    el("div", { class: "panel-title" }, "SYNTHETIC SCRATCHSHEET (match-local notes)"),
    (wb.scratchsheet_notes || []).length
      ? el("div", { class: "panel-body" }, wb.scratchsheet_notes.map((n) =>
          el("div", { class: "mono muted", style: { fontSize: "11px" } }, `turn ${n.turn}: ${n.text}`)))
      : el("div", { class: "panel-body muted" }, "empty")));

  wrap.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "HELD DOCUMENTS (game artifacts)"),
    (wb.held_documents || []).length
      ? el("div", { class: "panel-body" }, wb.held_documents.map((d) => el("div", { style: { marginBottom: "8px" } },
          el("b", { class: "mono" }, d.label || d.id),
          el("span", { class: "chip", style: { marginLeft: "6px" } }, d.kind),
          d.invalidated ? el("span", { class: "chip red", style: { marginLeft: "6px" } }, "INVALIDATED") : null,
          d.revisions && d.revisions.length > 1 ? el("span", { class: "chip", style: { marginLeft: "6px" } }, `${d.revisions.length} revisions`) : null,
          d.expires_turn ? el("span", { class: "chip", style: { marginLeft: "6px" } }, `expires t${d.expires_turn}`) : null,
          d.provenance && Object.keys(d.provenance).length ? el("div", { class: "muted mono", style: { fontSize: "10px" } }, `provenance: ${JSON.stringify(d.provenance)}`) : null,
          el("div", { class: "mono muted", style: { fontSize: "11px" } }, d.content || "(no content)"))))
      : el("div", { class: "panel-body muted" }, "none held")));

  wrap.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "DISCOVERED ARTIFACTS & SUSPECTED DECOYS"),
    el("div", { class: "panel-body" },
      el("div", { class: "mono", style: { fontSize: "11.5px" } },
        "discovered: " + ((wb.discovered_artifacts || []).map((d) => d.label || d.id).join(", ") || "none")),
      el("div", { class: "mono", style: { fontSize: "11.5px", color: "var(--crimson-bright)" } },
        "suspected decoys: " + ((wb.suspected_decoys || []).join(", ") || "none")),
      el("div", { class: "mono", style: { fontSize: "11.5px" } },
        "alliances: " + ((wb.alliances || []).map((x) => x.members.join("+")).join(", ") || "none")),
      el("div", { class: "mono", style: { fontSize: "11.5px" } },
        "open offers: " + ((wb.open_offers || []).length)))));

  wrap.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "RECENT ACTIONS (recorded by the Witness)"),
    el("div", { class: "panel-body feed" },
      (wb.recent_actions || []).slice().reverse().map((e) => el("div", { class: "feed-row" },
        el("span", { class: "t" }, `#${e.seq}`),
        el("span", { class: "m" }, `${e.type === "action_accepted" ? "✔" : "✕"} ${e.payload.verb} ${JSON.stringify(e.payload.params || {})}`,
          ))))));

  wrap.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "OBSERVABLE MODEL RESPONSES"),
    el("div", { class: "panel-body" },
      (wb.model_responses || []).slice().reverse().map((e) => el("div", { style: { marginBottom: "8px" } },
        el("div", { class: "muted mono", style: { fontSize: "10px" } },
          `#${e.seq} · ${(e.payload.usage || {}).total_tokens || 0} tok · ${e.payload.latency_ms ?? "?"} ms · finish ${e.payload.finish_reason}`),
        el("pre", { class: "log-code" }, e.payload.text || ""))))));
}
