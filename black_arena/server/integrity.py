# v0.8.3 Live Competition Integrity: execution modes, validated-configuration
# binding, and live-versus-fixture enforcement.
#
# Shared by /api/preflight and POST /api/matches so the frontend cannot grant
# itself a live competition the backend would refuse, and a competition can
# never be created from a configuration other than the one that was validated.

from ..util.jsonutil import canonical_hash
from ..engine.scenario import role_conflict, apply_role_reversal, role_reversal_rejected

EXECUTION_MODES = ("live", "fixture", "human", "mixed")

# D14 (v0.8.5): established budget defaults, verified against the current
# source (engine/scenario.py: actions 40 / tokens 40000; roster resolution in
# server/api.py applies the same). Omitted budget fields receive these
# defaults BEFORE validation — an omitted field is never an error, and an
# explicit operator value is never replaced.
DEFAULT_BUDGET = {"actions": 40, "tokens": 40000}
MAX_BUDGET_ACTIONS = 100000
MAX_BUDGET_TOKENS = 10_000_000


def is_fixture_endpoint(ep) -> bool:
    """D5 (v0.8.5): an endpoint is a fixture ONLY by explicit declaration.

    Two sources count: the operator's explicit `fixture` metadata flag, or the
    `mock` adapter kind (the builtin fixture adapter). Display-name substrings
    are NEVER consulted — a genuine server named 'Mockingbird Workstation'
    must not be treated as simulated, and mock adapters remain prohibited in
    LIVE competitions."""
    if not ep:
        return True
    kind = (ep.get("kind") or "").lower()
    return bool(ep.get("fixture") or kind == "mock" or kind.endswith(".mock"))


def is_human_agent(agent_entry) -> bool:
    return bool(agent_entry.get("human"))


def participant_kind(agent_entry, ep) -> str:
    """Classify one roster entry: human / external / remote / fixture / live.

    D12 (v0.8.5): external Universal-Participant entries and remote-laboratory
    entries are genuine inference (their own architecture / another lab), so
    they classify distinctly instead of being silently treated as fixtures —
    the old code classified anything without an endpoint as 'fixture', which
    made external participants invisible to validation."""
    if is_human_agent(agent_entry) or (ep or {}).get("kind") == "human":
        return "human"
    if agent_entry.get("participant_id"):
        return "external"
    if agent_entry.get("remote"):
        return "remote"
    return "fixture" if is_fixture_endpoint(ep) else "live"


GENUINE_KINDS = ("live", "external", "remote")


def _side_agents(side) -> list:
    """Normalize a roster side into its list of agent entries.

    Accepts all three shapes so the fingerprint can never silently hash the
    wrong level: the raw request shape ({"agents": [ {...}, ... ]}) — which is
    what callers actually send, the per-participant fields living inside the
    agents list; the pre-normalized validated shape where roster[team] is
    already a LIST of agent dicts; and the older flat per-agent dict."""
    if isinstance(side, list):
        return [a if isinstance(a, dict) else {} for a in side]
    if not isinstance(side, dict):
        return []
    agents = side.get("agents")
    if isinstance(agents, list):
        return [a if isinstance(a, dict) else {} for a in agents]
    if any(side.get(k) is not None for k in ("endpoint_id", "model", "template_id")):
        return [side]
    return []


def endpoint_config_hash(ep):
    if not ep:
        return None
    # Credentials are deliberately excluded from public provenance.
    return canonical_hash({k: ep.get(k) for k in ("kind", "base_url", "params", "fixture")})


def participant_config_hash(participant):
    """Bind execution-relevant registration metadata, excluding credentials
    and volatile heartbeat/status information."""
    if not participant:
        return None
    return canonical_hash({k: participant.get(k) for k in
                           ("id", "type", "architecture", "platform_version",
                            "capabilities", "contact_url")})


