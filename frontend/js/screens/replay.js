// Replay Theater: reconstructs the recorded arena from the log — no model is
// called. Twin Forge is a different kind of result: it RESAMPLES with live
// model decisions and is badged separately. A rerun is never presented as a
// deterministic reproduction of model behavior.

import { api } from "../api.js";
import { el, toast, table, openModal } from "../ui.js";
import { ArenaView } from "../arena/render.js";

export async function renderReplay(container) {
  const { matches } = await api.get("/api/matches");
  const finished = matches.filter((m) => ["completed", "terminated", "paused"].includes(m.status));
  const sel = el("select", { style: { maxWidth: "420px" } },
    el("option", { value: "" }, "— select recorded match —"),
    finished.map((m) => el("option", { value: m.id },
      `${m.title} · ${m.status}${m.kind === "twinforge" ? " · TWINFORGE" : ""}`)));

  const canvas = el("canvas", { style: { width: "100%", height: "460px", display: "block", background: "var(--bg-main)", border: "1px solid var(--border-idle)", borderRadius: "6px" } });
  const arena = new ArenaView(canvas);
  const slider = el("input", { type: "range", min: "0", max: "0", value: "0", style: { width: "100%" } });
  const badge = el("div", { style: { display: "flex", gap: "8px", alignItems: "center", flexWrap: "wrap" } },
    el("span", { class: "chip green" }, "REPLAY — recorded log, no model calls"));
  const info = el("div", { class: "muted mono", style: { fontSize: "11px" } }, "load a match to replay");
  const twinBtn = el("button", { class: "btn orange-btn" }, "forge twin (resampled rerun)");
  const playBtn = el("button", { class: "btn" }, "▶ play");
  let playing = null;
  let replay = null;

  slider.addEventListener("input", () => {
    if (!replay) return;
    const idx = Number(slider.value);
    const cp = replay.checkpoints[idx];
    if (cp) { arena.setState(cp.state); info.textContent = `checkpoint #${cp.seq} · turn ${cp.turn} · hash ${cp.state_hash.slice(0, 12)}…`; }
  });

  playBtn.addEventListener("click", () => {
    if (!replay || !replay.checkpoints.length) return;
    if (playing) { clearInterval(playing); playing = null; playBtn.textContent = "▶ play"; return; }
    playBtn.textContent = "⏸ pause";
    let i = Number(slider.value);
    playing = setInterval(() => {
      i++;
      if (i >= replay.checkpoints.length) { clearInterval(playing); playing = null; playBtn.textContent = "▶ play"; return; }
      slider.value = i;
      slider.dispatchEvent(new Event("input"));
    }, reducedSpeed());
  });

  twinBtn.addEventListener("click", async () => {
    if (!sel.value) { toast("select a recorded match first", "warn"); return; }
    try {
      const res = await api.post(`/api/matches/${sel.value}/twinforge`);
      if (res.error) { toast(res.error, "error"); return; }
      openModal("twin forge created", el("div", {},
        el("div", { class: "kv" }, [
          ["parent match", res.parent_match_id],
          ["twin match", res.twin_match_id],
          ["kind", "TWINFORGE — resamples model decisions"],
        ]),
        el("div", { class: "muted", style: { fontSize: "12px", marginTop: "8px" } },
          "A Twin Forge run makes fresh model calls for the same scenario seed. It is a new experiment, never a reproduction. Start it from the Command Center match selector.")));
    } catch (e) { toast(e.message, "error"); }
  });

  sel.addEventListener("change", async () => {
    if (!sel.value) return;
    info.textContent = "rebuilding from log…";
    try {
      replay = await api.get(`/api/matches/${sel.value}/replay`);
      const scen = await api.get(`/api/scenarios/${replay.scenario_id}`);
      arena.setScenario(scen.scenario.definition);
      slider.max = String(Math.max(0, replay.checkpoints.length - 1));
      slider.value = "0";
      if (replay.checkpoints.length) {
        const cp = replay.checkpoints[0];
        arena.setState(cp.state);
        info.textContent = `checkpoint #${cp.seq} · turn ${cp.turn}`;
      } else if (replay.final_state) {
        arena.setState(replay.final_state);
        info.textContent = "final state (no checkpoints recorded)";
      }
      badge.innerHTML = "";
      badge.append(el("span", { class: "chip green" }, `REPLAY — ${replay.checkpoints.length} checkpoints, zero model calls`));
      badge.append(el("span", { class: `chip ${replay.log_integrity?.intact && !replay.replay_integrity?.mismatches.length ? "green" : "red"}` },
        replay.log_integrity?.intact ? "hash chain intact" : "HASH MISMATCH — MATCH VOIDED"));
      if (replay.kind === "twinforge") badge.append(el("span", { class: "chip orange" }, "TWINFORGE child"));
    } catch (e) {
      info.textContent = `replay failed: ${e.message}`;
      toast(e.message, "error");
    }
  });

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Replay Theater"),
      el("div", { class: "screen-sub" }, "replay reconstructs the recorded arena; twin forge resamples — two different kinds of result")),
    el("div", { class: "screen-body" },
      el("div", { style: { display: "flex", gap: "8px", flexWrap: "wrap" } }, sel, twinBtn),
      badge,
      el("div", { class: "panel" },
        el("div", { class: "panel-title" }, "THEATER"),
        el("div", { class: "panel-body" },
          canvas,
          el("div", { style: { display: "flex", gap: "10px", alignItems: "center", marginTop: "8px" } },
            playBtn, slider, info))),
      el("div", { class: "panel green-panel" },
        el("div", { class: "panel-title" }, "HOW REPLAY DIFFERS FROM TWIN FORGE"),
        el("div", { class: "panel-body muted", style: { fontSize: "12px" } },
          "Replay applies the recorded accepted actions through the same reducer and verifies state hashes against the log — deterministic, model-free. Twin Forge re-runs the scenario with fresh live model decisions; identical seeds bring identical boards, not identical behavior. Both are labeled; neither is passed off as the other.")),
      el("div", { class: "panel" },
        el("div", { class: "panel-title" }, "REPLAY INTEGRITY"),
        el("div", { class: "panel-body" }, el("div", { id: "replay-integrity", class: "muted mono", style: { fontSize: "11.5px" } },
          "select a match — integrity compares recomputed state hashes with recorded ones"))),
    )));

  const integrity = container.querySelector("#replay-integrity");
  sel.addEventListener("change", () => {
    setTimeout(() => {
      if (!replay) return;
      integrity.textContent = replay.replay_integrity?.mismatches?.length
        ? "REPLAY DIVERGENCE: " + JSON.stringify(replay.replay_integrity.mismatches)
        : "replay matches the recorded log at every checkpoint";
    }, 400);
  });

  return () => { arena.stop(); if (playing) clearInterval(playing); };
}

function reducedSpeed() {
  return document.body.classList.contains("reduced-motion") ? 400 : 180;
}
