// Persistent Campaigns (Phase 14): rounds, carry-over, checkpoints.

import { api } from "../api.js";
import { el, toast, openModal } from "../ui.js";   // v0.8.2: openModal was used but never imported

export async function renderCampaigns(container) {
  const { campaigns } = await api.get("/api/campaigns");
  const body = el("div", { class: "screen-body" });
  body.append(el("div", { style: { display: "flex", gap: "8px" } },
    el("button", { class: "btn primary", onclick: () => defModal() }, "+ new campaign")));

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "CAMPAIGNS"),
    campaigns.length ? campaigns.map((c) => el("div", { class: "agent-block" },
      el("div", { class: "agent-name" },
        el("b", { class: "mono" }, c.name),
        el("span", { class: "chip" }, c.status),
        el("span", { class: "muted mono", style: { fontSize: "10px" } },
          ` round ${c.current_round || 0}/${c.config?.rounds} · scenario ${c.scenario_id}`)),
      el("div", { class: "muted mono", style: { fontSize: "11px", marginTop: "4px" } },
        `reputation: ${JSON.stringify(c.state?.reputation || {})} · resources: ${JSON.stringify(c.state?.resources || {})}`),
      (c.rounds || []).map((r) => el("div", { class: "muted mono", style: { fontSize: "11px" } },
        `· R${r.round_no}: ${r.summary?.winner || "—"} (${r.summary?.status}) match ${r.match_id}`)),
      el("div", { style: { display: "flex", gap: "6px", marginTop: "8px", flexWrap: "wrap" } },
        el("button", { class: "btn small primary", onclick: async (ev) => {
          ev.target.disabled = true; ev.target.textContent = "playing round…";
          try { const res = await api.post(`/api/campaigns/${c.id}/run-next`);
                toast(res.campaign_complete ? "campaign complete" : `round ${res.round} done — winner ${res.winner}`);
                location.reload(); }
          catch (e2) { toast(e2.message, "error"); ev.target.disabled = false; ev.target.textContent = "run next round"; }
        } }, "run next round"),
        el("button", { class: "btn small", onclick: async () => { await api.post(`/api/campaigns/${c.id}/pause`); toast("paused — checkpoint saved"); location.reload(); } }, "pause"),
        el("button", { class: "btn small", onclick: async () => { await api.post(`/api/campaigns/${c.id}/resume`); toast("resumed from checkpoint"); location.reload(); } }, "resume"),
        el("button", { class: "btn small danger", onclick: async () => {
          if (!confirm(`delete campaign '${c.name}'?`)) return;
          await api.del(`/api/campaigns/${c.id}`); location.reload(); } }, "delete"))))
    : el("div", { class: "panel-body muted" }, "no campaigns — chain matches with persistent reputation and resources")));

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Persistent Campaigns"),
      el("div", { class: "screen-sub" }, "evolving territories, reputation, and resources across rounds — pausable and resumable across restarts")),
    body));
  return null;

  async function defModal() {
    const { scenarios } = await api.get("/api/scenarios");
    const { rosters } = await api.get("/api/rosters");
    const nameIn = el("input", { value: "Kayock vs Tim — campaign" });
    const scenSel = el("select", {}, scenarios.map((s) => el("option", { value: s.id }, s.name)));
    const roundsIn = el("input", { type: "number", value: 3, min: 1, max: 64 });
    const seedIn = el("input", { type: "number", value: 7000 });
    const purpleSel = el("select", {}, el("option", { value: "" }, "— purple roster —"), rosters.map((r) => el("option", { value: r.id }, r.name)));
    const orangeSel = el("select", {}, el("option", { value: "" }, "— orange roster —"), rosters.map((r) => el("option", { value: r.id }, r.name)));
    openModal("new campaign", el("div", { class: "form-grid" },
      el("label", { class: "field" }, "name", nameIn),
      el("label", { class: "field" }, "scenario", scenSel),
      el("label", { class: "field" }, "rounds", roundsIn),
      el("label", { class: "field" }, "seed base", seedIn),
      el("label", { class: "field" }, "purple side", purpleSel),
      el("label", { class: "field" }, "orange side", orangeSel),
      el("div", { class: "muted", style: { fontSize: "11px", gridColumn: "1/-1" } },
        "Carry-over: the winner gains action-credit resources next round; reputation carries as agent trust. Checkpoints survive restarts.")), [
      el("button", { class: "btn primary", onclick: async () => {
        try {
          await api.post("/api/campaigns", { definition: {
            name: nameIn.value, scenario_id: scenSel.value,
            rounds: Number(roundsIn.value) || 3, seed_base: Number(seedIn.value) || 7000,
            turn_delay_ms: 0,
            sides: { purple: { roster_id: purpleSel.value }, orange: { roster_id: orangeSel.value } },
          }});
          toast("campaign created"); location.reload();
        } catch (e) { toast(e.message, "error"); }
      } }, "create campaign"),
    ]);
  }
}
