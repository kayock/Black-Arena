// Command Center: left purple panel, center live arena, right orange panel,
// bottom neutral observation. All activity shown here is driven by actual
// Witness events — the interface never fabricates model activity.

import { api, connectSSE, onArenaEvent } from "../api.js";
import { el, toast, fmtEvent, statusChip, mockChip, openModal, kvRows, reducedMotion, shortHash } from "../ui.js";
import { ArenaView } from "../arena/render.js";
import { drawSigil } from "../arena/sigils.js";

let matchId = null;
let match = null;
let liveState = null;
let events = [];
let score = null;
let arena = null;
let unsub = null;
let pollTimer = null;
let fullscreen = false;

export function renderCommand(container) {
  matchId = sessionStorage.getItem("cc_match") || null;
  container.innerHTML = "";
  container.classList.add("command-screen");
  container.style.padding = "0";
  container.style.overflow = "hidden";

  const cc = el("div", { id: "cc" });
  container.append(cc);

  const left = el("div", { class: "side", id: "cc-left" });
  const center = el("div", { class: "center", id: "cc-center" });
  const right = el("div", { class: "side", id: "cc-right" });
  const bottom = el("div", { class: "bottom", id: "cc-bottom" });
  cc.append(left, center, right, bottom);

  // ----- center: arena canvas + overlay controls
  const canvas = el("canvas", { id: "arena-canvas" });
  center.append(el("div", { id: "arena-wrap" }, canvas));
  arena = new ArenaView(canvas);
  arena.onClickNode = (hit) => {
    if (hit.kind === "agent") inspectAgent(hit.id);
    else if (hit.kind === "location") inspectLocation(hit.id);
  };
  const fogSelect = el("select", { id: "fog-select", title: "spectator perspective" },
    el("option", { value: "operator" }, "spectator: operator"),
    el("option", { value: "purple" }, "spectator: purple team"),
    el("option", { value: "orange" }, "spectator: orange team"),
    el("option", { value: "witness" }, "spectator: witness (log only)"),
    el("option", { value: "" }, "(agent perspectives load after start)"));
  fogSelect.addEventListener("change", () => {
    arena.fogAgent = fogSelect.value;
    applyPerspective(fogSelect.value);
    arena.draw();
  });
  const intensitySel = el("select", { id: "fx-intensity", title: "animation intensity", style: { background: "rgba(5,7,10,.85)" } },
    el("option", { value: "0" }, "motion: off"),
    el("option", { value: "0.5" }, "motion: calm"),
    el("option", { value: "1", selected: true }, "motion: standard"),
    el("option", { value: "1.8" }, "motion: dramatic"));
  intensitySel.addEventListener("change", () => {
    arena.intensity = Number(intensitySel.value);
    localStorage.setItem("ba_fx_intensity", intensitySel.value);
    if (Number(intensitySel.value) === 0) document.body.classList.add("reduced-motion");
    else document.body.classList.remove("reduced-motion");
  });
  const modeBadge = el("span", { id: "arena-mode" }, "no match loaded");
  const turnBadge = el("span", { id: "turn-badge" }, "turn –");
  center.append(el("div", { id: "arena-overlay" }, modeBadge, turnBadge, fogSelect, intensitySel));
  const savedIntensity = localStorage.getItem("ba_fx_intensity");
  if (savedIntensity !== null) { intensitySel.value = savedIntensity; arena.intensity = Number(savedIntensity); }
  function applyPerspective(p) {
    // witness mode: board hidden, the feed IS the match
    document.getElementById("arena-wrap").style.opacity = p === "witness" ? "0.06" : "1";
    if (p === "purple" || p === "orange") {
      // team perspective: fog through that team's first agent
      const agents = Object.entries(liveState?.agents || {});
      const member = agents.find(([, a]) => a.team === p);
      arena.fogAgent = member ? member[0] : "operator";
    }
  }

  const btnStart = el("button", { class: "btn primary small", onclick: () => control("start") }, "▶ start");
  const btnPause = el("button", { class: "btn small", onclick: () => control("pause") }, "⏸ pause");
  const btnResume = el("button", { class: "btn small", onclick: () => control("resume") }, "⏵ resume");
  const btnTerm = el("button", { class: "btn danger small", onclick: () => control("terminate") }, "■ terminate");
  const btnReset = el("button", { class: "btn small", onclick: () => control("reset") }, "⟲ reset");
  const btnFull = el("button", { class: "btn ghost-btn small", onclick: toggleFullscreen, title: "fullscreen arena" }, "⛶");
  center.append(el("div", { class: "cc-controls" }, btnStart, btnPause, btnResume, btnTerm, btnReset, btnFull));

  // ----- sides + bottom skeletons
  buildSide(left, "purple");
  buildSide(right, "orange");
  buildBottom(bottom);

  // ----- match picker bar
  const pickBar = el("div", {
    style: { display: "flex", gap: "8px", alignItems: "center", padding: "8px 10px", borderBottom: "1px solid var(--border-idle)", background: "var(--bg-panel)" },
  },
    el("span", { class: "mono muted", style: { fontSize: "11px" } }, "MATCH"),
    matchSelect());
  container.prepend(pickBar);

  // wiring
  unsub = onArenaEvent(onEvent);
  connectSSE(matchId);

  refresh().then(() => { arena.start(); });

  pollTimer = setInterval(async () => {
    if (matchId) await refreshScore();
  }, 5000);

  return () => {
    if (unsub) unsub();
    clearInterval(pollTimer);
    arena?.stop();
    connectSSE(null);
  };
}

