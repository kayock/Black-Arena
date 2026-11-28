// Team Builder: compose rosters of agent instances bound to endpoints+models.
// A roster feeds one side of a match.

import { api } from "../api.js";
import { el, toast, table, openModal, mockChip } from "../ui.js";

export async function renderTeams(container) {
  const [{ rosters }, { agents }, { endpoints }, { teams }] = await Promise.all([
    api.get("/api/rosters"), api.get("/api/agents"), api.get("/api/endpoints"), api.get("/api/teams"),
  ]);

  const body = el("div", { class: "screen-body" });
  body.append(el("div", { style: { display: "flex", gap: "8px" } },
    el("button", { class: "btn primary", onclick: () => rosterModal(null, agents, endpoints) }, "+ new roster")));

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "ROSTERS (ONE SIDE OF A MATCH)"),
    rosters.length ? rosters.map((r) => {
      const d = r.definition || {};
      return el("div", { class: "agent-block" },
        el("div", { class: "agent-name" },
          el("b", { class: "mono" }, r.name),
          el("span", { class: `chip ${r.team === "purple" ? "purple" : r.team === "orange" ? "orange" : ""}` }, r.team || "unassigned"),
          el("span", { class: "muted mono", style: { fontSize: "10px" } }, `${(d.agents || []).length} agents`)),
        ...((d.agents || []).map((a) => el("div", { class: "muted mono", style: { fontSize: "11px", marginTop: "4px" } },
          `· ${a.display_name || a.id} — ${a.model || "no model"} @ ${a.endpoint_name || a.endpoint_id || "no endpoint"} `,
          mockChip(a.endpoint_kind, a.model)))),
        el("div", { style: { display: "flex", gap: "6px", marginTop: "8px" } },
          el("button", { class: "btn small", onclick: () => rosterModal(r, agents, endpoints) }, "edit"),
          el("button", { class: "btn small danger", onclick: async () => {
            if (!confirm(`delete roster '${r.name}'?`)) return;
            await api.del(`/api/rosters/${r.id}`); toast("deleted"); location.reload();
          } }, "delete")));
    }) : el("div", { class: "panel-body muted" }, "no rosters yet — build a team to run a match")));

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "SIDES / TEAMS"),
    table(["team", "name", "color"], teams.map((t) => [
      el("span", { class: "chip" }, t.id), t.name,
      el("span", { style: { color: t.color } }, "■"),
    ]))));

  container.append(body);
  return null;
}

function rosterModal(existing, agents, endpoints) {
  const d = existing?.definition || { agents: [] };
  const nameIn = el("input", { id: "roster-name", value: existing?.name || "" });
  const teamSel = el("select", { id: "roster-team" },
    ["purple", "orange", ""].map((t) => el("option", { value: t, selected: (existing?.team || "") === t },
      t || "unassigned")));
  const rowsWrap = el("div", {});

  function addRow(entry = {}) {
    const agentSel = el("select", {},
      el("option", { value: "" }, "— choose template —"),
      agents.map((a) => el("option", { value: a.id, selected: entry.template_id === a.id }, `${a.definition?.display_name || a.name} (${a.definition?.role})`)));
    const epSel = el("select", {},
      el("option", { value: "" }, "— endpoint —"),
      endpoints.map((e) => el("option", { value: e.id, selected: entry.endpoint_id === e.id, dataset: { kind: e.kind } }, `${e.name} [${e.kind}]`)));
    // D10 (v0.8.5): searchable model picker with MANUAL ENTRY. Discovery can
    // fail (offline endpoint, slow server); an uneditable <select> would lock
    // the operator out. The datalist suggests discovered ids; any exact
    // identifier can be typed freely.
    const modelList = el("datalist", { id: `dl_models_${Math.random().toString(36).slice(2, 8)}` });
    const modelSel = el("input", { list: modelList.id, value: entry.model || "",
                                   placeholder: "— discover or type exactly —" });
    const displayName = el("input", { value: entry.display_name || "", placeholder: "override callsign" });
    const mock = el("span", {});
    const refreshMock = () => {
      const ep = endpoints.find((e) => e.id === epSel.value);
      mock.innerHTML = "";
      if (ep) { const c = mockChip(ep.kind, modelSel.value); if (c) mock.append(c); }
    };
    const loadModels = async () => {
      modelList.innerHTML = "";
      if (!epSel.value) return;
      try {
        const { models } = await api.get(`/api/endpoints/${epSel.value}/models`);
        for (const m of models) modelList.append(el("option", { value: m.id }));
        // the stored id always remains selectable even if discovery omits it
        if (modelSel.value && ![...modelList.children].some((o) => o.value === modelSel.value)) {
          modelList.append(el("option", { value: modelSel.value }));
        }
      } catch (e) {
        toast(`model discovery failed: ${e.message} — type the exact model id instead`, "warn");
      }
      refreshMock();
    };
    epSel.addEventListener("change", loadModels);
    modelSel.addEventListener("change", refreshMock);
    loadModels();

    const row = el("div", { class: "form-grid", style: { borderBottom: "1px solid var(--border-idle)", paddingBottom: "8px", marginBottom: "8px" } },
      el("label", { class: "field" }, "agent template", agentSel),
      el("label", { class: "field" }, "display callsign", displayName),
      el("label", { class: "field" }, "endpoint", epSel),
      el("label", { class: "field" }, "model (search or type exactly)", modelSel, modelList),
      el("div", { style: { display: "flex", alignItems: "center", gap: "8px" } }, mock,
        el("button", { class: "btn small danger", onclick: () => row.remove() }, "remove")));
    row._collect = () => ({
      template_id: agentSel.value,
      display_name: displayName.value || undefined,
      endpoint_id: epSel.value,
      model: modelSel.value,
    });
    rowsWrap.append(row);
  }

  (d.agents || []).forEach((a) => addRow({ ...a }));

  const form = el("div", {},
    el("div", { class: "form-grid" },
      el("label", { class: "field" }, "roster name", nameIn),
      el("label", { class: "field" }, "side", teamSel)),
    rowsWrap,
    el("button", { class: "btn", onclick: () => addRow() }, "+ add agent slot"),
    el("div", { class: "muted", style: { fontSize: "11px", marginTop: "8px" } },
      "Multiple models per machine are supported: add several agent slots pointing at the same endpoint with different models. Mock endpoints are labeled fixtures for testing — never competitive inference."),
  );

  openModal(existing ? `edit roster — ${existing.name}` : "new roster", form, [
    el("button", { class: "btn primary", onclick: async () => {
      const agentsOut = [...rowsWrap.children].filter((c) => c._collect).map((c) => c._collect()).filter((a) => a.template_id);
      if (!agentsOut.length) { toast("add at least one agent", "warn"); return; }
      const payload = {
        name: nameIn.value || "roster",
        team: teamSel.value,
        definition: { agents: agentsOut },
      };
      try {
        if (existing) await api.put(`/api/rosters/${existing.id}`, payload);
        else await api.post("/api/rosters", payload);
        toast("roster saved");
        location.reload();
      } catch (e) { toast(e.message, "error"); }
    } }, "save roster"),
  ]);
}
