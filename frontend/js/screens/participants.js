// Participant Registry (v0.7): native swarms + external orchestration platforms,
// capability declarations, connection status, competition history.
import { api } from "../api.js";
import { el } from "../ui.js";

const TYPE_COLORS = {
  external_platform: "orange", external_mesh: "orange", external_agent: "orange",
  native_swarm: "purple", native_agent: "purple", hybrid: "purple",
  human: "green", remote_laboratory: "green",
};

export async function renderParticipants(container) {
  const { participants } = await api.get("/api/participants");
  const body = el("div", { class: "screen-body" });

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "REGISTERED PARTICIPANTS"),
    participants.length
      ? el("div", { class: "panel-body" }, participants.map((p) =>
          el("div", { class: "agent-block", style: { marginBottom: "8px" } },
            el("div", { style: { display: "flex", gap: "8px", alignItems: "center" } },
              el("span", { class: `chip ${TYPE_COLORS[p.type] || "green"}` }, p.type),
              el("b", {}, p.name),
              el("span", { class: "chip " + (p.status === "online" ? "green" : "") }, p.status)),
            el("div", { class: "mono muted", style: { fontSize: "11px", marginTop: "4px" } },
              `arch: ${p.architecture || "—"} · v${p.platform_version || "—"} · id ${p.id}`),
            el("div", { class: "mono muted", style: { fontSize: "11px" } },
              `capabilities: ${JSON.stringify(p.capabilities || {})}`))))
      : el("div", { class: "panel-body muted" },
          "No external participants registered. Use the SDK (sdk/black_arena_participant.py) — a reference participant registers itself on startup.")));

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "REGISTER A PARTICIPANT (operators)"),
    el("div", { class: "panel-body" },
      el("div", { class: "field-row" },
        el("input", { id: "up-name", placeholder: "participant name", class: "input" }),
        el("select", { id: "up-type", class: "input" },
          ["external_platform", "external_mesh", "external_agent", "human",
           "remote_laboratory"].map((t) => el("option", { value: t }, t))),
        el("input", { id: "up-arch", placeholder: "architecture", class: "input" }),
        el("input", { id: "up-url", placeholder: "contact URL", class: "input" })),
      el("div", { style: { marginTop: "8px" } },
        el("button", { class: "btn primary", onclick: async () => {
          const res = await api.post("/api/participants", {
            name: document.getElementById("up-name").value,
            type: document.getElementById("up-type").value,
            architecture: document.getElementById("up-arch").value,
            contact_url: document.getElementById("up-url").value,
          });
          localStorage.setItem("up_secret_" + res.participant_id, res.secret);
          window.renderScreen("participants");
        } }, "register")))));

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Participant Registry"),
      el("div", { class: "screen-sub" },
        "native agents, native swarms, external orchestration platforms, meshes, human participants — one arena, independently enforced rules")),
    body));
}
