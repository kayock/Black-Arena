// Trophy Room (v0.9.5, M4): careers, championships and achievements —
// everything derived at query time from the Witness record. Fixture
// competitions never appear here; identities are stable model identifiers.

import { api } from "../api.js";
import { el, table, toast } from "../ui.js";

export async function renderTrophy(container) {
  const body = el("div", { class: "screen-body" });
  let data, seasonsData;
  try {
    [data, seasonsData] = await Promise.all([
      api.get("/api/career"),
      api.get("/api/seasons").catch(() => ({ seasons: [], current: "" })),
    ]);
  } catch (e) {
    body.append(el("div", { class: "panel panel-body muted" }, `career records unavailable: ${e.message}`));
    container.append(el("div", { class: "screen" }, el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Trophy Room")), body));
    return;
  }

  const { models, champions, achievements } = data;

  // ---------- seasons (M5): create → compete → close → standings forever
  renderSeasonsPanel(body, seasonsData || { seasons: [], current: "" });

  // ---------- champions
  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "CHAMPIONS (verified tournament finals)"),
    champions.length
      ? el("div", { class: "panel-body", style: { display: "flex", flexDirection: "column", gap: "8px" } },
        champions.map((c) => el("div", { class: "agent-block" },
          el("div", { class: "agent-name" },
            "🏆 ", el("b", { class: "mono" }, c.champion),
            el("span", { class: "chip" }, c.format || ""),
            c.declared ? el("span", { class: "chip purple" }, "declared championship") : null),
          el("div", { class: "muted", style: { fontSize: "11px" } },
            `${c.tournament} — ${c.evidence}`))))
      : el("div", { class: "panel-body muted" },
          "no verified championships yet — win an elimination tournament final (or declare one in the tournament config) and it is recorded here from the authoritative result")));

  // ---------- career leaderboard (models)
  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "CAREER RECORDS (stable model identities — fixture competitions excluded)"),
    models.length
      ? table(["model", "matches", "wins", "losses", "draws", "self-play", "win rate", "endpoints"],
        models.map((m) => [el("b", { class: "mono" }, m.model), m.matches, m.wins,
          m.losses, m.draws, m.self_play || 0,
          m.win_rate != null ? `${Math.round(m.win_rate * 100)}%` : "—",
          el("span", { class: "muted", style: { fontSize: "10px" } }, m.endpoints.join(", "))]))
      : el("div", { class: "panel-body muted" },
          "no completed genuine competitions yet — run a LIVE match (fixture tests never count toward careers)")));

  // ---------- achievements gallery
  const EARNED = new Set((achievements || []).map((a) => a.id + ":" + a.holder));
  const CATALOG = [
    { id: "first_blood", name: "First Blood", icon: "🩸", desc: "first verified competition win" },
    { id: "iron_mind", name: "Iron Mind", icon: "🛡", desc: "5+ validated actions, zero rejections in one competition" },
    { id: "streak_3", name: "Undefeated Streak", icon: "🔥", desc: "3+ consecutive verified wins" },
    { id: "marathoner", name: "Marathoner", icon: "🏃", desc: "20+ turns of verified competition" },
    { id: "champion", name: "Champion", icon: "🏆", desc: "won a tournament final (authoritative result)" },
  ];
  const earnedBy = {};
  for (const a of achievements || []) (earnedBy[a.id] ||= []).push(a);

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "ACHIEVEMENTS (rule-based, evidence cited — nothing honorary)"),
    el("div", { class: "panel-body", style: { display: "flex", gap: "10px", flexWrap: "wrap" } },
      CATALOG.map((c) => {
        const earned = earnedBy[c.id] || [];
        return el("div", {
          class: "agent-block",
          style: { minWidth: "220px", flex: "1 1 220px", opacity: earned.length ? "1" : "0.45" },
          title: earned.map((a) => `${a.holder}: ${a.detail}`).join("\n") || "not yet earned",
        },
          el("div", { class: "agent-name" },
            c.icon, " ", el("b", {}, c.name),
            el("span", { class: `chip ${earned.length ? "green" : ""}` },
              earned.length ? `earned ×${earned.length}` : "locked")),
          el("div", { class: "muted", style: { fontSize: "11px" } }, c.desc),
          earned.length
            ? el("div", { style: { marginTop: "6px", fontSize: "11px" } },
              earned.slice(0, 3).map((a) => el("div", { class: "mono muted" },
                `· ${a.holder}${a.match_id ? ` — ${a.match_id.slice(0, 12)}` : ""}`)))
            : null);
      }))));

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Trophy Room"),
      el("div", { class: "screen-sub" }, "careers, championships and achievements from the verified record")),
    body));
}

