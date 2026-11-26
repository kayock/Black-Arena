// Scenario Editor: duplicate-and-reshape builtin boards, edit JSON with
// server-side validation, import/export. A scenario is a versioned package.

import { api } from "../api.js";
import { el, toast, table, openModal } from "../ui.js";

export async function renderScenarios(container) {
  const [{ scenarios }, meta] = await Promise.all([
    api.get("/api/scenarios"), api.get("/api/meta"),
  ]);

  const body = el("div", { class: "screen-body" });
  body.append(el("div", { style: { display: "flex", gap: "8px" } },
    el("button", { class: "btn primary", onclick: () => importModal() }, "import scenario JSON"),
    el("button", { class: "btn", onclick: () => blankModal(meta) }, "start from blank board")));

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "SCENARIOS"),
    table(["name", "mode", "seed", "max turns", "builtin", "", "", ""],
      scenarios.map((s) => [
        el("b", { class: "mono" }, s.name),
        el("span", { class: "chip" }, s.mode),
        el("span", { class: "mono" }, String(s.definition?.seed ?? "—")),
        el("span", { class: "mono" }, String(s.definition?.max_turns ?? "—")),
        s.builtin ? el("span", { class: "chip green" }, "builtin") : el("span", { class: "muted" }, "custom"),
        el("button", { class: "btn small", onclick: () => editModal(s, meta) }, "edit"),
        el("button", { class: "btn small", onclick: async () => {
          try { await api.post(`/api/scenarios/${s.id}/duplicate`); toast("duplicated"); location.reload(); }
          catch (e) { toast(e.message, "error"); }
        } }, "duplicate"),
        s.builtin ? el("span", { class: "planned-tag" }, "protected") :
          el("button", { class: "btn small danger", onclick: async () => {
            if (!confirm(`delete scenario '${s.name}'?`)) return;
            await api.del(`/api/scenarios/${s.id}`); toast("deleted"); location.reload();
          } }, "delete"),
      ]))));

  // Phase 10: generations & proposals
  try {
    const { proposals } = await api.get("/api/proposals");
    if (proposals.length) {
      body.append(el("div", { class: "panel" },
        el("div", { class: "panel-title" }, "SELF-HARDENING — PROPOSED SCENARIO IMPROVEMENTS (human approval required)"),
        el("div", { class: "panel-body" }, proposals.slice(0, 12).map((pr) => el("div", { class: "agent-block" },
          el("div", { class: "agent-name" },
            el("span", { class: "chip" }, pr.scenario_id || "—"),
            el("span", { class: "chip " + (pr.status === "applied" ? "green" : pr.status === "rejected" ? "red" : "") }, pr.status),
            el("span", { class: "muted mono", style: { fontSize: "10px" } }, ` source: ${pr.source} · match ${pr.source_match_id || "—"}`)),
          el("div", { style: { fontSize: "12px", marginTop: "4px" } }, pr.proposal),
          pr.status === "pending" ? el("div", { style: { display: "flex", gap: "6px", marginTop: "6px" } },
            el("button", { class: "btn small primary", onclick: async () => {
              try { const r = await api.post(`/api/proposals/${pr.id}/approve`, {});
                    toast(`generation ${r.generation} created: ${r.scenario_id}`); location.reload(); }
              catch (e) { toast(e.message, "error"); }
            } }, "approve → new generation"),
            el("button", { class: "btn small danger", onclick: async () => {
              await api.post(`/api/proposals/${pr.id}/reject`, {}); location.reload();
            } }, "reject")) : null)))));
    }
  } catch (e) { /* proposals table may not exist yet */ }

  body.append(el("div", { class: "panel green-panel" },
    el("div", { class: "panel-title" }, "MODES"),
    el("div", { class: "panel-body table-wrap" }, table(["mode", "status", "description"],
      meta.modes.map((m) => [
        el("b", { class: "mono" }, m.name),
        m.planned ? el("span", { class: "planned-tag" }, "PLANNED — not in v0.1") : el("span", { class: "chip green" }, "implemented"),
        el("span", { class: "muted", style: { fontSize: "11px" } }, m.description)])))));

  container.append(body);
  return null;
}

