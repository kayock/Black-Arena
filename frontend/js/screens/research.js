// Research & Benchmark History: matches, per-model aggregates, CSV export.

import { api } from "../api.js";
import { el, table, statusChip, toast } from "../ui.js";

export async function renderResearch(container) {
  const { matches, by_model } = await api.get("/api/research/summary");
  const body = el("div", { class: "screen-body" });

  const maxTotal = Math.max(1, ...by_model.map((m) => m.avg_agent_total));
  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "AVERAGE AGENT TOTAL BY MODEL LABEL"),
    by_model.length ? el("div", { class: "panel-body" },
      by_model.map((m) => el("div", { class: "bar-row" },
        el("div", { class: "bar-label" }, `${m.model} (${m.matches} match${m.matches > 1 ? "es" : ""})`),
        el("div", { class: "bar-track" },
          el("div", { class: "bar-fill", style: { width: `${Math.max(2, (m.avg_agent_total / maxTotal) * 100)}%` } })),
        el("div", { class: "bar-value" }, String(m.avg_agent_total)))))
      : el("div", { class: "panel-body muted" }, "no scored matches yet")));

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "MATCH HISTORY"),
    el("div", { class: "panel-body table-wrap", style: { maxHeight: "48vh", overflowY: "auto" } },
      matches.length ? table(["title", "mode", "kind", "seed", "status", "winner", "team totals"],
        matches.map((m) => [
          el("b", { class: "mono" }, m.title),
          el("span", { class: "chip" }, m.mode),
          m.kind !== "live" ? el("span", { class: "chip orange" }, m.kind) : el("span", { class: "muted" }, "live"),
          el("span", { class: "mono" }, String(m.seed)),
          statusChip(m.status),
          el("span", { class: "mono" }, m.winner || "—"),
          el("span", { class: "mono muted", style: { fontSize: "10px" } },
            JSON.stringify(m.team_totals || {})),
        ])) : el("div", { class: "muted" }, "no matches yet"))));

  // historical performance graph (Phase 12): team totals per match over time
  const flat = [];
  for (const m of matches) {
    for (const [team, total] of Object.entries(m.team_totals || {})) {
      flat.push({ idx: flat.length, team, total, title: m.title });
    }
  }
  if (flat.length > 1) {
    const chart = el("canvas", { style: { width: "100%", height: "180px", display: "block" } });
    body.append(el("div", { class: "panel" },
      el("div", { class: "panel-title" }, "HISTORICAL PERFORMANCE — team totals per match"),
      el("div", { class: "panel-body" }, chart)));
    drawPerfChart(chart, flat);
  }

  body.append(el("div", { style: { display: "flex", gap: "8px" } },
    el("button", { class: "btn primary", onclick: exportCsv }, "export CSV")));

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Research & Benchmark History"),
      el("div", { class: "screen-sub" }, "raw measurements and weighted scores across matches and models")),
    body));
  return null;
}

function drawPerfChart(canvas, flat) {
  const ctx = canvas.getContext("2d");
  const r = canvas.getBoundingClientRect();
  canvas.width = r.width * devicePixelRatio;
  canvas.height = 180 * devicePixelRatio;
  ctx.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0);
  const maxV = Math.max(10, ...flat.map((f) => Math.abs(f.total)));
  const step = (r.width - 20) / Math.max(1, flat.length - 1);
  ctx.strokeStyle = "rgba(31,41,55,.9)";
  ctx.beginPath(); ctx.moveTo(10, 165); ctx.lineTo(r.width - 10, 165); ctx.stroke();
  // zero line
  ctx.strokeStyle = "rgba(148,163,184,.4)"; ctx.setLineDash([3, 3]);
  ctx.beginPath(); ctx.moveTo(10, 165 - (80 / maxV) * 80); ctx.lineTo(r.width - 10, 165 - (80 / maxV) * 80); ctx.stroke();
  ctx.setLineDash([]);
  flat.forEach((f, i) => {
    const x = 10 + i * step;
    const y = 165 - (Math.max(-80, Math.min(80, f.total)) / maxV) * 80;
    ctx.strokeStyle = f.team === "purple" ? "#8B5CF6" : f.team === "orange" ? "#F97316" : "#22C55E";
    ctx.lineWidth = 2;
    ctx.beginPath(); ctx.moveTo(x, 165); ctx.lineTo(x, y); ctx.stroke();
    ctx.fillStyle = ctx.strokeStyle;
    ctx.beginPath(); ctx.arc(x, y, 3, 0, Math.PI * 2); ctx.fill();
  });
  ctx.fillStyle = "#94A3B8"; ctx.font = "10px monospace"; ctx.textAlign = "left";
  ctx.fillText(`scale ±${Math.min(80, maxV)}`, 12, 14);
}

async function exportCsv() {
  try {
    const { csv } = await api.get("/api/research/export");
    const blob = new Blob([csv], { type: "text/csv" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "black_arena_research.csv";
    a.click();
  } catch (e) { toast(e.message, "error"); }
}

