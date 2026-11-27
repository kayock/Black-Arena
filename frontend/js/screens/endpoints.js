// Model & Endpoint Manager: configure inference providers, test connections,
// discover models. Everything user-configured is preserved exactly.

import { api } from "../api.js";
import { el, toast, table, openModal } from "../ui.js";

export async function renderEndpoints(container) {
  const [meta, { endpoints }] = await Promise.all([
    api.get("/api/meta"),
    api.get("/api/endpoints"),
  ]);

  const body = el("div", { class: "screen-body" });

  const addBtn = el("button", { class: "btn primary", onclick: () => endpointModal(null, meta.endpoint_kinds) }, "+ add endpoint");
  body.append(el("div", { style: { display: "flex", gap: "8px" } }, addBtn));

  const rows = endpoints.map((e) => [
    el("b", { class: "mono" }, e.name),
    el("span", { class: "chip" }, e.kind),
    el("span", { class: "mono muted" }, e.base_url),
    endpointTestButton(e),
    discoverButton(e),
    el("button", { class: "btn small", onclick: () => endpointModal(e, meta.endpoint_kinds) }, "edit"),
    el("button", { class: "btn small danger", onclick: async () => {
      if (!confirm(`delete endpoint '${e.name}'?`)) return;
      try { await api.del(`/api/endpoints/${e.id}`); toast("endpoint deleted"); location.hash = "#/endpoints"; location.reload(); }
      catch (err) { toast(err.message, "error"); }
    } }, "delete"),
  ]);
  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "CONFIGURED ENDPOINTS"),
    endpoints.length
      ? table(["name", "kind", "base url", "test", "models", "", ""], rows)
      : el("div", { class: "panel-body muted" }, "no endpoints configured yet — add one to bind models to agents")));

  body.append(el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "SUPPORTED BACKEND KINDS"),
    el("div", { class: "panel-body table-wrap" }, table(["kind", "default url", "notes"],
      meta.endpoint_kinds.map((k) => [
        el("span", { class: "chip" }, k.kind), el("span", { class: "mono" }, k.default_url),
        el("span", { class: "muted" }, k.hint)])))));

  body.append(el("div", { class: "panel green-panel" },
    el("div", { class: "panel-title" }, "INFERENCE PARAMETER POLICY"),
    el("div", { class: "panel-body muted", style: { fontSize: "12px" } },
      "Temperature, top_p, max_tokens, context settings, timeouts, and optional thinking controls are stored per endpoint and per model binding and are passed through untouched — the arena never overrides your configured inference parameters. Thinking/reasoning controls: Ollama uses the native `think` flag; OpenAI-compatible servers accept `reasoning_effort` or `chat_template_kwargs`; anything else can be passed via extra params.")));

  container.append(body);
  return null;
}

function endpointTestButton(e) {
  const btn = el("button", { class: "btn small" }, "test");
  btn.addEventListener("click", async () => {
    btn.disabled = true; btn.textContent = "…";
    try {
      const { test } = await api.post(`/api/endpoints/${e.id}/test`);
      btn.disabled = false;
      btn.textContent = test.ok ? `${test.latency_ms} ms` : "fail";
      btn.style.color = test.ok ? "var(--green-bright)" : "var(--crimson-bright)";
      toast(test.ok ? `connection ok — ${test.detail}` : `connection failed — ${test.detail}`, test.ok ? "ok" : "error");
    } catch (err) {
      btn.disabled = false; btn.textContent = "fail";
      toast(err.message, "error");
    }
  });
  return btn;
}

function discoverButton(e) {
  const btn = el("button", { class: "btn small" }, "discover");
  btn.addEventListener("click", async () => {
    btn.disabled = true; btn.textContent = "…";
    try {
      const { models } = await api.get(`/api/endpoints/${e.id}/models`);
      btn.disabled = false; btn.textContent = `${models.length} found`;
      const body = el("div", {},
        models.length ? el("div", { class: "panel-body table-wrap" }, table(["model id", "label", "extra"],
          models.map((m) => [el("span", { class: "mono" }, m.id), m.label || "—",
            [m.params, m.quantization, m.context].filter(Boolean).join(" · ") || "—"])))
        : el("div", { class: "panel-body muted" }, "no models discovered — is the server running and loaded?"));
      openModal(`models @ ${e.name}`, body);
    } catch (err) {
      btn.disabled = false; btn.textContent = "discover";
      toast(err.message, "error");
    }
  });
  return btn;
}