def competition_fingerprint(config: dict) -> str:
    """Stable fingerprint of the competition-relevant configuration.

    Everything the operator selected and everything preflight validated feeds
    this hash: execution mode, scenario, seed, global and per-agent budgets,
    energy, and — for EVERY agent on EVERY side — the endpoint, model, role
    template and participant identity. Roster sides are accepted in either
    shape: the raw request shape ({"agents": [ … ]}) or the pre-normalized
    validated shape (a flat per-agent dict). A match creation request carries
    the fingerprint it was validated under; a mismatch proves the
    configuration drifted after preflight (stale preflight) and the request
    is rejected."""
    core = {
        "execution_mode": config.get("execution_mode"),
        "scenario_id": config.get("scenario_id"),
        "seed": config.get("seed"),
        "budget": config.get("budget"),
        "energy": config.get("energy"),
        "role_reversal": bool(config.get("role_reversal")),
        **({"max_turns": config["max_turns"]} if config.get("max_turns") is not None else {}),
        "scenario_hash": config.get("scenario_hash"),
        "settings_hash": config.get("settings_hash"),
        "roster": {
            team: [
                {
                    "id": a.get("id"),
                    "endpoint_id": a.get("endpoint_id"),
                    "model": a.get("model"),
                    "template_id": a.get("template_id"),
                    "human": bool(a.get("human")),
                    "participant_id": a.get("participant_id"),
                    "budget": a.get("budget"),
                    "params": a.get("params"),
                    "definition_hash": a.get("definition_hash"),
                    "endpoint_hash": a.get("endpoint_hash"),
                    "template_hash": a.get("template_hash"),
                    **({"participant_hash": a["participant_hash"]}
                       if a.get("participant_hash") is not None else {}),
                }
                for a in _side_agents(side)
            ]
            for team, side in (config.get("roster") or {}).items()
        },
    }
    return canonical_hash(core)


def _authored_team_roles(scen, team) -> set:
    """Roles the scenario authors for one team (empty when unauthored).
    `scen` is the stored scenario row — agents live under `definition`."""
    if not scen:
        return set()
    defn = scen.get("definition") or (scen if "agents" in scen else {})
    return {(a.get("role") or "").strip().lower()
            for a in (defn.get("agents") or []) if a.get("team") == team}


