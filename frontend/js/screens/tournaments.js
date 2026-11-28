// Tournament Manager (v0.8.5, D8/D9): deterministic bracket generation,
// asynchronous background progression, authoritative standings.
//
// The backend runs matches one at a time in a worker thread — creating and
// starting a tournament never blocks the UI. This screen polls the tournament
// state while a worker is active and shows each round's authoritative winner
// (from the match record, never from score sums).

import { api } from "../api.js";
import { openModal, el, toast, table, statusChip } from "../ui.js";

const ACTIVE_STATUSES = ["created", "running", "partial"];

export async function renderTournaments(container) {
  const [{ tournaments, supported_formats }, { rosters }, { scenarios }] =
    await Promise.all([
      api.get("/api/tournaments"), api.get("/api/rosters"), api.get("/api/scenarios"),
    ]);

  const body = el("div", { class: "screen-body" });
  body.append(el("div", { style: { display: "flex", gap: "8px" } },
    el("button", { class: "btn primary", onclick: () => createModal(rosters, scenarios, supported_formats) }, "+ new tournament")));

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "TOURNAMENTS"),
    tournaments.length ? tournaments.map((t) => {
      const active = ACTIVE_STATUSES.includes(t.status);
      const runLabel = t.status === "partial" ? "resume pending rounds"
        : (t.status === "done" ? "re-run (resumes completed)" : "run tournament");
      return el("div", { class: "agent-block" },
        el("div", { class: "agent-name" },
          el("b", { class: "mono" }, t.name),
          el("span", { class: "chip" }, t.scenario_id),
          el("span", { class: "chip" }, (t.config || {}).format || "round_robin"),
          statusChip(t.status)),
        el("div", { style: { marginTop: "8px", display: "flex", gap: "6px", flexWrap: "wrap" } },
          el("button", { class: "btn small primary", onclick: (e) => runTournament(t, e.target) }, runLabel),
          el("button", { class: "btn small", onclick: () => detailModal(t) }, "bracket & standings"),
          el("button", { class: "btn small danger", onclick: async () => {
            if (!confirm(`delete tournament '${t.name}'?`)) return;
            await api.del(`/api/tournaments/${t.id}`); toast("deleted"); location.reload();
          } }, "delete")));
    }) : el("div", { class: "panel-body muted" }, "no tournaments yet")));

  body.append(el("div", { class: "panel green-panel" },
    el("div", { class: "panel-title" }, "HOW TOURNAMENTS RUN"),
    el("div", { class: "panel-body muted", style: { fontSize: "12px" } },
      "Matches progress one at a time in a background worker — you can navigate away and come back; completed rounds are preserved and a tournament left unfinished (e.g. by a restart) resumes from its completed rounds. A round is marked complete only after its match reaches an authoritative terminal state, and the winner is the match's verified winner — never a score comparison. Cross-laboratory tournaments remain PLANNED (signed envelopes are architecture-ready but not implemented).")));

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Tournament Manager"),
      el("div", { class: "screen-sub" }, "generate a bracket, run it unattended, watch standings build from authoritative results")),
    body));
  return null;
}

async function runTournament(t, btn) {
  btn.disabled = true;
  btn.textContent = "starting…";
  try {
    const res = await api.post(`/api/tournaments/${t.id}/run`);
    toast(`tournament worker ${res.worker} — ${res.rounds_pending} round(s) pending, `
      + `${res.rounds_total} total; watch the bracket`);
    btn.disabled = false;
    btn.textContent = "bracket & standings";
    btn.onclick = () => detailModal(t);
    detailModal(t);
  } catch (e) {
    btn.disabled = false;
    btn.textContent = "run tournament";
    toast(e.message, "error");
  }
}

const ROUND_CHIP = {
  done: ["green", "complete"],
  bye: ["", "bye"],
  running: ["orange", "running"],
  pending: ["", "pending"],
  error: ["orange", "error — see note"],
};

