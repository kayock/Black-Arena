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

  // M2 (v0.8.6): Connection Center strip — live probe status per endpoint,
  // server-side concurrent probes with short timeouts and brief caching.
  let connections = [];
  try {
    const res = await api.get("/api/connections/status");
    connections = res.status || [];
  } catch (e) { /* the strip is an enhancement, never a blocker */ }
  if (connections.length) {
    body.append(el("div", { class: "panel" },
      el("div", { class: "panel-title" }, "CONNECTION STATUS",
        el("button", { class: "btn small", style: { marginLeft: "auto" },
          onclick: async (e) => {
            e.target.textContent = "probing…";
            try { await api.get("/api/connections/status?refresh=1"); } catch {}
            location.reload();
          } }, "re-probe all")),
      el("div", { class: "panel-body", style: { display: "flex", gap: "10px", flexWrap: "wrap" } },
        connections.map((c) => el("div", {
          class: "chip " + (c.ok ? "green" : "orange"),
          title: `${c.detail} · probe ${c.probed_at_ms ?? 0} ms` + (c.fixture ? " · FIXTURE" : ""),
          style: { display: "inline-flex", gap: "6px" } },
          c.ok ? "⌁" : "⚠", `${c.name} `,
          el("span", { class: "muted", style: { fontSize: "10px" } },
            `${c.latency_ms != null ? c.latency_ms + " ms · " : ""}${c.models ?? 0} models${c.fixture ? " · FIXTURE" : ""}`))))));
  }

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

// Dedicated form fields; every OTHER parameter is managed via the extra JSON
// box, which is pre-populated from the stored configuration so nothing is
// invisible or silently dropped (D4).
const DEDICATED_KEYS = ["temperature", "top_p", "max_tokens", "num_ctx", "timeout", "protocol", "thinking"];

