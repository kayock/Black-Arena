// Spectator Command Center (v0.8.5, D2/D3/D13/D20): fullscreen competition
// viewing over the SHARED event stream.
// - subscribes via the api.js singleton (correct /api/events/stream route,
//   named `arena` events) instead of a private, broken /api/stream
//   subscription that relied on onmessage;
// - one EventSource per screen lifetime: switching matches reuses the shared
//   connection, and leaving the screen disconnects it (no leaked streams);
// - catch-up after reconnects comes from the persisted Witness log (api.js).
import { api, connectSSE, disconnectSSE, onArenaEvent, onSSEStatus } from "../api.js";
import { el } from "../ui.js";
import { createCommentaryPanel } from "../arena/commentary.js";

const MATCH_STATUS_BY_EVENT = new Map([
  ["match_started", "running"],
  ["match_paused", "paused"],
  ["match_resumed", "running"],
  ["match_completed", "completed"],
  ["match_terminated", "terminated"],
]);

export async function renderSpectator(container) {
  const { matches } = await api.get("/api/matches");
  const live = matches.filter((m) => m.status === "running");
  // recent non-live matches stay watchable (replay from the persisted log) —
  // e.g. after an application restart interrupted a match mid-stream
  const recent = matches.filter((m) =>
    ["completed", "terminated", "interrupted", "paused"].includes(m.status)).slice(0, 6);
  const body = el("div", { class: "screen-body" });

  const matchBtn = (m, cls) => el("button", { class: cls || "btn", onclick: () => openMatch(m.id) },
    `${m.title || m.scenario_id} · ${m.id.slice(0, 10)} · ${m.status}`);

  const picker = el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "LIVE COMPETITIONS"),
    el("div", { class: "panel-body" },
      live.length
        ? live.map((m) => matchBtn(m))
        : el("span", { class: "muted" }, "No live matches — start one from Setup, Quick Match or Command Center.")));
  if (recent.length) {
    picker.append(el("div", { class: "panel-title", style: { marginTop: "10px" } }, "RECENT — RESUME WATCHING (replays from the verified log)"),
      el("div", { class: "panel-body" }, recent.map((m) => matchBtn(m, "btn small"))));
  }

  body.append(picker, el("div", { id: "spec-stage" }));

  const unsubEvents = onArenaEvent(handleEvent);
  const unsubStatus = onSSEStatus((st) => {
    const ind = document.getElementById("spec-status");
    if (ind) ind.textContent = st.connected ? "stream live" : "stream reconnecting…";
  });
  // D20: leaving the screen releases the shared connection and the listeners.
  window.addEventListener("hashchange", () => {
    unsubEvents(); unsubStatus(); disconnectSSE();
  }, { once: true });

  let currentMatchId = null;
  let lastTurn = 0;
  let scores = { purple: 0, orange: 0 };

  let commentaryPush = null;         // bound per opened match (M3)

  function handleEvent(e) {
    if (currentMatchId && e.match_id && e.match_id !== currentMatchId) return;
    if (commentaryPush) commentaryPush(e);
    const box = document.getElementById("spec-stream");
    if (box && e.type) {
      const row = document.createElement("div");
      row.className = "mono";
      row.style.cssText = "font-size:11px;margin-bottom:2px;animation:ba-pulse .6s ease-out;";
      row.append(el("span", {class: "muted"}, `#${e.seq ?? "?"} t${e.turn ?? "?"} `),
        el("span", {}, String(e.type || "")), el("span", {class: "muted"}, String(e.actor || "")));
      box.prepend(row);
      while (box.children.length > 40) box.removeChild(box.lastChild);
    }
    if (e.type === "score_updated" && e.payload?.kind === "team") {
      scores[e.payload.subject] = e.payload.total;
      const sp = document.getElementById("spec-score-purple");
      const so = document.getElementById("spec-score-orange");
      if (sp) sp.textContent = String(scores.purple ?? 0);
      if (so) so.textContent = String(scores.orange ?? 0);
    }
    if (typeof e.turn === "number" && e.turn > lastTurn) {
      lastTurn = e.turn;
      const st = document.getElementById("spec-turn");
      if (st) st.textContent = String(e.turn);
    }
    if (e.type === "model_request") {
      const inf = document.getElementById("spec-inflight");
      if (inf) inf.textContent = String((parseInt(inf.textContent || "0", 10) || 0) + 1) + " in flight";
    }
    if (e.type === "model_response" || e.type === "model_error") {
      const inf = document.getElementById("spec-inflight");
      if (inf) inf.textContent = String(Math.max(0, (parseInt(inf.textContent || "0", 10) || 0) - 1)) + " in flight";
    }
    const matchStatus = MATCH_STATUS_BY_EVENT.get(e.type);
    const matchState = document.getElementById("spec-match-state");
    if (matchStatus && matchState) matchState.textContent = matchStatus;
  }

  async function openMatch(mid) {
    currentMatchId = mid;
    commentaryPush = null;
    disconnectSSE();
    const stage = document.getElementById("spec-stage");
    stage.innerHTML = "";
    const { match } = await api.get(`/api/matches/${mid}`);
    const { events } = await api.get(`/api/matches/${mid}/events?limit=200`);
    const prov = await api.get(`/api/matches/${mid}/provenance`).catch(() => null);
    let energy = null;
    try { energy = (await api.get(`/api/energy/match?match_id=${mid}`)).sessions[0]; } catch {}

    if (currentMatchId !== mid || !stage.isConnected) return;
    const badge = prov && prov.verification === "fixture"
      ? el("span", { class: "chip orange", title: prov.note }, "FIXTURE EXECUTION")
      : prov ? el("span", { class: "chip green", title: prov.note },
          String(prov.classification || "").replace(/_/g, " ")) : null;

    scores = {};
    for (const e of events) {
      if (e.type === "score_updated" && e.payload.kind === "team") {
        scores[e.payload.subject] = e.payload.total;
      }
    }
    lastTurn = events.reduce((max, e) => Math.max(max, e.turn || 0), match.turn || 0);
    const modelActive = events.filter((e) => e.type === "model_request").length
      - events.filter((e) => e.type === "model_response" || e.type === "model_error").length;

    stage.append(el("div", { class: "panel" },
      el("div", { class: "panel-title" },
        `SPECTATOR — ${match.title || match.scenario_id}`,
        badge,
        el("span", { class: "chip", id: "spec-status" }, "stream live")),
      el("div", { class: "panel-body stat-grid", style: { display: "flex", flexWrap: "wrap", gap: "18px" } },
        el("div", {}, el("div", { class: "muted", style: { fontSize: "11px" } }, "TURN"),
          el("b", { id: "spec-turn", style: { fontSize: "22px", color: "#4ADE80" } }, String(lastTurn))),
        el("div", {}, el("div", { class: "muted", style: { fontSize: "11px" } }, "PURPLE"),
          el("b", { id: "spec-score-purple", style: { fontSize: "22px", color: "#A78BFA" } }, String(scores.purple ?? 0))),
        el("div", {}, el("div", { class: "muted", style: { fontSize: "11px" } }, "ORANGE"),
          el("b", { id: "spec-score-orange", style: { fontSize: "22px", color: "#FB923C" } }, String(scores.orange ?? 0))),
        el("div", {}, el("div", { class: "muted", style: { fontSize: "11px" } }, "INFERENCE"),
          el("b", { id: "spec-inflight", style: { fontSize: "22px" } }, String(Math.max(0, modelActive)) + " in flight")),
        el("div", {}, el("div", { class: "muted", style: { fontSize: "11px" } }, "ENERGY"),
          el("b", { style: { fontSize: "18px" } },
            energy && energy.report ? `${energy.report.wh_total ?? "unavailable"} Wh` : "no telemetry")),
        el("div", {}, el("div", { class: "muted", style: { fontSize: "11px" } }, "STATUS"),
          el("b", { id: "spec-match-state", style: { fontSize: "18px" } }, match.status)))));

    const commentary = createCommentaryPanel({ height: 120 });
    stage.append(commentary.el);
    const stream = el("div", { class: "panel" },
      el("div", { class: "panel-title" }, "WITNESS EVENT STREAM (independent record)"),
      el("div", { class: "panel-body log-code", id: "spec-stream",
                  style: { maxHeight: "320px", overflow: "auto" } },
        events.slice(-30).reverse().map((e) =>
          el("div", { class: "mono", style: { fontSize: "11px", marginBottom: "2px" } },
            el("span", { class: "muted" }, `#${e.seq} t${e.turn} `),
            el("span", { style: { color: e.type.includes("accepted") || e.type.includes("verified")
              ? "#4ADE80" : e.type.includes("error") ? "#EF4444" : "#8B5CF6" } },
              e.type),
            " ",
            el("span", { class: "muted" }, e.actor || "")))));
    stage.append(stream);

    // live updates: the SHARED stream (api.js) — correct route, named events,
    // dedupe, reconnect with catch-up from the persisted log.
    commentaryPush = commentary.push;
    for (const event of events.slice(-100)) commentaryPush(event);
    connectSSE(mid, events.reduce((max, e) => Math.max(max, e.seq || 0), 0));
  }

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Spectator Command Center"),
      el("div", { class: "screen-sub" }, "watch entire organizations compete — animations reflect only recorded events"),
      el("button", { class: "btn", onclick: () => document.documentElement.requestFullscreen?.() },
        "fullscreen")),
    body));
}
