// First-competition setup assistant (v0.8): guided preflight for a genuine match.
// v0.8.1: append the form panel; clone option nodes per select; expose mode,
// token/action budgets, and optional energy telemetry using existing APIs.
// v0.8.3 Live Competition Integrity: Hunter-vs-Guardian preset initializes real
// roles/scenarios; explicit execution modes (live/fixture/human/mixed); the
// selected configuration persists across navigation and refresh; preflight
// validates the FULL configuration and returns a fingerprint — any setting
// change invalidates it; the backend independently rejects stale or
// live-claimed-fixture configurations; a confirmation summary shows exactly
// which competitors will participate before startup.
import { api } from "../api.js";
import { el, toast, openModal } from "../ui.js";

const STORE_KEY = "black_arena_setup_v1";
const EXEC_MODES = [
  { id: "live", label: "LIVE AI COMPETITION — real inference only" },
  { id: "fixture", label: "FIXTURE TESTING — labeled mock fixtures (not real AI)" },
  { id: "human", label: "HUMAN PARTICIPATION" },
  { id: "mixed", label: "MIXED COMPETITION — explicit combination" },
];

function optionList(items, mapFn) {
  return items.map(mapFn);
}

function isFixture(e) {
  // D5 (v0.8.5): fixture status is explicit metadata or the mock adapter kind
  // — display-name substrings never classify an endpoint (a genuine server
  // named "Mockingbird Workstation" is a genuine server).
  return (e.kind === "mock") || !!e.fixture;
}

