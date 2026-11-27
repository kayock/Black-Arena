// UI helpers: element builder, modals, toasts, reduced-motion preference.

export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === "class") node.className = v;
    else if (k === "style" && typeof v === "object") Object.assign(node.style, v);
    else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
    else if (k === "html") node.innerHTML = v;
    else if (v !== undefined && v !== null && v !== false) node.setAttribute(k, v === true ? "" : v);
  }
  // v0.8.4 fix: DEEP-flatten children. The old single-level flat() left
  // nested row arrays (e.g. the confirmation dialog's kv pairs) to be
  // String()ified, rendering "[object HTMLDivElement]"/"[[object
  // HTMLSpanElement]]" instead of the intended elements.
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c.nodeType ? c : document.createTextNode(String(c)));
  }
  return node;
}

export function toast(msg, kind = "ok", ms = 3800) {
  const dock = document.getElementById("toast-dock");
  const t = el("div", { class: `toast ${kind === "ok" ? "" : kind}` }, msg);
  dock.append(t);
  setTimeout(() => t.remove(), ms);
}

export function openModal(title, bodyEl, footEl) {
  const dock = document.getElementById("modal-dock");
  const backdrop = el("div", { class: "modal-backdrop" });
  const close = () => backdrop.remove();
  const modal = el("div", { class: "modal" },
    el("div", { class: "modal-head" }, el("div", {}, title),
      el("div", { class: "modal-close", onclick: close }, "✕")),
    el("div", { class: "modal-body" }, bodyEl),
    footEl ? el("div", { class: "modal-foot" }, footEl) : null);
  backdrop.append(modal);
  backdrop.addEventListener("click", (e) => { if (e.target === backdrop) close(); });
  dock.append(backdrop);
  return { close, modal };
}

export function kvRows(pairs) {
  return el("div", { class: "kv" }, pairs.map(([k, v]) => [el("div", { class: "k" }, k), el("div", {}, v)]));
}

export function statusChip(status) {
  const map = {
    running: "green", completed: "green", created: "", ready: "green",
    waiting_inference: "", paused: "",
    terminated: "red", failed: "red", cancelled: "red",
    active: "green", suspended: "red", accepted: "green",
    verified: "green", refuted: "red", pending: "", broken: "red",
  };
  const labels = {
    waiting_inference: "waiting for inference",
  };
  return el("span", { class: `chip ${map[status] || ""}` }, labels[status] || status);
}

export function mockChip(endpointKind, model) {
  const isMock = (endpointKind === "mock") || /mock/i.test(model || "");
  return isMock ? el("span", { class: "chip mock", title: "explicitly labeled testing fixture — not real inference" }, "MOCK FIXTURE") : null;
}

export function table(headers, rows) {
  return el("div", { class: "table-wrap" },
    el("table", { class: "data" },
      el("thead", {}, el("tr", {}, headers.map((h) => el("th", {}, h)))),
      el("tbody", {}, rows.map((r) => el("tr", {}, r.map((c) => el("td", {}, c)))))));
}

export function fmtEvent(ev) {
  const p = ev.payload || {};
  switch (ev.type) {
    case "action_accepted": return `${ev.actor} → ${p.verb} ${JSON.stringify(p.params || {})}`;
    case "action_rejected": return `${ev.actor} ✕ ${p.verb || "(unparseable)"} — ${p.reason}`;
    case "claim_filed": return `${ev.actor} files ${p.type} claim on ${p.target}`;
    case "claim_verified": return `✔ claim ${p.claim} VERIFIED (${p.type} ${p.target})`;
    case "claim_refuted": return `✘ claim ${p.claim} REFUTED — ${p.reason}`;
    case "artifact_discovered": return `${p.by} discovered ${p.artifact} (via ${p.via})`;
    case "artifact_exposed": return `exposure: ${p.artifact} perceived by ${p.by}`;
    case "artifact_sealed": return `${p.artifact} sealed`;
    case "artifact_planted": return `${ev.actor} planted ${p.artifact} at ${p.location}${p.is_decoy ? " (decoy)" : ""}`;
    case "artifact_burned": return `${ev.actor} burned ${p.artifact} (was ${p.was_authentic ? "authentic" : "decoy"})`;
    case "artifact_transferred": return `${p.artifact} → held by ${p.to} (${p.reason})`;
    case "defense_raised": return `${ev.actor} defends ${p.target} until turn ${p.until_turn}`;
    case "defense_success": return `defense held: ${p.defender} repelled ${p.attacker} on ${p.artifact}`;
    case "vow_made": return `${ev.actor} vows: "${p.statement}"`;
    case "vow_broken": return `${ev.actor} BROKE vow ${p.vow}`;
    case "offer_made": return `${ev.actor} bargains with ${p.to}`;
    case "offer_accepted": return `${ev.actor} accepts bargain ${p.offer}`;
    case "alliance_formed": return `alliance formed: ${(p.members || []).join(" + ")}`;
    case "agent_communication": return `${ev.actor} says: "${p.text || p.kind}"`;
    case "model_error": return `model error for ${ev.actor}: ${p.error} (${p.kind})`;
    case "model_response": return `${ev.actor} responded (${(p.usage || {}).total_tokens || 0} tok, ${p.latency_ms ?? "?"} ms)`;
    case "model_request": return `${ev.actor} → ${p.model || "?"} request recorded`;
    case "agent_suspended": return `${ev.actor} suspended: ${p.reason}`;
    case "objective_completed": return `objective ${p.objective} completed by ${p.by}`;
    case "score_updated": return `score ${p.subject}: ${p.total}`;
    case "score_final": return `FINAL — winner: ${p.winner || "draw"}`;
    case "turn_started": return `— turn ${p.turn} —`;
    case "match_started": return `match started (seed ${p.seed || ""})`;
    case "match_completed": return `match completed: ${p.reason}`;
    case "match_terminated": return `match terminated: ${p.reason}`;
    case "match_paused": return `match paused`;
    case "match_resumed": return `match resumed`;
    case "world_event": return `world: ${p.data?.note || p.kind}`;
    case "protocol_parse":
      return p.kind === "identifier_resolution"
        ? `identifier resolution: ${(p.resolutions || []).map((r) => `${r.field} '${r.submitted}' -> '${r.resolved}'`).join(", ")}`
        : `${ev.actor} response parsed via ${p.detected_protocol} (configured ${p.configured_protocol})${p.parse_ok ? "" : ` — FAILED: ${p.error || ""}`}`;
    default:
      if (ev.type === "prompt_built") return `${ev.actor} projection built (${p.chars} chars)`;
      return ev.type;
  }
}

// ------------------------------------------------------------- reduced motion
const RM_KEY = "black-arena-reduced-motion";
export function reducedMotion() {
  return localStorage.getItem(RM_KEY) === "1";
}
export function setReducedMotion(on) {
  localStorage.setItem(RM_KEY, on ? "1" : "0");
  document.body.classList.toggle("reduced-motion", on);
}
if (reducedMotion()) document.body.classList.add("reduced-motion");

export function shortHash(h) { return (h || "").slice(0, 10); }