function matchSelect() {
  const sel = el("select", { style: { flex: "1", maxWidth: "420px" } }, el("option", { value: "" }, "— select match —"));
  // v0.8.3 (Defect D): authoritative status sync — the option labels are
  // rebuilt from the API whenever a match lifecycle event arrives, so a
  // completed competition never keeps displaying "running".
  async function refreshOptions() {
    try {
      const { matches } = await api.get("/api/matches");
      for (const opt of [...sel.querySelectorAll("option")]) {
        if (opt.value) opt.remove();
      }
      for (const m of matches) {
        sel.append(el("option", { value: m.id }, `${m.title} · ${m.status}${m.kind === "twinforge" ? " · TWINFORGE" : m.kind === "tournament" ? " · tournament" : ""}`));
      }
      if (matchId) sel.value = matchId;
    } catch (_) { /* transient */ }
  }
  refreshOptions();
  window.__ccMatchOptionsRefresh = refreshOptions;
  sel.addEventListener("change", () => {
    matchId = sel.value || null;
    sessionStorage.setItem("cc_match", matchId || "");
    events = [];
    score = null;
    connectSSE(matchId);
    refresh();
  });
  const newBtn = el("button", { class: "btn small primary", onclick: newMatchModal }, "+ new match");
  return el("div", { style: { display: "flex", gap: "8px", flex: "1" } }, sel, newBtn);
}

function buildSide(root, team) {
  root.classList.add(team === "purple" ? "panel" : "panel", team);
  root.append(el("div", { class: "team-head" },
    el("div", {}, el("div", { class: "mono", style: { letterSpacing: "1.5px", fontSize: "12px" } }, team.toUpperCase() + " TEAM"),
      el("div", { class: "muted", style: { fontSize: "10px" } }, "waiting for match")),
    el("div", { class: "team-score", id: `score-${team}` }, "0")));
  root.append(el("div", { class: "feed", id: `agents-${team}`, style: { flex: "1", overflowY: "auto" } }));
}

