// Hardware Observatory (v0.7): CPU/GPU/RAM/swap + inference observability.
// Read-only; agents never receive host telemetry. Green = system data.
import { api } from "../api.js";
import { el } from "../ui.js";

function metricRow(label, value, unit) {
  return el("div", { class: "mono", style: { fontSize: "12px", marginBottom: "4px" } },
    el("span", { class: "muted", style: { width: "180px", display: "inline-block" } }, label),
    value === null || value === undefined
      ? el("span", { class: "chip" }, "unavailable")
      : el("b", {}, `${value}${unit ? " " + unit : ""}`));
}

export async function renderHardware(container) {
  const { snapshot, note } = await api.get("/api/hardware/current");
  const body = el("div", { class: "screen-body" });
  const gpu = snapshot.gpu || {};

  body.append(el("div", { class: "panel green-panel" },
    el("div", { class: "panel-title" }, "HOST SNAPSHOT (read-only sampling)"),
    el("div", { class: "panel-body" },
      metricRow("CPU utilization", snapshot.cpu_util, "%"),
      metricRow("CPU frequency", snapshot.cpu_freq_mhz, "MHz"),
      metricRow("CPU temperature", snapshot.cpu_temp_c, "°C"),
      metricRow("RAM used", snapshot.ram_used_pct, "%"),
      metricRow("RAM total", snapshot.ram_total_mb, "MB"),
      metricRow("Swap used", snapshot.swap_used_pct, "%"),
      metricRow("GPU utilization", gpu.util, "%"),
      metricRow("GPU temperature", gpu.temp_c, "°C"),
      metricRow("GPU power", gpu.power_w, "W"),
      metricRow("VRAM used", gpu.vram_used_mb, "MB"),
      metricRow("VRAM total", gpu.vram_total_mb, "MB"),
      el("div", { class: "muted", style: { fontSize: "11px", marginTop: "8px" } }, note || ""))));

  const mid = new URLSearchParams(location.hash.split("?")[1] || "").get("match");
  if (mid) {
    const { inference } = await api.get(`/api/hardware/inference?match_id=${mid}`);
    const lat = inference.latency_ms || {};
    const tps = inference.generation_tokens_per_s || {};
    body.append(el("div", { class: "panel" },
      el("div", { class: "panel-title" }, `INFERENCE OBSERVABILITY — match ${mid}`),
      el("div", { class: "panel-body" },
        metricRow("latency mean", lat.mean, "ms"),
        metricRow("latency median", lat.median, "ms"),
        metricRow("latency max", lat.max, "ms"),
        metricRow("tokens/s mean", tps.mean),
        metricRow("active inference requests", inference.active_inference_requests),
        el("div", { class: "muted", style: { fontSize: "11px" } },
          inference.prompt_processing_note || ""))));
  } else {
    body.append(el("div", { class: "panel" },
      el("div", { class: "panel-title" }, "INFERENCE OBSERVABILITY"),
      el("div", { class: "panel-body muted" },
        "Open a live match with ?match=<id> — latency, tokens/s and request counts are derived from recorded Witness events.")));
  }

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "Hardware Observatory"),
      el("div", { class: "screen-sub" }, "optional, read-only host telemetry — separate from competing agents")),
    body));
}
