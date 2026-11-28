// Command Center (v0.8.4): dedicated match toolbar above the arena, resizable
// faction/arena/witness panels with draggable dividers and saved layouts,
// interactive arena navigation, working fullscreen, and lifecycle indicators
// synchronized with authoritative Meridian state. All activity shown here is
// driven by actual Witness events — the interface never fabricates model
// activity, never labels a request as generating tokens unless streaming or
// other telemetry establishes that, and never presents a terminated trial as
// a completed match.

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
let fullscreenRoot = null;
let agentPhase = {};       // agent_id -> {state, since, model, latency_ms, usage}
let inferenceTimers = [];   // elapsed-inference tickers

const TERMINAL_STATES = new Set(["completed", "terminated", "failed", "cancelled"]);
const STATUS_LABELS = {
  created: "created",
  ready: "ready",
  running: "running",
  waiting_inference: "waiting for inference",
  paused: "paused",
  completed: "completed",
  terminated: "terminated",
  failed: "failed",
  cancelled: "cancelled",
};

// ---------------------------------------------------------------- layout persistence
const LAYOUT_KEY = "ba_cc_layout_v84";
const DEFAULT_LAYOUT = { left: 300, right: 300, bottom: 240, leftCollapsed: false, rightCollapsed: false };
function loadLayout() {
  try { return { ...DEFAULT_LAYOUT, ...(JSON.parse(localStorage.getItem(LAYOUT_KEY) || "{}")) }; }
  catch (e) { return { ...DEFAULT_LAYOUT }; }
}
function saveLayout(l) {
  try { localStorage.setItem(LAYOUT_KEY, JSON.stringify(l)); } catch (_) {}
}