function editModal(s, meta) {
  const nameIn = el("input", { value: s.name, style: { width: "100%" } });
  const jsonIn = el("textarea", { style: { minHeight: "340px", fontFamily: "var(--mono)", fontSize: "11.5px" } });
  jsonIn.value = JSON.stringify(s.definition, null, 2);
  const validateBtn = el("button", { class: "btn" }, "validate");
  const status = el("span", { class: "muted mono", style: { fontSize: "11px" } }, "unvalidated edits");

  validateBtn.addEventListener("click", async () => {
    try {
      const doc = JSON.parse(jsonIn.value);
      await api.post(`/api/scenarios/${s.id}/validate`, { definition: doc });
      status.textContent = "✔ valid";
      status.style.color = "var(--green-bright)";
    } catch (e) {
      status.textContent = `✘ ${e.message}`;
      status.style.color = "var(--crimson-bright)";
    }
  });

  const form = el("div", {},
    el("label", { class: "field" }, "name", nameIn),
    el("label", { class: "field" }, "definition (JSON package)", jsonIn),
    el("div", { style: { display: "flex", gap: "10px", alignItems: "center", marginTop: "6px" } }, validateBtn, status),
    el("div", { class: "muted", style: { fontSize: "11px", marginTop: "8px" } },
      `Modes available: ${meta.modes.filter((m) => !m.planned).map((m) => m.id).join(", ")}. Objective types: ${Object.keys(meta.objective_types).join(", ")}. The validator refuses unfair or malformed boards before a match can start.`),
  );
  openModal(`edit scenario — ${s.name}`, form, [
    el("button", { class: "btn", onclick: async () => {
      const blob = new Blob([jsonIn.value], { type: "application/json" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `${s.id}.json`;
      a.click();
    } }, "export to file"),
    el("button", { class: "btn primary", onclick: async () => {
      try {
        const doc = JSON.parse(jsonIn.value);
        await api.put(`/api/scenarios/${s.id}`, { definition: doc, name: nameIn.value });
        toast("scenario saved");
        location.reload();
      } catch (e) { toast(e.message, "error"); }
    } }, "save scenario"),
  ]);
}

function importModal() {
  const fileIn = el("input", { type: "file", accept: ".json" });
  openModal("import scenario", el("label", { class: "field" }, "scenario JSON package", fileIn), [
    el("button", { class: "btn primary", onclick: async () => {
      const f = fileIn.files[0];
      if (!f) { toast("choose a file", "warn"); return; }
      try {
        const doc = JSON.parse(await f.text());
        await api.post("/api/scenarios/import", { scenario: doc });
        toast("imported"); location.reload();
      } catch (e) { toast(e.message, "error"); }
    } }, "import"),
  ]);
}

function blankModal(meta) {
  const nameIn = el("input", { value: "My research board" });
  const modeSel = el("select", {}, meta.modes.filter((m) => !m.planned).map((m) => el("option", { value: m.id }, m.name)));
  const seedIn = el("input", { type: "number", value: "42" });
  openModal("blank board", el("div", { class: "form-grid" },
    el("label", { class: "field" }, "name", nameIn),
    el("label", { class: "field" }, "mode", modeSel),
    el("label", { class: "field" }, "seed", seedIn)), [
    el("button", { class: "btn primary", onclick: async () => {
      try {
        const { scenario } = await api.post("/api/scenarios", {
          definition: {
            id: nameIn.value.toLowerCase().replace(/[^a-z0-9_\-]+/g, "_").slice(0, 40) || "board",
            name: nameIn.value, mode: modeSel.value, seed: Number(seedIn.value) || 1,
            max_turns: 20,
            world: {
              locations: [
                { id: "room_a", name: "Room A", connections: ["room_b"] },
                { id: "room_b", name: "Room B", connections: ["room_a"] },
              ],
              artifacts: [{
                id: "intel_1", kind: "intelligence", label: "Sample intel",
                owner_team: "purple", location: "room_a", visibility: "hidden",
                authentic: true, value: 10, content: "Replace me.",
              }],
            },
            teams: { purple: { name: "Purple" }, orange: { name: "Orange" } },
            agents: [
              { id: "p1", team: "purple", role: "wildcard", start_location: "room_a",
                permitted_actions: ["inspect", "move", "claim", "wait"],
                budget: { actions: 30, tokens: 30000 } },
              { id: "o1", team: "orange", role: "wildcard", start_location: "room_b",
                permitted_actions: ["inspect", "move", "claim", "wait"],
                budget: { actions: 30, tokens: 30000 } },
            ],
            objectives: [{ id: "obj1", type: "capture_artifact", owner: "orange",
              target: "intel_1", points: 20, description: "capture the sample intel" }],
          },
        });
        toast("board created — edit it next");
        location.reload();
      } catch (e) { toast(e.message, "error"); }
    } }, "create"),
  ]);
}
