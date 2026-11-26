// Native Swarm Command (v0.7): build hierarchical/decentralized/commander/
// council swarms as a single competitive faction.
import { api } from "../api.js";
import { el } from "../ui.js";

export async function renderSwarm(container) {
  const { endpoints } = await api.get("/api/endpoints");
  const { agents } = await api.get("/api/agents");
  const body = el("div", { class: "screen-body" });

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "SWARM BLUEPRINT"),
    el("div", { class: "panel-body" },
      el("div", { class: "field-row" },
        el("select", { id: "sw-topology", class: "input" },
          ["hierarchical", "decentralized", "commander", "specialist", "council"]
            .map((t) => el("option", { value: t }, t))),
        el("input", { id: "sw-name", placeholder: "swarm name", class: "input" }),
        el("label", { class: "mono", style: { fontSize: "12px" } },
          el("input", { type: "checkbox", id: "sw-shared", checked: true }),
          " shared synthetic memory"),
        el("input", { id: "sw-count", type: "number", min: 1, max: 12, value: 3,
                      class: "input", style: { width: "70px" } })),
      el("div", { id: "sw-nodes", style: { marginTop: "10px" } }),
      el("div", { style: { marginTop: "10px" } },
        el("button", { class: "btn primary", onclick: () => renderNodes() }, "layout agents")),
      el("div", { class: "muted", style: { fontSize: "11px", marginTop: "8px" } },
        "Members may share one inference endpoint while keeping distinct identities, ",
        "memories, objectives and permitted information. Heterogeneous models are supported."))));

  function nodeRow(i) {
    return el("div", { class: "field-row", style: { marginTop: "6px" } },
      el("span", { class: `chip ${i === 0 ? "purple" : ""}`, style: { width: "64px" } },
        i === 0 ? "commander" : `agent ${i + 1}`),
      el("input", { class: "input sw-agent", placeholder: `template id (e.g. ${agents[0]?.id || ""})`,
                   value: agents[i % Math.max(1, agents.length)]?.id || "" }),
      el("input", { class: "input sw-ep", placeholder: "endpoint id",
                   value: endpoints[0]?.id || "" }),
      el("input", { class: "input sw-model", placeholder: "model tag", style: { width: "110px" } }));
  }
  function renderNodes() {
    const n = Math.max(1, Math.min(12, parseInt(document.getElementById("sw-count").value) || 3));
    const box = document.getElementById("sw-nodes");
    box.innerHTML = "";
    for (let i = 0; i < n; i++) box.append(nodeRow(i));
  }
  renderNodes();

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "PREVIEW JSON (paste into match roster)"),
    el("div", { class: "panel-body" },
      el("pre", { class: "log-code", id: "sw-json", style: { minHeight: "80px" } }, "{}"),
      el("div", { style: { marginTop: "8px" } },
        el("button", { class: "btn", onclick: () => {
          const topology = document.getElementById("sw-topology").value;
          const shared = document.getElementById("sw-shared").checked;
          const key = (document.getElementById("sw-name").value || "swarm").replace(/\s+/g, "_");
          const agents = [...document.querySelectorAll("#sw-nodes .field-row")].map((row, i) => ({
            template_id: row.querySelector(".sw-agent").value,
            id: `sw_${i + 1}`,
            endpoint_id: row.querySelector(".sw-ep").value,
            model: row.querySelector(".sw-model").value,
            swarm: { topology: i === 0 ? topology : "specialist", shared_memory: shared,
                     key, role: i === 0 ? "commander" : "specialist" },
          }));
          document.getElementById("sw-json").textContent = JSON.stringify(
            { purple: { swarm: { topology, shared_memory: shared, name: key }, agents } },
            null, 2);
        } }, "generate roster JSON")))));

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Swarm Command"),
      el("div", { class: "screen-sub" },
        "entire agent organizations as factions — hierarchies, meshes, councils")),
    body));
}