async function detailModal(t) {
  try {
    const { rounds, standings } = await api.get(`/api/tournaments/${t.id}`);
    const byRound = {};
    for (const r of rounds) (byRound[r.round_no] ||= []).push(r);
    const bracket = el("div", { style: { display: "flex", gap: "14px", overflowX: "auto" } },
      Object.entries(byRound).sort((a, b) => a[0] - b[0]).map(([rn, rs]) =>
        el("div", { style: { minWidth: "230px" } },
          el("div", { class: "panel-title" }, `ROUND ${rn} (${rs[0]?.phase || ""})`),
          rs.map((r) => {
            const [chipCls, chipTxt] = ROUND_CHIP[r.status] || ["", r.status];
            const res_ = r.result || {};
            const winnerSide = res_.winner_side;
            return el("div", { class: "panel", style: { marginBottom: "8px" } },
              el("div", { class: "panel-body mono", style: { fontSize: "11px" } },
                el("div", {}, `${r.side_a || "(bye)"} vs ${r.side_b || "(bye)"}`),
                el("div", { style: { marginTop: "4px" } },
                  el("span", { class: `chip ${chipCls}` }, chipTxt),
                  winnerSide ? el("span", { class: "chip green", style: { marginLeft: "6px" } },
                    `winner: ${winnerSide}`) : null),
                res_.error || res_.note
                  ? el("div", { class: "muted", style: { fontSize: "10px" } }, res_.error || res_.note)
                  : null,
                res_.totals && Object.keys(res_.totals).length
                  ? el("div", { class: "muted", style: { fontSize: "10px" } },
                    `totals ${JSON.stringify(res_.totals)} (displayed, never decisive)`)
                  : null,
                r.match_id ? el("div", { class: "muted", style: { fontSize: "10px" } },
                  `match ${r.match_id.slice(0, 14)}`) : null));
          }))));
    const standingsPanel = el("div", { class: "panel", style: { marginTop: "10px" } },
      el("div", { class: "panel-title" }, "STANDINGS (authoritative results only)"),
      standings && standings.length
        ? table(["competitor", "played", "wins", "draws", "byes", "points"],
          standings.map((s) => [el("b", { class: "mono" }, s.roster), s.played,
            s.wins, s.draws, s.byes || 0, s.points]))
        : el("div", { class: "panel-body muted" }, "no completed matches yet"));

    const bracketHolder = el("div", {}, bracket);
    const standingsHolder = el("div", {}, standingsPanel);
    const bodyEl = el("div", {}, bracketHolder, standingsHolder,
      el("div", { class: "muted", style: { fontSize: "11px", marginTop: "8px" } },
        "This view polls every 3 seconds while the tournament is active."));
    const { close } = openModal(`${t.name} — bracket & standings`, bodyEl);
    // live progression: poll while the modal is open and the tournament active
    const timer = setInterval(async () => {
      if (!document.body.contains(bodyEl)) { clearInterval(timer); return; }
      try {
        const fresh = await api.get(`/api/tournaments/${t.id}`);
        // ALWAYS render the fetched state first: the transition to a terminal
        // status happens server-side between polls, and stopping without a
        // final render would leave the operator staring at stale "pending"
        // rounds instead of the actual outcome.
        bracketHolder.replaceChildren(bracketNode(fresh.rounds));
        standingsHolder.replaceChildren(standingsPanelNode(fresh.standings));
        if (!ACTIVE_STATUSES.includes((fresh.tournament || {}).status)) {
          clearInterval(timer);        // terminal state reached — outcome shown
        }
      } catch (e) { clearInterval(timer); }
    }, 3000);
    window.addEventListener("hashchange", () => clearInterval(timer), { once: true });
  } catch (e) { toast(e.message, "error"); }
}

function bracketNode(rounds) {
  const byRound = {};
  for (const r of rounds) (byRound[r.round_no] ||= []).push(r);
  return el("div", { class: "panel", style: { display: "flex", gap: "14px", overflowX: "auto" } },
    Object.entries(byRound).sort((a, b) => a[0] - b[0]).map(([rn, rs]) =>
      el("div", { style: { minWidth: "230px" } },
        el("div", { class: "panel-title" }, `ROUND ${rn} (${rs[0]?.phase || ""})`),
        rs.map((r) => {
          const [chipCls, chipTxt] = ROUND_CHIP[r.status] || ["", r.status];
          const res_ = r.result || {};
          return el("div", { class: "panel", style: { marginBottom: "8px" } },
            el("div", { class: "panel-body mono", style: { fontSize: "11px" } },
              el("div", {}, `${r.side_a || "(bye)"} vs ${r.side_b || "(bye)"}`),
              el("div", { style: { marginTop: "4px" } },
                el("span", { class: `chip ${chipCls}` }, chipTxt),
                res_.winner_side ? el("span", { class: "chip green", style: { marginLeft: "6px" } },
                  `winner: ${res_.winner_side}`) : null),
              r.match_id ? el("div", { class: "muted", style: { fontSize: "10px" } },
                `match ${r.match_id.slice(0, 14)}`) : null));
        }))));
}

