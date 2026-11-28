// Native Swarm Command (v0.7): build hierarchical/decentralized/commander/
// council swarms as a single competitive faction.
// v0.8.1: use element references (not document.getElementById) before the
// screen is attached; persist blueprint locally so layout survives reloads.
import { api } from "../api.js";
import { el, toast } from "../ui.js";

const STORAGE_KEY = "black_arena_swarm_blueprint_v1";

export async function renderSwarm(container) {
  const { endpoints } = await api.get("/api/endpoints");
  const { agents } = await api.get("/api/agents");
  const body = el("div", { class: "screen-body" });

  const topologySelect = el("select", { id: "sw-topology", class: "input" },
    ["hierarchical", "decentralized", "commander", "specialist", "council"]
      .map((t) => el("option", { value: t }, t)));
  const nameInput = el("input", { id: "sw-name", placeholder: "swarm name", class: "input" });
  const sharedInput = el("input", { type: "checkbox", id: "sw-shared", checked: true });
  const countInput = el("input", { id: "sw-count", type: "number", min: 1, max: 12, value: 3,
                                   class: "input", style: { width: "70px" } });
  const nodesBox = el("div", { id: "sw-nodes", style: { marginTop: "10px" } });
  const jsonPre = el("pre", { class: "log-code", id: "sw-json", style: { minHeight: "80px" } }, "{}");

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "SWARM BLUEPRINT"),
    el("div", { class: "panel-body" },
      el("div", { class: "field-row" },
        topologySelect,
        nameInput,
        el("label", { class: "mono", style: { fontSize: "12px" } },
          sharedInput, " shared synthetic memory"),
        countInput),
      nodesBox,
      el("div", { style: { marginTop: "10px", display: "flex", gap: "8px", flexWrap: "wrap" } },
        el("button", { class: "btn primary", onclick: () => renderNodes() }, "layout agents"),
        el("button", { class: "btn", onclick: () => {
          const n = Math.min(12, (parseInt(countInput.value, 10) || 1) + 1);
          countInput.value = String(n);
          renderNodes();
        } }, "+ agent"),
        el("button", { class: "btn", onclick: () => {
          const n = Math.max(1, (parseInt(countInput.value, 10) || 1) - 1);
          countInput.value = String(n);
          renderNodes();
        } }, "− agent"),
        el("button", { class: "btn", onclick: saveBlueprint }, "save blueprint"),
        el("button", { class: "btn", onclick: () => { loadBlueprint(); renderNodes(); toast("blueprint reloaded"); } },
          "reload blueprint")),
      el("div", { class: "muted", style: { fontSize: "11px", marginTop: "8px" } },
        "Members may share one inference endpoint while keeping distinct identities, ",
        "memories, objectives and permitted information. Heterogeneous models are supported."))));

  function nodeRow(i, preset) {
    const roleLabel = i === 0 ? "commander" : `specialist ${i}`;
    return el("div", { class: "field-row", style: { marginTop: "6px" }, "data-sw-idx": String(i) },
      el("span", { class: `chip ${i === 0 ? "purple" : "orange"}`, style: { width: "84px" } },
        roleLabel),
      el("input", { class: "input sw-agent", placeholder: `template id (e.g. ${agents[0]?.id || ""})`,
                   value: (preset && preset.template_id) ||
                          agents[i % Math.max(1, agents.length)]?.id || "" }),
      el("input", { class: "input sw-ep", placeholder: "endpoint id",
                   value: (preset && preset.endpoint_id) || endpoints[0]?.id || "" }),
      el("input", { class: "input sw-model", placeholder: "model tag", style: { width: "110px" },
                   value: (preset && preset.model) || "" }));
  }

  function currentPresets() {
    return [...nodesBox.querySelectorAll(".field-row")].map((row) => ({
      template_id: row.querySelector(".sw-agent")?.value || "",
      endpoint_id: row.querySelector(".sw-ep")?.value || "",
      model: row.querySelector(".sw-model")?.value || "",
    }));
  }

  function renderNodes() {
    // Scope to the in-memory nodesBox — never require document attachment first.
    const n = Math.max(1, Math.min(12, parseInt(countInput.value, 10) || 3));
    countInput.value = String(n);
    const keep = currentPresets();
    nodesBox.innerHTML = "";
    for (let i = 0; i < n; i++) nodesBox.append(nodeRow(i, keep[i]));
  }

  function buildRoster() {
    const topology = topologySelect.value;
    const shared = sharedInput.checked;
    const key = (nameInput.value || "swarm").replace(/\s+/g, "_");
    const swarmAgents = [...nodesBox.querySelectorAll(".field-row")].map((row, i) => ({
      template_id: row.querySelector(".sw-agent").value,
      id: `sw_${i + 1}`,
      endpoint_id: row.querySelector(".sw-ep").value,
      model: row.querySelector(".sw-model").value,
      swarm: { topology: i === 0 ? topology : "specialist", shared_memory: shared,
               key, role: i === 0 ? "commander" : "specialist" },
    }));
    return { purple: { swarm: { topology, shared_memory: shared, name: key }, agents: swarmAgents } };
  }

  function saveBlueprint() {
    const blueprint = {
      topology: topologySelect.value,
      name: nameInput.value,
      shared: sharedInput.checked,
      count: parseInt(countInput.value, 10) || 3,
      agents: currentPresets(),
      roster: buildRoster(),
    };
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(blueprint));
      jsonPre.textContent = JSON.stringify(blueprint.roster, null, 2);
      toast("swarm blueprint saved");
    } catch (e) {
      toast(String(e.message || e), "error");
    }
  }

  function loadBlueprint() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return;
      const bp = JSON.parse(raw);
      if (bp.topology) topologySelect.value = bp.topology;
      if (typeof bp.name === "string") nameInput.value = bp.name;
      if (typeof bp.shared === "boolean") sharedInput.checked = bp.shared;
      if (bp.count) countInput.value = String(bp.count);
      if (Array.isArray(bp.agents)) {
        nodesBox.innerHTML = "";
        bp.agents.forEach((a, i) => nodesBox.append(nodeRow(i, a)));
        countInput.value = String(Math.max(1, bp.agents.length));
      }
      if (bp.roster) jsonPre.textContent = JSON.stringify(bp.roster, null, 2);
    } catch (_) { /* ignore corrupt local storage */ }
  }

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "PREVIEW JSON (paste into match roster)"),
    el("div", { class: "panel-body" },
      jsonPre,
      el("div", { style: { marginTop: "8px" } },
        el("button", { class: "btn", onclick: () => {
          const roster = buildRoster();
          jsonPre.textContent = JSON.stringify(roster, null, 2);
        } }, "generate roster JSON")))));

  // Initial layout uses element refs — safe before document attachment.
  loadBlueprint();
  if (!nodesBox.childElementCount) renderNodes();

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Swarm Command"),
      el("div", { class: "screen-sub" },
        "entire agent organizations as factions — hierarchies, meshes, councils")),
    body));
}
