// Tournament Manager: sequential rounds between roster pairs, standings.

import { api } from "../api.js";
import {openModal,  el, toast, table, statusChip } from "../ui.js";

export async function renderTournaments(container) {
  const [{ tournaments }, { rosters }, { scenarios }] = await Promise.all([
    api.get("/api/tournaments"), api.get("/api/rosters"), api.get("/api/scenarios"),
  ]);

  const body = el("div", { class: "screen-body" });
  body.append(el("div", { style: { display: "flex", gap: "8px" } },
    el("button", { class: "btn primary", onclick: () => createModal(rosters, scenarios) }, "+ new tournament")));

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "TOURNAMENTS"),
    tournaments.length ? tournaments.map((t) =>
      el("div", { class: "agent-block" },
        el("div", { class: "agent-name" },
          el("b", { class: "mono" }, t.name),
          el("span", { class: "chip" }, t.scenario_id),
          statusChip(t.status)),
        el("div", { style: { marginTop: "8px", display: "flex", gap: "6px", flexWrap: "wrap" } },
          el("button", { class: "btn small primary", onclick: (e) => runTournament(t, e.target) }, t.status === "done" ? "re-run pending rounds" : "run all rounds"),
          el("button", { class: "btn small", onclick: () => detailModal(t) }, "rounds & standings"),
          el("button", { class: "btn small danger", onclick: async () => {
            if (!confirm(`delete tournament '${t.name}'?`)) return;
            await api.del(`/api/tournaments/${t.id}`); toast("deleted"); location.reload();
          } }, "delete"))))
    : el("div", { class: "panel-body muted" }, "no tournaments yet")));

  body.append(el("div", { class: "panel green-panel" },
    el("div", { class: "panel-title" }, "SCOPE NOTE"),
    el("div", { class: "panel-body muted", style: { fontSize: "12px" } },
      "v0.1 tournaments run rounds sequentially on this station. Cross-laboratory tournaments, leaderboards across labs, and concurrent arenas are architecture-ready (signed envelopes, event exchange) but not implemented yet — they are labeled PLANNED wherever they would appear.")));

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Tournament Manager"),
      el("div", { class: "screen-sub" }, "pair rosters into rounds and run them sequentially")),
    body));
  return null;
}

async function runTournament(t, btn) {
  btn.disabled = true;
  btn.textContent = "running…";
  try {
    const res = await api.post(`/api/tournaments/${t.id}/run`);
    toast(`tournament done — ${res.results.length} round(s)`);
    btn.disabled = false;
    btn.textContent = "open results";
    btn.onclick = () => detailModal(t);
  } catch (e) {
    btn.disabled = false;
    btn.textContent = "run all rounds";
    toast(e.message, "error");
  }
}

async function detailModal(t) {
  try {
    const { rounds } = await api.get(`/api/tournaments/${t.id}`);
    // bracket view: columns per round number
    const byRound = {};
    for (const r of rounds) (byRound[r.round_no] ||= []).push(r);
    const bracket = el("div", { style: { display: "flex", gap: "14px", overflowX: "auto" } },
      Object.entries(byRound).sort((a, b) => a[0] - b[0]).map(([rn, rs]) =>
        el("div", { style: { minWidth: "230px" } },
          el("div", { class: "panel-title" }, `ROUND ${rn}`),
          rs.map((r) => el("div", { class: "panel", style: { marginBottom: "8px" } },
            el("div", { class: "panel-body mono", style: { fontSize: "11px" } },
              el("div", {}, `${r.side_a} vs ${r.side_b}`),
              el("div", { style: { marginTop: "4px" } },
                r.status === "done"
                  ? el("span", { class: "chip green" }, `winner: ${r.result?.winner || "draw"}`)
                  : el("span", { class: "chip" }, r.status)),
              el("div", { class: "muted", style: { fontSize: "10px" } },
                JSON.stringify(r.result?.totals || {}))))))));
    openModal(`${t.name} — bracket`, el("div", {}, bracket.length ? bracket : el("div", { class: "muted" }, "no rounds")));
  } catch (e) { toast(e.message, "error"); }
}

function createModal(rosters, scenarios) {
  const nameIn = el("input", { value: "Kayock vs Tim — round robin" });
  const scenSel = el("select", {}, scenarios.map((s) => el("option", { value: s.id }, s.name)));
  const seedIn = el("input", { type: "number", value: "1847" });
  const pairWrap = el("div", {});
  const rosterOptions = () => rosters.map((r) => el("option", { value: r.id }, `${r.name} (${r.team || "?"})`));

  function addPair(a = "", b = "") {
    const aSel = el("select", {}, el("option", { value: "" }, "— purple side —"), rosterOptions());
    const bSel = el("select", {}, el("option", { value: "" }, "— orange side —"), rosterOptions());
    aSel.value = a; bSel.value = b;
    const row = el("div", { class: "form-grid", style: { borderBottom: "1px solid var(--border-idle)", paddingBottom: "8px", marginBottom: "8px" } },
      el("label", { class: "field" }, "side A (purple)", aSel),
      el("label", { class: "field" }, "side B (orange)", bSel),
      el("button", { class: "btn small danger", style: { alignSelf: "end" }, onclick: () => row.remove() }, "remove"));
    row._collect = () => ({ a: aSel.value, b: bSel.value });
    pairWrap.append(row);
  }
  addPair();

  openModal("new tournament", el("div", {},
    el("div", { class: "form-grid" },
      el("label", { class: "field" }, "name", nameIn),
      el("label", { class: "field" }, "scenario", scenSel),
      el("label", { class: "field" }, "seed", seedIn)),
    pairWrap,
    el("button", { class: "btn", onclick: () => addPair() }, "+ add round pair"),
    el("div", { class: "muted", style: { fontSize: "11px", marginTop: "8px" } },
      "Each pair becomes one match. Rosters must bind real (or explicitly mocked) endpoints. Rounds run sequentially and can take a while with real models.")), [
    el("button", { class: "btn primary", onclick: async () => {
      const pairs = [...pairWrap.children].filter((c) => c._collect).map((c) => c._collect()).filter((p) => p.a && p.b);
      if (!pairs.length) { toast("add at least one roster pair", "warn"); return; }
      try {
        await api.post("/api/tournaments", {
          name: nameIn.value, scenario_id: scenSel.value,
          config: { seed: Number(seedIn.value) || 1847 },
          pairs,
        });
        toast("tournament created"); location.reload();
      } catch (e) { toast(e.message, "error"); }
    } }, "create tournament"),
  ]);
}
