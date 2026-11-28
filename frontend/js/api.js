// Black Arena — API client (REST + SSE). No build step; plain ES module.
//
// v0.8.5 (D13): reliable event streaming. Every Witness event carries a
// persisted per-match `seq`; this client deduplicates by seq, reconnects with
// bounded backoff, and after every reconnect replays the missed range from
// the persisted event log (`/api/matches/<id>/events?since=<seq>`) before
// live delivery resumes. A `gap` event (server-side queue overflow) also
// triggers a REST refetch of the missed range. Screens can subscribe to
// connection status via onSSEStatus.

const BASE = "";

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

async function req(method, path, body) {
  const opts = { method, headers: {} };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  let resp;
  try {
    resp = await fetch(BASE + path, opts);
  } catch (e) {
    throw new ApiError(0, "server unreachable — is black-arena running?");
  }
  let data = {};
  try { data = await resp.json(); } catch (e) { /* empty body */ }
  if (!resp.ok) {
    throw new ApiError(resp.status, data.error || `HTTP ${resp.status}`);
  }
  return data;
}

export const api = {
  get: (p) => req("GET", p),
  post: (p, b) => req("POST", p, b ?? {}),
  put: (p, b) => req("PUT", p, b ?? {}),
  del: (p) => req("DELETE", p),
};

// ------------------------------------------------------------- SSE singleton
let es = null;
let esMatch = null;
let lastSeq = 0;
let generation = 0;
const listeners = new Set();
const statusListeners = new Set();
let backoffMs = 1000;
const BACKOFF_MAX_MS = 30000;
let reconnectTimer = null;
const recentSeqs = new Set();

function notifyStatus(st) {
  statusListeners.forEach((fn) => { try { fn(st); } catch (e) { console.error(e); } });
}

function dispatch(ev, source) {
  const seq = typeof ev.seq === "number" ? ev.seq : null;
  if (esMatch && ev.match_id && ev.match_id !== esMatch) return;
  if (seq !== null) {
    const key = JSON.stringify([ev.match_id || esMatch || "", seq]);
    if (recentSeqs.has(key) || (esMatch && seq <= lastSeq)) return;
    recentSeqs.add(key);
    if (recentSeqs.size > 4000) {
      for (const v of [...recentSeqs].slice(0, 2000)) recentSeqs.delete(v);
    }
    if (esMatch) lastSeq = Math.max(lastSeq, seq);
  }
  ev._source = source;
  listeners.forEach((fn) => { try { fn(ev); } catch (e) { console.error(e); } });
}

function closeCurrent() {
  if (reconnectTimer !== null) clearTimeout(reconnectTimer);
  reconnectTimer = null;
  if (es) { es.close(); es = null; }
}

function openStream(matchId, epoch) {
  if (epoch !== generation) return;
  const url = matchId
    ? `/api/events/stream?match_id=${encodeURIComponent(matchId)}&since=${lastSeq}`
    : `/api/events/stream`;
  const stream = new EventSource(url);
  es = stream;
  const active = () => epoch === generation && es === stream;
  function reconnect(reason) {
    if (!active()) return;
    stream.close(); es = null;
    notifyStatus({connected: false, matchId, lastSeq, reason});
    const delay = backoffMs;
    backoffMs = Math.min(backoffMs * 2, BACKOFF_MAX_MS);
    reconnectTimer = setTimeout(() => {
      reconnectTimer = null;
      if (epoch === generation) openStream(matchId, epoch);
    }, delay);
  }
  stream.onopen = () => {
    if (!active()) return;
    notifyStatus({ connected: true, matchId, lastSeq });
  };
  stream.onerror = () => reconnect("disconnected");
  stream.addEventListener("arena", (msg) => {
    if (!active()) return;
    try {
      const ev = JSON.parse(msg.data);
      if (matchId && typeof ev.seq === "number" && ev.seq > lastSeq + 1) {
        reconnect("sequence gap"); return;
      }
      dispatch(ev, "live");
      backoffMs = 1000;
    } catch (e) { console.error(e); }
  });
  stream.addEventListener("gap", () => {
    if (matchId) reconnect("queue overflow");
    else if (active()) notifyStatus({connected: true, matchId, lastSeq,
      reason: "global event gap; select a match to recover its persisted history"});
  });
  stream.addEventListener("replay_error", () => reconnect("persisted replay unavailable"));
}

export function connectSSE(matchId = null, initialSeq = null) {
  const want = matchId || null;
  if (es && esMatch === want && initialSeq === null) return;
  generation++;
  closeCurrent();
  recentSeqs.clear();
  lastSeq = want && Number.isInteger(initialSeq) ? Math.max(0, initialSeq) : 0;
  backoffMs = 1000;
  esMatch = want;
  openStream(want, generation);
}

export function disconnectSSE() {
  generation++;
  closeCurrent();
  esMatch = null;
  lastSeq = 0;
  recentSeqs.clear();
  notifyStatus({ connected: false, matchId: null, lastSeq: 0 });
}

export function onArenaEvent(fn) { listeners.add(fn); return () => listeners.delete(fn); }
export function onSSEStatus(fn) { statusListeners.add(fn); return () => statusListeners.delete(fn); }

export function setConn(ok) {
  const dot = document.getElementById("conn-dot");
  const label = document.getElementById("conn-label");
  if (!dot) return;
  dot.className = "dot " + (ok ? "on" : "off");
  label.textContent = ok ? "witness online" : "server offline";
}