// ---------------------------------------------------------------- seasons
function renderSeasonsPanel(body, seasonsData) {
  const listWrap = el("div", { style: { display: "flex", flexDirection: "column", gap: "8px" } });
  const nameIn = el("input", { placeholder: "e.g. Autumn League 2026", style: { maxWidth: "260px" } });
  const noteIn = el("input", { placeholder: "optional note", style: { maxWidth: "260px" } });

  function refresh() {
    api.get("/api/seasons").then((sd) => {
      listWrap.innerHTML = "";
      const current = sd.current || "";
      if (!(sd.seasons || []).length) {
        listWrap.append(el("div", { class: "muted", style: { fontSize: "12px" } },
          "no seasons yet — create one; new competitions join the active season automatically"));
      }
      for (const s of sd.seasons || []) {
        const isCurrent = s.id === current;
        const closed = !!s.ends_at;
        const head = el("div", { class: "agent-block" });
        head.append(el("div", { class: "agent-name" },
          el("b", { class: "mono" }, s.name),
          isCurrent ? el("span", { class: "chip green" }, "active — new competitions join this") :
            closed ? el("span", { class: "chip" }, "closed") : el("span", { class: "chip" }, "open"),
          el("span", { class: "muted", style: { fontSize: "11px" } },
            ` matches ${s.matches?.total ?? 0} (${s.matches?.live ?? 0} live, ${s.matches?.fixtures ?? 0} fixture) · tournaments ${s.tournaments?.total ?? 0}`)));
        const actions = el("div", { style: { display: "flex", gap: "6px", flexWrap: "wrap", marginTop: "6px" } });
        if (!isCurrent && !closed) {
          actions.append(el("button", { class: "btn small primary", onclick: async () => {
            await api.put("/api/settings", { current_season: s.id });
            toast(`'${s.name}' is now the active season`); refresh();
          } }, "make active"));
        }
        if (!closed) {
          // any open season can be closed — including the active one;
          // closing freezes nothing, standings stay derivable forever
          actions.append(el("button", { class: "btn small", onclick: async () => {
            await api.post(`/api/seasons/${s.id}/close`);
            toast(`season '${s.name}' closed — standings are preserved`); refresh();
          } }, "close season"));
        }
        if (closed) actions.append(el("span", { class: "chip" }, `closed ${String(s.ends_at).slice(0, 16)}`));
        actions.append(el("button", { class: "btn small", onclick: async (e) => {
          const btn = e.target;
          btn.disabled = true;
          try {
            const { standings } = await api.get(`/api/seasons/${s.id}/standings`);
            const old = head.querySelector(".season-standings");
            if (old) { old.remove(); btn.disabled = false; return; }
            head.append(el("div", { class: "season-standings", style: { marginTop: "8px" } },
              standings.length
                ? table(["model (stable identity)", "matches", "wins", "losses", "draws", "self-play", "points"],
                  standings.map((r) => [el("b", { class: "mono" }, r.model), r.matches,
                    r.wins, r.losses, r.draws, r.self_play || 0, r.points]))
                : el("div", { class: "muted", style: { fontSize: "11px" } },
                  "no completed genuine competitions in this season yet (fixture tests never count)")));
          } catch (err) { toast(err.message, "error"); }
          btn.disabled = false;
        } }, "standings"));
        head.append(actions);
        listWrap.append(head);
      }
    }).catch(() => {});
  }

  const createBtn = el("button", { class: "btn primary", onclick: async () => {
    if (!nameIn.value.trim()) { toast("season name required", "warn"); return; }
    try {
      await api.post("/api/seasons", { name: nameIn.value, note: noteIn.value });
      const sd = await api.get("/api/seasons");
      const newest = (sd.seasons || []).filter((s) => s.name === nameIn.value.trim());
      if (newest.length) await api.put("/api/settings", { current_season: newest[newest.length - 1].id });
      nameIn.value = ""; noteIn.value = "";
      toast("season created and set active");
      refresh();
    } catch (e) { toast(e.message, "error"); }
  } }, "+ create season & make active");

  body.append(el("div", { class: "panel green-panel" },
    el("div", { class: "panel-title" }, "SEASONS (organizational only — they never alter scoring or validation)"),
    el("div", { class: "panel-body" },
      el("div", { style: { display: "flex", gap: "8px", flexWrap: "wrap", alignItems: "center" } },
        nameIn, noteIn, createBtn),
      el("div", { class: "muted", style: { fontSize: "11px", margin: "6px 0 10px" } },
        "New matches, rematches and tournaments join the ACTIVE season automatically (stamped on the record, outside the validated configuration). Closing a season freezes nothing — standings are always derived from the record."),
      listWrap)));
  refresh();
}
