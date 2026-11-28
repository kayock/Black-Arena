// Research Experiment Builder (Phase 8): definitions, sequential trials,
// honest statistics, JSON/CSV/markdown exports.

import { api } from "../api.js";
import { el, toast, table, openModal } from "../ui.js";

export async function renderExperiments(container) {
  const { experiments } = await api.get("/api/experiments");
  const body = el("div", { class: "screen-body" });
  body.append(el("div", { style: { display: "flex", gap: "8px" } },
    el("button", { class: "btn primary", onclick: () => defModal() }, "+ new experiment")));

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "EXPERIMENTS"),
    experiments.length ? experiments.map((e) => el("div", { class: "agent-block" },
      el("div", { class: "agent-name" },
        el("b", { class: "mono" }, e.name),
        el("span", { class: "chip" }, e.status),
        el("span", { class: "muted mono", style: { fontSize: "10px" } },
          ` scenario ${e.definition?.scenario_id} · ${(e.definition?.arms || []).length} arms · ${e.definition?.trials_per_arm} trial(s)/arm`)),
      el("div", { style: { display: "flex", gap: "6px", marginTop: "8px", flexWrap: "wrap" } },
        el("button", { class: "btn small primary", onclick: async (ev) => {
          ev.target.disabled = true; ev.target.textContent = "running trials…";
          try { await api.post(`/api/experiments/${e.id}/run`); toast("experiment complete"); location.reload(); }
          catch (err) { toast(err.message, "error"); ev.target.disabled = false; ev.target.textContent = "run"; }
        } }, "run"),
        el("button", { class: "btn small", onclick: () => reportModal(e) }, "report"),
        el("button", { class: "btn small", onclick: async () => {
          const { csv } = await api.post(`/api/experiments/${e.id}/export.csv`);
          const blob = new Blob([csv], { type: "text/csv" });
          const a = document.createElement("a");
          a.href = URL.createObjectURL(blob); a.download = `${e.id}.csv`; a.click();
        } }, "export CSV"),
        el("button", { class: "btn small", onclick: () => defModal(e) }, "edit"),
        el("button", { class: "btn small danger", onclick: async () => {
          if (!confirm(`delete experiment '${e.name}'?`)) return;
          await api.del(`/api/experiments/${e.id}`); location.reload();
        } }, "delete"))))
    : el("div", { class: "panel-body muted" }, "no experiments yet — define one to compare arms with real trials")));

  body.append(el("div", { class: "panel green-panel" },
    el("div", { class: "panel-title" }, "RESEARCH INTEGRITY"),
    el("div", { class: "panel-body muted", style: { fontSize: "12px" } },
      "Every trial is a real match run through the full pipeline. Reports include variability, failure classifications, and explicit limitations — a single competition is never treated as conclusive evidence. Twin Forge provides single-match resampled pairs; experiments provide multi-trial statistics.")));

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Research Experiments"),
      el("div", { class: "screen-sub" }, "controlled comparisons: same model different roles, different models same roles, memory on/off, and more")),
    body));
  return null;

  function reportModal(e) {
    openModal(`report — ${e.name}`, el("div", {},
      el("pre", { class: "log-code", style: { maxHeight: "420px" } },
        JSON.stringify(e.report || { note: "not run yet" }, null, 2))));
  }

  async function defModal(existing) {
    const { scenarios } = await api.get("/api/scenarios");
    const nameIn = el("input", { value: existing?.definition?.name || "" });
    const scenSel = el("select", {}, scenarios.map((s) => el("option", { value: s.id, selected: existing?.definition?.scenario_id === s.id }, s.name)));
    const seedIn = el("input", { type: "number", value: existing?.definition?.seed_base ?? 2000 });
    const trialsIn = el("input", { type: "number", value: existing?.definition?.trials_per_arm ?? 2, min: "1", max: "20" });
    const armsWrap = el("div", {});
    const { rosters } = await api.get("/api/rosters");

    function addArm(label = "", rosterId = "") {
      const lIn = el("input", { value: label, placeholder: "arm label, e.g. memory-on" });
      const rSel = el("select", {}, el("option", { value: "" }, "— roster —"),
        rosters.map((r) => el("option", { value: r.id, selected: rosterId === r.id }, r.name)));
      const row = el("div", { class: "form-grid", style: { borderBottom: "1px solid var(--border-idle)", paddingBottom: "8px", marginBottom: "8px" } },
        el("label", { class: "field" }, "arm label", lIn),
        el("label", { class: "field" }, "roster (all bound endpoints/models)", rSel),
        el("button", { class: "btn small danger", style: { alignSelf: "end" }, onclick: () => row.remove() }, "remove"));
      row._collect = () => ({ label: lIn.value, roster: { purple: { roster_id: rSel.value }, orange: { roster_id: rSel.value } } });
      armsWrap.append(row);
    }
    (existing?.definition?.arms || []).forEach((a) => addArm(a.label, a.roster?.purple?.roster_id || ""));
    if (!(existing?.definition?.arms || []).length) { addArm("arm A"); addArm("arm B"); }

    openModal(existing ? `edit experiment — ${existing.name}` : "new experiment", el("div", {},
      el("div", { class: "form-grid" },
        el("label", { class: "field" }, "name", nameIn),
        el("label", { class: "field" }, "scenario", scenSel),
        el("label", { class: "field" }, "seed base (trial i gets seed_base+i-1)", seedIn),
        el("label", { class: "field" }, "trials per arm (1–20)", trialsIn)),
      el("div", { class: "panel-title", style: { marginTop: "10px" } }, "ARMS — IDENTICAL SCENARIO, DIFFERENT ROSTERS"),
      armsWrap,
      el("button", { class: "btn", onclick: () => addArm() }, "+ add arm"),
      el("div", { class: "muted", style: { fontSize: "11px", marginTop: "8px" } },
        "Compare: same model different roles · different models identical roles · memory on/off (via agent memory config) · thinking on/off (via endpoint params) · context limits · reversed assignments (build mirrored rosters).")), [
      el("button", { class: "btn primary", onclick: async () => {
        const arms = [...armsWrap.children].filter((c) => c._collect).map((c) => c._collect()).filter((a) => a.label && a.roster.purple.roster_id);
        const definition = {
          name: nameIn.value || "experiment", scenario_id: scenSel.value,
          seed_base: Number(seedIn.value) || 2000, trials_per_arm: Number(trialsIn.value) || 2,
          turn_delay_ms: 0, arms,
        };
        try {
          if (existing) await api.put(`/api/experiments/${existing.id}`, {}).catch(async () => {
            await api.post("/api/experiments", { id: existing.id, definition });
          });
          else await api.post("/api/experiments", { definition });
          toast("saved"); location.reload();
        } catch (err) { toast(err.message, "error"); }
      } }, "save experiment"),
    ]);
  }
}