def _validate_side(db, team, side, mode, checks, scen, scenario_roles,
                   role_reversal=False):
    """Validate one roster side. Returns (ok, participant classification)."""
    ok = True
    agents = side.get("agents") or []
    if not agents:
        checks.append({"check": f"{team} participants", "ok": False,
                       "detail": "no agent configured — select an endpoint, model and role"})
        return False, []
    kinds = []
    for a in agents:
        aid = a.get("id") or team
        ep = db.get_endpoint(a.get("endpoint_id") or "") if a.get("endpoint_id") else None
        kind = participant_kind(a, ep)
        kinds.append(kind)
        # D12 (v0.8.5): external participants and remote-laboratory entries
        # have NO endpoint by design — the endpoint check applies only to
        # kinds that actually use one (live / fixture).
        if kind in ("live", "fixture") and not ep:
            checks.append({"check": f"{team} endpoint ({aid})", "ok": False,
                           "detail": f"endpoint '{a.get('endpoint_id')}' not registered "
                                     f"— it may have been deleted; reselect it, do not fall back silently"})
            ok = False
            kinds[-1] = "missing"
            continue
        if kind in ("live", "fixture") and ep and not ep.get("enabled", 1):
            checks.append({"check": f"{team} endpoint ({ep.get('name')})", "ok": False,
                           "detail": f"endpoint '{ep.get('name')}' is disabled — enable it before running"})
            ok = False
            continue
        if kind == "live":
            model = (a.get("model") or "").strip()
            if not model:
                checks.append({"check": f"{team} model ({aid})", "ok": False,
                               "detail": "blank model identifier — a live competitor needs an "
                                         "actual model id; discover or type one explicitly"})
                ok = False
            else:
                # A single discovery response must establish both reachability
                # and model availability, not two potentially inconsistent probes.
                try:
                    from ..adapters.base import get_adapter
                    models = get_adapter(ep["kind"]).discover(ep)
                    ids = {m.get("id") or m.get("name") for m in models
                           if isinstance(m, dict)}
                    ids.update(m for m in models if isinstance(m, str))
                    ids.discard(None)
                    ids.discard("")
                    if ids and model not in ids:
                        checks.append({"check": f"{team} model ({aid})", "ok": False,
                                       "detail": f"model '{model}' is not offered by endpoint "
                                                 f"'{ep.get('name')}' — verify discovery or correct the id"})
                        ok = False
                    else:
                        checks.append({"check": f"{team} endpoint ({ep.get('name')})",
                                       "ok": True, "detail": ("reachable; model identifier advertised, inference not independently verified"
                                                               if ids else "reachable; no models advertised, manual identifier unverified"),
                                       "verified": bool(ids)})
                except Exception as e:
                    checks.append({"check": f"{team} endpoint ({ep.get('name')})", "ok": False,
                                   "detail": f"unreachable: {str(e)[:120]}"})
                    ok = False
        elif kind == "external":
            # D12: external Universal-Participant entries are validated like
            # any other genuine competitor — registration + contact URL.
            p = db.get_participant(a.get("participant_id") or "")
            if not p:
                checks.append({"check": f"{team} participant ({aid})", "ok": False,
                               "detail": f"external participant "
                                         f"'{a.get('participant_id')}' is not registered "
                                         "— register it first"})
                ok = False
            elif not p.get("contact_url"):
                checks.append({"check": f"{team} participant ({aid})", "ok": False,
                               "detail": "external participant has no contact URL — "
                                         "no observations can be delivered"})
                ok = False
            else:
                checks.append({"check": f"{team} participant ({aid})", "ok": True,
                               "detail": "external participant registered — inference "
                                         "source declared, not independently verified"})
        elif kind == "remote":
            if not a.get("remote") or not (a.get("remote") or {}).get("lab_id"):
                checks.append({"check": f"{team} participant ({aid})", "ok": False,
                               "detail": "remote laboratory entry without lab binding"})
                ok = False
            else:
                checks.append({"check": f"{team} participant ({aid})", "ok": True,
                               "detail": "remote laboratory participation"})
        elif kind == "fixture":
            if mode == "live":
                checks.append({"check": f"{team} endpoint ({ep.get('name')})", "ok": False,
                               "detail": "MOCK/FIXTURE endpoint selected for a LIVE AI "
                                         "competition — choose a real inference endpoint or "
                                         "switch execution mode to Fixture Testing"})
                ok = False
            else:
                checks.append({"check": f"{team} endpoint ({ep.get('name')})", "ok": True,
                               "detail": "MOCK INFERENCE FIXTURE — labeled testing fixture, "
                                         "never real inference"})
        else:  # human
            if mode not in ("human", "mixed"):
                checks.append({"check": f"{team} participant ({aid})", "ok": False,
                               "detail": "human participant requires execution mode "
                                         "'human' or 'mixed'"})
                ok = False
            else:
                checks.append({"check": f"{team} participant ({aid})", "ok": True,
                               "detail": "human participant"})
        # role template exists?
        t = db.get_agent(a.get("template_id") or "") if a.get("template_id") else None
        if a.get("template_id") and not t:
            checks.append({"check": f"{team} role ({aid})", "ok": False,
                           "detail": f"agent template '{a.get('template_id')}' not found"})
            ok = False
        elif t and scen is not None:
            # v0.8.3: roles are roster fiction — the mode defines win conditions
            # and roster agents REPLACE scenario agents of their team, so a
            # template role outside the scenario's own cast is a labeled note,
            # not a rejection (the Hunter-vs-Guardian preset intentionally fields
            # hunter/guardian templates onto hvgrd scenarios). Hard errors remain
            # for missing templates, missing endpoints, and live/fixture rules.
            rid = (t.get("definition") or {}).get("role", t.get("role_id") or "")
            if scenario_roles and rid and rid not in scenario_roles:
                checks.append({"check": f"{team} role ({aid})", "ok": True,
                               "detail": f"role '{rid}' is not part of scenario "
                                         f"'{scen['id']}' cast ({', '.join(sorted(scenario_roles))}) "
                                         "— roster substitution applies; verify this is intended"})
            # v0.8.4 role/objective compatibility: the selected archetype must
            # agree with the objective the scenario assigns this team, unless
            # the operator deliberately requested validated role reversal.
            authored = _authored_team_roles(scen, team)
            for ar in sorted(authored):
                conflict = role_conflict(ar, rid)
                if conflict is None:
                    continue
                if role_reversal:
                    checks.append({"check": f"{team} role/objective ({aid})",
                                   "ok": True,
                                   "detail": f"DELIBERATE ROLE REVERSAL — {conflict}; "
                                             "scenario objectives, intelligence, artifact "
                                             "ownership and placement were remapped"})
                else:
                    checks.append({"check": f"{team} role/objective ({aid})",
                                   "ok": False, "detail": conflict + (
                                       " — select a compatible role for this faction, "
                                       "or enable deliberate role reversal in setup")})
                    ok = False
                break
    return ok, kinds


def _model_not_in_endpoint(ep, model: str) -> bool:
    """True when the endpoint supports discovery and the model is absent.
    Providers without discovery never fail here (manual ids are preserved)."""
    try:
        from ..adapters.base import get_adapter
        ad = get_adapter(ep["kind"])
        if not hasattr(ad, "discover"):
            return False
        r = ad.discover(ep)
        models = r if isinstance(r, list) else None
        if not models:
            return False
        ids = {m.get("id") for m in models if isinstance(m, dict) and m.get("id")}
        ids |= {m.get("name") for m in models if isinstance(m, dict) and m.get("name")}
        ids |= {m for m in models if isinstance(m, str)}
        return bool(ids) and model not in ids
    except Exception:
        return False  # unreachable endpoints are reported by the reachability check