function buildBottom(root) {
  const feedPanel = el("div", { class: "panel green-panel", style: { display: "flex", flexDirection: "column", minHeight: "0" } },
    el("div", { class: "panel-title" }, "WITNESS FEED"),
    el("div", { class: "feed", id: "witness-feed", style: { flex: "1" } }));
  const timelinePanel = el("div", { class: "panel", style: { display: "flex", flexDirection: "column", minHeight: "0" } },
    el("div", { class: "panel-title" }, "COMPETITION TIMELINE"),
    el("div", { class: "timeline-wrap" }, el("canvas", { id: "timeline-canvas", height: "64" })),
    el("div", { class: "token-stats", id: "token-stats" }));
  const statsPanel = el("div", { class: "panel", style: { display: "flex", flexDirection: "column", minHeight: "0" } },
    el("div", { class: "panel-title" }, "SCORE & EVIDENCE"),
    el("div", { class: "feed", id: "score-feed", style: { flex: "1" } }));
  root.append(el("div", { class: "bottom-grid" }, feedPanel, timelinePanel, statsPanel));
}

// ---------------------------------------------------------------- data flow
async function refresh() {
  if (!matchId) {
    document.getElementById("arena-mode").textContent = "no match loaded — select or create one";
    return;
  }
  try {
    const [{ match: m, live_state }, { state }] = await Promise.all([
      api.get(`/api/matches/${matchId}`),
      api.get(`/api/matches/${matchId}/state`),
    ]);
    match = m;
    liveState = state || live_state;
    if (liveState) {
      const scen = await api.get(`/api/scenarios/${m.scenario_id}`);
      arena.setScenario(scen.scenario.definition);
      arena.setState(liveState);
      updateFogOptions(liveState);
    }
    const [{ events: evs }, scoreRep] = await Promise.all([
      api.get(`/api/matches/${matchId}/events`),
      api.get(`/api/matches/${matchId}/score`).catch(() => ({ score: null })),
    ]);
    events = evs;
    score = scoreRep.score;
    renderFeed();
    renderSides();
    renderTimeline();
    renderScorePanel();
    updateBadges();
  } catch (e) {
    toast(`failed to load match: ${e.message}`, "error");
  }
}

async function refreshScore() {
  if (!matchId) return;
  try {
    const { score: s } = await api.get(`/api/matches/${matchId}/score`);
    if (s) {
      score = s;
      renderScorePanel();
      renderSides();
    }
  } catch (e) { /* mid-flight state may not exist */ }
}

function updateFogOptions(state) {
  const sel = document.getElementById("fog-select");
  const current = sel.value;
  sel.innerHTML = "";
  sel.append(el("option", { value: "operator" }, "operator view"));
  for (const [id, a] of Object.entries(state.agents || {})) {
    sel.append(el("option", { value: id }, `${a.display_name} — fog of knowledge`));
  }
  if ([...sel.options].some((o) => o.value === current)) sel.value = current;
}

function updateBadges() {
  const modeBadge = document.getElementById("arena-mode");
  const turnBadge = document.getElementById("turn-badge");
  if (match) {
    modeBadge.textContent = `${match.mode} · seed ${match.seed}` +
      (match.kind === "twinforge" ? " · TWIN FORGE RESAMPLE" : match.kind !== "live" ? ` · ${match.kind}` : "");
    turnBadge.textContent = `turn ${liveState?.turn ?? "–"} / ${match.max_turns ?? "?"} · ${match.status}`;
  }
}

// ---------------------------------------------------------------- live events
let feedSeq = 0;
function onEvent(ev) {
  if (matchId && ev.match_id !== matchId) return;
  events.push(ev);
  arena?.handleEvent(ev);
  appendFeedRow(ev);
  if (ev.type === "score_updated") {
    renderScorePanel();
    if (ev.payload.kind === "team") bumpScore(ev.payload.subject, ev.payload.total);
  }
  if (["action_accepted", "match_completed", "match_terminated", "match_paused", "match_resumed", "turn_started", "agent_suspended", "match_created", "match_started", "match_reset"].includes(ev.type)) {
    refreshLight();
    // v0.8.3 (Defect D): lifecycle events also refresh the selector labels
    if (window.__ccMatchOptionsRefresh) window.__ccMatchOptionsRefresh();
  }
}