export function renderCommand(container) {
  matchId = sessionStorage.getItem("cc_match") || null;
  agentPhase = {};
  container.innerHTML = "";
  container.classList.add("command-screen");
  container.style.padding = "0";
  container.style.overflow = "hidden";

  const layout = loadLayout();
  const shell = el("div", { id: "cc-shell" });
  container.append(shell);

  // ---------- match toolbar (dedicated row above the arena — nothing overlaps)
  const toolbar = el("div", { id: "cc-toolbar" });
  shell.append(toolbar);

  // ---------- main area: purple | arena | orange with draggable dividers
  const main = el("div", { id: "cc-main" });
  shell.append(main);
  const left = el("div", { class: "side panel purple", id: "cc-left" });
  const divL = el("div", { class: "cc-divider v", id: "cc-div-left", title: "drag to resize — double-click to reset" });
  const center = el("div", { class: "center", id: "cc-center" });
  const divR = el("div", { class: "cc-divider v", id: "cc-div-right", title: "drag to resize — double-click to reset" });
  const right = el("div", { class: "side panel orange", id: "cc-right" });
  main.append(left, divL, center, divR, right);

  // ---------- bottom: witness | timeline | score with draggable divider
  const divB = el("div", { class: "cc-divider h", id: "cc-div-bottom", title: "drag to resize — double-click to reset" });
  shell.append(divB);
  const bottom = el("div", { id: "cc-bottom" });
  shell.append(bottom);

  // ---------- center: arena canvas + minimap + view controls
  const canvas = el("canvas", { id: "arena-canvas" });
  const minimap = el("canvas", { id: "arena-minimap", width: "170", height: "110", title: "minimap — click to jump" });
  const stage = el("div", { id: "arena-stage" }, canvas, minimap);
  const celebrationHost = el("div", { id: "arena-celebration" });   // M3 winner banner
  center.append(celebrationHost);   // banner above the arena
  center.append(stage);
  arena = new ArenaView(canvas);
  arena.attachMinimap(minimap);
  arena.onClickNode = (hit) => {
    if (hit.kind === "agent") inspectAgent(hit.id);
    else if (hit.kind === "artifact") centerOnArtifact(hit.id);
    else if (hit.kind === "location") inspectLocation(hit.id);
  };
  arena.onCameraChange = () => { /* view controls reflect state if needed */ };

  // ---------- view controls (inside stage, bottom-right — never over nodes)
  const fogSelect = el("select", { id: "fog-select", class: "viewctl", title: "spectator perspective" },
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
  const intensitySel = el("select", { id: "fx-intensity", class: "viewctl", title: "animation intensity" },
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
  const savedIntensity = localStorage.getItem("ba_fx_intensity");
  if (savedIntensity !== null) { intensitySel.value = savedIntensity; arena.intensity = Number(savedIntensity); }

  const lockBtn = el("button", { class: "btn small ghost-btn viewctl", title: "camera lock — freeze pan/zoom", onclick: () => {
    arena.setCameraLocked(!arena.cameraLocked);
    lockBtn.textContent = arena.cameraLocked ? "🔒 locked" : "🔓 lock";
    lockBtn.classList.toggle("active", arena.cameraLocked);
  } }, "🔓 lock");
  const viewctl = el("div", { id: "view-controls" },
    navBtn("＋", "zoom in", () => arena.zoomBy(1.25)),
    navBtn("－", "zoom out", () => arena.zoomBy(1 / 1.25)),
    navBtn("⤢", "fit all", () => arena.fitAll()),
    navBtn("⟲", "reset view", () => arena.resetView()),
    el("select", { id: "center-agent-sel", class: "viewctl", title: "center on selected agent",
      onchange: (e) => { if (e.target.value) { arena.centerOnAgent(e.target.value); e.target.value = ""; } } },
      el("option", { value: "" }, "center: agent…")),
    el("select", { id: "center-artifact-sel", class: "viewctl", title: "center on selected artifact",
      onchange: (e) => { if (e.target.value) { arena.centerOnArtifact(e.target.value); e.target.value = ""; } } },
      el("option", { value: "" }, "center: artifact…")),
    lockBtn,
    // v0.8.4 fix: the exit-fullscreen control must live INSIDE the fullscreened
    // stage — the toolbar exit button is outside it and unreachable in
    // fullscreen (only Esc worked). Hidden in windowed mode via CSS.
    el("button", { class: "btn small ghost-btn viewctl fs-exit", title: "exit fullscreen",
      onclick: () => { if (document.fullscreenElement) document.exitFullscreen().catch(() => {}); } },
      "⤡ exit"),
    el("span", { class: "viewctl-hint mono", title: "drag = pan · wheel = zoom · double-click = fit" }, "drag · wheel"),
    fogSelect, intensitySel);
  stage.append(viewctl);

  const modeBadge = el("span", { id: "arena-mode" }, "no match loaded");
  const turnBadge = el("span", { id: "turn-badge" }, "turn –");
  stage.append(el("div", { id: "arena-overlay" }, modeBadge, turnBadge));

  function applyPerspective(p) {
    // witness mode: board hidden, the feed IS the match
    stage.style.opacity = p === "witness" ? "0.06" : "1";
    if (p === "purple" || p === "orange") {
      const agents = Object.entries(liveState?.agents || {});
      const member = agents.find(([, a]) => a.team === p);
      arena.fogAgent = member ? member[0] : "operator";
    }
  }

  // ---------- toolbar contents
  const sel = matchSelect();
  const statusChipEl = el("span", { id: "cc-status-chip", class: "chip" }, "no match");
  const turnLimitEl = el("span", { id: "cc-turnlimit", class: "mono muted" }, "");
  const btnStart = el("button", { class: "btn primary small", id: "tb-start", onclick: () => control("start") }, "▶ start");
  const btnPause = el("button", { class: "btn small", id: "tb-pause", onclick: () => control("pause") }, "⏸ pause");
  const btnResume = el("button", { class: "btn small", id: "tb-resume", onclick: () => control("resume") }, "⏵ resume");
  const btnTerm = el("button", { class: "btn danger small", id: "tb-term", onclick: () => control("terminate") }, "■ terminate");
  const btnReset = el("button", { class: "btn small", id: "tb-reset", onclick: () => control("reset") }, "⟲ reset");
  // M2 (v0.8.6): one-click REMATCH of a finished competition — same roster,
  // same configuration, deterministic new seed, validated afresh.
  const btnRematch = el("button", { class: "btn small", id: "tb-rematch",
    title: "rematch: same rosters and configuration, deterministic new seed",
    onclick: async () => {
      if (!matchId) { toast("select a finished match first", "warn"); return; }
      btnRematch.disabled = true;
      try {
        const { match: m } = await api.post(`/api/matches/${matchId}/rematch`);
        matchId = m.id;
        sessionStorage.setItem("cc_match", m.id);
        await api.post(`/api/matches/${m.id}/start`, {});
        toast(`rematch started: ${m.title}`);
        events = [];
        await refresh();
        connectSSE(matchId);
      } catch (e) { toast(e.message, "error"); }
      finally { btnRematch.disabled = false; }
    } }, "↺ rematch");
  const btnFull = el("button", { class: "btn ghost-btn small", id: "tb-full", onclick: toggleFullscreen, title: "fullscreen arena" }, "⛶ fullscreen");
  const btnL = el("button", { class: "btn ghost-btn small", id: "tb-collapse-left", title: "collapse/expand purple panel",
    onclick: () => setCollapsed("left", !layout.leftCollapsed) }, "◀");
  const btnR = el("button", { class: "btn ghost-btn small", id: "tb-collapse-right", title: "collapse/expand orange panel",
    onclick: () => setCollapsed("right", !layout.rightCollapsed) }, "▶");
  toolbar.append(
    el("span", { class: "mono muted tb-label" }, "MATCH"), sel,
    el("span", { class: "tb-sep" }), statusChipEl, turnLimitEl,
    el("span", { class: "tb-sep" }),
    btnStart, btnPause, btnResume, btnTerm, btnReset, btnRematch,
    el("span", { class: "tb-spacer" }),
    btnL, btnR, btnFull);

  // ---------- sides + bottom
  buildSide(left, "purple");
  buildSide(right, "orange");
  buildBottom(bottom);

  // ---------- resizable dividers
  wireDivider(divL, (dx) => {
    layout.left = clamp(layout.left + dx, 200, Math.min(560, window.innerWidth * 0.4));
    applyLayout();
  }, () => { layout.left = DEFAULT_LAYOUT.left; applyLayout(); });
  wireDivider(divR, (dx) => {
    layout.right = clamp(layout.right - dx, 200, Math.min(560, window.innerWidth * 0.4));
    applyLayout();
  }, () => { layout.right = DEFAULT_LAYOUT.right; applyLayout(); });
  wireDivider(divB, (dy) => {
    layout.bottom = clamp(layout.bottom - dy, 120, Math.max(480, window.innerHeight * 0.6));
    applyLayout();
  }, () => { layout.bottom = DEFAULT_LAYOUT.bottom; applyLayout(); });
  function applyLayout() {
    left.style.width = layout.leftCollapsed ? "0px" : layout.left + "px";
    right.style.width = layout.rightCollapsed ? "0px" : layout.right + "px";
    left.style.display = layout.leftCollapsed ? "none" : "";
    right.style.display = layout.rightCollapsed ? "none" : "";
    divL.style.display = layout.leftCollapsed ? "none" : "";
    divR.style.display = layout.rightCollapsed ? "none" : "";
    bottom.style.height = layout.bottom + "px";
    btnL.textContent = layout.leftCollapsed ? "▶" : "◀";
    btnR.textContent = layout.rightCollapsed ? "◀" : "▶";
    saveLayout(layout);
    arena.draw();
    renderTimeline();
  }
  function setCollapsed(side, v) {
    layout[side + "Collapsed"] = v;
    applyLayout();
  }
  window.__ccRestoreDefaultLayout = () => {
    Object.assign(layout, { ...DEFAULT_LAYOUT });
    applyLayout();
    toast("default layout restored");
  };
  applyLayout();

  // fullscreen exit handler (Esc / API change)
  document.addEventListener("fullscreenchange", onFullscreenChange);

  // wiring
  unsub = onArenaEvent(onEvent);
  connectSSE(matchId);

  refresh().then(() => { arena.start(); });
  pollTimer = setInterval(async () => {
    if (matchId) await refreshScore();
  }, 5000);
  // inference elapsed ticker (only while requests are in flight)
  inferenceTimers.push(setInterval(updateInferenceLabels, 1000));

  return () => {
    if (unsub) unsub();
    clearInterval(pollTimer);
    if (lightRefreshTimer) clearTimeout(lightRefreshTimer);
    lightRefreshTimer = null;
    window.__ccMatchOptionsRefresh = null;
    inferenceTimers.forEach(clearInterval);
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    document.removeEventListener("fullscreenchange", onFullscreenChange);
    arena?.destroy();
    connectSSE(null);
  };

  // ---------------------------------------------------------------- impl
  function wireDivider(div, onDelta, onReset) {
    div.addEventListener("mousedown", (e) => {
      e.preventDefault();
      const startX = e.clientX, startY = e.clientY;
      const move = (ev) => onDelta(ev.clientX - startX, ev.clientY - startY);
      const up = () => {
        window.removeEventListener("mousemove", move);
        window.removeEventListener("mouseup", up);
        document.body.style.cursor = "";
      };
      document.body.style.cursor = "col-resize";
      window.addEventListener("mousemove", move);
      window.addEventListener("mouseup", up);
    });
    div.addEventListener("dblclick", onReset);
  }
  function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }
  function navBtn(glyph, title, fn) {
    return el("button", { class: "btn small ghost-btn viewctl", title, onclick: fn }, glyph);
  }
}

function matchSelect() {
  const sel = el("select", { id: "cc-match-select", style: { maxWidth: "340px", minWidth: "180px" } },
    el("option", { value: "" }, "— select match —"));
  // v0.8.3 (Defect D) + v0.8.4: authoritative status sync — option labels are
  // rebuilt from the API whenever a lifecycle event arrives, so a terminated
  // competition never keeps displaying "running".
  async function refreshOptions() {
    try {
      const { matches } = await api.get("/api/matches");
      for (const opt of [...sel.querySelectorAll("option")]) {
        if (opt.value) opt.remove();
      }
      for (const m of matches) {
        const label = STATUS_LABELS[m.status] || m.status;
        sel.append(el("option", { value: m.id },
          `${m.title} · ${label}${m.kind === "twinforge" ? " · TWINFORGE" : m.kind === "tournament" ? " · tournament" : ""}`));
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
    agentPhase = {};
    connectSSE(matchId);
    refresh();
  });
  const newBtn = el("button", { class: "btn small primary", onclick: newMatchModal }, "+ new match");
  return el("div", { style: { display: "flex", gap: "8px", flex: "0 1 auto", minWidth: "0" } }, sel, newBtn);
}

function buildSide(root, team) {
  root.append(el("div", { class: "team-head" },
    el("div", {},
      el("div", { class: "mono", style: { letterSpacing: "1.5px", fontSize: "12px" } }, team.toUpperCase() + " TEAM"),
      el("div", { class: "muted", id: `team-state-${team}`, style: { fontSize: "10px" } }, "no match loaded")),
    el("div", { class: "team-score", id: `score-${team}` }, "0")));
  root.append(el("div", { class: "feed", id: `agents-${team}`, style: { flex: "1", overflowY: "auto" } }));
}

function buildBottom(root) {
  const feedPanel = el("div", { class: "panel green-panel", id: "witness-panel", style: { display: "flex", flexDirection: "column", minHeight: "0" } },
    el("div", { class: "panel-title", style: { display: "flex", justifyContent: "space-between", alignItems: "center" } },
      el("span", {}, "WITNESS FEED"),
      el("span", { style: { display: "flex", gap: "6px" } },
        el("button", { class: "btn small ghost-btn", title: "expand — full-width witness inspection", onclick: expandWitness }, "⤢ expand"),
        el("button", { class: "btn small ghost-btn", title: "open the full Witness / Forensics screen", onclick: () => { location.hash = "#/witness"; } }, "forensics"))),
    witnessControls(),
    el("div", { class: "feed", id: "witness-feed", style: { flex: "1", minHeight: "0" } }));
  const timelinePanel = el("div", { class: "panel", style: { display: "flex", flexDirection: "column", minHeight: "0" } },
    el("div", { class: "panel-title" }, "COMPETITION TIMELINE"),
    el("div", { class: "timeline-wrap" }, el("canvas", { id: "timeline-canvas", height: "64" })),
    el("div", { class: "token-stats", id: "token-stats" }));
  const statsPanel = el("div", { class: "panel", style: { display: "flex", flexDirection: "column", minHeight: "0" } },
    el("div", { class: "panel-title" }, "SCORE & EVIDENCE"),
    el("div", { class: "feed", id: "score-feed", style: { flex: "1" } }));
  root.append(el("div", { class: "bottom-grid", id: "bottom-grid" }, feedPanel, timelinePanel, statsPanel));
}

// ------------------------------------------------------------ witness controls
let witnessFilter = { text: "", team: "", type: "", result: "" };
let witnessAutoScroll = true;
let witnessPaused = false;
let witnessBuffer = [];   // rows accumulated while paused

function witnessControls() {
  const search = el("input", { type: "search", placeholder: "search events…", class: "input witness-search",
    oninput: (e) => { witnessFilter.text = e.target.value.toLowerCase(); renderFeed(); } });
  const teamF = el("select", { class: "input witness-filter", onchange: (e) => { witnessFilter.team = e.target.value; renderFeed(); } },
    el("option", { value: "" }, "all factions"),
    el("option", { value: "purple" }, "purple"),
    el("option", { value: "orange" }, "orange"),
    el("option", { value: "system" }, "system"));
  const typeF = el("select", { class: "input witness-filter", onchange: (e) => { witnessFilter.type = e.target.value; renderFeed(); } },
    el("option", { value: "" }, "all types"),
    el("option", { value: "actions" }, "actions"),
    el("option", { value: "claims" }, "claims & evidence"),
    el("option", { value: "artifacts" }, "artifacts"),
    el("option", { value: "model" }, "model requests & responses"),
    el("option", { value: "protocol" }, "protocol & parsing"),
    el("option", { value: "errors" }, "errors"),
    el("option", { value: "lifecycle" }, "match lifecycle"));
  const resultF = el("select", { class: "input witness-filter", onchange: (e) => { witnessFilter.result = e.target.value; renderFeed(); } },
    el("option", { value: "" }, "accepted + rejected"),
    el("option", { value: "accepted" }, "accepted only"),
    el("option", { value: "rejected" }, "rejected only"));
  const auto = el("label", { class: "witness-auto mono", title: "follow new events" },
    el("input", { type: "checkbox", checked: true, onchange: (e) => { witnessAutoScroll = e.target.checked; } }),
    " follow");
  const pauseBtn = el("button", { class: "btn small ghost-btn", title: "pause the VISUAL feed — the competition itself is never paused",
    onclick: () => {
      witnessPaused = !witnessPaused;
      pauseBtn.textContent = witnessPaused ? "▶ resume feed" : "⏸ pause feed";
      if (!witnessPaused && witnessBuffer.length) { witnessBuffer = []; renderFeed(); }
    } }, "⏸ pause feed");
  const copySel = el("button", { class: "btn small ghost-btn", title: "copy the events currently visible",
    onclick: () => {
      const rows = filteredEvents().slice(-80).map((e) => `#${e.seq} [${e.type}] ${fmtEvent(e)}`).join("\n");
      navigator.clipboard?.writeText(rows).then(() => toast("visible events copied"), () => {});
    } }, "copy visible");
  const copyAll = el("button", { class: "btn small ghost-btn", title: "copy the complete event report",
    onclick: async () => {
      if (!matchId) return toast("select a match first", "warn");
      try {
        const { events: all } = await api.get(`/api/matches/${matchId}/events`);
        const txt = all.map((e) => `#${e.seq} [${e.type}] (${e.actor} turn ${e.turn}) ${fmtEvent(e)}`).join("\n");
        navigator.clipboard?.writeText(txt).then(() => toast(`complete report copied (${all.length} events)`), () => {});
      } catch (e) { toast(e.message, "error"); }
    } }, "copy report");
  return el("div", { class: "witness-controls" }, search, teamF, typeF, resultF, auto, pauseBtn, copySel, copyAll);
}

function typeFamily(ev) {
  const t = ev.type;
  if (t === "action_accepted" || t === "action_submitted") return "actions";
  if (t.startsWith("claim") || t === "objective_completed") return "claims";
  if (t.startsWith("artifact") || t === "rumor_shared") return "artifacts";
  if (t.startsWith("model_") || t === "prompt_built") return "model";
  if (t === "protocol_parse") return "protocol";
  if (t === "model_error" || t === "agent_suspended") return "errors";
  if (t.startsWith("match_") || t === "turn_started") return "lifecycle";
  return "other";
}

function filteredEvents() {
  return events.filter((ev) => {
    if (witnessFilter.team) {
      const t = ev.actor === "system" ? "system" : (liveState?.agents?.[ev.actor]?.team || "system");
      if (t !== witnessFilter.team) return false;
    }
    if (witnessFilter.type && typeFamily(ev) !== witnessFilter.type) return false;
    if (witnessFilter.result === "accepted" && ev.type !== "action_accepted") return false;
    if (witnessFilter.result === "rejected" && !(ev.type === "action_rejected" || ev.type === "model_error")) return false;
    if (witnessFilter.text) {
      const hay = `#${ev.seq} ${ev.type} ${ev.actor} ${fmtEvent(ev)}`.toLowerCase();
      if (!hay.includes(witnessFilter.text)) return false;
    }
    return true;
  });
}

function expandWitness() {
  if (!matchId && !events.length) { toast("select a match first", "warn"); return; }
  const list = el("div", { class: "feed", style: { maxHeight: "60vh", overflowY: "auto", border: "1px solid var(--border-idle)", padding: "6px", background: "var(--bg-deep)" } });
  const big = filteredEvents().slice(-400);
  for (const ev of big) {
    list.append(el("div", { class: `feed-row ev-${ev.type}` },
      el("span", { class: "t" }, `#${ev.seq} · turn ${ev.turn} · ${ev.actor}`),
      el("span", { class: "m" }, fmtEvent(ev)),
      el("div", { class: "muted mono", style: { fontSize: "10px", marginLeft: "8px" } },
        JSON.stringify(ev.payload || {}).slice(0, 220))));
  }
  const stats = el("div", { class: "mono muted", style: { fontSize: "11px", marginTop: "6px" } },
    `${big.length} events shown · seed ${match?.seed ?? "—"} · chain verified by Replay/Witness screens`);
  openModal(`witness — full-width inspection (${match?.title || "no match"})`,
    el("div", {}, witnessControls(), list, stats));
}

// ---------------------------------------------------------------- data flow
async function refresh() {
  if (!matchId) {
    const modeBadge = document.getElementById("arena-mode");
    if (modeBadge) modeBadge.textContent = "no match loaded — select or create one";
    updateStatusChip();
    renderSides();
    return;
  }
  try {
    const id = matchId;
    const [{ match: m, live_state }, { state }] = await Promise.all([
      api.get(`/api/matches/${id}`),
      api.get(`/api/matches/${id}/state`),
    ]);
    if (id !== matchId) return;
    match = m;
    liveState = state || live_state;
    if (liveState) {
      const definition = m.config?.scenario_snapshot || (await api.get(`/api/scenarios/${m.scenario_id}`)).scenario.definition;
      if (id !== matchId) return;
      arena.setScenario(definition);
      arena.setState(liveState);
      updateFogOptions(liveState);
    }
    const [{ events: evs }, scoreRep] = await Promise.all([
      api.get(`/api/matches/${id}/events`),
      api.get(`/api/matches/${id}/score`).catch(() => ({ score: null })),
    ]);
    if (id !== matchId) return;
    const known = new Map(evs.map(e => [e.seq, e]));
    for (const e of events) if (e.match_id === id && !known.has(e.seq)) known.set(e.seq, e);
    events = [...known.values()].sort((a,b) => a.seq-b.seq);
    score = scoreRep.score;
    rebuildAgentPhase(events);
    renderFeed();
    renderSides();
    renderTimeline();
    renderScorePanel();
    updateBadges();
    updateCenterSelectors();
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
  if (!sel) return;
  const current = sel.value;
  sel.innerHTML = "";
  sel.append(el("option", { value: "operator" }, "operator view"));
  for (const [id, a] of Object.entries(state.agents || {})) {
    sel.append(el("option", { value: id }, `${a.display_name} — fog of knowledge`));
  }
  if ([...sel.options].some((o) => o.value === current)) sel.value = current;
}

function updateCenterSelectors() {
  const aSel = document.getElementById("center-agent-sel");
  const artSel = document.getElementById("center-artifact-sel");
  if (!aSel || !liveState) return;
  const keep = (sel, firstLabel) => {
    const cur = sel.value;
    sel.innerHTML = "";
    sel.append(el("option", { value: "" }, firstLabel));
    return cur;
  };
  const aCur = keep(aSel, "center: agent…");
  for (const [id, a] of Object.entries(liveState.agents || {})) {
    aSel.append(el("option", { value: id }, `${a.display_name || id} (${a.team})`));
  }
  if ([...aSel.options].some((o) => o.value === aCur)) aSel.value = aCur;
  const artCur = keep(artSel, "center: artifact…");
  for (const [id, art] of Object.entries(liveState.artifacts || {})) {
    if (!art.destroyed) artSel.append(el("option", { value: id }, art.label || id));
  }
  if ([...artSel.options].some((o) => o.value === artCur)) artSel.value = artCur;
}

// ------------------------------------------------------------ lifecycle
function rebuildAgentPhase(evs) {
  for (const ev of evs) notePhaseFromEvent(ev);
}

function notePhaseFromEvent(ev) {
  const a = ev.actor;
  if (!a || a === "system") return;
  const p = ev.payload || {};
  const t = ev.type;
  if (t === "model_request") agentPhase[a] = { state: "inference", since: Date.now() - 0, model: p.model, latency_ms: null };
  else if (t === "model_response") agentPhase[a] = { state: "responded", since: Date.now(), model: p.model, latency_ms: p.latency_ms, usage: p.usage };
  else if (t === "model_error") agentPhase[a] = { state: "error", since: Date.now(), model: p.model };
  else if (t === "action_accepted") agentPhase[a] = { state: "accepted", since: Date.now(), latency_ms: agentPhase[a]?.latency_ms };
  else if (t === "action_rejected") agentPhase[a] = { state: "rejected", since: Date.now(), latency_ms: agentPhase[a]?.latency_ms };
  else if (t === "agent_suspended") agentPhase[a] = { state: "unavailable", since: Date.now() };
  else if (t === "turn_started" && agentPhase[a] && ["accepted", "rejected", "responded", "error"].includes(agentPhase[a].state)) {
    agentPhase[a] = { state: "idle", since: Date.now() };
  }
}

function agentStateLabel(a) {
  const ph = agentPhase[a.id];
  const isTerminal = TERMINAL_STATES.has(match?.status || "");
  if (a.status === "suspended") return "unavailable";
  if (a.status === "terminated") return "finished";
  if (isTerminal) return a.status === "active" ? "finished" : a.status;
  if (!ph || ph.state === "idle") return "idle";
  if (ph.state === "inference") return "inference request in progress";
  if (ph.state === "responded") return "response received";
  if (ph.state === "accepted") return "action accepted";
  if (ph.state === "rejected") return "action rejected";
  if (ph.state === "error") return "inference error";
  return ph.state;
}

function updateInferenceLabels() {
  // elapsed inference request time — shown while a request is in flight;
  // never claims token generation (no streaming telemetry assumption)
  for (const [aid, ph] of Object.entries(agentPhase)) {
    if (ph.state !== "inference") continue;
    const node = document.querySelector(`[data-agent-phase="${aid}"]`);
    if (!node) continue;
    const elapsed = Math.max(0, Math.round((Date.now() - ph.since) / 1000));
    node.textContent = `inference request in progress — ${Math.floor(elapsed / 60)}m ${elapsed % 60}s elapsed`;
  }
}

// M3 (v0.9.0): winner celebration — a dignified banner when the match
// completes, driven ONLY by the authoritative record (match.winner from the
// reducer). One banner per match; a reset/reload clears it.
let celebratedFor = null;
function maybeCelebrate() {
  const host = document.getElementById("arena-celebration");
  if (!host || !match) return;
  if (match.status === "completed" && celebratedFor !== match.id) {
    celebratedFor = match.id;
    const names = { purple: "PURPLE", orange: "ORANGE" };
    const w = match.winner ? (names[match.winner] || match.winner) : null;
    host.innerHTML = "";
    host.append(el("div", {
      style: { margin: "8px 0", padding: "12px 16px", borderRadius: "8px",
               border: "1px solid var(--green-bright, #4ADE80)",
               background: "rgba(74, 222, 128, 0.08)",
               fontSize: "18px", fontWeight: "700",
               display: "flex", gap: "12px", alignItems: "center",
               animation: "ba-pulse 1.2s ease-out" } },
      "🏆 ",
      w ? `${w} wins — verified by the Witness record` : "Competition complete — a draw is recorded",
      el("span", { style: { flex: "1" } }),
      el("button", { class: "btn small", onclick: () => {
        const b = document.getElementById("tb-rematch");
        if (b) b.click();
      } }, "↺ rematch"),
      el("a", { class: "btn small", href: `#/replay?match=${match.id}` }, "watch replay")));
  } else if (match.status !== "completed" && celebratedFor !== match.id) {
    host.innerHTML = "";      // new/reset match — banner goes away
  }
}

function updateStatusChip() {
  const chip = document.getElementById("cc-status-chip");
  if (!chip) return;
  const s = match?.status;
  chip.textContent = s ? (STATUS_LABELS[s] || s) : "no match";
  chip.className = "chip " + (s === "running" ? "green" : s === "completed" ? "green"
    : TERMINAL_STATES.has(s || "") ? "red" : s === "paused" ? "" : "");
  maybeCelebrate();
  // start/resume vs pause/terminate enablement follows authoritative state
  const set = (id, on) => { const b = document.getElementById(id); if (b) b.disabled = !on; };
  const running = s === "running";
  set("tb-start", s && !running && !TERMINAL_STATES.has(s));
  set("tb-pause", running);
  set("tb-resume", s === "paused");
  set("tb-term", s === "running" || s === "paused" || s === "waiting_inference");
  set("tb-reset", !!s && s !== "running");
}

function updateBadges() {
  const modeBadge = document.getElementById("arena-mode");
  const turnBadge = document.getElementById("turn-badge");
  const turnLimitEl = document.getElementById("cc-turnlimit");
  if (match) {
    // honest labeling: the execution classification rides the match config —
    // anything that is not a live AI competition is labeled in the arena
    const execMode = ((match.config || {}).execution_mode || "").toUpperCase();
    modeBadge.textContent = `${match.mode} · seed ${match.seed}` +
      (execMode && execMode !== "LIVE" ? ` · ${execMode}` : "") +
      (match.kind === "twinforge" ? " · TWIN FORGE RESAMPLE" : match.kind !== "live" ? ` · ${match.kind}` : "");
    // v0.8.4: the ACTUAL turn limit — explicit "Unlimited" when none applies
    const mt = liveState?.max_turns ?? match.max_turns ?? null;
    const limit = (mt && Number(mt) > 0) ? mt : "Unlimited";
    turnBadge.textContent = `turn ${liveState?.turn ?? "–"} / ${limit} · ${STATUS_LABELS[match.status] || match.status}`;
    if (turnLimitEl) turnLimitEl.textContent = `turn limit ${limit}`;
  }
  updateStatusChip();
  for (const team of ["purple", "orange"]) {
    const elx = document.getElementById(`team-state-${team}`);
    if (!elx) continue;
    const agents = Object.values(liveState?.agents || {}).filter((a) => a.team === team);
    if (!match) { elx.textContent = "no match loaded"; continue; }
    const st = STATUS_LABELS[match.status] || match.status;
    // never claim "waiting for match" while agents are actively competing
    elx.textContent = agents.length
      ? `${agents.length} agent${agents.length > 1 ? "s" : ""} · ${st}`
      : `no agents · ${st}`;
  }
}

// ---------------------------------------------------------------- live events
let feedSeq = 0;
let lightRefreshTimer = null;
function onEvent(ev) {
  if (!matchId || ev.match_id !== matchId) return;
  if (ev.seq != null && events.some(e => e.seq === ev.seq)) return;
  events.push(ev);
  arena?.handleEvent(ev);
  notePhaseFromEvent(ev);
  if (!witnessPaused) appendFeedRow(ev);
  else if (witnessBuffer.length < 300) witnessBuffer.push(ev);
  if (ev.type === "score_updated") {
    renderScorePanel();
    if (ev.payload.kind === "team") bumpScore(ev.payload.subject, ev.payload.total);
  }
  if (["action_accepted", "action_rejected", "model_response", "model_error", "agent_suspended",
    "match_completed", "match_terminated", "match_paused", "match_resumed", "turn_started",
    "match_created", "match_started", "match_reset"].includes(ev.type)) {
    if (!lightRefreshTimer) lightRefreshTimer = setTimeout(() => {
      lightRefreshTimer = null;
      refreshLight();
      if (window.__ccMatchOptionsRefresh) window.__ccMatchOptionsRefresh();
    }, 150);
  }
}

async function refreshLight() {
  if (!matchId) return;
  try {
    const id = matchId;
    const [{ state }, { match: m }] = await Promise.all([api.get(`/api/matches/${id}/state`), api.get(`/api/matches/${id}`)]);
    if (id !== matchId) return;
    if (state) { liveState = state; arena?.setState(state); }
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
  for (const ev of filteredEvents().slice(-160)) appendFeedRow(ev, feed, false);
  if (witnessAutoScroll) feed.scrollTop = feed.scrollHeight;
}

function appendFeedRow(ev, feedEl, doScroll = true) {
  const feed = feedEl || document.getElementById("witness-feed");
  if (!feed) return;
  const team = ev.actor === "system" ? "system" : (liveState?.agents?.[ev.actor]?.team || "system");
  const row = el("div", { class: `feed-row ev-${ev.type} ev-${team}` },
    el("span", { class: "t" }, `#${ev.seq}`),
    el("span", { class: "m" }, fmtEvent(ev)),
    ev.type === "protocol_parse" && ev.payload.detected_protocol
      ? el("span", { class: "chip", title: `configured: ${ev.payload.configured_protocol}` },
        ev.payload.detected_protocol) : null);
  const atEnd = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 40;
  feed.append(row);
  while (feed.children.length > 260) feed.firstChild.remove();
  if (doScroll && atEnd && witnessAutoScroll) feed.scrollTop = feed.scrollHeight;
}

function renderSides() {
  if (!liveState || !match) {
    for (const team of ["purple", "orange"]) {
      const wrap = document.getElementById(`agents-${team}`);
      if (wrap && !wrap.children.length) {
        wrap.append(el("div", { class: "agent-block muted" }, "select a match to see its roster"));
      }
    }
    return;
  }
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
      const stateLabel = agentStateLabel(a);
      const phase = agentPhase[a.id] || {};
      const block = el("div", { class: "agent-block" },
        el("div", { class: "agent-name" },
          sigilChip(a.role, team),
          el("span", {}, a.display_name || a.id),
          el("span", { class: "agent-role" }, a.role),
          mockChipFor(a.id)),
        el("div", { class: `agent-activity ${phase.state === "inference" ? "thinking" : ""} agent-state-${stateLabel.replace(/[^a-z]+/g, "_")}`,
          "data-agent-phase": a.id },
          phase.state === "inference" ? "inference request in progress — 0m 0s elapsed"
            : `@ ${liveState.locations?.[a.location]?.name || a.location} · ${stateLabel}`),
        phase.latency_ms != null ? el("div", { class: "mono muted", style: { fontSize: "10px" } },
          `last inference: ${(phase.latency_ms / 1000).toFixed(1)}s${phase.usage?.total_tokens ? ` · ${phase.usage.total_tokens} tok` : ""}`) : null,
        el("div", { class: "res-bar", title: "token budget used" },
          el("i", { style: { width: tokenPct + "%", background: team === "purple" ? "var(--purple)" : "var(--orange)" } })),
        el("div", { class: "muted", style: { fontSize: "10px", marginTop: "3px", fontFamily: "var(--mono)" } },
          `tokens ${a.tokens_used}/${a.token_budget || "∞"} · actions left ${a.actions_left}`),
        el("div", { style: { marginTop: "4px", display: "flex", gap: "4px" } },
          el("button", { class: "btn small ghost-btn", onclick: () => inspectAgent(a.id) }, "inspect"),
          el("button", { class: "btn small ghost-btn", title: "center the arena camera on this agent",
            onclick: () => arena.centerOnAgent(a.id) }, "◎ center")));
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
  if (!r.width) return;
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
    if (action === "reset") { events = []; score = null; agentPhase = {}; }
    toast(`${action}: ok`);
    await refresh();
    if (window.__ccMatchOptionsRefresh) window.__ccMatchOptionsRefresh();
  } catch (e) {
    toast(`${action} failed: ${e.message}`, "error");
  }
}

// ---------------------------------------------------------------- fullscreen
// v0.8.4 root-cause fix: the old CSS-only class collapsed grid tracks while the
// canvas kept stale pixel dimensions, producing a black screen. Fullscreen now
// uses the real Fullscreen API on the arena stage; a ResizeObserver (in
// ArenaView) re-sizes the canvas and redraws on every transition, and the live
// SSE feed keeps driving events throughout.
async function toggleFullscreen() {
  const stage = document.getElementById("arena-stage");
  if (!stage) return;
  try {
    if (document.fullscreenElement) {
      await document.exitFullscreen();
    } else {
      fullscreenRoot = stage;
      await stage.requestFullscreen();
    }
  } catch (e) {
    // API unavailable/denied: CSS fallback still resizes via ResizeObserver
    fullscreen = !fullscreen;
    stage.classList.toggle("cc-fs-fallback", fullscreen);
    toast(`fullscreen via fallback (${e.message})`, "warn");
  }
}

function onFullscreenChange() {
  fullscreen = !!document.fullscreenElement;
  const stage = document.getElementById("arena-stage");
  if (stage) stage.classList.toggle("cc-fs-active", fullscreen);
  // redraw on the next two frames (enter + settle) and after exit
  requestAnimationFrame(() => { arena?.fitAll(); });
  setTimeout(() => arena?.draw(), 120);
  const btn = document.getElementById("tb-full");
  if (btn) btn.textContent = fullscreen ? "⤡ exit fullscreen" : "⛶ fullscreen";
  if (fullscreen) toast("fullscreen arena — live events continue; Esc or ⤡ to exit");
}

// ---------------------------------------------------------------- modals
async function inspectAgent(agentId) {
  if (!matchId) return;
  try {
    const { match: m } = await api.get(`/api/matches/${matchId}`);
    const rosterAgent = Object.values(m.roster || {}).flatMap((s) => s.agents || []).find((a) => a.id === agentId);
    const st = liveState?.agents?.[agentId] || {};
    const phase = agentPhase[agentId] || {};
    const body = el("div", {},
      el("h3", { style: { marginTop: "0", fontFamily: "var(--mono)" } }, st.display_name || agentId),
      kvRows([
        ["team / role", `${st.team} / ${st.role}`],
        ["status", st.status],
        ["activity state", agentStateLabel(st)],
        ["location", liveState?.locations?.[st.location]?.name || st.location],
        ["model", rosterAgent ? `${rosterAgent.model_label || rosterAgent.model || "unbound"}` : "—"],
        ["protocol", rosterAgent?.protocol || "auto"],
        ["tokens", `${st.tokens_used} / ${st.token_budget || "∞"}`],
        ["actions left", st.actions_left],
        ["last inference latency", phase.latency_ms != null ? `${(phase.latency_ms / 1000).toFixed(1)} s` : "—"],
        ["permitted verbs", (st.permitted_actions || []).join(", ")],
        ["notebook entries", (st.notebook || []).length],
      ]),
      rosterAgent?.persona ? el("div", { style: { marginTop: "10px" } },
        el("div", { class: "panel-title" }, "PERSONA"), el("div", { class: "panel-body muted" }, rosterAgent.persona)) : null,
      rosterAgent?.strategy ? el("div", { style: { marginTop: "10px" } },
        el("div", { class: "panel-title" }, "STRATEGY INSTRUCTIONS"), el("div", { class: "panel-body muted" }, rosterAgent.strategy)) : null,
      (st.action_history || []).length ? el("div", { style: { marginTop: "10px" } },
        el("div", { class: "panel-title" }, "ACTION HISTORY (OBSERVED EFFECTS)"),
        el("div", { class: "panel-body feed" }, st.action_history.slice(-14).map((h) =>
          el("div", { class: "feed-row" },
            el("span", { class: "t" }, `T${h.turn}`),
            el("span", { class: "m" }, `${h.verb} ${JSON.stringify(h.params || {})} — ${h.result}${h.new_info ? " · new information" : ""}`))))) : null,
      el("div", { style: { marginTop: "10px" } },
        el("div", { class: "panel-title" }, "RECENT WITNESS EVENTS"),
        el("div", { class: "panel-body feed" }, events.filter((e) => e.actor === agentId && ["action_accepted", "action_rejected", "model_error", "protocol_parse"].includes(e.type)).slice(-12).map((e) =>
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
    ),
    el("div", { style: { marginTop: "10px" } },
      el("button", { class: "btn small", onclick: () => { arena.centerOnWorld((0), (0)); document.querySelector(".modal-close")?.click(); arena.centerOnLocation?.(locId); } },
        "◎ center camera on this location")));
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
  const preflightBox = el("div", { style: { marginTop: "8px", display: "flex", flexDirection: "column", gap: "2px" } });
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
    preflightBox,
  );
  let closeModal = () => {};   // v0.8.2: bound after openModal returns (TDZ fix)
  const { close } = openModal("new match", form, [/* buttons below */
    el("button", { class: "btn", onclick: () => closeModal() }, "cancel"),
    el("button", { class: "btn", onclick: async () => {
      // v0.8.5 (D12): mandatory preflight — every genuine competition is
      // validated before creation; the report shows exactly what passed.
      const roster = {};
      if (purpleSel.value) roster.purple = { roster_id: purpleSel.value };
      if (orangeSel.value) roster.orange = { roster_id: orangeSel.value };
      const payload = {
        scenario_id: scenSel.value,
        title: titleInput.value || undefined,
        seed: seedInput.value ? Number(seedInput.value) : undefined,
        roster,
      };
      preflightBox.innerHTML = "";
      preflightBox.append(el("div", { class: "muted" }, "validating configuration…"));
      try {
        const val = await api.post("/api/preflight", payload);
        preflightBox.innerHTML = "";
        for (const c of val.checks || []) {
          preflightBox.append(el("div", { style: { fontSize: "11px" } },
            el("span", { style: { color: c.ok ? "var(--green-bright)" : "var(--crimson-bright)" } },
              c.ok ? "✓" : "✗"), " ", c.check, " — ",
            el("span", { class: "muted" }, c.detail)));
        }
        preflightBox.dataset.fingerprint = val.fingerprint || "";
        if (!val.ready) toast("preflight found problems — fix them before starting", "error");
        else toast(`preflight ok — fingerprint ${String(val.fingerprint).slice(0, 10)}`);
      } catch (e) {
        preflightBox.innerHTML = "";
        preflightBox.append(el("div", { class: "muted" }, `preflight failed: ${e.message}`));
      }
    } }, "run preflight"),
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
          preflight_fingerprint: preflightBox.dataset.fingerprint || undefined,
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
