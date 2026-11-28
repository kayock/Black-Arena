// Quick Match (v0.8.6, M2 — operator independence): one screen from launch to
// a running competition. The operator does not need a terminal, a coding agent
// or an external AI assistant for routine operation:
//   pick two rosters → pick a scenario → START.
// The configuration persists across restarts (server-side settings), preflight
// runs automatically, the match starts, and the app jumps to the live Command
// Center. Rematching a finished competition is one click.

import { api, connectSSE, onArenaEvent } from "../api.js";
import { el, toast } from "../ui.js";

const PROFILE_KEY = "quick_match";

export async function renderQuickMatch(container) {
  const [{ scenarios }, { rosters }, { status: connections }, settings, seasonsRes] =
    await Promise.all([
      api.get("/api/scenarios"), api.get("/api/rosters"),
      api.get("/api/connections/status").catch(() => ({ status: [] })),
      api.get("/api/settings").catch(() => ({ settings: {} })),
      api.get("/api/seasons").catch(() => ({ seasons: [], current: "" })),
    ]);
  const currentSeason = (seasonsRes.current || "");
  const currentSeasonName = ((seasonsRes.seasons || []).find((s) => s.id === currentSeason) || {}).name;
  const profile = (settings.settings || {}).quick_match || {};

  const body = el("div", { class: "screen-body" });

  // ---------- connection status strip (Connection Center core)
  const connPanel = el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "CONNECTIONS",
      el("button", { class: "btn small", style: { marginLeft: "auto" },
        onclick: async (e) => {
          e.target.textContent = "probing…";
          try { await api.get("/api/connections/status?refresh=1"); } catch {}
          location.reload();
        } }, "re-probe all")),
    el("div", { class: "panel-body", style: { display: "flex", gap: "10px", flexWrap: "wrap" } },
      connections.length
        ? connections.map((c) => el("div", {
            class: "chip " + (c.ok ? "green" : "orange"),
            title: `${c.detail} · ${c.name} [${c.kind}]` + (c.fixture ? " · FIXTURE" : ""),
            style: { display: "inline-flex", gap: "6px" } },
            c.ok ? "⌁" : "⚠", `${c.name} `,
            el("span", { class: "muted", style: { fontSize: "10px" } },
              `${c.models ?? 0} models${c.fixture ? " · FIXTURE" : ""}`)))
        : el("span", { class: "muted" },
            "no endpoints configured yet — add one under Models & Endpoints"),
      el("a", { href: "#/endpoints", class: "btn small", style: { alignSelf: "center" } },
        "manage endpoints")));

  // ---------- quick match form
  const scenSel = el("select", { style: { width: "100%" } },
    scenarios.map((s) => el("option", { value: s.id }, `${s.name} (${s.mode})`)));
  scenSel.value = profile.scenario_id || scenSel.value || "sandbox_blank";
  const rosterOpts = (team) => rosters.filter((r) => !r.team || r.team === team)
    .map((r) => el("option", { value: r.id }, `${r.name} (${(r.definition?.agents || []).length} agents)`));
  const purpleSel = el("select", { style: { width: "100%" } },
    el("option", { value: "" }, "— purple roster —"), rosterOpts("purple"));
  const orangeSel = el("select", { style: { width: "100%" } },
    el("option", { value: "" }, "— orange roster —"), rosterOpts("orange"));
  purpleSel.value = profile.purple_roster || "";
  orangeSel.value = profile.orange_roster || "";
  const seedIn = el("input", { type: "number", value: profile.seed ?? "", placeholder: "scenario default" });
  const status = el("div", { class: "muted", style: { fontSize: "12px", minHeight: "18px" } },
    profile.last_match_id ? `last quick match: ${String(profile.last_match_id).slice(0, 14)} — rematch button below` : "ready");
  if (currentSeasonName) {
    status.append(el("div", { style: { marginTop: "4px" } },
      el("span", { class: "chip green" }, `season: ${currentSeasonName}`),
      el("span", { class: "muted", style: { fontSize: "11px" } },
        " — this competition joins the active season (manage seasons in the Trophy Room)")));
  }

  function validate() {
    if (!purpleSel.value || !orangeSel.value) {
      toast("select both a purple and an orange roster (build them in the Team Builder)", "warn");
      return null;
    }
    return {
      scenario_id: scenSel.value,
      roster: { purple: { roster_id: purpleSel.value },
                orange: { roster_id: orangeSel.value } },
      seed: seedIn.value ? Number(seedIn.value) : undefined,
    };
  }

  async function saveProfile(extra) {
    try {
      const cur = await api.get("/api/settings");
      await api.put("/api/settings", {
        quick_match: { ...(cur.settings?.quick_match || {}), ...extra,
          scenario_id: scenSel.value, purple_roster: purpleSel.value,
          orange_roster: orangeSel.value, seed: seedIn.value ? Number(seedIn.value) : null },
      });
    } catch (e) { /* settings are an enhancement, never block a match */ }
  }

  async function startMatch() {
    const payload = validate();
    if (!payload) return;
    status.textContent = "running preflight (mandatory for genuine competitions)…";
    try {
      const val = await api.post("/api/preflight", payload);
      if (!val.ready) {
        status.innerHTML = "";
        for (const c of val.checks || []) {
          status.append(el("div", { style: { fontSize: "11px" } },
            el("span", { style: { color: c.ok ? "var(--green-bright)" : "var(--crimson-bright)" } },
              c.ok ? "✓" : "✗"), " ", c.check, " — ",
            el("span", { class: "muted" }, c.detail)));
        }
        toast("preflight found problems — see the report below", "error");
        return;
      }
      status.textContent = "preflight ok — creating and starting the match…";
      const { match: m } = await api.post("/api/matches",
        { ...payload, execution_mode: "live",
          preflight_fingerprint: val.fingerprint });
      await saveProfile({ last_match_id: m.id, last_mode: "live" });
      await api.post(`/api/matches/${m.id}/start`, {});
      status.textContent = `match running: ${m.title}`;
      sessionStorage.setItem("cc_match", m.id);   // the Command Center selects it
      location.hash = "#/command";
    } catch (e) {
      status.textContent = "";
      toast(e.message, "error");
    }
  }

  async function startFixture() {
    const payload = validate();
    if (!payload) return;
    try {
      const { match: m } = await api.post("/api/matches",
        { ...payload, execution_mode: "fixture" });
      await saveProfile({ last_match_id: m.id, last_mode: "fixture" });
      await api.post(`/api/matches/${m.id}/start`, {});
      status.textContent = `fixture test running (labeled, not real AI): ${m.title}`;
      sessionStorage.setItem("cc_match", m.id);   // the Command Center selects it
      location.hash = "#/command";
    } catch (e) { toast(e.message, "error"); }
  }

  async function rematchLast() {
    if (!profile.last_match_id) { toast("no previous quick match yet", "warn"); return; }
    try {
      const { match: m } = await api.post(`/api/matches/${profile.last_match_id}/rematch`);
      await api.post(`/api/matches/${m.id}/start`, {});
      await saveProfile({ last_match_id: m.id });
      toast(`rematch started: ${m.title}`);
      location.hash = "#/command";
    } catch (e) { toast(e.message, "error"); }
  }

  body.append(connPanel,
    el("div", { class: "panel" },
      el("div", { class: "panel-title" }, "QUICK MATCH — select competitors, select arena, start"),
      el("div", { class: "panel-body" },
        el("div", { class: "form-grid" },
          el("label", { class: "field" }, "arena (scenario)", scenSel),
          el("label", { class: "field" }, "purple side", purpleSel),
          el("label", { class: "field" }, "orange side", orangeSel),
          el("label", { class: "field" }, "seed (optional, deterministic)", seedIn)),
        el("div", { style: { display: "flex", gap: "8px", marginTop: "10px", flexWrap: "wrap" } },
          el("button", { class: "btn primary", onclick: startMatch }, "▶ START LIVE COMPETITION"),
          el("button", { class: "btn", onclick: startFixture,
            title: "labeled fixture execution — mock adapters only, never counted as real AI" },
            "fixture test"),
          el("button", { class: "btn", onclick: rematchLast }, "↺ rematch last"),
          el("a", { class: "btn", href: "#/setup" }, "guided setup…")),
        status,
        el("div", { class: "muted", style: { fontSize: "11px", marginTop: "8px" } },
          "The configuration persists across restarts. Live competitions always run preflight first — this is the same mandatory integrity gate every route uses."))));

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Quick Match"),
      el("div", { class: "screen-sub" }, "launch → competitors → arena → watch → rematch — no terminal required"),
      el("a", { class: "btn", href: "#/command" }, "Command Center ▸")),
    body));
}