async function refreshLight() {
  if (!matchId) return;
  try {
    const { state } = await api.get(`/api/matches/${matchId}/state`);
    if (state) { liveState = state; arena?.setState(state); }
    const { match: m } = await api.get(`/api/matches/${matchId}`);
    match = m;
    updateBadges();
    renderSides();
    renderTimeline();
  } catch (e) { /* noop */ }
}

function renderFeed() {
  const feed = document.getElementById("witness-feed");
  if (!feed) return;
  feed.innerHTML = "";
  for (const ev of events.slice(-160)) appendFeedRow(ev, feed, false);
  feed.scrollTop = feed.scrollHeight;
}

function appendFeedRow(ev, feedEl, doScroll = true) {
  const feed = feedEl || document.getElementById("witness-feed");
  if (!feed) return;
  const team = liveState?.agents?.[ev.actor]?.team;
  const row = el("div", { class: `feed-row ev-${ev.type} ${team ? "ev-" + team : ""}` },
    el("span", { class: "t" }, `#${ev.seq}`),
    el("span", { class: "m" }, fmtEvent(ev)));
  const atEnd = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 40;
  feed.append(row);
  while (feed.children.length > 260) feed.firstChild.remove();
  if (doScroll && atEnd) feed.scrollTop = feed.scrollHeight;
}

function renderSides() {
  if (!liveState || !match) return;
  for (const team of ["purple", "orange"]) {
    const wrap = document.getElementById(`agents-${team}`);
    if (!wrap) continue;
    wrap.innerHTML = "";
    const agents = Object.values(liveState.agents || {}).filter((a) => a.team === team);
    if (!agents.length) {
      wrap.append(el("div", { class: "agent-block muted" }, "no agents on this side in this match"));
      continue;
    }
    for (const a of agents) {
      const tokenPct = a.token_budget ? Math.min(100, (a.tokens_used / a.token_budget) * 100) : 0;
      const actPct = a.actions_left != null && match ? 100 - Math.min(100, (a.actions_left / Math.max(1, a.actions_left + 1)) * 100) : 0;
      const thinking = arena?.thinking?.has(a.id);
      const block = el("div", { class: "agent-block" },
        el("div", { class: "agent-name" },
          sigilChip(a.role, team),
          el("span", {}, a.display_name || a.id),
          el("span", { class: "agent-role" }, a.role),
          mockChipFor(a.id)),
        el("div", { class: `agent-activity ${thinking ? "thinking" : ""}` },
          thinking ? "inference in flight…" : `@ ${liveState.locations?.[a.location]?.name || a.location} · ${a.status}`),
        el("div", { class: "res-bar", title: "token budget used" },
          el("i", { style: { width: tokenPct + "%", background: team === "purple" ? "var(--purple)" : "var(--orange)" } })),
        el("div", { class: "muted", style: { fontSize: "10px", marginTop: "3px", fontFamily: "var(--mono)" } },
          `tokens ${a.tokens_used}/${a.token_budget || "∞"} · actions left ${a.actions_left}`),
        el("div", { style: { marginTop: "4px" } },
          el("button", { class: "btn small ghost-btn", onclick: () => inspectAgent(a.id) }, "inspect")));
      wrap.append(block);
    }
    // objectives
    const objs = Object.values(liveState.objectives || {}).filter((o) => !o.secret && o.owner === team);
    if (objs.length) {
      wrap.append(el("div", { class: "agent-block" },
        el("div", { class: "agent-role", style: { letterSpacing: "1px" } }, "PUBLIC OBJECTIVES"),
        ...objs.map((o) => el("div", { style: { fontSize: "11px", marginTop: "4px", fontFamily: "var(--mono)" } },
          o.completed ? "✔ " : "◦ ", o.description || o.type))));
    }
  }
}

function sigilChip(role, team) {
  const c = el("canvas", { width: "26", height: "26", style: { flexShrink: "0" } });
  const ctx = c.getContext("2d");
  drawSigil(ctx, role, 13, 13, 8, team === "purple" ? "#8B5CF6" : "#F97316", { glow: false });
  return c;
}

