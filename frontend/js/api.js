// Black Arena — API client (REST + SSE). No build step; plain ES module.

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
const listeners = new Set();
let backoff = 1000;

export function connectSSE(matchId = null) {
  const want = matchId || null;
  if (es && esMatch === want) return;
  if (es) { es.close(); es = null; }
  esMatch = want;
  const url = want ? `/api/events/stream?match_id=${encodeURIComponent(want)}` : "/api/events/stream";
  es = new EventSource(url);
  es.onopen = () => { backoff = 1000; setConn(true); };
  es.onerror = () => { setConn(false); };
  es.addEventListener("arena", (ev) => {
    try {
      const data = JSON.parse(ev.data);
      listeners.forEach((fn) => { try { fn(data); } catch (e) { console.error(e); } });
    } catch (e) { /* ignore */ }
  });
}

export function onArenaEvent(fn) { listeners.add(fn); return () => listeners.delete(fn); }

export function setConn(ok) {
  const dot = document.getElementById("conn-dot");
  const label = document.getElementById("conn-label");
  if (!dot) return;
  dot.className = "dot " + (ok ? "on" : "off");
  label.textContent = ok ? "witness online" : "server offline";
}
