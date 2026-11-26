// Player Console (Phase 13): a human plays a slot under the same rules as AI
// agents — fogged projection only, verb-lattice actions only. This is NOT the
// operator view; privileged information never appears here.

import { api, onArenaEvent } from "../api.js";
import { el, toast } from "../ui.js";

export function renderPlayer(container) {
  const wrap = el("div", {});
  let currentMatch = sessionStorage.getItem("player_match") || "";

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Player Console"),
      el("div", { class: "screen-sub" }, "human participation — same projection, same verbs, same scoring as AI competitors")),
    el("div", { class: "screen-body" },
      el("div", { style: { display: "flex", gap: "8px" } }, matchSel(), el("button", { class: "btn", onclick: refresh }, "refresh")),
      el("div", { id: "awaiting-banner" }),
      wrap)));

  let matchesData = [];

  function matchSel() {
    const sel = el("select", { style: { maxWidth: "420px" } }, el("option", { value: "" }, "— select match —"));
    api.get("/api/matches").then(({ matches }) => {
      matchesData = matches;
      for (const m of matches) sel.append(el("option", { value: m.id }, `${m.title} · ${m.status}`));
      if (currentMatch) sel.value = currentMatch;
    });
    sel.addEventListener("change", () => { currentMatch = sel.value; sessionStorage.setItem("player_match", currentMatch); refresh(); });
    return sel;
  }

  const unsub = onArenaEvent((ev) => {
    if (["human_awaited", "human_submitted", "action_accepted", "action_rejected"].includes(ev.type)) refresh();
  });

  async function refresh() {
    wrap.innerHTML = "";
    document.getElementById("awaiting-banner").innerHTML = "";
    if (!currentMatch) return;
    let pending;
    try { pending = await api.get(`/api/matches/${currentMatch}/human`); }
    catch (e) { wrap.append(el("div", { class: "panel" }, el("div", { class: "panel-body muted" }, String(e.message)))); return; }
    const banner = document.getElementById("awaiting-banner");
    if ((pending.awaiting || []).length) {
      banner.append(el("div", { class: "panel crimson-panel" },
        el("div", { class: "panel-title" }, `YOUR MOVE — awaiting: ${pending.awaiting.join(", ")}`)));
    }
    for (const [aid, proj] of Object.entries(pending.projections || {})) {
      wrap.append(el("div", { class: "panel purple" },
        el("div", { class: "panel-title" }, `PERMITTED INFORMATION — ${aid} (fog of knowledge)`),
        el("div", { class: "panel-body" }, el("pre", { class: "log-code", style: { maxHeight: "240px" } },
          JSON.stringify(proj, null, 1)))));
      wrap.append(consoleForm(aid));
    }
    if (!(pending.awaiting || []).length && !Object.keys(pending.projections || {}).length) {
      wrap.append(el("div", { class: "panel" }, el("div", { class: "panel-body muted" },
        "no slot is awaiting input. To play: create a match whose agent binds a 'Human player slot' endpoint — the match pauses for you each turn.")));
    }
  }

  function consoleForm(agentId) {
    const textIn = el("textarea", { style: { minHeight: "90px" },
      placeholder: '{"verb": "inspect", "params": {"target": "vault"}, "note": "…", "say": "…"}' });
    const hint = el("div", { class: "muted mono", style: { fontSize: "10.5px" } },
      "same output contract as AI agents — illegal verbs are rejected exactly the same way");
    return el("div", { class: "panel" },
      el("div", { class: "panel-title" }, `SUBMIT ACTION — ${agentId}`),
      el("div", { class: "panel-body" }, textIn, hint,
        el("div", { style: { marginTop: "8px" } },
          el("button", { class: "btn primary", onclick: async () => {
            try {
              await api.post(`/api/matches/${currentMatch}/human/${agentId}`, { text: textIn.value });
              toast("submitted"); refresh();
            } catch (e) { toast(e.message, "error"); }
          } }, "submit action"))));
  }

  refresh();
  return () => { if (unsub) unsub(); };
}