function standingsPanelNode(standings) {
  return el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "STANDINGS (authoritative results only)"),
    standings && standings.length
      ? table(["competitor", "played", "wins", "draws", "byes", "points"],
        standings.map((s) => [el("b", { class: "mono" }, s.roster), s.played,
          s.wins, s.draws, s.byes || 0, s.points]))
      : el("div", { class: "panel-body muted" }, "no completed matches yet"));
}

function createModal(rosters, scenarios, supportedFormats) {
  const nameIn = el("input", { value: "Championship — Kayock vs Tim" });
  const scenSel = el("select", {}, scenarios.map((s) => el("option", { value: s.id }, `${s.name} (${s.mode})`)));
  const fmtSel = el("select", {}, (supportedFormats || []).map((f) =>
    el("option", { value: f.id, disabled: !f.implemented },
      f.name + (f.implemented ? "" : " (planned — not implemented)"))));
  const seedIn = el("input", { type: "number", value: "1847" });
  const repeatsIn = el("input", { type: "number", value: "3", min: "1", max: "20" });
  const modeSel = el("select", {},
    el("option", { value: "" }, "auto (classified from rosters)"),
    el("option", { value: "live" }, "live AI competition"),
    el("option", { value: "fixture" }, "fixture testing (labeled, not real AI)"),
    el("option", { value: "mixed" }, "mixed"));
  const compWrap = el("div", {});
  const picked = new Set();

  function rosterPicker() {
    const sel = el("select", {}, el("option", { value: "" }, "— add competitor (roster) —"),
      rosters.map((r) => el("option", { value: r.id }, `${r.name} (${r.team || "?"})`)));
    sel.addEventListener("change", () => {
      if (!sel.value || picked.has(sel.value)) return;
      const rosterId = sel.value;
      picked.add(rosterId);
      const r = rosters.find((x) => x.id === rosterId);
      const row = el("div", { class: "chip", style: { display: "inline-flex", gap: "6px", alignItems: "center", margin: "2px" } },
        el("span", {}, r.name), el("span", { class: "muted", style: { fontSize: "10px" } }, "×"));
      row.style.cursor = "pointer";
      row.title = "click to remove";
      row.addEventListener("click", () => { picked.delete(rosterId); row.remove(); });
      compWrap.append(row);
      sel.value = "";
    });
    return sel;
  }

  const fmtNote = el("div", { class: "muted", style: { fontSize: "11px" } }, "");

  function describeFormat(fid) {
    const f = (supportedFormats || []).find((x) => x.id === fid);
    fmtNote.textContent = f ? `${f.name}: ${f.description}` : "";
  }
  fmtSel.addEventListener("change", () => describeFormat(fmtSel.value));
  describeFormat(fmtSel.value);

  openModal("new tournament", el("div", {},
    el("div", { class: "form-grid" },
      el("label", { class: "field" }, "name", nameIn),
      el("label", { class: "field" }, "scenario", scenSel),
      el("label", { class: "field" }, "format", fmtSel),
      el("label", { class: "field" }, "seed (deterministic brackets)", seedIn),
      el("label", { class: "field" }, "repeats (repeated/architecture formats)", repeatsIn),
      el("label", { class: "field" }, "execution mode", modeSel)),
    fmtNote,
    el("div", { class: "field", style: { marginTop: "8px" } },
      el("div", { class: "muted", style: { fontSize: "11px", marginBottom: "4px" } },
        "competitors — pick rosters in bracket-seed order (first pick gets the head bye):"),
      rosterPicker(), compWrap),
    el("div", { class: "muted", style: { fontSize: "11px", marginTop: "8px" } },
      "Rosters must bind real (or explicitly declared fixture) endpoints with discovered or manually typed model ids. Every match passes the same integrity validation as any other competition.")), [
    el("button", { class: "btn primary", onclick: async () => {
      const competitors = [...picked];
      if (competitors.length < 2) { toast("add at least two rosters as competitors", "warn"); return; }
      try {
        const res = await api.post("/api/tournaments", {
          name: nameIn.value, scenario_id: scenSel.value,
          format: fmtSel.value,
          competitors,
          config: { seed: Number(seedIn.value) || 1847,
                    repeats: Number(repeatsIn.value) || 3,
                    execution_mode: modeSel.value || undefined },
        });
        toast(`tournament created — ${res.rounds_generated} round(s) generated`);
        location.reload();
      } catch (e) { toast(e.message, "error"); }
    } }, "generate bracket"),
  ]);
}