function endpointModal(existing, kinds) {
  const baseline = (existing?.params) || {};
  const kindSel = el("select", { id: "ep-kind" }, kinds.map((k) => el("option", { value: k.kind, selected: existing?.kind === k.kind }, `${k.name}`)));
  const nameIn = el("input", { id: "ep-name", value: existing?.name || "", placeholder: "e.g. Kayock Lab Ollama" });
  const urlIn = el("input", { id: "ep-url", value: existing?.base_url || "", placeholder: "http://192.168.1.20:11434" });
  const keyIn = el("input", { value: "", placeholder: existing ? "(unchanged)" : "optional bearer token",
                              title: "stored locally, never echoed, never logged" });
  const fixtureIn = el("input", { type: "checkbox", id: "ep-fixture-chk" });
  fixtureIn.checked = !!(existing?.fixture);
  // dedicated inputs remember the value they were initialized with; only an
  // actual change by the operator alters the stored configuration (D4:
  // "only explicitly edited values may change")
  const mkNum = (key, step, placeholder, title) => {
    const inp = el("input", { type: "number", step: step || "any",
                              value: baseline[key] !== undefined ? baseline[key] : "",
                              placeholder: placeholder || "", title: title || "" });
    inp.dataset.orig = baseline[key] !== undefined ? String(baseline[key]) : "";
    return inp;
  };
  const tempIn = mkNum("temperature", "0.05");
  const topPIn = mkNum("top_p", "0.01");
  const maxTokIn = mkNum("max_tokens");
  const ctxIn = mkNum("num_ctx", "1", "context (ollama num_ctx)");
  const timeoutIn = mkNum("timeout", "1",
    "endpoint inference timeout in seconds — default 1800 s for slow local models; discovery/health probes keep short independent timeouts");
  const protoIn = el("select", { title: "action protocol for models on this endpoint" },
    el("option", { value: "auto" }, "auto (deterministic detection)"),
    el("option", { value: "meridian_native" }, "meridian native"),
    el("option", { value: "als_text_helper" }, "ALS text-helper"),
    el("option", { value: "openai_tool_calls" }, "OpenAI native tool calling"));
  protoIn.value = baseline.protocol || "auto";
  protoIn.dataset.orig = baseline.protocol || "auto";
  const thinkSel = el("select", {},
    el("option", { value: "" }, "provider default"),
    el("option", { value: "true" }, "thinking on"),
    el("option", { value: "false" }, "thinking off"));
  thinkSel.value = baseline.thinking === true ? "true" : baseline.thinking === false ? "false" : "";
  thinkSel.dataset.orig = String(baseline.thinking ?? "");

  const extraKeys = Object.keys(baseline).filter((k) => !DEDICATED_KEYS.includes(k));
  const extraBase = {};
  for (const k of extraKeys) extraBase[k] = baseline[k];   // nested objects, arrays, false/0/null preserved verbatim
  const extraIn = el("textarea", { placeholder: '{"chat_template_kwargs": {"enable_thinking": false}}',
                                   style: { minHeight: "80px" } });
  extraIn.value = Object.keys(extraBase).length ? JSON.stringify(extraBase, null, 2) : "";
  extraIn.dataset.orig = extraIn.value;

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
      el("label", { class: "field", style: { gridColumn: "1 / -1" } },
        el("span", {}, fixtureIn, " "),
        el("span", {}, "FIXTURE endpoint (explicit testing declaration — this endpoint never counts as real inference; the mock adapter kind is always a fixture)")),
      el("label", { class: "field", style: { gridColumn: "1 / -1" } }, "other inference parameters (JSON, passed through verbatim — pre-loaded from the stored configuration)", extraIn)),
    el("div", { class: "muted", style: { fontSize: "11px" } },
      "Editing preserves every stored parameter: untouched fields keep their exact values (including false, 0 and null); only explicitly edited values change. Remove a parameter by prefixing its key with \"!\" in the JSON (e.g. \"!top_k\": 0). Machine addresses and model names are never hardcoded by the app — they live in these records only."),
  );

  // D4: build the params exactly as they would be saved (shared by probe & save)
  function buildParams() {
    let params;
    try {
      params = extraIn.value.trim() ? JSON.parse(extraIn.value) : {};
    } catch (e) {
      throw new Error("other inference parameters must be valid JSON");
    }
    if (params === null || typeof params !== "object" || Array.isArray(params)) {
      throw new Error("other inference parameters must be a JSON object");
    }
    const numFields = [["temperature", tempIn], ["top_p", topPIn], ["max_tokens", maxTokIn],
                       ["num_ctx", ctxIn], ["timeout", timeoutIn]];
    for (const [key, inp] of numFields) {
      const orig = inp.dataset.orig ?? "";
      if (inp.value !== orig) {
        if (inp.value === "") delete params[key];
        else {
          const n = Number(inp.value);
          if (!Number.isFinite(n)) throw new Error(`${key} must be a number`);
          params[key] = n;
        }
      } else if (key in baseline) {
        params[key] = baseline[key];          // unchanged → preserve exactly
      }
    }
    for (const [inp, coerce] of [[protoIn, (v) => v], [thinkSel, (v) => v === "true" ? true : v === "false" ? false : v]]) {
      const key = inp === protoIn ? "protocol" : "thinking";
      const orig = inp.dataset.orig ?? "";
      if (inp.value !== orig) {
        const v = coerce(inp.value);
        if (v === "" || v === undefined || (key === "protocol" && v === "auto")) delete params[key];
        else params[key] = v;
      } else if (key in baseline) {
        params[key] = baseline[key];
      }
    }
    // explicit deletion convention: "!key": <any> removes `key`
    for (const k of Object.keys(params)) {
      if (k.startsWith("!")) { delete params[k.slice(1)]; delete params[k]; }
    }
    return params;
  }

  function buildPayload() {
    const params = buildParams();             // throws with an actionable message
    const payload = {
      name: nameIn.value, kind: kindSel.value, base_url: urlIn.value,
      fixture: fixtureIn.checked ? 1 : 0, params,
    };
    const key = keyIn.value.trim();
    if (key) payload.api_key = key;
    else if (!existing) payload.api_key = "";
    return payload;
  }

  const testBtn = el("button", { class: "btn" }, "test before save");

  let closeModal = () => {};   // v0.8.2: bound after openModal returns (TDZ fix)
  const { close } = openModal(existing ? `edit endpoint — ${existing.name}` : "add endpoint", form, [
    testBtn,
    el("button", { class: "btn", onclick: () => closeModal() }, "cancel"),
    el("button", { class: "btn primary", id: "ep-save", onclick: async () => {
      let payload;
      try { payload = buildPayload(); }
      catch (e) { toast(e.message, "error"); return; }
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

  // D11 (v0.8.5): test the ACTUAL proposed configuration — the parameters the
  // save will store and the typed api key — not an empty placeholder. Secrets
  // are never exposed: the probe response and errors carry no credentials.
  testBtn.addEventListener("click", async () => {
    testBtn.disabled = true; testBtn.textContent = "probing…";
    try {
      const payload = buildPayload();
      payload.name = nameIn.value || "probe";
      const { test } = await api.post("/api/endpoints/probe", payload);
      testBtn.disabled = false;
      testBtn.textContent = test.ok ? `ok — ${test.detail}` : `fail — ${test.detail}`;
      testBtn.style.color = test.ok ? "var(--green-bright)" : "var(--crimson-bright)";
    } catch (e) {
      testBtn.disabled = false; testBtn.textContent = `fail — ${e.message}`;
    }
  });
}