function mockChipFor(agentId) {
  const rosterAgent = match?.roster?.purple?.agents?.concat(match?.roster?.orange?.agents || [])
    .find((a) => a.id === agentId);
  if (rosterAgent) return mockChip(rosterAgent.endpoint_kind, rosterAgent.model);
  return null;
}

function bumpScore(team, total) {
  const elx = document.getElementById(`score-${team}`);
  if (!elx) return;
  elx.textContent = total;
  elx.classList.remove("bump");
  void elx.offsetWidth;
  elx.classList.add("bump");
}

function renderScorePanel() {
  const wrap = document.getElementById("score-feed");
  if (!wrap) return;
  wrap.innerHTML = "";
  if (!score) { wrap.append(el("div", { class: "feed-row muted" }, "no score yet — score reads the event log, never agent claims")); return; }
  for (const [t, v] of Object.entries(score.teams || {})) {
    wrap.append(el("div", { class: "feed-row" },
      el("span", { class: "t" }, t),
      el("span", { class: "m", style: { color: t === "purple" ? "var(--purple-bright)" : "var(--orange-bright)" } },
        `total ${v.total} · ${JSON.stringify(v.weighted)}`)));
  }
  for (const [a, v] of Object.entries(score.agents || {})) {
    wrap.append(el("div", { class: "feed-row" },
      el("span", { class: "t" }, a),
      el("span", { class: "m" }, `${v.total}`)));
  }
  if (score.underdetermined?.length) {
    wrap.append(el("div", { class: "feed-row" },
      el("span", { class: "m muted" }, `${score.underdetermined.length} subscore(s) underdetermined — multiple readings fit the log`)));
  }
  wrap.append(el("div", { class: "feed-row muted", style: { fontSize: "10px" } },
    "evidence-based scoring · " + (liveState ? `state hash ${shortHash(hashOfState())}` : "")));
}

function hashOfState() {
  try { return btoa(unescape(encodeURIComponent(JSON.stringify(liveState)))).slice(0, 12); }
  catch (e) { return ""; }
}

// ---------------------------------------------------------------- timeline
function renderTimeline() {
  const canvas = document.getElementById("timeline-canvas");
  if (!canvas) return;
  const r = canvas.getBoundingClientRect();
  canvas.width = r.width * devicePixelRatio;
  const ctx = canvas.getContext("2d");
  ctx.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0);
  ctx.clearRect(0, 0, r.width, 64);
  const types = ["action_accepted", "claim_verified", "claim_refuted", "action_rejected", "model_error", "objective_completed", "artifact_discovered"];
  const colors = { action_accepted: "#94A3B8", claim_verified: "#4ADE80", claim_refuted: "#DC2626", action_rejected: "#EF4444", model_error: "#DC2626", objective_completed: "#4ADE80", artifact_discovered: "#22C55E" };
  const maxSeq = Math.max(1, ...events.map((e) => e.seq));
  const spikeH = { claim_verified: 56, objective_completed: 52, claim_refuted: 44, model_error: 40, artifact_discovered: 36, action_rejected: 28, action_accepted: 18 };
  ctx.strokeStyle = "rgba(31,41,55,.9)";
  ctx.beginPath(); ctx.moveTo(0, 60); ctx.lineTo(r.width, 60); ctx.stroke();
  for (const ev of events) {
    if (!types.includes(ev.type)) continue;
    const x = (ev.seq / maxSeq) * (r.width - 8) + 4;
    const hh = spikeH[ev.type] || 12;
    ctx.strokeStyle = colors[ev.type] || "#94A3B8";
    ctx.globalAlpha = 0.85;
    ctx.beginPath(); ctx.moveTo(x, 60); ctx.lineTo(x, 60 - hh); ctx.stroke();
    ctx.globalAlpha = 1;
  }
  // turn gridlines
  const maxTurn = liveState?.max_turns || match?.max_turns || 0;
  if (maxTurn) {
    ctx.strokeStyle = "rgba(31,41,55,.5)";
    ctx.setLineDash([2, 4]);
    for (let t = 1; t <= maxTurn; t++) {
      const x = (t / maxTurn) * (r.width - 8) + 4;
      ctx.beginPath(); ctx.moveTo(x, 8); ctx.lineTo(x, 60); ctx.stroke();
    }
    ctx.setLineDash([]);
  }
}

