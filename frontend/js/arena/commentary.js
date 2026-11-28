// Arena Commentary (v0.9.0, M3 — entertainment core): a LOCAL, deterministic
// commentary ticker rendered from actual Witness events. No external AI, no
// network calls — every line is derived from a recorded event so the
// commentary can never invent facts. Lines are short, present-tense and
// factual, in the style of play-by-play commentary.

// Event-shape reference (Witness): {seq, type, actor, turn, payload}
import { el } from "../ui.js";

const TEAM_COLORS = { purple: "Purple", orange: "Orange" };

function short(id) {
  return String(id || "").length > 18 ? String(id).slice(0, 18) + "…" : String(id || "");
}

// per-type templates; {x} fields come from the event, never invented
const TEMPLATES = {
  turn_started: (e) => `— turn ${e.turn} —`,
  model_request: (e) => `${e.actor} consults ${short(e.payload?.model || "its model")}…`,
  model_response: (e) => null, // response text is never commentary (unverified content)
  action_accepted: (e, state) => {
    const v = e.payload?.verb;
    const p = e.payload?.params || {};
    if (v === "move") return `${e.actor} moves to ${p.to ?? "a new position"}.`;
    if (v === "inspect") return `${e.actor} inspects ${p.target ?? "the surroundings"}.`;
    if (v === "seal") return `${e.actor} seals ${p.artifact ?? "the artifact"} — secured!`;
    if (v === "capture") return `${e.actor} CAPTURES ${p.artifact ?? "the intelligence"}!!`;
    if (v === "claim") return `${e.actor} claims ${p.artifact ?? "an artifact"}. Bold.`;
    if (v === "communicate") return `${e.actor} sends a message to ${p.to ?? "a rival"}.`;
    if (v === "wait") return `${e.actor} holds position, watching.`;
    if (v === "decoy") return `${e.actor} deploys a decoy — misdirection in play.`;
    if (v === "probe") return `${e.actor} probes ${p.target ?? "the area"} for tells.`;
    return `${e.actor} executes ${v}.`;
  },
  action_rejected: (e) => `${e.actor}'s action is rejected — ${short(e.payload?.reason || "invalid")}`,
  agent_suspended: (e) => `${e.actor} is suspended — ${short(e.payload?.reason || "out of the competition")}`,
  model_error: (e) => {
    const dom = e.payload?.fault_domain;
    if (dom && dom !== "model") return `infrastructure fault at ${e.actor}'s endpoint (${e.payload?.kind}) — recorded, not a model failure`;
    return `${e.actor}'s inference failed (${e.payload?.kind})`;
  },
  score_updated: (e) => {
    if (e.payload?.kind !== "team") return null;
    const team = TEAM_COLORS[e.payload?.subject] || e.payload?.subject;
    return `${team} scores ${e.payload?.total} points.`;
  },
  world_event: (e) => {
    const k = e.payload?.kind;
    if (k === "execution_classification") return null;
    if (k === "budget_overshoot") return `budget note: ${e.payload?.data?.agent_id || "an agent"} exceeded its generation limit — recorded honestly`;
    if (k === "energy_budget_exhausted") return `energy budget exhausted — the telemetry ruled here`;
    return `the arena shifts: ${k}.`;
  },
  match_completed: (e) => `full time — the competition is complete`,
  match_terminated: (e) => `the match was terminated (${e.payload?.reason || "operator decision"})`,
};

export function commentaryFor(ev) {
  const fn = TEMPLATES[ev.type];
  if (!fn) return null;
  try {
    return fn(ev);
  } catch (e) {
    return null;                     // commentary never breaks the arena
  }
}

export function isMajorEvent(ev) {
  return ["action_accepted", "agent_suspended", "match_completed",
          "match_terminated", "score_updated"].includes(ev.type);
}

// CommentaryPanel: a scrolling ticker. Attach to any screen; feed it events
// via push(). Optionally derived winner celebration at match_completed.
export function createCommentaryPanel({ height = 140, withCelebration = false } = {}) {
  const list = el("div", {
    style: { display: "flex", flexDirection: "column", gap: "3px",
             maxHeight: height + "px", overflowY: "auto", padding: "6px 8px" } });
  const wrap = el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "LIVE COMMENTARY (from the Witness record — nothing invented)"),
    list);
  let lastSeq = 0;
  function push(ev) {
    const seq = typeof ev.seq === "number" ? ev.seq : (lastSeq + 1);
    if (seq <= lastSeq) return;                     // dedupe
    lastSeq = seq;
    const line = commentaryFor(ev);
    if (!line) return;
    const major = isMajorEvent(ev);
    const row = el("div", { style: { fontSize: "12px", lineHeight: "1.35",
      color: major ? "var(--text-bright, #E5E7EB)" : "var(--muted, #9CA3AF)",
      fontWeight: major ? "600" : "400",
      animation: "ba-pulse .6s ease-out" } }, line);
    list.append(row);
    while (list.children.length > 60) list.removeChild(list.firstChild);
    list.scrollTop = list.scrollHeight;
    if (withCelebration && ev.type === "match_completed") celebrate(wrap);
  }
  return { el: wrap, push };
}

// M3: winner celebration — a dignified banner driven by the authoritative
// match record (winner team), no confetti spam, no invented scores.
export function celebrate(container, winnerText) {
  if (container.querySelector(".ba-celebrate")) return;
  const banner = el("div", { class: "ba-celebrate",
    style: { margin: "10px 8px", padding: "14px 16px", borderRadius: "8px",
             border: "1px solid var(--green-bright, #4ADE80)",
             background: "rgba(74, 222, 128, 0.08)",
             fontSize: "18px", fontWeight: "700",
             animation: "ba-pulse 1.2s ease-out" } },
    "🏆 ", winnerText || "Competition complete — winner recorded by the Witness");
  container.append(banner);
}
