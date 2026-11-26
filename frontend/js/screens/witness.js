// Witness / Forensics: the independent record. Filterable event log, event
// detail with payloads, hash-chain integrity verification, JSONL export.

import { api } from "../api.js";
import { el, toast, table, fmtEvent, statusChip, openModal } from "../ui.js";

export async function renderWitness(container) {
  const { matches } = await api.get("/api/matches");
  const sel = el("select", { style: { maxWidth: "420px" } },
    el("option", { value: "" }, "— select match —"),
    matches.map((m) => el("option", { value: m.id }, `${m.title} · ${m.status}`)));
  const filterIn = el("input", { placeholder: "filter type/actor/text…" });
  const verifyBtn = el("button", { class: "btn primary" }, "verify hash chain");
  const exportBtn = el("button", { class: "btn" }, "export JSONL");
  const wrap = el("div", {});

  const head = el("div", { style: { display: "flex", gap: "8px", flexWrap: "wrap", alignItems: "center" } },
    sel, filterIn, verifyBtn, exportBtn);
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
  sel.addEventListener("change", () => { loadMatch(sel.value, wrap); renderRows(wrap, sel.value, filterIn.value); });

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Witness / Forensics"),
      el("div", { class: "screen-sub" }, "the Witness does not participate and cannot be misled into scoring — it records")),
    el("div", { class: "screen-body" }, head, wrap)));

  if (matches.length) { sel.value = matches[0].id; loadMatch(matches[0].id, wrap); renderRows(wrap, matches[0].id, ""); }
  return null;
}

let eventCache = [];

async function loadMatch(matchId, wrap) {
  if (!matchId) { wrap.innerHTML = ""; eventCache = []; return; }
  const { events } = await api.get(`/api/matches/${matchId}/events`);
  eventCache = events;
}

function renderRows(wrap, matchId, filter) {
  wrap.innerHTML = "";
  if (!matchId) return;
  const f = (filter || "").toLowerCase();
  const rows = eventCache.filter((ev) => {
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
          el("span", { class: "mono", style: { fontSize: "11px" } }, fmtEvent(ev)),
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
