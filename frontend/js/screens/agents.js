// Agent Workshop: create, edit, duplicate, import, export, delete agent
// templates. Roles are editable configuration, never hardcoded behavior.
// Memory configuration and human-approved lessons live here too.

import { api } from "../api.js";
import { el, toast, table, openModal } from "../ui.js";

export async function renderAgents(container) {
  const [{ agents }, { roles }, { lessons }] = await Promise.all([
    api.get("/api/agents"), api.get("/api/roles"), api.get("/api/lessons?all=1"),
  ]);

  const body = el("div", { class: "screen-body" });
  body.append(el("div", { style: { display: "flex", gap: "8px", flexWrap: "wrap" } },
    el("button", { class: "btn primary", onclick: () => agentModal(null, roles) }, "+ new agent template"),
    el("button", { class: "btn", onclick: () => importModal() }, "import"),
    el("button", { class: "btn", onclick: () => lessonsModal(lessons) }, "persistent lessons (memory)")));

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "AGENT TEMPLATES"),
    table(["name", "role", "verbs", "budget", "memory", "", "", "", ""],
      agents.map((a) => {
        const d = a.definition || {};
        return [
          el("b", { class: "mono" }, d.display_name || a.name),
          el("span", { class: "chip purple" }, d.role || "—"),
          el("span", { class: "muted mono", style: { fontSize: "10px" } }, (d.permitted_actions || []).length + " verbs"),
          el("span", { class: "mono muted" }, `${d.budget?.actions ?? "?"}a / ${d.budget?.tokens ?? "?"}t`),
          el("span", { class: "chip" }, memoryLabel(d.memory)),
          el("button", { class: "btn small", onclick: () => agentModal(a, roles) }, "edit"),
          el("button", { class: "btn small", onclick: async () => {
            try { await api.post(`/api/agents/${a.id}/duplicate`); toast("duplicated"); location.reload(); }
            catch (e) { toast(e.message, "error"); }
          } }, "duplicate"),
          el("button", { class: "btn small", onclick: async () => {
            const exp = await api.get(`/api/agents/${a.id}/export`);
            downloadJSON(`${a.id}.json`, exp);
          } }, "export"),
          el("button", { class: "btn small danger", onclick: async () => {
            if (!confirm(`delete template '${a.name}'?`)) return;
            try { await api.del(`/api/agents/${a.id}`); toast("deleted"); location.reload(); }
            catch (e) { toast(e.message, "error"); }
          } }, "delete"),
        ];
      }))));

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "ROLE TEMPLATES (EDITABLE CONFIGURATION — A NEW ROLE IS A JSON FILE)"),
    el("div", { class: "panel-body table-wrap" }, table(["role", "sigil", "default verbs", "skills"],
      roles.map((r) => {
        const d = r.definition || {};
        return [
          el("b", { class: "mono" }, d.name || r.id),
          el("span", { class: "muted mono" }, d.sigil || "—"),
          el("span", { class: "muted mono", style: { fontSize: "10px" } }, (d.default_permitted_actions || []).join(", ")),
          el("span", { class: "mono muted" }, JSON.stringify(d.skills || {})),
        ];
      })))));

  body.append(el("div", { class: "panel green-panel" },
    el("div", { class: "panel-title" }, "MEMORY POLICY NOTE"),
    el("div", { class: "panel-body muted", style: { fontSize: "12px" } },
      "Match-local notebooks and persistent lessons are prompt channels. Model weights are never modified by Black Arena, and every score sheet states which channel changed. Lesson capacity is an experimental variable (default 3 lines, fully configurable).")));

  container.append(body);
  return null;
}

function memoryLabel(m) {
  if (!m) return "default";
  const parts = [];
  if (m.match_local !== false) parts.push("local");
  if (m.persistent) parts.push(`persistent≤${m.max_lessons ?? "∞"}`);
  else parts.push("no persistent");
  return parts.join(" · ");
}