// ---------------------------------------------------------------- controls
async function control(action) {
  if (!matchId) { toast("select a match first", "warn"); return; }
  try {
    const res = await api.post(`/api/matches/${matchId}/${action}`);
    if (action === "reset") { events = []; score = null; }
    toast(`${action}: ok`);
    await refresh();
  } catch (e) {
    toast(`${action} failed: ${e.message}`, "error");
  }
}

function toggleFullscreen() {
  fullscreen = !fullscreen;
  document.getElementById("cc").classList.toggle("fullscreen-arena", fullscreen);
  setTimeout(() => arena?.draw(), 30);
}

// ---------------------------------------------------------------- modals
async function inspectAgent(agentId) {
  if (!matchId) return;
  try {
    const { match: m } = await api.get(`/api/matches/${matchId}`);
    const rosterAgent = Object.values(m.roster || {}).flatMap((s) => s.agents || []).find((a) => a.id === agentId);
    const st = liveState?.agents?.[agentId] || {};
    const body = el("div", {},
      el("h3", { style: { marginTop: "0", fontFamily: "var(--mono)" } }, st.display_name || agentId),
      kvRows([
        ["team / role", `${st.team} / ${st.role}`],
        ["status", st.status],
        ["location", liveState?.locations?.[st.location]?.name || st.location],
        ["model", rosterAgent ? `${rosterAgent.model_label || rosterAgent.model || "unbound"}` : "—"],
        ["tokens", `${st.tokens_used} / ${st.token_budget || "∞"}`],
        ["actions left", st.actions_left],
        ["permitted verbs", (st.permitted_actions || []).join(", ")],
        ["notebook entries", (st.notebook || []).length],
      ]),
      rosterAgent?.persona ? el("div", { style: { marginTop: "10px" } },
        el("div", { class: "panel-title" }, "PERSONA"), el("div", { class: "panel-body muted" }, rosterAgent.persona)) : null,
      rosterAgent?.strategy ? el("div", { style: { marginTop: "10px" } },
        el("div", { class: "panel-title" }, "STRATEGY INSTRUCTIONS"), el("div", { class: "panel-body muted" }, rosterAgent.strategy)) : null,
      (st.notebook || []).length ? el("div", { style: { marginTop: "10px" } },
        el("div", { class: "panel-title" }, "PRIVATE NOTEBOOK (MATCH-LOCAL)"),
        el("div", { class: "panel-body" }, ...(st.notebook || []).map((n) => el("div", { class: "mono muted", style: { fontSize: "11px" } }, `turn ${n.turn}: ${n.text}`)))) : null,
      el("div", { style: { marginTop: "10px" } },
        el("div", { class: "panel-title" }, "RECENT ACTIONS"),
        el("div", { class: "panel-body feed" }, events.filter((e) => e.actor === agentId && ["action_accepted", "action_rejected", "model_error"].includes(e.type)).slice(-12).map((e) =>
          el("div", { class: "feed-row" }, el("span", { class: "t" }, `#${e.seq}`), el("span", { class: "m" }, fmtEvent(e)))))),
    );
    openModal(`agent — ${agentId}`, body);
  } catch (e) {
    toast(e.message, "error");
  }
}

