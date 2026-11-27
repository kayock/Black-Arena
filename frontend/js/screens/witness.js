// Witness / Forensics: the independent record. Filterable event log, event
// detail with payloads, hash-chain integrity verification, JSONL export.

import { api } from "../api.js";
import { el, toast, table, fmtEvent, statusChip, openModal } from "../ui.js";

export async function renderWitness(container) {
  const { matches } = await api.get("/api/matches");
  const sel = el("select", { style: { maxWidth: "420px" } },
    el("option", { value: "" }, "— select match —"),
    matches.map((m) => el("option", { value: m.id }, `${m.title} · ${m.status}`)));
  const filterIn = el("input", { placeholder: "search type/actor/text…" });
  // v0.8.4: faction / event-type / result filters + sanitized public export
  const teamF = el("select", { class: "input", onchange: () => renderRows(wrap, sel.value, filterIn.value) },
    el("option", { value: "" }, "all factions"),
    el("option", { value: "purple" }, "purple"),
    el("option", { value: "orange" }, "orange"),
    el("option", { value: "system" }, "system"));
  const typeF = el("select", { class: "input", onchange: () => renderRows(wrap, sel.value, filterIn.value) },
    el("option", { value: "" }, "all types"),
    el("option", { value: "actions" }, "actions"),
    el("option", { value: "claims" }, "claims & evidence"),
    el("option", { value: "artifacts" }, "artifacts"),
    el("option", { value: "model" }, "model requests & responses"),
    el("option", { value: "protocol" }, "protocol & parsing"),
    el("option", { value: "errors" }, "errors"),
    el("option", { value: "lifecycle" }, "lifecycle"));
  const resultF = el("select", { class: "input", onchange: () => renderRows(wrap, sel.value, filterIn.value) },
    el("option", { value: "" }, "accepted + rejected"),
    el("option", { value: "accepted" }, "accepted actions"),
    el("option", { value: "rejected" }, "rejected actions"));
  const verifyBtn = el("button", { class: "btn primary" }, "verify hash chain");
  const exportBtn = el("button", { class: "btn" }, "export JSONL (original)");
  const exportSanBtn = el("button", { class: "btn",
    title: "public-safe copy: host info, credentials and local paths removed; the manifest distinguishes it from the original chain" },
    "export sanitized (public)");
  const wrap = el("div", {});

  const seedLabel = el("span", { class: "mono muted", style: { fontSize: "11px" } }, "");
  const head = el("div", { style: { display: "flex", gap: "8px", flexWrap: "wrap", alignItems: "center" } },
    sel, filterIn, teamF, typeF, resultF, seedLabel, verifyBtn, exportBtn, exportSanBtn);
  filterIn.addEventListener("input", () => renderRows(wrap, sel.value, filterIn.value));
  verifyBtn.addEventListener("click", async () => {
    if (!sel.value) { toast("select a match", "warn"); return; }
    try {
      const res = await api.get(`/api/matches/${sel.value}/verify`);
      openModal("log integrity", el("div", {},
        el("div", { class: "kv" }, [
          ["events", res.events],
          ["intact", res.intact ? "YES — chain verifies" : "NO"],
          ["first bad seq", res.first_bad_seq ?? "—"],
          ["verdict", res.verdict],
        ])));
    } catch (e) { toast(e.message, "error"); }
  });
  exportSanBtn.addEventListener("click", () => {
    if (!sel.value) { toast("select a match", "warn"); return; }
    api.get(`/api/matches/${sel.value}/export?sanitize=1`).then((res) => {
      const m = res.integrity_manifest || {};
      const header = `# SANITIZED PUBLIC COPY — NOT THE ORIGINAL EVENT CHAIN\n` +
        `# original chain intact: ${m.original_chain_intact} (${m.original_event_count} events)\n` +
        `# original chain sha256: ${m.original_chain_sha256 || "—"}\n` +
        `# sanitized copy sha256: ${m.sanitized_copy_sha256 || "—"}\n` +
        `# competition class: ${m.competition_class || "—"}\n`;
      const blob = new Blob([header + res.jsonl], { type: "application/x-ndjson" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `witness_${sel.value}_sanitized_public.jsonl`;
      a.click();
      toast("sanitized public export written — manifest embedded in the file header");
    }).catch((e) => toast(e.message, "error"));
  });
  exportBtn.addEventListener("click", () => {
    if (!sel.value) { toast("select a match", "warn"); return; }
    api.get(`/api/matches/${sel.value}/export`).then(({ jsonl }) => {
      const blob = new Blob([jsonl], { type: "application/x-ndjson" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `witness_${sel.value}.jsonl`;
      a.click();
    }).catch((e) => toast(e.message, "error"));
  });
  sel.addEventListener("change", async () => {
    await loadMatch(sel.value, wrap);
    const m = matches.find((x) => x.id === sel.value);
    seedLabel.textContent = m ? `seed ${m.seed ?? "—"} · ${m.status}` : "";
    renderRows(wrap, sel.value, filterIn.value);
  });

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Witness / Forensics"),
      el("div", { class: "screen-sub" }, "the Witness does not participate and cannot be misled into scoring — it records")),
    el("div", { class: "screen-body" }, head, wrap)));

  if (matches.length) { sel.value = matches[0].id; loadMatch(matches[0].id, wrap); renderRows(wrap, matches[0].id, ""); }
  return null;
}

let eventCache = [];

let agentTeams = {};   // actor -> team for the faction filter (v0.8.4)

async function loadMatch(matchId, wrap) {
  if (!matchId) { wrap.innerHTML = ""; eventCache = []; agentTeams = {}; return; }
  const [{ events }, { match }] = await Promise.all([
    api.get(`/api/matches/${matchId}/events`),
    api.get(`/api/matches/${matchId}`),
  ]);
  eventCache = events;
  agentTeams = {};
  for (const [team, side] of Object.entries(match.roster || {})) {
    for (const a of (side.agents || [])) agentTeams[a.id] = team;
  }
}

function renderRows(wrap, matchId, filter) {
  wrap.innerHTML = "";
  if (!matchId) return;
  const f = (filter || "").toLowerCase();
  const fam = (t) => t === "action_accepted" || t === "action_submitted" ? "actions"
    : t.startsWith("claim") || t === "objective_completed" ? "claims"
    : t.startsWith("artifact") || t === "rumor_shared" ? "artifacts"
    : t.startsWith("model_") || t === "prompt_built" ? "model"
    : t === "protocol_parse" ? "protocol"
    : t === "model_error" || t === "agent_suspended" ? "errors"
    : t.startsWith("match_") || t === "turn_started" ? "lifecycle" : "other";
  const rows = eventCache.filter((ev) => {
    if (teamF.value) {
      const t = ev.actor === "system" ? "system" : (agentTeams[ev.actor] || "system");
      if (t !== teamF.value) return false;
    }
    if (typeF.value && fam(ev.type) !== typeF.value) return false;
    if (resultF.value === "accepted" && ev.type !== "action_accepted") return false;
    if (resultF.value === "rejected" && !(ev.type === "action_rejected" || ev.type === "model_error")) return false;
    if (!f) return true;
    return JSON.stringify({ t: ev.type, a: ev.actor, p: ev.payload }).toLowerCase().includes(f);
  }).slice(-400).reverse();
  wrap.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, `EVENT LOG — ${rows.length} shown (newest first)`),
    el("div", { class: "panel-body table-wrap", style: { maxHeight: "60vh", overflowY: "auto" } },
      table(["#", "turn", "type", "actor", "summary"],
        rows.map((ev) => [
          el("span", { class: "muted mono" }, String(ev.seq)),
          el("span", { class: "muted mono" }, String(ev.turn ?? "—")),
          el("span", { class: "chip" }, ev.type),
          el("span", { class: "mono muted" }, ev.actor || "system"),
          // v0.8.4: long Windows model paths wrap instead of breaking layout
          el("span", { class: "mono", style: { fontSize: "11px", overflowWrap: "anywhere",
              wordBreak: "break-word" } }, fmtEvent(ev)),
          // click for detail
        ])))));
  wrap.querySelectorAll("tbody tr").forEach((tr, i) => {
    tr.style.cursor = "pointer";
    tr.addEventListener("click", () => detailModal(rows[i]));
  });
}

function detailModal(ev) {
  openModal(`event #${ev.seq} — ${ev.type}`, el("div", {},
    el("div", { class: "kv" }, [
      ["seq", ev.seq], ["ts", ev.ts], ["type", ev.type], ["actor", ev.actor || "system"],
      ["turn", ev.turn ?? "—"], ["prev hash", ev.prev_hash?.slice(0, 16) + "…"],
      ["hash", ev.hash?.slice(0, 16) + "…"],
    ]),
    el("div", { style: { marginTop: "10px" } },
      el("div", { class: "panel-title" }, "PAYLOAD"),
      el("pre", { class: "log-code" }, JSON.stringify(ev.payload, null, 2)))));
}