function agentModal(existing, roles) {
  const d = existing?.definition || {};
  const idIn = el("input", { value: d.id || "", placeholder: "auto", disabled: !!existing });
  const nameIn = el("input", { value: d.name || existing?.name || "" });
  const displayIn = el("input", { value: d.display_name || "", placeholder: "callsign, e.g. BRASS" });
  const roleSel = el("select", {}, roles.map((r) => el("option", { value: r.id, selected: (d.role || "") === r.id }, r.id)));
  const personaIn = el("textarea", { value: d.persona || "", placeholder: "who is this agent?" });
  const strategyIn = el("textarea", { value: d.strategy || "", placeholder: "strategy instructions (prompt-level)" });
  const verbsIn = el("textarea", { value: (d.permitted_actions || []).join(", "), placeholder: "inspect, move, claim, wait" });
  const actionsIn = el("input", { type: "number", value: d.budget?.actions ?? 40 });
  const tokensIn = el("input", { type: "number", value: d.budget?.tokens ?? 40000 });
  const skillsIn = el("input", { value: JSON.stringify(d.skills || {}) });
  const memLocal = el("input", { type: "checkbox", checked: d.memory?.match_local !== false });
  const memPersist = el("input", { type: "checkbox", checked: !!d.memory?.persistent });
  const memMax = el("input", { type: "number", value: d.memory?.max_lessons ?? 3 });
  const memNote = el("input", { type: "number", value: d.memory?.notebook_max_entries ?? 20 });
  const cogSel = el("select", {},
    ["reactive", "deliberative", "strategic", "investigative", "cooperative",
     "competitive", "memory_driven", "planning"].map((m) =>
      el("option", { value: m, selected: (d.cognition?.mode || "reactive") === m }, m)));
  const planFreqIn = el("input", { type: "number", value: d.cognition?.planning_frequency ?? "", placeholder: "turns between plan refreshes" });

  const form = el("div", {},
    el("div", { class: "form-grid" },
      el("label", { class: "field" }, "id", idIn),
      el("label", { class: "field" }, "name", nameIn),
      el("label", { class: "field" }, "display callsign", displayIn),
      el("label", { class: "field" }, "role preset (capabilities lease — presets, not powers)", roleSel),
      el("label", { class: "field" }, "permitted verbs (capability lease)", verbsIn),
      el("label", { class: "field" }, "action budget", actionsIn),
      el("label", { class: "field" }, "token budget", tokensIn),
      el("label", { class: "field" }, "skills JSON (discovery/defense/decoy_detection)", skillsIn),
      el("label", { class: "field", style: { gridColumn: "1 / -1" } }, "persona", personaIn),
      el("label", { class: "field", style: { gridColumn: "1 / -1" } }, "strategy instructions", strategyIn)),
    el("div", { class: "form-grid", style: { marginTop: "8px" } },
      el("label", { class: "field" }, "cognition mode (Phase 2)", cogSel),
      el("label", { class: "field" }, "planning frequency (turns)", planFreqIn)),
    el("div", { class: "form-grid", style: { marginTop: "8px" } },
      el("label", { class: "checkbox-row" }, memLocal, "match-local notebook"),
      el("label", { class: "checkbox-row" }, memPersist, "persistent lessons enabled"),
      el("label", { class: "field" }, "max persistent lessons", memMax),
      el("label", { class: "field" }, "notebook max entries", memNote)),
    el("div", { class: "muted", style: { fontSize: "11px", marginTop: "8px" } },
      "Roles are presets over capability leases, objective contracts, and information partitions. The model binding is chosen per-match in the Team Builder."),
  );

  openModal(existing ? `edit template — ${existing.name}` : "new agent template", form, [
    el("button", { class: "btn primary", onclick: async () => {
      let skills = {};
      try { skills = JSON.parse(skillsIn.value || "{}"); }
      catch (e) { toast("skills must be valid JSON", "error"); return; }
      const verbs = verbsIn.value.split(",").map((s) => s.trim()).filter(Boolean);
      if (!verbs.length) { toast("at least one permitted verb required", "error"); return; }
      const definition = {
        id: idIn.value || undefined,
        name: nameIn.value,
        display_name: displayIn.value || nameIn.value,
        role: roleSel.value,
        persona: personaIn.value,
        strategy: strategyIn.value,
        permitted_actions: verbs,
        budget: { actions: Number(actionsIn.value) || 40, tokens: Number(tokensIn.value) || 40000 },
        skills,
        memory: {
          match_local: memLocal.checked,
          persistent: memPersist.checked,
          max_lessons: memMax.value === "" ? null : Number(memMax.value),
          notebook_max_entries: Number(memNote.value) || 20,
        },
        cognition: {
          mode: cogSel.value,
          planning_frequency: planFreqIn.value === "" ? null : Number(planFreqIn.value),
        },
      };
      try {
        if (existing) await api.put(`/api/agents/${existing.id}`, { definition });
        else await api.post("/api/agents", { definition });
        toast("template saved");
        location.reload();
      } catch (e) { toast(e.message, "error"); }
    } }, "save template"),
  ]);
}