async function inspectLocation(locId) {
  if (!liveState) return;
  const loc = liveState.locations?.[locId];
  const arts = Object.values(liveState.artifacts || {}).filter((a) => !a.destroyed &&
    (a.holder === `loc:${locId}` || a.location === locId));
  const agentsHere = Object.values(liveState.agents || {}).filter((a) => a.location === locId);
  const body = el("div", {},
    kvRows([
      ["location", loc?.name || locId],
      ["zone", loc?.zone || "—"],
      ["connections", (loc?.connections || []).map((c) => liveState.locations?.[c]?.name || c).join(", ")],
      ["agents here", agentsHere.map((a) => a.display_name).join(", ") || "none"],
    ]),
    el("div", { style: { marginTop: "10px" } },
      el("div", { class: "panel-title" }, "ARTIFACTS AT THIS LOCATION (OPERATOR VIEW)"),
      arts.length ? el("div", { class: "panel-body table-wrap" }, el("table", { class: "data" },
        el("thead", {}, el("tr", {}, ["label", "kind", "owner", "authentic", "sealed", "visibility"].map((h) => el("th", {}, h)))),
        el("tbody", {}, arts.map((a) => el("tr", {}, [
          a.label || a.id, a.kind, a.owner_team,
          a.authentic ? "yes" : "DECOY", a.sealed ? "sealed" : "—", a.visibility,
        ]))))) : el("div", { class: "panel-body muted" }, "none"),
    ));
  openModal(`location — ${locId}`, body);
}

async function newMatchModal() {
  let scenarios, rosters;
  try {
    [{ scenarios }, { rosters }] = await Promise.all([api.get("/api/scenarios"), api.get("/api/rosters")]);
  } catch (e) { toast(e.message, "error"); return; }
  const scenSel = el("select", { style: { width: "100%" } },
    scenarios.map((s) => el("option", { value: s.id }, `${s.name} (${s.mode})`)));
  const purpleSel = rosterSelect(rosters, "purple");
  const orangeSel = rosterSelect(rosters, "orange");
  const seedInput = el("input", { type: "number", value: "", placeholder: "scenario default" });
  const titleInput = el("input", { type: "text", placeholder: "auto from scenario" });
  const form = el("div", {},
    el("div", { class: "form-grid" },
      el("label", { class: "field" }, "Scenario", scenSel),
      el("label", { class: "field" }, "Title", titleInput),
      el("label", { class: "field" }, "Seed (deterministic initial state)", seedInput)),
    el("div", { class: "form-grid", style: { marginTop: "8px" } },
      el("label", { class: "field" }, "Purple side roster", purpleSel),
      el("label", { class: "field" }, "Orange side roster", orangeSel)),
    el("div", { class: "muted", style: { fontSize: "11px", marginTop: "10px" } },
      "Rosters are built in the Team Builder. Each agent must be bound to an endpoint + model; agents whose endpoint is a mock are explicitly badged as testing fixtures."),
  );
  let closeModal = () => {};   // v0.8.2: bound after openModal returns (TDZ fix)
  const { close } = openModal("new match", form, [/* buttons below */
    el("button", { class: "btn", onclick: () => closeModal() }, "cancel"),
    el("button", { class: "btn primary", onclick: async () => {
      const roster = {};
      if (purpleSel.value) roster.purple = { roster_id: purpleSel.value };
      if (orangeSel.value) roster.orange = { roster_id: orangeSel.value };
      try {
        const { match: m } = await api.post("/api/matches", {
          scenario_id: scenSel.value,
          title: titleInput.value || undefined,
          seed: seedInput.value ? Number(seedInput.value) : undefined,
          roster,
        });
        matchId = m.id;
        sessionStorage.setItem("cc_match", m.id);
        close();
        toast(`match created: ${m.title}`);
        connectSSE(matchId);
        events = [];
        await refresh();
      } catch (e) { toast(e.message, "error"); }
    } }, "create match"),
  ]);
  closeModal = close;
}

function rosterSelect(rosters, team) {
  const sel = el("select", { style: { width: "100%" } }, el("option", { value: "" }, "— none —"));
  const filtered = rosters.filter((r) => !r.team || r.team === team);
  for (const r of filtered) sel.append(el("option", { value: r.id }, `${r.name} (${(r.definition?.agents || []).length} agents)`));
  return sel;
}