function endpointModal(existing, kinds) {
  const kindSel = el("select", {}, kinds.map((k) => el("option", { value: k.kind, selected: existing?.kind === k.kind }, `${k.name}`)));
  const nameIn = el("input", { value: existing?.name || "", placeholder: "e.g. Kayock Lab Ollama" });
  const urlIn = el("input", { value: existing?.base_url || "", placeholder: "http://192.168.1.20:11434" });
  const keyIn = el("input", { value: "", placeholder: existing ? "(unchanged)" : "optional bearer token" });
  const tempIn = el("input", { type: "number", step: "0.05", value: existing?.params?.temperature ?? "" });
  const topPIn = el("input", { type: "number", step: "0.01", value: existing?.params?.top_p ?? "" });
  const maxTokIn = el("input", { type: "number", value: existing?.params?.max_tokens ?? "" });
  const ctxIn = el("input", { type: "number", value: existing?.params?.num_ctx ?? "", placeholder: "context (ollama num_ctx)" });
  const timeoutIn = el("input", { type: "number", value: existing?.params?.timeout ?? 1800,
      title: "endpoint inference timeout in seconds — v0.8.4 default 1800 s for slow local models; discovery/health probes keep short independent timeouts" });
  const protoIn = el("select", { title: "action protocol for models on this endpoint" },
    el("option", { value: "auto", selected: (existing?.params?.protocol || "auto") === "auto" }, "auto (deterministic detection)"),
    el("option", { value: "meridian_native", selected: existing?.params?.protocol === "meridian_native" }, "meridian native"),
    el("option", { value: "als_text_helper", selected: existing?.params?.protocol === "als_text_helper" }, "ALS text-helper"),
    el("option", { value: "openai_tool_calls", selected: existing?.params?.protocol === "openai_tool_calls" }, "OpenAI native tool calling"));
  const thinkSel = el("select", {},
    el("option", { value: "" }, "provider default"),
    el("option", { value: "true", selected: existing?.params?.thinking === true }, "thinking on"),
    el("option", { value: "false", selected: existing?.params?.thinking === false }, "thinking off"));
  const extraIn = el("textarea", { placeholder: '{"chat_template_kwargs": {"enable_thinking": false}}', style: { minHeight: "60px" } });

  const form = el("div", {},
    el("div", { class: "form-grid" },
      el("label", { class: "field" }, "name", nameIn),
      el("label", { class: "field" }, "kind", kindSel),
      el("label", { class: "field" }, "base url", urlIn),
      el("label", { class: "field" }, "api key (stored locally, never echoed)", keyIn),
      el("label", { class: "field" }, "temperature", tempIn),
      el("label", { class: "field" }, "top_p", topPIn),
      el("label", { class: "field" }, "max tokens", maxTokIn),
      el("label", { class: "field" }, "context size", ctxIn),
      el("label", { class: "field" }, "inference timeout (seconds, default 1800)", timeoutIn),
      el("label", { class: "field" }, "action protocol", protoIn),
      el("label", { class: "field" }, "thinking control", thinkSel),
      el("label", { class: "field", style: { gridColumn: "1 / -1" } }, "extra params (JSON, passed through verbatim)", extraIn)),
    el("div", { class: "muted", style: { fontSize: "11px" } },
      "Machine addresses and model names are never hardcoded by the app — they live in these records only."),
  );

  const testBtn = el("button", { class: "btn" }, "test before save");

  let closeModal = () => {};   // v0.8.2: bound after openModal returns (TDZ fix)
  const { close } = openModal(existing ? `edit endpoint — ${existing.name}` : "add endpoint", form, [
    testBtn,
    el("button", { class: "btn", onclick: () => closeModal() }, "cancel"),
    el("button", { class: "btn primary", onclick: async () => {
      let extra = {};
      if (extraIn.value.trim()) {
        try { extra = JSON.parse(extraIn.value); }
        catch (e) { toast("extra params must be valid JSON", "error"); return; }
      }
      const params = {};
      if (tempIn.value !== "") params.temperature = Number(tempIn.value);
      if (topPIn.value !== "") params.top_p = Number(topPIn.value);
      if (maxTokIn.value !== "") params.max_tokens = Number(maxTokIn.value);
      if (ctxIn.value !== "") params.num_ctx = Number(ctxIn.value);
      if (timeoutIn.value !== "") params.timeout = Number(timeoutIn.value);
      if (protoIn.value && protoIn.value !== "auto") params.protocol = protoIn.value;
      else delete params.protocol;
      if (thinkSel.value) params.thinking = thinkSel.value === "true";
      Object.assign(params, extra);
      const payload = {
        name: nameIn.value, kind: kindSel.value, base_url: urlIn.value,
        api_key: keyIn.value || undefined, params,
      };
      try {
        if (existing) await api.put(`/api/endpoints/${existing.id}`, payload);
        else await api.post("/api/endpoints", payload);
        toast("endpoint saved");
        close();
        location.reload();
      } catch (e) { toast(e.message, "error"); }
    } }, "save endpoint"),
  ]);
  closeModal = close;

  testBtn.addEventListener("click", async () => {
    testBtn.disabled = true; testBtn.textContent = "probing…";
    try {
      const { test } = await api.post("/api/endpoints/probe", {
        name: nameIn.value || "probe", kind: kindSel.value,
        base_url: urlIn.value, params: {},
      });
      testBtn.disabled = false;
      testBtn.textContent = test.ok ? `ok — ${test.detail}` : `fail — ${test.detail}`;
      testBtn.style.color = test.ok ? "var(--green-bright)" : "var(--crimson-bright)";
    } catch (e) {
      testBtn.disabled = false; testBtn.textContent = `fail — ${e.message}`;
    }
  });
}