export async function renderSetup(container) {
  const [{ endpoints }, { scenarios }, { agents }, meta, protoRes] = await Promise.all([
    api.get("/api/endpoints"),
    api.get("/api/scenarios"),
    api.get("/api/agents"),
    api.get("/api/meta"),
    api.get("/api/protocols").catch(() => ({ protocols: [{ name: "auto", description: "deterministic detection" }] })),
  ]);
  const modes = meta.modes || [];
  const body = el("div", { class: "screen-body" });

  const epLabel = (e) =>
    `${e.name} · ${e.kind}${isFixture(e) ? " · FIXTURE" : ""}`;
  const realEndpoints = endpoints.filter((e) => !isFixture(e));
  const fixtureEndpoints = endpoints.filter(isFixture);

  // ---- restore persisted configuration (v0.8.3 Defect C): the operator's
  // selections survive navigation, refresh and app restarts.
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(STORE_KEY) || "{}"); } catch (_) { saved = {}; }

  const epById = Object.fromEntries(endpoints.map((e) => [e.id, e]));
  const agentById = Object.fromEntries(agents.map((a) => [a.id, a]));

  // Defaults: the Hunter-vs-Guardian preset. Real endpoints are selected
  // explicitly — the builtin mock fixture is NEVER a silent default.
  const defPurpleEp = saved.purple_ep && epById[saved.purple_ep] ? saved.purple_ep
    : (realEndpoints[0]?.id ?? "");
  const defOrangeEp = saved.orange_ep && epById[saved.orange_ep] ? saved.orange_ep
    : (realEndpoints[1]?.id ?? realEndpoints[0]?.id ?? "");
  // v0.8.4: role defaults DERIVE FROM THE SELECTED SCENARIO. The old build
  // hardcoded Hunter->purple / Guardian->orange, which contradicts scenarios
  // authored the other way round (hvgrd_glass_key: purple GUARDIAN protects,
  // orange HUNTER acquires) — agents were told to fight their own objectives.
  let scenarioDoc = null;            // selected scenario definition
  let roleTouched = { purple: !!saved.purple_role, orange: !!saved.orange_role };
  const OFFENSIVE_ROLES = ["hunter", "infiltrator", "ghost", "spy", "scout", "saboteur", "operative"];
  const PROTECTIVE_ROLES = ["guardian", "sentinel", "defender", "warden", "keeper"];
  function templateForRole(role) {
    const rid = (role || "").toLowerCase();
    if (!rid) return "";
    const exact = agents.find((a) => (a.role_id || (a.definition || {}).role || "").toLowerCase() === rid);
    if (exact) return exact.id;
    const fam = OFFENSIVE_ROLES.includes(rid) ? OFFENSIVE_ROLES
      : PROTECTIVE_ROLES.includes(rid) ? PROTECTIVE_ROLES : null;
    if (fam) {
      for (const cand of fam) {
        const t = agents.find((a) => (a.role_id || (a.definition || {}).role || "").toLowerCase() === cand);
        if (t) return t.id;
      }
    }
    return agentById["agt_pip_hunter"] ? "agt_pip_hunter" : (agents[0]?.id ?? "");
  }
  function authoredRolesFor(team) {
    const set = ((scenarioDoc || {}).agents || []).filter((a) => a.team === team)
      .map((a) => (a.role || "").toLowerCase()).filter(Boolean);
    return set;
  }
  async function applyScenarioDerivedRoles() {
    if (!scenarioSelect.value) return;
    try {
      const res = await api.get(`/api/scenarios/${scenarioSelect.value}`);
      scenarioDoc = res.scenario.definition;
    } catch (_) { scenarioDoc = null; return; }
    for (const team of ["purple", "orange"]) {
      if (roleTouched[team]) continue;   // an explicit operator choice wins
      const authored = authoredRolesFor(team);
      if (!authored.length) continue;
      const def = templateForRole(authored[0]);
      if (def) (team === "purple" ? purpleRole : orangeRole).value = def;
    }
  }
  const defMode = saved.mode && modes.some((m) => m.id === saved.mode)
    ? saved.mode : "hunter_vs_guardian";
  const defExecMode = saved.execution_mode || "";

  const scenarioSelect = el("select", { id: "su-scenario", class: "input" });
  const modeSelect = el("select", { id: "su-mode", class: "input" },
    [el("option", { value: "" }, "all modes"),
     ...modes.map((m) => el("option", { value: m.id }, `${m.id} — ${m.name || m.id}`))]);

  function fillScenarios(modeId, preferId) {
    scenarioSelect.innerHTML = "";
    const list = modeId
      ? scenarios.filter((s) => (s.mode || "") === modeId)
      : scenarios.slice();
    if (!list.length) {
      scenarioSelect.append(el("option", { value: "" }, "(no scenarios for this mode)"));
      return;
    }
    for (const s of list) {
      scenarioSelect.append(el("option", { value: s.id },
        `${s.id}${s.mode ? ` · ${s.mode}` : ""}`));
    }
    // prefer the restored scenario, else the preset scenario, else the first
    const wanted = (preferId && list.some((s) => s.id === preferId)) ? preferId
      : (modeId === "hunter_vs_guardian" && list.some((s) => s.id === "hvgrd_glass_key")
          ? "hvgrd_glass_key" : list[0].id);
    scenarioSelect.value = wanted;
  }
  fillScenarios(defMode, saved.scenario);
  modeSelect.value = defMode;
  // defaults are applied after the controls exist (post-declaration bootstrap)
  modeSelect.addEventListener("change", () => {
    // changing the competition mode updates the compatible scenario list;
    // other selections are preserved (never silently replaced)
    fillScenarios(modeSelect.value, saved.scenario);
    applyScenarioDerivedRoles().then(persistAndInvalidate);
  });
  scenarioSelect.addEventListener("change", () => {
    applyScenarioDerivedRoles().then(persistAndInvalidate);
  });

  // ---- controls
  const epOptions = () => optionList(endpoints, (e) => el("option", { value: e.id }, epLabel(e)));
  const roleOptions = () => optionList(agents, (a) => el("option", { value: a.id },
    `${a.id} · ${a.role_id || (a.definition || {}).role || a.name || ""}`));

  const purpleEp = el("select", { id: "su-purple-ep", class: "input" }, epOptions());
  const orangeEp = el("select", { id: "su-orange-ep", class: "input" }, epOptions());
  purpleEp.value = defPurpleEp;
  orangeEp.value = defOrangeEp;
  const purpleModel = el("input", { id: "su-purple-model", placeholder: "purple model identifier",
                                    class: "input" });
  const orangeModel = el("input", { id: "su-orange-model", placeholder: "orange model identifier",
                                    class: "input" });
  purpleModel.value = saved.purple_model || "";
  orangeModel.value = saved.orange_model || "";
  const purpleRole = el("select", { id: "su-purple-role", class: "input" }, roleOptions());
  const orangeRole = el("select", { id: "su-orange-role", class: "input" }, roleOptions());
  purpleRole.value = (saved.purple_role && agentById[saved.purple_role])
    ? saved.purple_role : (purpleRole.options[0]?.value ?? "");
  orangeRole.value = (saved.orange_role && agentById[saved.orange_role])
    ? saved.orange_role : (orangeRole.options[0]?.value ?? "");
  const seedIn = el("input", { id: "su-seed", type: "number", value: saved.seed ?? 42,
                               class: "input", style: { width: "90px" },
                               title: "deterministic scenario seed — used exactly as requested" });
  const actionsIn = el("input", { id: "su-actions", type: "number", value: saved.actions ?? 120,
                                  class: "input", style: { width: "130px" },
                                  title: "action budget per agent", placeholder: "actions" });
  const tokensIn = el("input", { id: "su-tokens", type: "number", value: saved.tokens ?? 40000,
                                 class: "input", style: { width: "140px" },
                                 title: "token budget per agent", placeholder: "tokens" });
  const energyIn = el("input", { type: "checkbox", id: "su-energy" });
  energyIn.checked = !!saved.energy;
  const execModeSel = el("select", { id: "su-execution-mode", class: "input" },
    el("option", { value: "" }, "— select execution mode —"),
    EXEC_MODES.map((m) => el("option", { value: m.id }, m.label)));
  execModeSel.value = defExecMode;

  const energyNote = el("div", { id: "su-energy-note", class: "muted",
    style: { fontSize: "11px", marginTop: "6px" } },
    "Energy telemetry is optional. Leave unchecked unless a physical measurement source is configured — otherwise matches report UNAVAILABLE honestly.");

  // v0.8.4: action protocol selection — lets ALS-specialized models speak
  // their established tool syntax instead of being instructed in Meridian
  // syntax with a parser bolted on. Instructions follow the selection.
  const protocols = protoRes.protocols || [{ name: "auto", description: "deterministic detection" }];
  const protoOptions = () => protocols.map((p) =>
    el("option", { value: p.name, title: p.description || "" },
      p.name === "auto" ? "auto (deterministic detection)" : p.name));
  const purpleProto = el("select", { id: "su-purple-proto", class: "input",
    title: "action protocol for the purple model — its instructions and examples will use this format" },
    protoOptions());
  const orangeProto = el("select", { id: "su-orange-proto", class: "input",
    title: "action protocol for the orange model — its instructions and examples will use this format" },
    protoOptions());
  purpleProto.value = saved.purple_protocol || "auto";
  orangeProto.value = saved.orange_protocol || "auto";
  purpleProto.addEventListener("change", persistAndInvalidate);
  orangeProto.addEventListener("change", persistAndInvalidate);

  // v0.8.4: deliberate role reversal — an explicitly validated mechanism.
  const reversalIn = el("input", { type: "checkbox", id: "su-role-reversal" });
  reversalIn.checked = !!saved.role_reversal;
  const reversalNote = el("span", { class: "muted", style: { fontSize: "11px" } },
    "deliberate role reversal — remaps objectives, intelligence, artifact ownership/placement and team metadata (validated by preflight; unsafe scenarios are rejected)");
  reversalIn.addEventListener("change", persistAndInvalidate);

  const timeoutNote = el("div", { class: "muted", style: { fontSize: "11px", marginTop: "4px" } },
    "inference timeout defaults to 1800 s (application + per endpoint) for slow local models — configurable in Settings and Models & Endpoints; discovery probes keep short independent timeouts.");

  const restoreWarn = el("div", { id: "su-restore-warn", class: "log-code",
    style: { display: saved._restore_error ? "block" : "none", color: "#EF4444",
             fontSize: "12px", marginTop: "8px" } },
    saved._restore_error || "");

  // Explicit model picker alongside manual entry for servers without discovery.
  const modelPickers = {};
  const discoveryGeneration = { purple: 0, orange: 0 };
  for (const side of ["purple", "orange"]) {
    const input = side === "purple" ? purpleModel : orangeModel;
    const picker = el("select", { id: `su-${side}-model-picker`, class: "input",
      "aria-label": `${side} discovered models` },
      el("option", { value: "" }, "Choose discovered model"));
    picker.addEventListener("change", () => {
      if (picker.value) {
        input.value = picker.value;
        persistAndInvalidate();
      }
    });
    input.addEventListener("input", () => {
      picker.value = input.value;
      persistAndInvalidate();
    });
    modelPickers[side] = picker;
  }
  async function refreshModelList(side, epSel, modelIn) {
    const picker = modelPickers[side];
    const generation = ++discoveryGeneration[side];
    const e = epById[epSel.value];
    picker.replaceChildren(el("option", { value: "" }, "Discovering models…"));
    picker.disabled = true;
    if (!e || isFixture(e)) {
      picker.replaceChildren(el("option", { value: "" }, "No discovery needed"));
      return;
    }
    try {
      const { models } = await api.get(`/api/endpoints/${e.id}/models`);
      if (generation !== discoveryGeneration[side]) return;
      const ids = [...new Set((models || []).map(m => m.id).filter(id => typeof id === "string" && id.trim()))];
      picker.replaceChildren(el("option", { value: "" }, ids.length ? "Choose discovered model" : "No models advertised"),
        ...ids.map(id => el("option", { value: id }, id)));
      picker.disabled = !ids.length;
      if (!modelIn.value && ids.length === 1) {
        modelIn.value = ids[0];
        persistAndInvalidate();
      }
      picker.value = ids.includes(modelIn.value) ? modelIn.value : "";
      modelIn.placeholder = ids.length ? "Model ID (manual override)" : "No models advertised — enter ID";
    } catch (_) {
      if (generation !== discoveryGeneration[side]) return;
      picker.replaceChildren(el("option", { value: "" }, "Discovery unavailable"));
      modelIn.placeholder = "Discovery unavailable — enter ID";
    }
  }

  // ---- persistence (Defect C): every field writes through immediately; any
  // change invalidates a previous preflight (the fingerprint no longer
  // describes the configuration).
  const FIELDS = { purple_ep: purpleEp, orange_ep: orangeEp, purple_model: purpleModel,
                   orange_model: orangeModel, purple_role: purpleRole, orange_role: orangeRole,
                   mode: modeSelect, scenario: scenarioSelect, seed: seedIn,
                   actions: actionsIn, tokens: tokensIn, execution_mode: execModeSel };
  function readConfig() {
    return {
      purple_ep: purpleEp.value, orange_ep: orangeEp.value,
      purple_model: purpleModel.value.trim(), orange_model: orangeModel.value.trim(),
      purple_role: purpleRole.value, orange_role: orangeRole.value,
      mode: modeSelect.value, scenario: scenarioSelect.value,
      seed: parseInt(seedIn.value, 10), actions: parseInt(actionsIn.value, 10) || 120,
      tokens: parseInt(tokensIn.value, 10) || 40000, energy: energyIn.checked,
      execution_mode: execModeSel.value,
      purple_protocol: purpleProto.value, orange_protocol: orangeProto.value,
      role_reversal: reversalIn.checked,
    };
  }
  let preflightFP = saved.preflight_fingerprint || "";
  let preflightConfig = saved.validated_config || null;
  const startBtn = el("button", { class: "btn", id: "su-start", disabled: true,
                                  onclick: confirmAndStart }, "start competition");
  const invalidationNote = el("div", { id: "su-invalidated", class: "log-code",
    style: { display: "none", color: "#FBBF24", fontSize: "12px", marginTop: "6px" } });

  function invalidatePreflight(reason) {
    if (!preflightFP) return;
    preflightFP = "";
    preflightConfig = null;
    startBtn.disabled = true;
    invalidationNote.style.display = "block";
    invalidationNote.textContent = `⚠ ${reason} — the previous preflight no longer matches; run preflight validation again before starting.`;
  }

  function persistSilent() {
    const cfg = readConfig();
    localStorage.setItem(STORE_KEY, JSON.stringify({ ...cfg,
      preflight_fingerprint: preflightFP, validated_config: preflightConfig }));
  }
  function persistAndInvalidate() {
    invalidatePreflight("configuration changed");
    persistSilent();
  }
  purpleRole.addEventListener("change", () => { roleTouched.purple = true; persistAndInvalidate(); });
  orangeRole.addEventListener("change", () => { roleTouched.orange = true; persistAndInvalidate(); });
  for (const [key, ctl] of Object.entries(FIELDS)) {
    ctl.addEventListener("change", () => {
      if (key === "purple_ep" || key === "orange_ep") {
        // changing an endpoint invalidates any incompatible model selection
        const side = key.startsWith("purple") ? purpleModel : orangeModel;
        side.value = "";
        refreshModelList(key.startsWith("purple") ? "purple" : "orange", ctl, side);
      }
      persistAndInvalidate();
    });
  }
  energyIn.addEventListener("change", persistAndInvalidate);

  // restore validation: a previously selected endpoint that was deleted (or a
  // session on another machine) surfaces a validation error — never a silent
  // substitution.
  {
    const problems = [];
    for (const side of ["purple", "orange"]) {
      const id = saved[`${side}_ep`];
      if (id && !epById[id]) {
        problems.push(`${side} endpoint '${id}' is no longer registered — select it again`);
      }
      const rid = saved[`${side}_role`];
      if (rid && !agentById[rid]) {
        problems.push(`${side} role '${rid}' no longer exists — select a role again`);
      }
    }
    if (problems.length) {
      saved._restore_error = "RESTORED CONFIGURATION INCOMPLETE: " + problems.join("; ");
      restoreWarn.textContent = saved._restore_error;
      restoreWarn.style.display = "block";
      preflightFP = "";
      preflightConfig = null;
    }
  }

  refreshModelList("purple", purpleEp, purpleModel);
  refreshModelList("orange", orangeEp, orangeModel);
  // v0.8.4 bootstrap: apply scenario-derived role defaults once all controls
  // exist, then record them; any later change invalidates the preflight
  applyScenarioDerivedRoles().then(() => { persistSilent(); });


  // ---- no-real-endpoint gating (Defect A): live competition cannot start
  // when there is no real inference endpoint at all.
  function liveReadiness() {
    const mode = execModeSel.value;
    const p = epById[purpleEp.value], o = epById[orangeEp.value];
    const pFix = !p || isFixture(p), oFix = !o || isFixture(o);
    return {
      mode,
      blockedLive: mode === "live" && (!realEndpoints.length || pFix || oFix),
      noRealEndpoints: !realEndpoints.length,
      pFix, oFix,
    };
  }
  function updateGating() {
    const st = liveReadiness();
    if (st.blockedLive) {
      startBtn.disabled = true;
      invalidationNote.style.display = "block";
      invalidationNote.style.color = "#EF4444";
      invalidationNote.textContent = st.noRealEndpoints
        ? "✗ LIVE AI COMPETITION requires at least one real inference endpoint — none is registered. Register one in Models & Endpoints, or deliberately select Fixture Testing."
        : `✗ LIVE AI COMPETITION requires real inference endpoints on BOTH sides${st.pFix ? " — purple is a fixture" : ""}${st.oFix ? " — orange is a fixture" : ""}. Never silently falls back to mock.`;
    } else {
      invalidationNote.style.color = "#FBBF24";
    }
  }
  execModeSel.addEventListener("change", () => { persistAndInvalidate(); updateGating(); });
  updateGating();

  const preflightOut = el("div", { id: "su-preflight", class: "log-code",
                    style: { marginTop: "10px", minHeight: "40px" } },
    el("span", { class: "muted" },
      "preflight validates the complete configuration — endpoints, models, roles, scenario, seed, budgets, execution mode — and binds the fingerprint"));

  const panel = el("div", { class: "panel" },
    el("div", { class: "panel-title" }, "FIRST LIVE MATCH — Hunter vs Guardian preset"),
    el("div", { class: "panel-body" },
      el("div", { class: "field-row" },
        el("label", { class: "mono", style: { fontSize: "11px", minWidth: "70px" } }, "purple ep"),
        purpleEp,
        el("label", { class: "mono", style: { fontSize: "11px", minWidth: "70px" } }, "orange ep"),
        orangeEp),
      el("div", { class: "field-row", style: { marginTop: "8px" } },
        modelPickers.purple, modelPickers.orange),
      el("div", { class: "field-row", style: { marginTop: "8px" } },
        purpleModel, orangeModel),
      el("div", { class: "field-row", style: { marginTop: "8px" } },
        el("label", { class: "mono", style: { fontSize: "11px", minWidth: "70px" } }, "mode"),
        modeSelect,
        el("label", { class: "mono", style: { fontSize: "11px", minWidth: "70px" } }, "scenario"),
        scenarioSelect,
        seedIn),
      el("div", { class: "field-row", style: { marginTop: "8px" } },
        el("label", { class: "mono", style: { fontSize: "11px", minWidth: "70px" } }, "purple role"),
        purpleRole,
        el("label", { class: "mono", style: { fontSize: "11px", minWidth: "70px" } }, "orange role"),
        orangeRole),
      el("div", { class: "field-row", style: { marginTop: "8px" } },
        el("label", { class: "mono", style: { fontSize: "11px", minWidth: "70px" } }, "purple protocol"),
        purpleProto,
        el("label", { class: "mono", style: { fontSize: "11px", minWidth: "70px" } }, "orange protocol"),
        orangeProto),
      el("div", { class: "field-row", style: { marginTop: "8px", alignItems: "center" } },
        el("label", { class: "mono", style: { fontSize: "12px" } },
          reversalIn, " "), reversalNote),
      timeoutNote,
      el("div", { class: "field-row", style: { marginTop: "8px" } },
        actionsIn,
        el("span", { class: "muted mono", style: { fontSize: "11px" } }, "actions"),
        tokensIn,
        el("span", { class: "muted mono", style: { fontSize: "11px" } }, "tokens")),
      el("div", { class: "field-row", style: { marginTop: "8px", alignItems: "center" } },
        el("label", { class: "mono", style: { fontSize: "11px", minWidth: "70px" } }, "execution"),
        execModeSel),
      el("div", { class: "field-row", style: { marginTop: "8px", alignItems: "center" } },
        el("label", { class: "mono", style: { fontSize: "12px" } },
          energyIn,
          " optional energy telemetry (requires configured measurement source)"),
        energyNote),
      restoreWarn,
      invalidationNote,
      el("div", { style: { marginTop: "10px" } },
        el("button", { class: "btn primary", onclick: preflight }, "run preflight validation"),
        startBtn,
        preflightOut)));

  // Root cause fix (v0.8.1): the panel was built but never attached to the screen body.
  body.append(panel);

  // The validated configuration survives navigation and refresh: if a
  // fingerprint was stored and the restored endpoints all exist, startup stays
  // enabled. The backend independently re-verifies the fingerprint and the
  // actual configuration at creation time (409 on drift), so a stale snapshot
  // can never authorize a different competition.
  if (preflightFP && !restoreWarn.style.display.startsWith("block")) {
    startBtn.disabled = false;
    invalidationNote.style.display = "none";
    preflightOut.append(el("div", { class: "mono", style: { fontSize: "12px", marginTop: "6px" } },
      el("span", { style: { color: "#4ADE80" } },
        `restored validated configuration (fingerprint ${String(preflightFP).slice(0, 12)}…) — settings unchanged since preflight`)));
  }

  function buildPayload() {
    const cfg = readConfig();
    const budget = { actions: cfg.actions, tokens: cfg.tokens };
    return {
      execution_mode: cfg.execution_mode,
      scenario_id: cfg.scenario,
      seed: cfg.seed,
      budget,
      energy: cfg.energy,
      config: cfg.energy ? { energy_sources: [] } : {},
      role_reversal: cfg.role_reversal || undefined,
      roster: {
        purple: { agents: [{ template_id: cfg.purple_role, id: "p1",
                             endpoint_id: cfg.purple_ep, model: cfg.purple_model,
                             protocol: cfg.purple_protocol !== "auto" ? cfg.purple_protocol : undefined,
                             budget }] },
        orange: { agents: [{ template_id: cfg.orange_role, id: "o1",
                             endpoint_id: cfg.orange_ep, model: cfg.orange_model,
                             protocol: cfg.orange_protocol !== "auto" ? cfg.orange_protocol : undefined,
                             budget }] },
      },
    };
  }

  let preflightRequest = 0;
  async function preflight() {
    invalidatePreflight("revalidating configuration");
    persistSilent();
    const snapshot = JSON.stringify(readConfig());
    const request = ++preflightRequest;
    preflightOut.innerHTML = "";
    const payload = buildPayload();
    if (!payload.execution_mode) {
      preflightOut.append(el("div", { style: { color: "#EF4444", fontSize: "12px" } },
        "✗ select an execution mode first — a competition must explicitly choose LIVE, FIXTURE, HUMAN or MIXED"));
      return;
    }
    let res;
    try {
      res = await api.post("/api/preflight", payload);
    } catch (e) {
      if (request !== preflightRequest || snapshot !== JSON.stringify(readConfig())) return;
      preflightOut.append(el("div", { style: { color: "#EF4444", fontSize: "12px" } },
        `✗ preflight failed: ${e.message}`));
      return;
    }
    if (request !== preflightRequest || snapshot !== JSON.stringify(readConfig())) return;
    for (const c of res.checks) {
      preflightOut.append(el("div", { class: "mono", style: { fontSize: "12px" } },
        el("span", { style: { color: c.ok ? "#4ADE80" : "#EF4444" } }, c.ok ? "✓" : "✗"),
        ` ${c.check} — ${c.detail}`));
    }
    if (res.ready && res.fingerprint) {
      preflightFP = res.fingerprint;
      preflightConfig = res.config;
      localStorage.setItem(STORE_KEY, JSON.stringify({ ...readConfig(),
        preflight_fingerprint: preflightFP, validated_config: preflightConfig }));
      preflightOut.append(el("div", { class: "mono", style: { fontSize: "12px", marginTop: "6px" } },
        el("span", { style: { color: "#4ADE80" } },
          `READY — validated configuration bound (fingerprint ${String(res.fingerprint).slice(0, 12)}…). `),
        el("span", { class: "muted" }, "changing ANY setting invalidates it.")));
      startBtn.disabled = false;
      invalidationNote.style.display = "none";
    } else {
      preflightFP = "";
      preflightConfig = null;
      preflightOut.append(el("div", { class: "mono", style: { fontSize: "12px", marginTop: "6px" } },
        el("span", { style: { color: "#EF4444" } }, "NOT READY — resolve the failed checks")));
      startBtn.disabled = true;
      persistSilent();
    }
    updateGating();
  }

  // ---- explicit confirmation (v0.8.3): exactly which competitors participate,
  // with faction colors and verification status, before anything starts.
  async function confirmAndStart() {
    const cfg = readConfig();
    const confirmedFingerprint = preflightFP;
    const p = epById[cfg.purple_ep], o = epById[cfg.orange_ep];
    if (!cfg.execution_mode) { toast("select an execution mode first", "error"); return; }
    if (!preflightFP) { toast("run preflight validation first — the start button should already be disabled", "error"); return; }
    // v0.8.4: the dialog shows each faction's ACTUAL objective from the
    // (possibly reversed) scenario — never merely the selected role.
    let objectives = { purple: [], orange: [] };
    let scenDef = null;
    try {
      const res = await api.get(`/api/scenarios/${cfg.scenario}`);
      scenDef = res.scenario.definition;
      const owners = cfg.role_reversal ? { purple: "orange", orange: "purple" } : { purple: "purple", orange: "orange" };
      for (const ob of (scenDef.objectives || [])) {
        const t = Object.entries(owners).find(([, ow]) => ow === ob.owner)?.[0];
        if (t) objectives[t].push(ob);
      }
    } catch (_) { /* objectives unavailable — dialog still shows roles */ }
    const objLines = (team) => objectives[team].length
      ? objectives[team].map((ob) => el("div", { style: { fontSize: "11.5px", fontFamily: "var(--mono)", marginTop: "3px" } },
        `◦ ${ob.description || ob.type}${cfg.role_reversal ? " (remapped by deliberate reversal)" : ""}`))
      : [el("div", { class: "muted", style: { fontSize: "11px" } }, "(scenario declares no explicit objectives for this faction)")];
    const faction = (team, e, model, roleId, epErr) => {
      const agent = agentById[roleId];
      const isFix = !e || isFixture(e);
      const statusColor = epErr ? "#EF4444" : isFix ? "#FBBF24" : "#4ADE80";
      const statusText = epErr ? "ENDPOINT MISSING"
        : isFix ? "MOCK INFERENCE FIXTURE — NOT REAL AI"
        : "real inference endpoint — verified in preflight";
      const authored = (authoredRolesFor(team)).join(", ") || "—";
      return el("div", { class: `panel ${team === "purple" ? "purple" : ""}`,
        style: { borderColor: team === "purple" ? "#A78BFA" : "#FB923C", marginBottom: "8px" } },
        el("div", { class: "panel-title", style: { color: team === "purple" ? "#C4B5FD" : "#FDBA74" } },
          `${team.toUpperCase()} FACTION`),
        el("div", { class: "panel-body kv" },
          [["endpoint name", e ? e.name : "(missing — must reselect)"],
           ["endpoint type", e ? e.kind : "—"],
           ["model identifier", isFix ? "(fixture — no real model)" : (model || "(BLANK — will be rejected)")],
           ["agent role", agent ? `${agent.id} · ${agent.role_id || (agent.definition || {}).role || agent.name}` : roleId],
           ["scenario-authored role for this faction", authored],
           ["action protocol", team === "purple" ? cfg.purple_protocol : cfg.orange_protocol],
           ["FACTION OBJECTIVE", el("div", {}, ...objLines(team))],
           ["inference verification", el("span", { style: { color: statusColor } }, statusText)]]));
    };
    const cls = cfg.execution_mode === "live" ? "live_inference"
      : cfg.execution_mode === "fixture" ? "mock_inference_fixture"
      : cfg.execution_mode === "human" ? "human_participation" : "mixed_competition";
    const warnFix = (cfg.execution_mode === "fixture" || cfg.execution_mode === "mixed")
      ? el("div", { style: { color: "#FBBF24", fontSize: "13px", margin: "8px 0", border: "1px solid #FBBF24", padding: "6px 8px" } },
          "⚠ FIXTURE COMPETITION — participants are labeled testing fixtures, NOT real AI. This match will be recorded as mock_inference_fixture and titled accordingly.")
      : null;
    const warnReversal = cfg.role_reversal
      ? el("div", { style: { color: "#FBBF24", fontSize: "13px", margin: "8px 0", border: "1px solid #FBBF24", padding: "6px 8px" } },
          "⚠ DELIBERATE ROLE REVERSAL — the scenario's objectives, intelligence, artifact ownership, starting positions and team metadata are remapped between purple and orange. Preflight has validated this configuration; the reversed objectives are shown above.")
      : null;
    const warnRoleConflict = (() => {
      const fam = (r) => PROTECTIVE_ROLES.includes(r) ? "protective"
        : OFFENSIVE_ROLES.includes(r) ? "offensive" : null;
      const pAuth = authoredRolesFor("purple")[0], oAuth = authoredRolesFor("orange")[0];
      const pTpl = (agentById[cfg.purple_role]?.role_id || "").toLowerCase();
      const oTpl = (agentById[cfg.orange_role]?.role_id || "").toLowerCase();
      const conflict = (a, t) => a && t && fam(a) === "protective" && fam(t) !== "protective";
      if (!cfg.role_reversal && (conflict(pAuth, pTpl) || conflict(oAuth, oTpl))) {
        return el("div", { style: { color: "#EF4444", fontSize: "13px", margin: "8px 0", border: "1px solid #EF4444", padding: "6px 8px" } },
          "✗ ROLE/OBJECTIVE CONTRADICTION — a faction's selected archetype fights its scenario objective. Preflight would reject this: choose compatible roles or enable deliberate role reversal.");
      }
      return null;
    })();
    if (confirmedFingerprint !== preflightFP || JSON.stringify(cfg) !== JSON.stringify(readConfig())) {
      toast("configuration changed — run preflight again", "warn");
      return;
    }
    const modal = openModal("confirm competition startup", el("div", {},
      faction("purple", p, cfg.purple_model, cfg.purple_role, !p),
      faction("orange", o, cfg.orange_model, cfg.orange_role, !o),
      warnFix, warnReversal, warnRoleConflict,
      el("div", { class: "panel" },
        el("div", { class: "panel-title" }, "COMPETITION"),
        el("div", { class: "panel-body kv" },
          [["competition mode", cfg.mode || "all modes"],
           ["scenario", cfg.scenario],
           ["requested seed", cfg.seed],
           ["action budget", cfg.actions],
           ["token budget", cfg.tokens],
           ["role reversal", cfg.role_reversal ? "DELIBERATE (validated remap)" : "no"],
           ["energy telemetry", cfg.energy ? "requested (reports measured/unavailable honestly)" : "disabled — UNAVAILABLE honestly"],
           ["execution classification", el("span", { style: { color: cls === "live_inference" ? "#4ADE80" : "#FBBF24" } }, cls)],
           ["validated fingerprint", el("span", { class: "mono", style: { color: "#4ADE80" } },
             String(preflightFP).slice(0, 12) + "…")]])),
      el("div", { class: "muted", style: { fontSize: "11px", marginTop: "8px" } },
        "Starting uses exactly the validated configuration. The backend independently re-verifies it and rejects any drift.")), [
      el("button", { class: "btn", onclick: () => modal.close() }, "cancel"),
      el("button", { class: "btn primary", onclick: async () => {
        modal.close();
        if (confirmedFingerprint !== preflightFP || JSON.stringify(cfg) !== JSON.stringify(readConfig())) {
          toast("configuration changed — run preflight again", "warn");
          return;
        }
        startBtn.disabled = true;
        const payload = buildPayload();
        payload.preflight_fingerprint = confirmedFingerprint;
        payload.title = cfg.execution_mode === "live"
          ? "First live match (setup assistant)"
          : `${cfg.execution_mode} competition (setup assistant)`; // fixture matches are NEVER titled "First live match"
        payload.config = cfg.energy ? { energy_sources: [] } : {};
        let res;
        try {
          res = await api.post("/api/matches", payload);
        } catch (e) {
          toast(`startup rejected: ${e.message}`, "error");
          startBtn.disabled = true;
          invalidatePreflight("startup rejected");
          return;
        }
        try {
          await api.post(`/api/matches/${res.match.id}/start`, {});
        } catch (e) {
          toast(`match ${res.match.id} created but failed to start: ${e.message}`, "error");
          return;
        }
        sessionStorage.setItem("cc_match", res.match.id);
        // D3 (v0.8.5): go straight to the FUNCTIONAL animated arena — the
        // Command Center. The old flow navigated to an incomplete spectator
        // page; the Command Center IS the live view (fullscreen Spectator
        // remains available from it).
        location.hash = "#/command";
      } }, "start — confirmed"),
    ]);
  }

  container.append(el("div", { class: "screen" },
    el("div", { class: "screen-head" },
      el("div", { class: "screen-title" }, "First-Competition Setup"),
      el("div", { class: "screen-sub" },
        "endpoints → models → roles → seed → preflight → genuine competition")),
    body));
}