function importModal() {
  const fileIn = el("input", { type: "file", accept: ".json" });
  const form = el("div", {},
    el("label", { class: "field" }, "choose an exported agent template JSON", fileIn),
    el("div", { class: "muted", style: { fontSize: "11px" } },
      "Imported lessons arrive unapproved; a human must approve them before they reach prompts."));
  openModal("import agent template", form, [
    el("button", { class: "btn primary", onclick: async () => {
      const f = fileIn.files[0];
      if (!f) { toast("choose a file first", "warn"); return; }
      try {
        const data = JSON.parse(await f.text());
        await api.post("/api/agents/import", data);
        toast("imported");
        location.reload();
      } catch (e) { toast(e.message, "error"); }
    } }, "import"),
  ]);
}

function lessonsModal(lessons) {
  const list = el("div", {},
    lessons.length ? table(["agent", "line", "falsifier", "status", ""], lessons.map((l) => [
      el("span", { class: "mono muted" }, l.agent_id),
      l.line, el("span", { class: "muted mono", style: { fontSize: "10px" } }, l.falsifier),
      l.approved ? el("span", { class: "chip green" }, "approved") : el("span", { class: "chip" }, "unapproved"),
      el("div", { style: { display: "flex", gap: "6px" } },
        !l.approved ? el("button", { class: "btn small primary", onclick: async () => {
          await api.post(`/api/lessons/${l.id}/approve`); toast("approved — will now appear in prompts"); location.reload();
        } }, "approve") : null,
        el("button", { class: "btn small danger", onclick: async () => {
          await api.del(`/api/lessons/${l.id}`); location.reload();
        } }, "delete")),
    ])) : el("div", { class: "panel-body muted" }, "no lessons yet — lessons are human-approved scars that persist across matches"));

  const agentIn = el("input", { placeholder: "agent template id, e.g. agt_pip_hunter" });
  const lineIn = el("input", { placeholder: "lesson line (≤300 chars)" });
  const falsifierIn = el("input", { placeholder: "what would prove this wrong?" });
  const form = el("div", {},
    el("div", { class: "panel" }, el("div", { class: "panel-title" }, "EXISTING LESSONS"), list),
    el("div", { class: "form-grid", style: { marginTop: "10px" } },
      el("label", { class: "field" }, "agent template", agentIn),
      el("label", { class: "field", style: { gridColumn: "1 / -1" } }, "line", lineIn),
      el("label", { class: "field", style: { gridColumn: "1 / -1" } }, "falsifier (required)", falsifierIn)));
  openModal("persistent experience (human-approved only)", form, [
    el("button", { class: "btn primary", onclick: async () => {
      try {
        await api.post("/api/lessons", { agent_id: agentIn.value, line: lineIn.value, falsifier: falsifierIn.value });
        toast("lesson stored unapproved — approve it to activate");
        location.reload();
      } catch (e) { toast(e.message, "error"); }
    } }, "add lesson (unapproved)"),
  ]);
}

function downloadJSON(name, data) {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  URL.revokeObjectURL(a.href);
}
