// Distributed Laboratories (Phase 7): pairings, envelopes, ingest, packages.

import { api } from "../api.js";
import { el, toast, table, openModal } from "../ui.js";   // v0.8.2: openModal was used but never imported

export async function renderFederation(container) {
  const { pairings, lab_id: labId, enabled } = await api.get("/api/fed/pairings");
  const status = await api.get("/api/fed/status");
  const { inbox } = await api.get("/api/fed/inbox");

  const body = el("div", { class: "screen-body" });
  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "THIS LABORATORY"),
    el("div", { class: "panel-body kv" },
      [["lab id", labId || "not initialized"],
       ["ingest listener", enabled ? el("span", { class: "chip green" }, "ENABLED — accepting paired envelopes") : el("span", { class: "chip red" }, "OFF (local-first default)")],
       ["outbox", JSON.stringify((status.outbox || []))]].map(([k, v]) => [el("span", { class: "k" }, k), el("span", {}, v)])),
    el("div", { class: "panel-body" },
      el("button", { class: enabled ? "btn danger" : "btn primary", onclick: async () => {
        await api.post("/api/fed/enable", { enabled: !enabled });
        toast(enabled ? "ingest disabled — local-only again" : "ingest enabled — paired labs may push events");
        location.reload();
      } }, enabled ? "disable ingest (go local-only)" : "enable ingest"),
      el("span", { class: "muted", style: { fontSize: "11px", marginLeft: "10px" } },
        "Remote connectivity is explicit and narrow: paired labs can push signed game events only — never administration."))));

  body.append(el("div", { style: { display: "flex", gap: "8px" } },
    el("button", { class: "btn primary", onclick: () => pairModal() }, "+ pair a laboratory")));

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "PAIRED LABORATORIES"),
    pairings.length ? table(["remote lab", "direction", "remote url", "secret", ""],
      pairings.map((p) => [el("b", { class: "mono" }, p.remote_lab_id), p.direction, p.remote_url || "—",
        p.shared_secret,
        el("button", { class: "btn small danger", onclick: async () => {
          await api.del(`/api/fed/pairings/${p.id}`); location.reload(); } }, "remove")]))
    : el("div", { class: "panel-body muted" }, "no pairings — this lab stands alone")));

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "EVENT INBOX (accepted + rejected envelopes)"),
    inbox.length ? table(["from", "match", "seq", "accepted", "reason"],
      inbox.slice(0, 40).map((r) => [r.remote_lab_id, r.match_id, r.seq,
        r.accepted ? el("span", { class: "chip green" }, "accepted") : el("span", { class: "chip red" }, r.reason),
        r.reason || ""]))
    : el("div", { class: "panel-body muted" }, "no envelopes received yet")));

  body.append(el("div", { class: "panel green-panel" },
    el("div", { class: "panel-title" }, "PROTOCOL SCOPE"),
    el("div", { class: "panel-body muted", style: { fontSize: "12px" } },
      "Laboratories exchange signed game-event envelopes (HMAC-SHA256 per pairing), shared scenario packages, and offline match packages. Duplicates, out-of-order events, gaps, and signature mismatches are rejected. A hash mismatch voids the transferred match. No lab ever touches another lab's OS, inference admin, credentials, or model files.")));

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Federation"),
      el("div", { class: "screen-sub" }, "independent labs, one protocol — Tim's lab can join whenever the holidays end")),
    body));
  return null;

  function pairModal() {
    const labIn = el("input", { placeholder: "remote lab id (e.g. lab_tims)" });
    const urlIn = el("input", { placeholder: "http://192.168.1.30:8787 (optional for offline-only)" });
    const secIn = el("input", { placeholder: "shared secret (blank = generate)" });
    const dirSel = el("select", {}, ["both", "send", "receive"].map((d) => el("option", { value: d }, d)));
    openModal("pair a laboratory", el("div", { class: "form-grid" },
      el("label", { class: "field" }, "remote lab id", labIn),
      el("label", { class: "field" }, "remote URL", urlIn),
      el("label", { class: "field" }, "shared secret", secIn),
      el("label", { class: "field" }, "direction", dirSel)), [
      el("button", { class: "btn primary", onclick: async () => {
        try {
          await api.post("/api/fed/pairings", {
            remote_lab_id: labIn.value, remote_url: urlIn.value,
            shared_secret: secIn.value || undefined, direction: dirSel.value });
          toast("paired"); location.reload();
        } catch (e) { toast(e.message, "error"); }
      } }, "create pairing"),
    ]);
  }
}
