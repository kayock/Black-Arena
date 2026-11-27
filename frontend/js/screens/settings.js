// Settings: motion preference, server behavior, identity, planned features.

import { api } from "../api.js";
import {table,  el, toast, kvRows, reducedMotion, setReducedMotion } from "../ui.js";

export async function renderSettings(container) {
  const { settings } = await api.get("/api/settings");
  const { health } = { health: null };
  let h = null;
  try { h = await api.get("/api/health"); } catch (e) { /* offline */ }

  const server = settings.server || {};
  const delayIn = el("input", { type: "number", value: server.turn_delay_ms ?? 800 });
  const promptIn = el("input", { type: "number", value: server.prompt_max_chars ?? 24000 });
  const timeoutIn = el("input", { type: "number", value: server.request_timeout_s ?? 1800,
      title: "default inference timeout in seconds — v0.8.4 default 1800 s (30 minutes) for slow local models; explicitly configured values are always preserved" });
  const motionChk = el("input", { type: "checkbox", checked: reducedMotion() });
  motionChk.addEventListener("change", () => {
    setReducedMotion(motionChk.checked);
    toast(motionChk.checked ? "reduced motion enabled" : "full motion enabled");
  });

  const body = el("div", { class: "screen-body" });

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "SERVER BEHAVIOR (PERSISTED)"),
    el("div", { class: "panel-body form-grid" },
      el("label", { class: "field" }, "inter-turn delay (ms) — pacing for live viewing", delayIn),
      el("label", { class: "field" }, "max prompt chars (context guard)", promptIn),
      el("label", { class: "field" }, "model request timeout (seconds) — default 1800 s for slow local inference", timeoutIn),
      el("button", { class: "btn primary", onclick: async () => {
        try {
          await api.put("/api/settings", { server: {
            turn_delay_ms: Number(delayIn.value),
            prompt_max_chars: Number(promptIn.value),
            request_timeout_s: Number(timeoutIn.value),
          }});
          toast("server settings saved — apply to new matches");
        } catch (e) { toast(e.message, "error"); }
      } }, "save server settings"))));

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "ACCESSIBILITY"),
    el("div", { class: "panel-body" },
      el("label", { class: "checkbox-row" }, motionChk, "reduced motion — draw states without animation, honor the fog, skip pulses"))));

  body.append(el("div", { class: "panel green-panel" },
    el("div", { class: "panel-title" }, "SYSTEM"),
    el("div", { class: "panel-body" },
      kvRows([
        ["application", `Black Arena v${h?.version || "0.1.0"}`],
        ["engine", "Meridian (deterministic reducer + hash-chained event log)"],
        ["server uptime", h ? `${h.uptime_s}s` : "offline"],
        ["sse clients", h ? String(h.sse_clients) : "—"],
        ["binding", "127.0.0.1 by default — local operator application"],
        ["authentication", "none (local single-operator). Optional access-control design documented in docs/ACCESS_CONTROL.md for human review"],
        ["data", "SQLite in ./data/black_arena.db — configs survive restarts"],
        ["containment", "agents interact only through validated verbs; no shell, host filesystem, external network, or real credentials are reachable from any competitive action"],
      ]))));

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "PLANNED — NOT IMPLEMENTED IN v0.1 (LABELED, NO FAKE BUTTONS)"),
    el("div", { class: "panel-body" },
      el("div", { class: "table-wrap" }, table(["feature", "status"], [
        ["Cross-laboratory signed event exchange (Kayock ↔ Tim)", el("span", { class: "planned-tag" }, "PLANNED — Phase 2")],
        ["Multiple concurrent arenas", el("span", { class: "planned-tag" }, "PLANNED — Phase 2")],
        ["Offline scenario/replay package exchange over USB", el("span", { class: "planned-tag" }, "PLANNED — Phase 2")],
        ["Twin Forge auto-scheduling and paired analysis views", el("span", { class: "planned-tag" }, "PARTIAL — twin creation implemented")],
        ["Visual drag-and-drop scenario map editor", el("span", { class: "planned-tag" }, "PLANNED — JSON editor ships instead")],
        ["Native Anthropic/hosted-provider adapters beyond OpenAI-compatible", el("span", { class: "planned-tag" }, "PLANNED — custom OpenAI-compatible kind covers most")],
        ["Stronger process isolation (containers/VMs)", el("span", { class: "planned-tag" }, "PLANNED — verb-level containment ships now")],
        ["Additional modes (Scar League, Belief Pit, Minority Bench, Glass Referendum, Ash Map)", el("span", { class: "planned-tag" }, "PLANNED — mode framework ready")],
      ])))));

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Settings"),
      el("div", { class: "screen-sub" }, "preferences and system identity")),
    body));
  return null;
}