def _scenario_role_requirements(scen) -> set:
    """Roles the scenario expects, from its agents' role fields (if any)."""
    roles = set()
    for a in (scen["definition"].get("agents") or []):
        r = (a.get("role") or "").lower()
        if r and r != "wildcard":
            roles.add(r)
    return roles


def validate_competition_config(db, body: dict) -> dict:
    """Validate a full competition configuration.

    Returns a result dict with ready/checks/config/fingerprint/classification.
    Used by /api/preflight (validate only) and POST /api/matches (enforce)."""
    checks = []

    mode = body.get("execution_mode") or ""
    if mode not in EXECUTION_MODES:
        checks.append({"check": "execution mode", "ok": False,
                       "detail": f"must be one of {', '.join(EXECUTION_MODES)} — "
                                 "explicitly choose Live AI Competition, Fixture Testing, "
                                 "Human Participation or Mixed"})
        return {"ready": False, "checks": checks, "config": None,
                "fingerprint": None, "classification": None}

    scen = db.get_scenario(body.get("scenario_id") or "")
    checks.append({"check": "scenario", "ok": bool(scen),
                   "detail": scen["id"] if scen else "unknown scenario id"})
    scen_roles = _scenario_role_requirements(scen) if scen else set()

    # v0.8.4: deliberate role reversal is an explicitly validated mechanism —
    # never a silent fallback. When requested, the scenario must support the
    # generic purple<->orange remap; when rejected, the configuration fails.
    role_reversal = bool(body.get("role_reversal"))
    if role_reversal and scen:
        reason = role_reversal_rejected(scen.get("definition") or {})
        if reason:
            checks.append({"check": "role reversal", "ok": False, "detail": reason})
            return {"ready": False, "checks": checks, "config": None,
                    "fingerprint": None, "classification": None}
        checks.append({"check": "role reversal", "ok": True,
                       "detail": "deliberate reversal authorized — scenario "
                                 "objectives, intelligence, artifact ownership, "
                                 "placement and team metadata will be remapped"})

    roster = body.get("roster") or {}
    # M1/M2 (v0.8.5): resolve roster_id references BEFORE validating —
    # tournaments, Quick Match and rematches reference SAVED rosters; the
    # preflight must validate the actual competitors those rosters contain,
    # and the fingerprint must bind them (not just the reference id).
    resolved_roster = {}
    for team, side in roster.items():
        if isinstance(side, dict) and side.get("roster_id") and side.get("agents"):
            checks.append({"check": f"{team} roster", "ok": False,
                           "detail": "choose either saved roster or explicit agents, not both"})
            return {"ready": False, "checks": checks, "config": None,
                    "fingerprint": None, "classification": None}
        if isinstance(side, dict) and side.get("roster_id"):
            r = db.get_roster(side["roster_id"])
            if not r:
                checks.append({"check": f"{team} roster", "ok": False,
                               "detail": f"roster '{side['roster_id']}' not found — "
                                         "it may have been deleted; reselect it"})
                return {"ready": False, "checks": checks, "config": None,
                        "fingerprint": None, "classification": None}
            resolved_roster[team] = {"agents": r["definition"].get("agents") or [],
                                     "roster_id": side["roster_id"]}
        else:
            resolved_roster[team] = side
    roster = resolved_roster
    sides = {}
    all_kinds = []
    for team in ("purple", "orange"):
        ok, kinds = _validate_side(db, team, roster.get(team) or {}, mode,
                                   checks, scen, scen_roles,
                                   role_reversal=role_reversal)
        all_kinds.extend(kinds)
        sides[team] = ok

    # seed / budgets: validated when provided. The deliberate setup path
    # (explicit execution_mode) must supply both; legacy callers may omit them
    # and fall back to scenario defaults.
    deliberate = mode is not None and body.get("execution_mode") in EXECUTION_MODES
    seed = body.get("seed")
    if seed is None and scen is not None:
        # D12 (v0.8.5): an omitted seed falls back to the scenario's authored
        # default — the same fallback the creation path applies, so the
        # validated configuration matches what actually runs.
        seed = (scen.get("definition") or {}).get("seed")
    if seed is not None:
        try:
            seed = int(seed)
            assert 0 <= seed < 2 ** 31
        except (TypeError, ValueError, AssertionError):
            checks.append({"check": "seed", "ok": False,
                           "detail": f"seed must be an integer in [0, 2^31), got {seed!r}"})
    # D14 (v0.8.5): budgets — apply the established defaults FIRST, then
    # validate. Omitted fields get DEFAULT_BUDGET (never an error, never a
    # replacement of explicit operator values). Invalid values produce an
    # actionable message naming the offending field.
    budget_in = dict(body.get("budget") or {})
    budget = {
        "actions": budget_in.get("actions") if budget_in.get("actions") is not None
        else DEFAULT_BUDGET["actions"],
        "tokens": budget_in.get("tokens") if budget_in.get("tokens") is not None
        else DEFAULT_BUDGET["tokens"],
    }
    _budget_limits = (("actions", MAX_BUDGET_ACTIONS), ("tokens", MAX_BUDGET_TOKENS))
    for k, upper in _budget_limits:
        v = budget[k]
        if not isinstance(v, int) or isinstance(v, bool) or v <= 0:
            src = "explicitly supplied" if (budget_in.get(k) is not None) else "defaulted"
            checks.append({"check": f"budget {k}", "ok": False,
                           "detail": f"budget.{k} ({src}) must be a positive integer, "
                                     f"got {v!r} — set it in the setup form or omit it "
                                     f"to use the default {DEFAULT_BUDGET[k]}"})
        elif v > upper:
            checks.append({"check": f"budget {k}", "ok": False,
                           "detail": f"budget.{k} = {v} exceeds the supported maximum "
                                     f"{upper} — reduce it or split the competition"})

    energy = bool(body.get("energy"))
    checks.append({"check": "energy telemetry", "ok": True,
                   "detail": "requested — reports measured/unavailable honestly"
                   if energy else "disabled — observatory will report UNAVAILABLE honestly"})

    max_turns_override = body.get("max_turns")
    if max_turns_override is not None:
        if isinstance(max_turns_override, bool) or not isinstance(max_turns_override, int) or not (1 <= max_turns_override <= 400):
            checks.append({"check": "max_turns", "ok": False,
                           "detail": f"max_turns must be an integer in [1, 400], got {max_turns_override!r}"})
        else:
            checks.append({"check": "max_turns", "ok": True,
                           "detail": f"configured round limit: {max_turns_override}"})

    # execution classification
    live_n = sum(all_kinds.count(k) for k in GENUINE_KINDS)
    fix_n, hum_n = (all_kinds.count("fixture"), all_kinds.count("human"))
    ext_n, rem_n = all_kinds.count("external"), all_kinds.count("remote")
    if mode == "live":
        classification = "live_inference"
    elif mode == "fixture":
        classification = "mock_inference_fixture"
    elif mode == "human":
        classification = "human_participation"
    else:
        classification = "mixed_competition"
    checks.append({"check": "execution classification", "ok": True,
                   "detail": f"{classification} ({live_n} live incl. "
                             f"{ext_n} external + {rem_n} remote / "
                             f"{fix_n} fixture / {hum_n} human)"})

    config = {
        "execution_mode": mode,
        "scenario_id": body.get("scenario_id"),
        "seed": seed if isinstance(seed, int) else None,
        "budget": {"actions": budget.get("actions"), "tokens": budget.get("tokens")},
        "energy": energy,
        "role_reversal": role_reversal,
        **({"max_turns": max_turns_override} if isinstance(max_turns_override, int) and not isinstance(max_turns_override, bool) else {}),
        "scenario_hash": canonical_hash((scen or {}).get("definition") or {}),
        "settings_hash": canonical_hash(body.get("config") or {}),
        "roster": {
            team: [
                {
                    "id": a.get("id"),
                    "endpoint_id": a.get("endpoint_id", ""),
                    "model": a.get("model", ""),
                    "template_id": a.get("template_id", ""),
                    "human": bool(a.get("human")),
                    "participant_id": a.get("participant_id"),
                    "budget": a.get("budget"),
                    "params": a.get("params"),
                    "definition_hash": canonical_hash(a),
                    "endpoint_hash": endpoint_config_hash(db.get_endpoint(a.get("endpoint_id") or "") if a.get("endpoint_id") else None),
                    "template_hash": canonical_hash((db.get_agent(a.get("template_id") or "") or {}).get("definition") or {}) if a.get("template_id") else None,
                    "participant_hash": participant_config_hash(db.get_participant(a["participant_id"])) if a.get("participant_id") else None,
                }
                for a in ((roster.get(team) or {}).get("agents") or [])
            ] for team in ("purple", "orange")
        },
    }
    ready = all(c["ok"] for c in checks) and sides.get("purple") and sides.get("orange") \
        and (isinstance(seed, int) or (seed is None and not deliberate))
    return {"ready": bool(ready), "checks": checks, "config": config,
            "fingerprint": competition_fingerprint(config),
            "classification": classification}
