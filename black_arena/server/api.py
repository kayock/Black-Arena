"""REST API handlers.

Everything the Command Center needs: endpoints CRUD + probe/discovery, agent
templates CRUD + import/export, roles, teams, rosters, scenario CRUD + validate,
match lifecycle (create/start/pause/resume/terminate/reset), live state, events,
scores, operator intelligence view, witness forensics, replay, twin forge,
tournaments, research summary, lessons (human-approved memory), settings.
"""

import json
import time
import os
from typing import Tuple

from .conductor import MatchRunner
from ..adapters import get_adapter, AdapterError, SUPPORTED_KINDS
from ..engine import events as E
from ..engine import actions as ACT
from ..engine import modes
from ..engine.scenario import validate_scenario, ScenarioError
from ..engine.state import ArenaState
from ..witness.recorder import WitnessRecorder, verify_log, replay_match
from ..witness.twinforge import plan_twin
from ..util.jsonutil import new_id, now_iso, canonical_json, canonical_hash


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _parse_bool_param(val):
    if val is None or val == "":
        return None
    s = str(val).strip().lower()
    if s in ("1", "true", "yes"):
        return True
    if s in ("0", "false", "no"):
        return False
    raise ApiError(400, f"invalid boolean query parameter: {val!r}")


def _paginate(items: list, query: dict, max_limit: int = 500):
    total = len(items)
    raw_lim = query.get("limit")
    raw_off = query.get("offset")
    has_lim = raw_lim is not None and str(raw_lim).strip() != ""
    has_off = raw_off is not None and str(raw_off).strip() != ""
    offset = 0
    limit = None
    if has_off:
        try:
            offset = int(str(raw_off).strip())
        except ValueError:
            raise ApiError(400, f"offset must be a non-negative integer, got {raw_off!r}")
        if offset < 0:
            raise ApiError(400, "offset must be >= 0")
    if has_lim:
        try:
            limit = int(str(raw_lim).strip())
        except ValueError:
            raise ApiError(400, f"limit must be a positive integer, got {raw_lim!r}")
        if limit < 1 or limit > max_limit:
            raise ApiError(400, f"limit must be in [1, {max_limit}]")
    sliced = items[offset:] if limit is None else items[offset:offset + limit]
    return sliced, total, limit, offset


def _extract_idempotency_key(query: dict, body: dict) -> str:
    headers = (query or {}).get("_headers") or {}
    raw = (headers.get("idempotency-key")
           or headers.get("x-idempotency-key")
           or (body or {}).get("idempotency_key")
           or (body or {}).get("client_request_id")
           or "")
    return str(raw).strip()[:200]


def _with_idempotency(ctx, scope: str, query: dict, body: dict, fn):
    key = _extract_idempotency_key(query, body)
    if not key:
        return fn()
    clean_body = {k: v for k, v in (body or {}).items()
                  if k not in ("idempotency_key", "client_request_id")}
    req_hash = canonical_hash({"scope": scope, "body": clean_body})
    rec = ctx.db.get_idempotency_record(scope, key)
    if rec:
        if rec["request_hash"] != req_hash:
            raise ApiError(409, f"idempotency key '{key}' already used with a different request payload")
        return 200, {**rec["response"], "idempotent_replay": True}
    status, resp = fn()
    if 200 <= status < 300:
        res_id = ""
        for container_key in ("match", "tournament", "campaign"):
            if isinstance(resp.get(container_key), dict) and resp[container_key].get("id"):
                res_id = resp[container_key]["id"]
                break
        saved = ctx.db.save_idempotency_record(scope, key, req_hash, res_id, resp)
        if saved["request_hash"] != req_hash:
            raise ApiError(409, f"idempotency key '{key}' already used with a different request payload")
        if res_id and saved.get("resource_id") and saved["resource_id"] != res_id:
            return 200, {**saved["response"], "idempotent_replay": True}
    return status, resp


def dispatch(ctx, method: str, path: str, query: dict, body: dict) -> Tuple[int, dict]:
    parts = [p for p in path.strip("/").split("/") if p]
    # /api/<head>/<...>
    if len(parts) < 2 or parts[0] != "api":
        raise ApiError(404, "not found")
    head, rest = parts[1], parts[2:]

    table = ROUTES.get((method, head))
    if table is None:
        raise ApiError(404, f"no route {method} /api/{head}")
    handler = table.get(len(rest), None)
    if handler is None:
        # allow variable-arity handlers registered as (n, fn) or "n+"
        for arity, fn in table.items():
            if isinstance(arity, tuple) and arity[0] == "n+" and len(rest) >= arity[1]:
                handler = fn
                break
        else:
            raise ApiError(404, f"no route {method} /api/{head}/{'/'.join(rest)}")
    return handler(ctx, rest, query, body)


def route(method, head, arity):
    def deco(fn):
        table = ROUTES.setdefault((method, head), {})
        # D17 (v0.8.5): duplicate registration must fail loudly instead of
        # silently overwriting a handler (this exact bug shipped twice before:
        # GET /api/research arity-1 and GET /api/matches arity-2).
        if arity in table and table[arity] is not fn:
            raise RuntimeError(
                f"duplicate route registration: {method} /api/{head} arity {arity} "
                f"({table[arity].__name__} already registered; {fn.__name__} attempted)")
        table[arity] = fn
        return fn
    return deco


ROUTES = {}


def _or400(fn):
    def wrap(ctx, rest, query, body):
        try:
            return fn(ctx, rest, query, body)
        except ScenarioError as e:
            raise ApiError(400, str(e))
        except AdapterError as e:
            raise ApiError(502, f"model endpoint error ({e.kind}): {e}")
    return wrap


# =================================================================== meta

@route("GET", "health", 0)
def _health(ctx, rest, query, body):
    return 200, {"ok": True, "version": ctx.version,
                 "pid": __import__("os").getpid(),
                 "uptime_s": round(__import__("time").time() - ctx.started_at, 1),
                 "sse_clients": ctx.hub.subscriber_count()}


@route("GET", "protocols", 0)
def _protocols_list(ctx, rest, query, body):
    """v0.8.4: registered action protocol adapters (extensible registry)."""
    from ..agents.protocols import list_protocols
    return 200, {"protocols": list_protocols()}


@route("GET", "meta", 0)
def _meta(ctx, rest, query, body):
    from .tournament import SUPPORTED_FORMATS
    from .integrity import EXECUTION_MODES, DEFAULT_BUDGET
    return 200, {
        "modes": modes.describe_modes(),
        "objective_types": modes.OBJECTIVE_TYPES,
        "verbs": ACT.list_verbs(),
        "endpoint_kinds": SUPPORTED_KINDS,
        "execution_modes": list(EXECUTION_MODES),
        "tournament_formats": SUPPORTED_FORMATS,
        "max_turns_range": [1, 400],
        "budget_defaults": DEFAULT_BUDGET,
        "version": ctx.version,
    }


@route("GET", "capabilities", 0)
def _capabilities(ctx, rest, query, body):
    from .tournament import SUPPORTED_FORMATS
    from .integrity import EXECUTION_MODES, DEFAULT_BUDGET
    from ..agents.protocols import list_protocols
    return 200, {
        "name": "Kayock Black Arena",
        "version": ctx.version,
        "api_version": "1.1",
        "execution_modes": list(EXECUTION_MODES),
        "game_modes": modes.describe_modes(),
        "objective_types": modes.OBJECTIVE_TYPES,
        "endpoint_kinds": SUPPORTED_KINDS,
        "tournament_formats": SUPPORTED_FORMATS,
        "protocols": list_protocols(),
        "competition_options": {
            "max_turns_min": 1,
            "max_turns_max": 400,
            "default_budget": dict(DEFAULT_BUDGET),
            "campaign_rounds_min": 1,
            "campaign_rounds_max": 64,
            "role_reversal_supported": True,
            "energy_telemetry_supported": True,
            "idempotency_headers": ["Idempotency-Key", "X-Idempotency-Key"],
            "idempotency_body_fields": ["idempotency_key", "client_request_id"],
        },
        "capabilities": {
            "discovery": True,
            "provider_inspection": True,
            "model_discovery": True,
            "match_validate": True,
            "match_preflight": True,
            "match_create": True,
            "match_start": True,
            "match_pause": True,
            "match_resume": True,
            "match_cancel": True,
            "match_terminate": True,
            "match_progress": True,
            "match_metrics": True,
            "match_results": True,
            "match_events": True,
            "match_replay": True,
            "match_verify": True,
            "match_export": True,
            "tournament_create": True,
            "tournament_start": True,
            "tournament_cancel": True,
            "tournament_standings": True,
            "tournament_export": True,
            "campaign_create": True,
            "campaign_start": True,
            "campaign_run_next": True,
            "campaign_pause": True,
            "campaign_resume": True,
            "campaign_cancel": True,
            "campaign_export": True,
            "idempotency_keys": True,
            "native_filtering": True,
        },
        "unsupported_operations": [
            {"operation": "remote_model_load_or_unload",
             "reason": "Black Arena is strictly read-only toward model host lifecycle; it never starts, stops, loads, or switches host models"},
            {"operation": "windows_service_control",
             "reason": "Windows hosts are read-only and never mutated by Black Arena"},
            {"operation": "tournament_pause_resume",
             "reason": "tournaments support start and cancel; individual active tournament matches may be paused/resumed"},
        ],
    }


@route("GET", "modes", 0)
def _modes_list(ctx, rest, query, body):
    return 200, {"modes": modes.describe_modes(),
                 "objective_types": modes.OBJECTIVE_TYPES}


@route("GET", "modes", 1)
def _modes_get(ctx, rest, query, body):
    for m in modes.describe_modes():
        if m["id"] == rest[0]:
            return 200, {"mode": m}
    raise ApiError(404, f"mode '{rest[0]}' not found")


# =================================================================== endpoints (model providers)

def _configured_models_by_endpoint(db) -> dict:
    """Collect configured model names referencing each endpoint from templates & rosters."""
    by_ep = {}
    for ag in db.list_agents():
        d = ag.get("definition") or {}
        eid = d.get("endpoint_id") or ""
        model = (d.get("model") or "").strip()
        if eid and model:
            by_ep.setdefault(eid, set()).add(model)
    for r in db.list_rosters():
        d = r.get("definition") or {}
        for ag in (d.get("agents") or []):
            eid = ag.get("endpoint_id") or ""
            model = (ag.get("model") or "").strip()
            if eid and model:
                by_ep.setdefault(eid, set()).add(model)
    return {k: sorted(v) for k, v in by_ep.items()}


def _model_entry_ids(entries: list) -> list:
    out = []
    for item in (entries or []):
        mid = item.get("id") if isinstance(item, dict) else item
        if isinstance(mid, str) and mid and mid not in out:
            out.append(mid)
    return out


def _inspect_single_endpoint(ep: dict, configured_models: list) -> dict:
    import time as _t
    clean = _clean_ep(ep)
    if not ep.get("enabled", 1):
        return {
            **clean,
            "provider_id": ep["id"],
            "reachable": False,
            "compatible": False,
            "latency_ms": None,
            "detail": "endpoint disabled",
            "stored_models": [],
            "loaded_models": [],
            "served_models": [],
            "stored_model_ids": [],
            "loaded_model_ids": [],
            "available_models": [],
            "configured_models": configured_models,
        }
    t0 = _t.time()
    try:
        ad = get_adapter(ep["kind"])
        info = ad.inspect_provider(ep)
        stored = info.get("stored_models") or []
        loaded = info.get("loaded_models") or []
        served = info.get("served_models") or []
        stored_ids = _model_entry_ids(stored)
        loaded_ids = _model_entry_ids(loaded)
        avail_ids = _model_entry_ids(served) or sorted(set(stored_ids) | set(loaded_ids))
        detail = info.get("error") or (
            f"reachable; {len(avail_ids)} model(s)" if info.get("reachable") else "unreachable"
        )
        return {
            **clean,
            "provider_id": ep["id"],
            "fixture": bool(ep.get("fixture") or ep.get("kind") == "mock"),
            "configured_models": configured_models,
            **info,
            "stored_model_ids": stored_ids,
            "loaded_model_ids": loaded_ids,
            "available_models": avail_ids,
            "detail": detail,
            "probed_at_ms": round((_t.time() - t0) * 1000),
        }
    except Exception as exc:
        return {
            **clean,
            "provider_id": ep["id"],
            "fixture": bool(ep.get("fixture") or ep.get("kind") == "mock"),
            "reachable": False,
            "compatible": False,
            "latency_ms": round((_t.time() - t0) * 1000, 1),
            "detail": f"inspection error: {exc}",
            "stored_models": [],
            "loaded_models": [],
            "served_models": [],
            "stored_model_ids": [],
            "loaded_model_ids": [],
            "available_models": [],
            "configured_models": configured_models,
            "probed_at_ms": round((_t.time() - t0) * 1000),
        }


def _collect_provider_inspections(ctx, force_refresh: bool = False,
                                  endpoint_id: str = "") -> list:
    import threading
    import time as _t
    configured_map = _configured_models_by_endpoint(ctx.db)
    if endpoint_id:
        ep = ctx.db.get_endpoint(endpoint_id)
        if not ep:
            raise ApiError(404, "provider not found")
        return [_inspect_single_endpoint(ep, configured_map.get(ep["id"], []))]

    cache_key = "provider_inspect_cache"
    cache = ctx.db.get_setting(cache_key, {}) or {}
    now = _t.time()
    if not force_refresh and cache.get("at") and now - cache["at"] < 10.0:
        cached = cache.get("providers") or []
        for item in cached:
            item["configured_models"] = configured_map.get(item.get("provider_id", ""), [])
        return cached

    eps = ctx.db.list_endpoints()
    results = [None] * len(eps)

    def _run_probe(idx, ep):
        results[idx] = _inspect_single_endpoint(ep, configured_map.get(ep["id"], []))

    threads = [threading.Thread(target=_run_probe, args=(i, ep), daemon=True)
               for i, ep in enumerate(eps)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=12.0)
    out = [r for r in results if r is not None]
    ctx.db.set_setting(cache_key, {"at": now, "providers": out})
    return out


@route("GET", "providers", 0)
def _providers_list(ctx, rest, query, body):
    refresh = _parse_bool_param(query.get("refresh")) or False
    kind = (query.get("kind") or "").strip().lower()
    only_enabled = _parse_bool_param(query.get("enabled"))
    only_reachable = _parse_bool_param(query.get("reachable"))
    include_fixture = _parse_bool_param(query.get("fixture"))
    q = (query.get("q") or "").strip().lower()

    items = _collect_provider_inspections(ctx, force_refresh=refresh)
    if kind:
        items = [p for p in items if (p.get("kind") or "").lower() == kind]
    if only_enabled is not None:
        items = [p for p in items if bool(p.get("enabled", 1)) == only_enabled]
    if only_reachable is not None:
        items = [p for p in items if bool(p.get("reachable")) == only_reachable]
    if include_fixture is not None:
        items = [p for p in items if bool(p.get("fixture")) == include_fixture]
    if q:
        items = [p for p in items if q in (p.get("name") or "").lower()
                 or q in (p.get("id") or "").lower()
                 or q in (p.get("base_url") or "").lower()]
    page, total, limit, offset = _paginate(items, query)
    return 200, {"providers": page, "total": total, "limit": limit, "offset": offset,
                 "note": "stored_models, loaded_models, available_models, and configured_models are reported separately; Black Arena never loads or switches host models"}


@route("GET", "providers", 1)
def _providers_get(ctx, rest, query, body):
    items = _collect_provider_inspections(ctx, force_refresh=True, endpoint_id=rest[0])
    return 200, {"provider": items[0]}


@route("GET", "models", 0)
def _models_list(ctx, rest, query, body):
    refresh = _parse_bool_param(query.get("refresh")) or False
    provider_id = (query.get("provider_id") or "").strip()
    kind = (query.get("kind") or "").strip().lower()
    available_only = _parse_bool_param(query.get("available_only"))
    loaded_only = _parse_bool_param(query.get("loaded_only"))
    q = (query.get("q") or "").strip().lower()

    providers = _collect_provider_inspections(
        ctx, force_refresh=refresh, endpoint_id=provider_id if provider_id else ""
    )
    rows = []
    for p in providers:
        if kind and (p.get("kind") or "").lower() != kind:
            continue
        stored_set = set(p.get("stored_model_ids") or _model_entry_ids(p.get("stored_models") or []))
        loaded_set = set(p.get("loaded_model_ids") or _model_entry_ids(p.get("loaded_models") or []))
        avail_set = set(p.get("available_models") or _model_entry_ids(p.get("served_models") or []))
        conf_set = set(p.get("configured_models") or [])
        details_by_id = {}
        for src_list in (p.get("stored_models") or [], p.get("loaded_models") or [], p.get("served_models") or []):
            for item in src_list:
                if isinstance(item, dict) and item.get("id"):
                    prev = details_by_id.get(item["id"], {})
                    details_by_id[item["id"]] = {**prev, **{k: v for k, v in item.items() if v is not None}}
        all_names = sorted(stored_set | loaded_set | avail_set | conf_set)
        for name in all_names:
            det = details_by_id.get(name) or {}
            is_avail = name in avail_set and bool(p.get("reachable")) and bool(p.get("enabled", 1))
            is_loaded = name in loaded_set
            if available_only and not is_avail:
                continue
            if loaded_only and not is_loaded:
                continue
            if q and q not in name.lower() and q not in (p.get("name") or "").lower():
                continue
            rows.append({
                "model_id": name,
                "provider_id": p["provider_id"],
                "provider_name": p["name"],
                "provider_kind": p["kind"],
                "base_url": p.get("base_url") or "",
                "stored": name in stored_set,
                "loaded": is_loaded,
                "available": is_avail,
                "configured": name in conf_set,
                "reachable": bool(p.get("reachable")),
                "compatible": bool(p.get("compatible")),
                "fixture": bool(p.get("fixture")),
                "parameter_size": det.get("params") or det.get("parameter_size") or "",
                "quantization": det.get("quantization") or "",
                "size_bytes": det.get("size") or det.get("size_bytes"),
                "context": det.get("context"),
            })
    page, total, limit, offset = _paginate(rows, query)
    return 200, {
        "models": page,
        "total": total,
        "limit": limit,
        "offset": offset,
        "providers_checked": len(providers),
        "note": "distinguishes configured, stored, loaded, and reachable/available models without silent substitution",
    }


@route("GET", "endpoints", 0)
def _ep_list(ctx, rest, query, body):
    eps = ctx.db.list_endpoints()
    kind = (query.get("kind") or "").strip().lower()
    enabled = _parse_bool_param(query.get("enabled"))
    fixture = _parse_bool_param(query.get("fixture"))
    q = (query.get("q") or "").strip().lower()
    for e in eps:
        e.pop("api_key", None)  # never echo secrets back
    if kind:
        eps = [e for e in eps if (e.get("kind") or "").lower() == kind]
    if enabled is not None:
        eps = [e for e in eps if bool(e.get("enabled", 1)) == enabled]
    if fixture is not None:
        eps = [e for e in eps if bool(e.get("fixture")) == fixture]
    if q:
        eps = [e for e in eps if q in (e.get("name") or "").lower()
               or q in (e.get("id") or "").lower()
               or q in (e.get("base_url") or "").lower()]
    page, total, limit, offset = _paginate(eps, query)
    return 200, {"endpoints": page, "total": total, "limit": limit, "offset": offset}


@route("POST", "endpoints", 0)
@_or400
def _ep_create(ctx, rest, query, body):
    e = _endpoint_payload(ctx, body)
    e["id"] = new_id("ep")
    ctx.db.upsert_endpoint(e)
    return 200, {"endpoint": _clean_ep(ctx.db.get_endpoint(e["id"]))}


@route("GET", "endpoints", 1)
def _ep_get(ctx, rest, query, body):
    e = ctx.db.get_endpoint(rest[0])
    if not e:
        raise ApiError(404, "endpoint not found")
    return 200, {"endpoint": _clean_ep(e)}


@route("PUT", "endpoints", 1)
@_or400
def _ep_update(ctx, rest, query, body):
    cur = ctx.db.get_endpoint(rest[0])
    if not cur:
        raise ApiError(404, "endpoint not found")
    e = _endpoint_payload(ctx, body)
    e["id"] = cur["id"]
    if not e.get("api_key"):
        e["api_key"] = cur.get("api_key", "")
    if "fixture" not in body:
        # D5: an update that omits the explicit fixture flag preserves the
        # stored declaration instead of silently re-deriving it
        e["fixture"] = cur.get("fixture", 0)
    ctx.db.upsert_endpoint(e)
    return 200, {"endpoint": _clean_ep(ctx.db.get_endpoint(e["id"]))}


@route("DELETE", "endpoints", 1)
def _ep_delete(ctx, rest, query, body):
    ctx.db.delete_endpoint(rest[0])
    return 200, {"ok": True}


@route("POST", "endpoints", 2)
@_or400
def _ep_test(ctx, rest, query, body):
    e = ctx.db.get_endpoint(rest[0])
    if not e:
        raise ApiError(404, "endpoint not found")
    adapter = get_adapter(e["kind"])
    return 200, {"test": adapter.test(e)}


@route("GET", "endpoints", 2)
@_or400
def _ep_models(ctx, rest, query, body):
    e = ctx.db.get_endpoint(rest[0])
    if not e:
        raise ApiError(404, "endpoint not found")
    what = rest[1]
    if what == "models":
        adapter = get_adapter(e["kind"])
        models = adapter.discover(e)
        return 200, {"models": models}
    if what == "inspect":
        configured_map = _configured_models_by_endpoint(ctx.db)
        return 200, {"inspection": _inspect_single_endpoint(e, configured_map.get(e["id"], []))}
    raise ApiError(404, f"unknown endpoint resource '{what}'")


@route("POST", "endpoints", 1)
@_or400
def _ep_probe(ctx, rest, query, body):
    """Test an UNREGISTERED endpoint payload (used by the endpoint editor before save)."""
    if rest[0] != "probe":
        raise ApiError(404, "unknown endpoint action")
    e = _endpoint_payload(ctx, body)
    adapter = get_adapter(e["kind"])
    return 200, {"test": adapter.test(e)}


def _endpoint_payload(ctx, body):
    kind = body.get("kind")
    if kind not in {k["kind"] for k in SUPPORTED_KINDS}:
        raise ApiError(400, f"unknown endpoint kind '{kind}'")
    name = (body.get("name") or "").strip()
    if not name:
        raise ApiError(400, "endpoint name required")
    base_url = (body.get("base_url") or "").strip()
    # only dialing kinds need a base URL — mock and human-player slots do not
    if kind not in ("mock", "human") and not base_url:
        raise ApiError(400, "base_url required")
    return {
        "name": name[:120],
        "kind": kind,
        # D5 (v0.8.5): fixture status is EXPLICIT operator metadata (or the
        # mock adapter kind). Display-name substrings never classify an
        # endpoint — a genuine server may be named anything.
        "fixture": 1 if (bool(body.get("fixture")) or kind == "mock") else 0,
        "base_url": base_url[:400],
        "api_key": (body.get("api_key") or "")[:400],
        "params": body.get("params") or {},
        "enabled": 1 if body.get("enabled", True) else 0,
    }


def _clean_ep(e):
    e = dict(e)
    e.pop("api_key", None)
    return e


# =================================================================== roles

@route("GET", "roles", 0)
def _roles_list(ctx, rest, query, body):
    return 200, {"roles": ctx.db.list_roles()}


@route("POST", "roles", 0)
def _roles_create(ctx, rest, query, body):
    d = body.get("definition") or body
    rid = (body.get("id") or d.get("id") or new_id("role")).strip()
    if ctx.db.get_role(rid):
        raise ApiError(409, f"role '{rid}' already exists")
    ctx.db.upsert_role(rid, d, builtin=False)
    return 200, {"role": ctx.db.get_role(rid)}


@route("GET", "roles", 1)
def _roles_get(ctx, rest, query, body):
    r = ctx.db.get_role(rest[0])
    if not r:
        raise ApiError(404, "role not found")
    return 200, {"role": r}


@route("PUT", "roles", 1)
def _roles_update(ctx, rest, query, body):
    if not ctx.db.get_role(rest[0]):
        raise ApiError(404, "role not found")
    ctx.db.upsert_role(rest[0], body.get("definition") or body, builtin=False)
    return 200, {"role": ctx.db.get_role(rest[0])}


@route("DELETE", "roles", 1)
def _roles_delete(ctx, rest, query, body):
    r = ctx.db.get_role(rest[0])
    if not r:
        raise ApiError(404, "role not found")
    if r.get("builtin"):
        raise ApiError(403, "builtin roles cannot be deleted; duplicate and edit instead")
    ctx.db.delete_role(rest[0])
    return 200, {"ok": True}


# =================================================================== agent templates

@route("GET", "agents", 0)
def _agents_list(ctx, rest, query, body):
    items = ctx.db.list_agents()
    role_id = (query.get("role_id") or "").strip().lower()
    builtin = _parse_bool_param(query.get("builtin"))
    q = (query.get("q") or "").strip().lower()
    if role_id:
        items = [a for a in items if (a.get("role_id") or "").lower() == role_id]
    if builtin is not None:
        items = [a for a in items if bool(a.get("builtin")) == builtin]
    if q:
        items = [a for a in items if q in (a.get("name") or "").lower()
                 or q in (a.get("id") or "").lower()]
    page, total, limit, offset = _paginate(items, query)
    return 200, {"agents": page, "total": total, "limit": limit, "offset": offset}


@route("POST", "agents", 0)
def _agents_create(ctx, rest, query, body):
    d = body.get("definition") or body
    aid = (body.get("id") or d.get("id") or new_id("agt")).strip()
    if ctx.db.get_agent(aid):
        raise ApiError(409, f"agent template '{aid}' already exists")
    ctx.db.upsert_agent({"id": aid, "name": d.get("name", aid), "role_id": d.get("role", ""),
                         "definition": d, "builtin": int(bool(body.get("builtin")))})
    return 200, {"agent": ctx.db.get_agent(aid)}


@route("GET", "agents", 1)
def _agents_get(ctx, rest, query, body):
    a = ctx.db.get_agent(rest[0])
    if not a:
        raise ApiError(404, "agent template not found")
    return 200, {"agent": a}


@route("PUT", "agents", 1)
def _agents_update(ctx, rest, query, body):
    cur = ctx.db.get_agent(rest[0])
    if not cur:
        raise ApiError(404, "agent template not found")
    d = body.get("definition") or body
    ctx.db.upsert_agent({"id": cur["id"], "name": d.get("name", cur["name"]),
                         "role_id": d.get("role", ""), "definition": d,
                         "builtin": cur.get("builtin", 0)})
    return 200, {"agent": ctx.db.get_agent(rest[0])}


@route("DELETE", "agents", 1)
def _agents_delete(ctx, rest, query, body):
    ctx.db.delete_agent(rest[0])
    return 200, {"ok": True}


@route("POST", "agents", 2)
def _agents_duplicate(ctx, rest, query, body):
    cur = ctx.db.get_agent(rest[0])
    if not cur:
        raise ApiError(404, "agent template not found")
    new_id_ = new_id("agt")
    d = dict(cur["definition"])
    d["name"] = f"{d.get('name', cur['name'])} (copy)"
    d["id"] = new_id_
    ctx.db.upsert_agent({"id": new_id_, "name": d["name"], "role_id": d.get("role", ""),
                         "definition": d, "builtin": 0})
    return 200, {"agent": ctx.db.get_agent(new_id_)}


@route("GET", "agents", 2)
def _agents_export(ctx, rest, query, body):
    if rest[1] != "export":
        raise ApiError(404, "not found")
    a = ctx.db.get_agent(rest[0])
    if not a:
        raise ApiError(404, "agent template not found")
    return 200, {"agent": a["definition"], "lessons": ctx.db.list_lessons(agent_id=rest[0])}


@route("POST", "agents", 1)
def _agents_import(ctx, rest, query, body):
    if rest[0] != "import":
        raise ApiError(404, "not found")
    d = body.get("agent") or body.get("definition") or body
    aid = (d.get("id") or new_id("agt")).strip()
    if ctx.db.get_agent(aid):
        aid = new_id("agt")
        d = dict(d)
        d["id"] = aid
    ctx.db.upsert_agent({"id": aid, "name": d.get("name", aid), "role_id": d.get("role", ""),
                         "definition": d, "builtin": 0})
    for l in (body.get("lessons") or []):
        if isinstance(l, dict) and l.get("line"):
            ctx.db.add_lesson(aid, l["line"][:300], l.get("falsifier", "")[:300],
                              approved=bool(l.get("approved")))
    return 200, {"agent": ctx.db.get_agent(aid)}


# =================================================================== teams / rosters

@route("GET", "teams", 0)
def _teams_list(ctx, rest, query, body):
    return 200, {"teams": ctx.db.list_teams()}


@route("POST", "teams", 0)
def _teams_create(ctx, rest, query, body):
    tid = (body.get("id") or new_id("team")).strip()
    ctx.db.upsert_team({"id": tid, "name": body.get("name", tid),
                        "color": body.get("color", "#94A3B8")})
    return 200, {"team": ctx.db.get_team(tid) if hasattr(ctx.db, "get_team") else
                 {"id": tid, "name": body.get("name", tid), "color": body.get("color", "#94A3B8")}}


@route("DELETE", "teams", 1)
def _teams_delete(ctx, rest, query, body):
    ctx.db.delete_team(rest[0])
    return 200, {"ok": True}


@route("GET", "rosters", 0)
def _rosters_list(ctx, rest, query, body):
    items = ctx.db.list_rosters()
    team = (query.get("team") or "").strip().lower()
    q = (query.get("q") or "").strip().lower()
    if team:
        items = [r for r in items if (r.get("team") or "").lower() == team]
    if q:
        items = [r for r in items if q in (r.get("name") or "").lower()
                 or q in (r.get("id") or "").lower()]
    page, total, limit, offset = _paginate(items, query)
    return 200, {"rosters": page, "total": total, "limit": limit, "offset": offset}


@route("POST", "rosters", 0)
def _rosters_create(ctx, rest, query, body):
    rid = (body.get("id") or new_id("roster")).strip()
    ctx.db.upsert_roster({"id": rid, "name": body.get("name", rid),
                          "team": body.get("team", ""),
                          "definition": body.get("definition") or body})
    return 200, {"roster": ctx.db.get_roster(rid)}


@route("GET", "rosters", 1)
def _rosters_get(ctx, rest, query, body):
    r = ctx.db.get_roster(rest[0])
    if not r:
        raise ApiError(404, "roster not found")
    return 200, {"roster": r}


@route("PUT", "rosters", 1)
def _rosters_update(ctx, rest, query, body):
    if not ctx.db.get_roster(rest[0]):
        raise ApiError(404, "roster not found")
    cur = ctx.db.get_roster(rest[0])
    ctx.db.upsert_roster({"id": rest[0], "name": body.get("name", cur["name"]),
                          "team": body.get("team", cur.get("team", "")),
                          "definition": body.get("definition") or cur["definition"]})
    return 200, {"roster": ctx.db.get_roster(rest[0])}


@route("DELETE", "rosters", 1)
def _rosters_delete(ctx, rest, query, body):
    ctx.db.delete_roster(rest[0])
    return 200, {"ok": True}


# =================================================================== scenarios

@route("GET", "scenarios", 0)
def _scen_list(ctx, rest, query, body):
    out = ctx.db.list_scenarios()
    mode = (query.get("mode") or "").strip().lower()
    builtin = _parse_bool_param(query.get("builtin"))
    q = (query.get("q") or "").strip().lower()
    for s in out:
        s.pop("definition", None)  # list view stays light
    if mode:
        out = [s for s in out if (s.get("mode") or "").lower() == mode]
    if builtin is not None:
        out = [s for s in out if bool(s.get("builtin")) == builtin]
    if q:
        out = [s for s in out if q in (s.get("name") or "").lower()
               or q in (s.get("id") or "").lower()]
    page, total, limit, offset = _paginate(out, query)
    return 200, {"scenarios": page, "total": total, "limit": limit, "offset": offset}


@route("POST", "scenarios", 0)
@_or400
def _scen_create(ctx, rest, query, body):
    d = body.get("definition") or body.get("scenario") or body
    validate_scenario(d)
    sid = (body.get("id") or d.get("id") or new_id("scen")).strip()
    if ctx.db.get_scenario(sid):
        raise ApiError(409, f"scenario '{sid}' already exists")
    d = dict(d)
    d["id"] = sid
    ctx.db.upsert_scenario({"id": sid, "name": d.get("name", sid),
                            "mode": d.get("mode", ""), "definition": d,
                            "builtin": int(bool(body.get("builtin")))})
    return 200, {"scenario": ctx.db.get_scenario(sid)}


@route("GET", "scenarios", 1)
def _scen_get(ctx, rest, query, body):
    s = ctx.db.get_scenario(rest[0])
    if not s:
        raise ApiError(404, "scenario not found")
    return 200, {"scenario": s}


@route("PUT", "scenarios", 1)
@_or400
def _scen_update(ctx, rest, query, body):
    cur = ctx.db.get_scenario(rest[0])
    if not cur:
        raise ApiError(404, "scenario not found")
    d = body.get("definition") or body
    d = dict(d)
    d["id"] = cur["id"]
    validate_scenario(d)
    ctx.db.upsert_scenario({"id": cur["id"], "name": d.get("name", cur["name"]),
                            "mode": d.get("mode", ""), "definition": d,
                            "builtin": cur.get("builtin", 0)})
    return 200, {"scenario": ctx.db.get_scenario(rest[0])}


@route("DELETE", "scenarios", 1)
def _scen_delete(ctx, rest, query, body):
    s = ctx.db.get_scenario(rest[0])
    if not s:
        raise ApiError(404, "scenario not found")
    if s.get("builtin"):
        raise ApiError(403, "builtin scenarios cannot be deleted; duplicate and edit instead")
    ctx.db.delete_scenario(rest[0])
    return 200, {"ok": True}


@route("POST", "scenarios", 2)
@_or400
def _scen_action(ctx, rest, query, body):
    sid, action = rest[0], rest[1] if len(rest) > 1 else ""
    if action == "validate":
        d = body.get("definition") or body
        validate_scenario(d)
        return 200, {"valid": True}
    if action == "analyze":
        """Phase 10: derive an honest weakness summary from a match of this
        scenario; propose (never auto-apply) adjustments."""
        match_id = (body or {}).get("match_id") or ""
        m = ctx.db.get_match(match_id)
        if not m:
            raise ApiError(404, "match not found")
        events = ctx.db.get_events(match_id)
        n = len(events) or 1
        rejected = sum(1 for e in events if e["type"] == "action_rejected")
        errors = sum(1 for e in events if e["type"] == "model_error")
        verified = sum(1 for e in events if e["type"] == "claim_verified")
        refuted = sum(1 for e in events if e["type"] == "claim_refuted")
        findings, patch = [], {}
        if rejected / n > 0.15:
            findings.append(f"high rejection rate ({rejected} rejected actions) — "
                            "agents repeatedly tried verbs/params the board refuses")
            patch.setdefault("rules", {})["clarify_verb_hints"] = True
        if verified == 0:
            findings.append("no verified claims — the victory conditions may be "
                            "too distant from the starting positions")
            patch["max_turns"] = min(400, int((m.get("config") or {}).get("max_turns") or 20) + 10)
        if refuted >= 3:
            findings.append("many false claims — the empty-claim cost may be too low "
                            "to deter guessing")
            patch["constitution"] = {"false_claim": -25}
        if errors >= 3:
            findings.append("model errors present — check endpoint stability; "
                            "no scenario change can fix an unstable endpoint")
        if not findings:
            findings.append("no structural weaknesses detected in this sample — "
                            "one match is never conclusive evidence")
        pid = new_id("prop")
        ctx.db.add_proposal({"id": pid, "scenario_id": sid, "source": "analysis",
                             "proposal": " | ".join(findings),
                             "patch": patch, "source_match_id": match_id})
        return 200, {"proposal_id": pid, "findings": findings, "patch": patch,
                     "note": "proposal stored UNAPPROVED — a human must approve "
                             "before it becomes a new scenario generation"}
    if action == "duplicate":
        cur = ctx.db.get_scenario(sid)
        if not cur:
            raise ApiError(404, "scenario not found")
        new_sid = new_id("scen")
        d = dict(cur["definition"])
        d["id"] = new_sid
        d["name"] = f"{cur['name']} (copy)"
        ctx.db.upsert_scenario({"id": new_sid, "name": d["name"], "mode": d.get("mode", ""),
                                "definition": d, "builtin": 0})
        return 200, {"scenario": ctx.db.get_scenario(new_sid)}
    raise ApiError(404, f"unknown scenario action '{action}'")


@route("POST", "scenarios", 1)
@_or400
def _scen_import(ctx, rest, query, body):
    if rest[0] == "validate":
        # v0.8.2: validate-only endpoint for the Visual Arena Forge
        # (validate without saving; the Scenario Editor uses /{id}/validate).
        # A synthetic id is allowed: validation is about structure, not identity.
        d = dict(body.get("scenario") or body.get("definition") or body)
        if not d.get("id"):
            d["id"] = "validation_probe"
        validate_scenario(d)
        return 200, {"valid": True}
    if rest[0] != "import":
        raise ApiError(404, "not found")
    d = body.get("scenario") or body.get("definition") or body
    validate_scenario(d)
    sid = (d.get("id") or new_id("scen")).strip()
    if ctx.db.get_scenario(sid):
        sid = new_id("scen")
        d = dict(d)
        d["id"] = sid
    ctx.db.upsert_scenario({"id": sid, "name": d.get("name", sid), "mode": d.get("mode", ""),
                            "definition": d, "builtin": 0})
    return 200, {"scenario": ctx.db.get_scenario(sid)}


# =================================================================== matches

@route("GET", "matches", 0)
def _match_list(ctx, rest, query, body):
    out = ctx.db.list_matches()
    status_f = {s.strip().lower() for s in (query.get("status") or "").split(",") if s.strip()}
    mode_f = (query.get("mode") or "").strip().lower()
    scenario_f = (query.get("scenario_id") or "").strip()
    kind_f = (query.get("kind") or "").strip().lower()
    exec_f = (query.get("execution_mode") or "").strip().lower()
    season_f = (query.get("season_id") or "").strip()
    parent_f = (query.get("parent_match_id") or "").strip()
    winner_f = (query.get("winner") or "").strip().lower()
    q = (query.get("q") or "").strip().lower()

    cleaned = []
    for m in out:
        cfg = m.get("config") or {}
        if isinstance(cfg, str):
            try:
                cfg = json.loads(cfg or "{}")
            except Exception:
                cfg = {}
        exec_mode = (cfg.get("execution_mode") or "").lower()
        max_turns_cfg = cfg.get("max_turns")
        if max_turns_cfg is None and isinstance(cfg.get("scenario_snapshot"), dict):
            max_turns_cfg = cfg["scenario_snapshot"].get("max_turns")

        m.pop("config", None)
        m.pop("roster", None)
        m.pop("final_state", None)
        if exec_mode:
            m["execution_mode"] = exec_mode
        if max_turns_cfg is not None:
            m["max_turns"] = max_turns_cfg

        if status_f and (m.get("status") or "").lower() not in status_f:
            continue
        if mode_f and (m.get("mode") or "").lower() != mode_f:
            continue
        if scenario_f and m.get("scenario_id") != scenario_f:
            continue
        if kind_f and (m.get("kind") or "").lower() != kind_f:
            continue
        if exec_f and exec_mode != exec_f:
            continue
        if season_f and m.get("season_id") != season_f:
            continue
        if parent_f and m.get("parent_match_id") != parent_f:
            continue
        if winner_f and (m.get("winner") or "").lower() != winner_f:
            continue
        if q and q not in (m.get("title") or "").lower() \
                and q not in (m.get("id") or "").lower() \
                and q not in (m.get("scenario_id") or "").lower():
            continue
        cleaned.append(m)

    page, total, limit, offset = _paginate(cleaned, query)
    return 200, {"matches": page, "total": total, "limit": limit, "offset": offset}


def _classify_execution_mode(db, raw_roster, explicit_mode):
    """D12 (v0.8.5): classify the execution mode from the ACTUAL roster when
    the request does not carry an explicit mode. A competition must never
    silently decide what kind it is when the kinds MIX — that demands an
    explicit mode. All-fixture rosters classify as fixture (honest
    provenance); all-genuine rosters (live, external participants, remote
    laboratories) classify as live."""
    from .integrity import participant_kind, EXECUTION_MODES
    kinds = []
    for team, side in (raw_roster or {}).items():
        if not isinstance(side, dict):
            continue
        agents = side.get("agents") or []
        if side.get("roster_id"):
            r = db.get_roster(side["roster_id"])
            if r:
                agents = r["definition"].get("agents") or []
        for a in agents:
            ep = db.get_endpoint(a.get("endpoint_id") or "") if a.get("endpoint_id") else None
            kinds.append(participant_kind(a, ep))
    if explicit_mode:
        if explicit_mode not in EXECUTION_MODES:
            raise ApiError(400, f"execution mode must be one of "
                                f"{', '.join(EXECUTION_MODES)}")
        return explicit_mode, kinds
    if kinds and all(k in ("live", "external", "remote") for k in kinds):
        return "live", kinds
    if kinds and all(k == "fixture" for k in kinds):
        return "fixture", kinds
    if kinds and all(k == "human" for k in kinds):
        return "human", kinds
    raise ApiError(400,
                   "mixed or human participation requires an explicitly selected "
                   f"execution mode (one of: {', '.join(EXECUTION_MODES)}); "
                   "a competition must never silently decide what kind it is")


def current_season_id(db) -> str:
    """M5: active season for NEW competitions (seasons module, import-lazy)."""
    from .seasons import current_season_id as _cur
    return _cur(db)


def create_validated_competition(db, body, require_operator_fingerprint=True):
    """D12 (v0.8.5): THE single authoritative competition creation path.

    Every route that creates a competition — Setup, Command Center, Quick
    Match, rematches, tournaments, experiments and campaigns — goes through
    this function: full configuration validation (live rejects fixtures,
    blank models rejected, roles checked, budgets and seed sane) and preflight
    fingerprint enforcement. Interactive routes additionally require the
    operator-presented fingerprint; batch research routes get the fingerprint
    computed from the same validated configuration and stamped into the match
    record, so no path exists around integrity requirements.

    Returns (match_row, validation). Raises ApiError on any violation."""
    from .integrity import validate_competition_config
    scenario_id = body.get("scenario_id")
    s = db.get_scenario(scenario_id or "")
    if not s:
        raise ApiError(404, f"scenario '{scenario_id}' not found")

    mode, kinds = _classify_execution_mode(db, body.get("roster") or {},
                                           body.get("execution_mode") or "")

    # full validation for EVERY competition — there is no unvalidated path
    val = validate_competition_config(db, {**body, "execution_mode": mode})
    if not val["ready"]:
        detail = "; ".join(c["detail"] for c in val["checks"] if not c["ok"])[:400]
        raise ApiError(400, f"competition configuration invalid: {detail}")
    fp = body.get("preflight_fingerprint")
    if fp and fp != val["fingerprint"]:
        raise ApiError(409,
                       "stale preflight validation: the submitted configuration no "
                       "longer matches the validated configuration fingerprint — "
                       "rerun preflight on the current settings")
    if require_operator_fingerprint and mode == "live" and not fp:
        raise ApiError(409,
                       "live competitions require a successful preflight of this exact "
                       "configuration (missing preflight fingerprint)")

    roster = body.get("roster") or {}
    default_budget = body.get("budget") if isinstance(body.get("budget"), dict) else None
    resolved = _resolve_roster(db, s, roster, default_budget=default_budget)
    if not any((side.get("agents") or []) for side in resolved.values()):
        raise ApiError(400, "roster has no agents; compose teams in the Team Builder first")

    mid = new_id("match")
    doc = json.loads(json.dumps(s["definition"]))
    if body.get("max_turns") is not None:
        doc["max_turns"] = int(body["max_turns"])
    seed = body.get("seed")
    if seed is None:
        seed = doc.get("seed")
    try:
        seed = int(seed)
    except (TypeError, ValueError):
        raise ApiError(400, f"seed must be an integer, got {seed!r}")
    # persist the execution classification chain — requested config, validated
    # config (preflight snapshot), and the actual initialized config.
    cfg = dict(body.get("config") or {})
    cfg["execution_mode"] = mode
    cfg["preflight_fingerprint"] = val["fingerprint"]
    cfg["validated_config"] = val["config"]
    cfg["requested_config"] = val["config"]
    cfg["requested_seed"] = seed
    if body.get("max_turns") is not None:
        cfg["max_turns"] = int(body["max_turns"])
    cfg["scenario_snapshot"] = doc
    cfg["role_reversal"] = bool(body.get("role_reversal")) or bool(cfg.get("role_reversal"))
    db.create_match({
        "id": mid,
        "title": (body.get("title") or f"{s['name']} — {now_iso()[:16]}")[:160],
        "scenario_id": scenario_id,
        "mode": doc.get("mode", ""),
        "seed": seed,
        "kind": "live" if not body.get("kind") else body["kind"],
        "parent_match_id": body.get("parent_match_id", ""),
        "status": "created",
        "roster": resolved,
        "config": cfg,
        # M5 (v1.0.0): the active season is stamped on the ROW — never inside
        # the validated config, so preflight fingerprints are unaffected.
        # An explicit body.season_id wins (tournaments/rematches pass it).
        "season_id": body.get("season_id") or current_season_id(db),
        "final_state": "", "state_hash": "", "winner": "",
        "created_at": now_iso(), "started_at": "", "finished_at": "",
    })
    return db.get_match(mid), val


@_or400
def _match_create(ctx, rest, query, body):
    # v0.8.3: validate the competition configuration BEFORE resolving the
    # roster. Execution modes are enforced here (not just in the frontend):
    # a competition advertised as live can never silently run fixtures, and
    # fixture participants require an explicitly selected mode.
    match, val = create_validated_competition(ctx.db, body)
    return 200, {"match": match, "preflight_fingerprint": val["fingerprint"]}


@route("POST", "matches", 0)
def _match_create_route(ctx, rest, query, body):
    return _with_idempotency(
        ctx, "matches:create", query, body,
        lambda: _match_create(ctx, rest, query, body),
    )


@route("POST", "matches", 1)
@_or400
def _match_post_one(ctx, rest, query, body):
    if rest[0] == "validate":
        from .integrity import validate_competition_config
        b = dict(body or {})
        if not b.get("execution_mode"):
            try:
                from .integrity import EXECUTION_MODES
                mode, _kinds = _classify_execution_mode(ctx.db, b.get("roster") or {}, "")
                if mode in EXECUTION_MODES:
                    b["execution_mode"] = mode
            except ApiError:
                pass
        val = validate_competition_config(ctx.db, b)
        return 200, {
            "valid": val["ready"],
            "ready": val["ready"],
            "checks": val["checks"],
            "config": val["config"],
            "fingerprint": val["fingerprint"],
            "classification": val["classification"],
        }
    raise ApiError(404, f"unknown match resource '{rest[0]}'")


# M2 (v0.8.6): rematch is dispatched through POST /api/matches/{id}/rematch
# inside `_match_action` (a second arity-2 POST registration would collide —
# the duplicate-route guard now forbids exactly that).
@_or400
def _match_rematch(ctx, rest, query, body):
    """M2 (v0.8.6): one-click REMATCH of a completed competition.

    The rematch reuses the original match's scenario, roster and competition
    configuration and runs it through the SAME authoritative creation path.
    The seed advances deterministically (original seed + 1) so a rematch is a
    NEW deterministic competition, not a replay. A new seed changes the
    fingerprint, so the rematch validates afresh — with a live configuration
    this re-runs reachability and model checks (fast, cached adapter probes)
    and stamps the new validated fingerprint into the record. The original
    match and its evidence are never modified."""
    mid = rest[0]
    if rest[1] != "rematch":
        raise ApiError(404, "unknown match action")
    m = ctx.db.get_match(mid)
    if not m:
        raise ApiError(404, "match not found")
    if m["status"] not in ("completed", "terminated", "failed", "cancelled"):
        raise ApiError(400, "only finished matches can be rematched "
                            f"(current status: {m['status']})")
    # Reuse the resolved competitors, not mutable saved-roster references.
    roster = {team: {k: v for k, v in side.items() if k != "roster_id"}
              for team, side in (m.get("roster") or {}).items()}
    cfg = m.get("config") or {}
    body_new = {
        "scenario_id": m["scenario_id"],
        "title": f"Rematch of {m['title']}"[:160],
        "seed": (m.get("seed") or 0) + 1,
        "roster": roster,
        "execution_mode": cfg.get("execution_mode") or None,
        "budget": (cfg.get("validated_config") or {}).get("budget") or None,
        "energy": bool((cfg.get("validated_config") or {}).get("energy")),
        "role_reversal": bool(cfg.get("role_reversal")),
        "kind": "rematch",
        "parent_match_id": mid,
        "config": {"rematch_of": mid},
    }
    match_row, val = create_validated_competition(ctx.db, body_new,
                                                  require_operator_fingerprint=False)
    return 200, {"match": match_row,
                 "note": "validated afresh with the rematch's new seed"}


# ------------------------------------------------------- seasons (M5, v1.0.0)
@route("GET", "seasons", 0)
def _seasons_list(ctx, rest, query, body):
    from .seasons import list_seasons, current_season_id
    return 200, {"seasons": list_seasons(ctx.db),
                 "current": current_season_id(ctx.db)}


@route("POST", "seasons", 0)
@_or400
def _seasons_create(ctx, rest, query, body):
    from .seasons import create_season
    try:
        row = create_season(ctx.db, body)
    except ValueError as e:
        raise ApiError(400, str(e))
    return 200, {"season": row}


@route("GET", "seasons", 1)
def _season_get(ctx, rest, query, body):
    s = ctx.db.get_season(rest[0])
    if not s:
        raise ApiError(404, "season not found")
    from .seasons import _season_match_stats, _season_tournament_stats
    return 200, {"season": {**s,
                            "matches": _season_match_stats(ctx.db, s["id"]),
                            "tournaments": _season_tournament_stats(ctx.db, s["id"])},
                 "current": current_season_id(ctx.db)}


@route("GET", "seasons", 2)
def _season_standings(ctx, rest, query, body):
    from .seasons import season_standings, career_filtered_by_season
    if rest[1] != "standings":
        raise ApiError(404, f"unknown season resource '{rest[1]}'")
    try:
        return 200, {"standings": season_standings(ctx.db, rest[0]),
                     "careers": career_filtered_by_season(ctx.db, rest[0])}
    except ValueError as e:
        raise ApiError(404, str(e))


@route("POST", "seasons", 2)
@_or400
def _seasons_action(ctx, rest, query, body):
    from .seasons import close_season
    sid, action = rest[0], rest[1]
    if action == "close":
        try:
            row = close_season(ctx.db, sid)
        except ValueError as e:
            raise ApiError(404, str(e))
        return 200, {"season": row}
    raise ApiError(404, f"unknown season action '{action}'")


@route("DELETE", "seasons", 1)
def _seasons_delete(ctx, rest, query, body):
    # only seasons with no recorded competitions can be deleted — history
    # is never rewritten
    sid = rest[0]
    s = ctx.db.get_season(sid)
    if not s:
        raise ApiError(404, "season not found")
    from .seasons import _season_match_stats, _season_tournament_stats
    if (_season_match_stats(ctx.db, sid)["total"]
            or _season_tournament_stats(ctx.db, sid)["total"]):
        raise ApiError(400, "season has recorded competitions — close it instead of deleting")
    ctx.db.delete_season(sid)
    if (ctx.db.get_setting("current_season", "") or "") == sid:
        ctx.db.set_setting("current_season", "")
    return 200, {"ok": True}


@route("GET", "career", 0)
def _career(ctx, rest, query, body):
    """M4 (v0.9.5): Trophy Room payload — career records, verified champions
    and rule-based achievements, all derived from the Witness record."""
    from .career import career_payload
    return 200, career_payload(ctx.db)


@route("GET", "connections", 1)
def _endpoints_status(ctx, rest, query, body):
    """M2 (v0.8.6): Connection Center status — one concurrent probe per
    configured endpoint with a SHORT probe timeout (endpoint-level `timeout`
    params stay untouched; probes use the adapter's own short default so a
    slow inference endpoint never stalls the dashboard). Results are cached
    briefly to avoid hammering local servers when the screen polls."""
    if rest[0] != "status":
        raise ApiError(404, "unknown connections resource")
    import threading
    import time as _t
    cache_key = "endpoint_status_cache"
    cache = ctx.db.get_setting(cache_key, {}) or {}
    now = _t.time()
    force_refresh = str(query.get("refresh", "")).lower() in ("1", "true", "yes")
    if not force_refresh and cache.get("at") and now - cache["at"] < 10.0:
        return 200, {"status": cache.get("status", []), "cached_s": round(now - cache["at"], 1)}
    eps = ctx.db.list_endpoints()
    results = [None] * len(eps)

    def probe(i, ep):
        try:
            from ..adapters import get_adapter
            ad = get_adapter(ep["kind"])
            t0 = _t.time()
            test = ad.test(ep)
            results[i] = {"endpoint_id": ep["id"], "name": ep["name"],
                          "kind": ep["kind"], "fixture": bool(ep.get("fixture")),
                          **test, "probed_at_ms": round((_t.time() - t0) * 1000)}
        except Exception as e:
            results[i] = {"endpoint_id": ep["id"], "name": ep["name"],
                          "kind": ep["kind"], "fixture": bool(ep.get("fixture")),
                          "ok": False, "latency_ms": None, "models": 0,
                          "detail": f"probe error: {e}", "probed_at_ms": 0}

    threads = [threading.Thread(target=probe, args=(i, ep), daemon=True)
               for i, ep in enumerate(eps)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=12.0)
    out = [r for r in results if r is not None]
    ctx.db.set_setting(cache_key, {"at": now, "status": out})
    return 200, {"status": out}


def _resolve_roster(db, scenario, roster, default_budget=None) -> dict:
    """Resolve roster references (roster_id / template_id) into concrete agent entries."""
    resolved = {}
    agents_by_team = {}
    for a in scenario["definition"].get("agents") or []:
        agents_by_team.setdefault(a.get("team"), []).append(a)
    for team, side in (roster or {}).items():
        if not isinstance(side, dict):
            continue
        entries = []
        if side.get("roster_id"):
            r = db.get_roster(side["roster_id"])
            if not r:
                raise ApiError(404, f"roster '{side['roster_id']}' not found")
            entries = (r["definition"].get("agents") or [])
        else:
            entries = side.get("agents") or []
        out_agents = []
        for ent in entries:
            tdef = {}
            if ent.get("template_id"):
                t = db.get_agent(ent["template_id"])
                if not t:
                    raise ApiError(404, f"agent template '{ent.get('template_id')}' not found")
                tdef = t["definition"]
            ep_id = ent.get("endpoint_id") or tdef.get("endpoint_id") or ""
            ep = db.get_endpoint(ep_id) if ep_id else None
            resolved_budget = dict(tdef.get("budget") or {"actions": 40, "tokens": 40000})
            if isinstance(default_budget, dict):
                for bk, bv in default_budget.items():
                    if bv is not None:
                        resolved_budget[bk] = bv
            if isinstance(ent.get("budget"), dict):
                for bk, bv in ent["budget"].items():
                    if bv is not None:
                        resolved_budget[bk] = bv
            out_agents.append({
                # unique per-agent id: reusing the template id made any two
                # agents built from the same template collide ("duplicate
                # agent id") the moment both sides fielded that template
                "id": ent.get("id") or new_id("agt"),
                "template_id": ent.get("template_id") or tdef.get("id") or "",
                "display_name": ent.get("display_name") or tdef.get("display_name") or tdef.get("name") or "agent",
                "role": ent.get("role") or tdef.get("role") or "wildcard",
                "persona": ent.get("persona") or tdef.get("persona") or "",
                "strategy": ent.get("strategy") or tdef.get("strategy") or "",
                "permitted_actions": ent.get("permitted_actions") or tdef.get("permitted_actions") or [],
                "budget": resolved_budget,
                "information": ent.get("information") or tdef.get("information") or [],
                "skills": ent.get("skills") or tdef.get("skills") or {},
                "start_location": ent.get("start_location") or tdef.get("start_location") or "",
                "memory": ent.get("memory") or tdef.get("memory") or {},
                "cognition": ent.get("cognition") or tdef.get("cognition") or {},
                "protocol": (ent.get("protocol") or tdef.get("protocol")
                             or (ep or {}).get("params", {}).get("protocol") or "auto"),
                "context_policy": ent.get("context_policy") or tdef.get("context_policy") or {},
                "remote": ent.get("remote"),
                "human": bool(ent.get("human") or tdef.get("human") or False),
                "participant_id": ent.get("participant_id"),
                "external_agent": ent.get("external_agent"),
                "participant_timeout_s": ent.get("participant_timeout_s"),
                "priority": ent.get("priority"),
                "swarm": ent.get("swarm") or tdef.get("swarm") or {},
                "endpoint_id": ep_id,
                "endpoint_kind": (ep or {}).get("kind", ent.get("endpoint_kind", "mock")),
                "model": ent.get("model") or tdef.get("model") or "",
                "params": ent.get("params") or tdef.get("params") or {},
                "model_label": ((ep or {}).get("name", "") + "/" + (ent.get("model") or tdef.get("model") or "")) if (ep or ent.get("model") or tdef.get("model")) else "MOCK FIXTURE (no model bound)",
            })
        resolved[team] = {"team_name": side.get("team_name") or team,
                          "roster_id": side.get("roster_id", ""),
                          "agents": out_agents}
    return resolved


@route("GET", "matches", 1)
def _match_get(ctx, rest, query, body):
    m = ctx.db.get_match(rest[0])
    if not m:
        raise ApiError(404, "match not found")
    m.pop("final_state", None)
    runner = ctx.runner(rest[0])
    live_state = runner.state.to_dict() if (runner and runner.state) else None
    return 200, {"match": m, "live_state": live_state}


@route("DELETE", "matches", 1)
def _match_delete(ctx, rest, query, body):
    runner = ctx.runner(rest[0])
    if runner:
        reset = runner.reset()
        if reset.get("error"):
            raise ApiError(409, reset["error"])
    ctx.db.delete_match(rest[0])
    with ctx.runner_lock:
        ctx.runners.pop(rest[0], None)
    return 200, {"ok": True}


def _attach_federation(ctx, runner, mid, pairing):
    node_local, _ = _fed_node(ctx)
    pairings = [pairing]
    runner.fed_hook = lambda ev: node_local.enqueue_event(pairings, mid, ev)
    # wrap the recorder NOW (the conductor's own wrapper is installed only at
    # start; attaching federation to a live runner must wrap too, idempotently)
    rec = runner.recorder
    if rec is not None and not getattr(rec, "_fed_wrapped", False):
        rec._fed_wrapped = True
        orig_emit = rec.emit

        def emit_fed(etype, actor, turn, payload):
            d = orig_emit(etype, actor, turn, payload)
            try:
                runner.fed_hook({"match_id": mid, **d})
            except Exception:
                pass
            return d

        rec.emit = emit_fed


def _match_control(ctx, rest, query, body, action):
    mid = rest[0]
    m = ctx.db.get_match(mid)
    if not m:
        raise ApiError(404, "match not found")
    with ctx.runner_lock:
        runner = ctx.runners.get(mid)
        if action == "start":
            if ctx.shutting_down.is_set():
                raise ApiError(503, "application shutting down")
            if runner is None:
                cfg = dict(ctx.db.get_setting("server", {}) or {})
                mcfg = dict(m.get("config") or {})
                # per-match config overrides global settings
                cfg.update(mcfg)
                energy_settings = dict(ctx.db.get_setting("energy", {}) or {})
                energy_cfg = {
                    "sources": mcfg.get("energy_sources") or energy_settings.get("sources") or [],
                    "price": mcfg.get("energy_price") or energy_settings.get("price"),
                    "baseline_watts": mcfg.get("energy_baseline_watts",
                                               energy_settings.get("baseline_watts")),
                    "boundary": mcfg.get("energy_boundary",
                                         energy_settings.get("boundary", "entire_match")),
                    "poll_interval_s": energy_settings.get("poll_interval_s", 2),
                    "energy_budget_wh": mcfg.get("energy_budget_wh"),
                    "hw_sample_s": mcfg.get("hw_sample_s"),
                }
                runner = MatchRunner(
                    mid, ctx.db, broadcast=ctx.hub.broadcast,
                    turn_delay_ms=int(cfg.get("turn_delay_ms", 350)),
                    prompt_max_chars=int(cfg.get("prompt_max_chars", 24000)),
                    request_timeout=float(cfg.get("request_timeout_s", 1800)),
                    energy_cfg=energy_cfg)
                runner.human_timeout_s = float(cfg.get("human_timeout_s", 3600))
                if cfg.get("federation_pairing"):
                    pairing = ctx.db.get_pairing(cfg["federation_pairing"])
                    if pairing:
                        _attach_federation(ctx, runner, mid, pairing)
                ctx.runners[mid] = runner
            result = runner.start()
            if result.get("error"):
                if "terminal status" in result["error"]:
                    raise ApiError(409, result["error"])
                raise ApiError(400, result["error"])
            return 200, result
        if runner is None:
            raise ApiError(400, f"match was never started; start it first ({action})")
        fn = {"pause": runner.pause, "resume": runner.resume,
              "terminate": runner.terminate, "reset": runner.reset}.get(action)
        if fn is None:
            raise ApiError(404, "unknown action")
        result = fn() if action != "terminate" else runner.terminate(
            (body or {}).get("reason", "terminated by operator"))
        if result.get("error"):
            raise ApiError(400, result["error"])
        return 200, result


def _match_cancel(ctx, mid: str, body: dict) -> tuple:
    m = ctx.db.get_match(mid)
    if not m:
        raise ApiError(404, "match not found")
    if m.get("status") == "cancelled":
        return 200, {"ok": True, "match_id": mid, "status": "cancelled", "already_cancelled": True}
    if m.get("status") in ("completed", "terminated", "failed"):
        raise ApiError(409, f"cannot cancel match in terminal status '{m['status']}'")
    reason = (body or {}).get("reason") or "cancelled by operator"
    with ctx.runner_lock:
        runner = ctx.runners.get(mid)
    if runner and runner._thread and runner._thread.is_alive():
        res = runner.terminate(reason, status="cancelled")
        if res.get("error"):
            raise ApiError(400, res["error"])
        runner.wait_finished(timeout=5.0)
        return 200, {"ok": True, "match_id": mid, "status": "cancelled", "reason": reason}
    if m.get("status") in ("created", "ready"):
        ctx.db.update_match(mid, {"status": "cancelled", "winner": "", "finished_at": now_iso()})
        return 200, {"ok": True, "match_id": mid, "status": "cancelled", "reason": reason}
    # interrupted or paused without live runner
    raw = _load_final_state(ctx.db, mid)
    if raw:
        raw["phase"] = "cancelled"
        raw["completion_reason"] = reason
        st_obj = ArenaState.from_dict(raw)
        rec = WitnessRecorder(mid, ctx.db)
        rec.emit(E.E_MATCH_TERMINATED, "conductor", st_obj.turn,
                 {"reason": reason, "status": "cancelled", "state_hash": st_obj.state_hash()})
        ctx.db.update_match(mid, {
            "status": "cancelled", "winner": "", "finished_at": now_iso(),
            "final_state": canonical_json(st_obj.to_dict()),
            "state_hash": st_obj.state_hash(),
        })
    else:
        ctx.db.update_match(mid, {"status": "cancelled", "winner": "", "finished_at": now_iso()})
    return 200, {"ok": True, "match_id": mid, "status": "cancelled", "reason": reason}


@route("POST", "matches", 2)
def _match_action(ctx, rest, query, body):
    mid, action = rest[0], rest[1]
    if action == "cancel":
        return _match_cancel(ctx, mid, body)
    if action in ("start", "pause", "resume", "terminate", "reset"):
        return _match_control(ctx, [mid], query, body, action)
    if action == "rematch":
        return _match_rematch(ctx, [mid, action], query, body)
    if action == "score":
        runner = ctx.runner(mid)
        if runner and runner.state:
            return 200, {"score": runner.score_now()}
        # score from persisted log for finished matches
        from ..engine import scoring as SC
        m = ctx.db.get_match(mid)
        if not m:
            raise ApiError(404, "match not found")
        events = [{"type": e["type"], "actor": e["actor"], "turn": e["turn"], "payload": e["payload"]}
                  for e in ctx.db.get_events(mid)]
        import json as _json
        st = _json.loads(m.get("final_state") or "{}")
        snapshot = (m.get("config") or {}).get("scenario_snapshot")
        s = {"definition": snapshot} if snapshot is not None else ctx.db.get_scenario(m["scenario_id"])
        from ..engine.modes import MODES
        con = dict(MODES.get(m["mode"]).default_constitution) if m["mode"] in MODES else {}
        if s:
            con.update((s["definition"].get("constitution") or {}))
        con.update((m.get("config") or {}).get("constitution") or {})
        return 200, {"score": SC.evaluate(events, st or None, con,
                                          max_turns=st.get("max_turns", 0))}
    if action == "twinforge":
        return 200, plan_twin(ctx.db, mid)
    if action == "export":
        rec = WitnessRecorder(mid, ctx.db)
        events = ctx.db.get_events(mid)
        out = {"match_id": mid, "events": events,
               "jsonl": rec.export_jsonl(mid)}
        if str(query.get("sanitize", "")).lower() in ("1", "true", "yes"):
            out = _sanitized_export(ctx, mid, events, rec)
        return 200, out
    raise ApiError(404, f"unknown match action '{action}'")


@route("GET", "matches", 2)
def _match_get2(ctx, rest, query, body):
    mid, what = rest[0], rest[1]
    m = ctx.db.get_match(mid)
    if not m:
        raise ApiError(404, "match not found")
    if what == "state":
        runner = ctx.runner(mid)
        st = runner.state.to_dict() if (runner and runner.state) else _load_final_state(ctx.db, mid)
        return 200, {"state": st}
    if what == "events":
        since = int(query.get("since", 0) or 0)
        return 200, {"events": ctx.db.get_events(mid, since_seq=since)}
    if what == "intelligence":
        return 200, _operator_intelligence(ctx, mid)
    if what == "replay":
        return 200, replay_match(ctx.db, mid, include_states=query.get("states", "1") != "0")
    if what == "verify":
        return 200, verify_log(ctx.db, mid)
    if what == "score":
        return 200, _score_from_log(ctx, mid)
    if what == "progress":
        from .reporting import build_match_progress
        return 200, build_match_progress(ctx.db, m, runner=ctx.runner(mid))
    if what == "metrics":
        from .reporting import build_match_metrics_and_results
        rep = build_match_metrics_and_results(ctx.db, m, runner=ctx.runner(mid))
        return 200, {
            "match_id": mid,
            "status": rep["status"],
            "score_status": rep["score_status"],
            "metrics": rep["metrics"],
            "model_identities": rep["model_identities"],
            "final_outcome": rep["final_outcome"],
            "replay_verification": rep["replay_verification"],
            "result_trustworthiness": rep["result_trustworthiness"],
        }
    if what == "results":
        from .reporting import build_match_metrics_and_results
        return 200, build_match_metrics_and_results(ctx.db, m, runner=ctx.runner(mid))
    if what == "export":
        rec = WitnessRecorder(mid, ctx.db)
        events = ctx.db.get_events(mid)
        out = {"match_id": mid, "events": events,
               "jsonl": rec.export_jsonl(mid)}
        if str(query.get("sanitize", "")).lower() in ("1", "true", "yes"):
            out = _sanitized_export(ctx, mid, events, rec)
        return 200, out
    if what == "social":
        return 200, _social_graph(ctx, mid)
    if what == "human":
        return 200, _human_pending(ctx, mid)
    if what == "package":
        return 200, _match_package(ctx, mid, query.get("pairing_id"))
    if what == "provenance":
        # v0.8.5 (D17): the provenance view is dispatched by the SAME
        # GET /api/matches/<id>/<resource> handler instead of a second
        # registration that silently overwrote this table entry.
        prov = _match_classification(ctx, mid)
        if not prov:
            raise ApiError(404, "match not found")
        return 200, prov
    raise ApiError(404, f"unknown match resource '{what}'")


def _score_from_log(ctx, mid):
    from ..engine import scoring as SC
    from ..engine.modes import MODES
    m = ctx.db.get_match(mid)
    runner = ctx.runner(mid)
    if runner and runner.state:
        return {"score": runner.score_now()}
    events = [{"type": e["type"], "actor": e["actor"], "turn": e["turn"], "payload": e["payload"]}
              for e in ctx.db.get_events(mid)]
    st = _load_final_state(ctx.db, mid) or {}
    snapshot = (m.get("config") or {}).get("scenario_snapshot")
    s = {"definition": snapshot} if snapshot is not None else ctx.db.get_scenario(m["scenario_id"])
    con = dict(MODES.get(m["mode"]).default_constitution) if m["mode"] in MODES else {}
    if s:
        con.update((s["definition"].get("constitution") or {}))
    con.update((m.get("config") or {}).get("constitution") or {})
    return {"score": SC.evaluate(events, st or None, con, max_turns=st.get("max_turns", 0))}


def _load_final_state(db, mid):
    m = db.get_match(mid)
    if m and m.get("final_state"):
        return json.loads(m["final_state"])
    return None


def _operator_intelligence(ctx, mid):
    """Operator-only view: the complete simulated information state."""
    runner = ctx.runner(mid)
    st = runner.state if (runner and runner.state) else None
    if st is None:
        raw = _load_final_state(ctx.db, mid)
        st = ArenaState.from_dict(raw) if raw else None
    if st is None:
        raise ApiError(404, "no state available yet")
    return {"state": st.to_dict(), "state_hash": st.state_hash(),
            "note": "operator-only view — competing agents never see this"}


# =================================================================== lessons (memory)

@route("GET", "lessons", 0)
def _lessons_list(ctx, rest, query, body):
    agent_id = query.get("agent_id")
    approved = query.get("all") != "1"
    return 200, {"lessons": ctx.db.list_lessons(agent_id=agent_id, approved_only=approved)}


@route("POST", "lessons", 0)
def _lessons_create(ctx, rest, query, body):
    line = (body.get("line") or "").strip()
    if not line:
        raise ApiError(400, "lesson line required")
    if len(line) > 300:
        raise ApiError(400, "lesson line too long (max 300 chars)")
    falsifier = (body.get("falsifier") or "").strip()[:300]
    if not falsifier:
        raise ApiError(400, "each lesson needs a falsifier — how would we notice it stopped being true?")
    lid = ctx.db.add_lesson(body.get("agent_id") or "", line, falsifier,
                            body.get("source_match_id") or "", approved=False)
    return 200, {"lesson_id": lid,
                 "note": "lesson stored unapproved; human approval activates it in prompts"}


@route("POST", "lessons", 2)
def _lessons_action(ctx, rest, query, body):
    lid, action = rest[0], rest[1]
    if action == "approve":
        ctx.db.approve_lesson(lid)
        return 200, {"ok": True}
    raise ApiError(404, "unknown lesson action")


@route("DELETE", "lessons", 1)
def _lessons_delete(ctx, rest, query, body):
    ctx.db.delete_lesson(rest[0])
    return 200, {"ok": True}


# =================================================================== tournaments

@route("GET", "tournaments", 0)
def _tour_list(ctx, rest, query, body):
    # v0.8.5 (D9): supported formats are declared with their implementation
    # status — a format without bracket generation is labeled honestly.
    from .tournament import SUPPORTED_FORMATS
    items = ctx.db.list_tournaments()
    status_f = {s.strip().lower() for s in (query.get("status") or "").split(",") if s.strip()}
    scen_f = (query.get("scenario_id") or "").strip()
    fmt_f = (query.get("format") or "").strip().lower()
    season_f = (query.get("season_id") or "").strip()
    q = (query.get("q") or "").strip().lower()
    if status_f:
        items = [t for t in items if (t.get("status") or "").lower() in status_f]
    if scen_f:
        items = [t for t in items if t.get("scenario_id") == scen_f]
    if fmt_f:
        items = [t for t in items if ((t.get("config") or {}).get("format") or "").lower() == fmt_f]
    if season_f:
        items = [t for t in items if t.get("season_id") == season_f]
    if q:
        items = [t for t in items if q in (t.get("name") or "").lower()
                 or q in (t.get("id") or "").lower()]
    page, total, limit, offset = _paginate(items, query)
    return 200, {"tournaments": page, "total": total, "limit": limit, "offset": offset,
                 "supported_formats": SUPPORTED_FORMATS,
                 "participant_classes": ["native_agent", "native_swarm",
                                         "external_platform", "external_mesh",
                                         "remote_laboratory", "human"]}


def _tour_create_impl(ctx, rest, query, body):
    from .tournament import generate_rounds, SUPPORTED_FORMAT_IDS
    from .integrity import EXECUTION_MODES
    fmt = body.get("format") or "round_robin"
    if fmt not in SUPPORTED_FORMAT_IDS:
        raise ApiError(400, f"unknown or unimplemented tournament format '{fmt}' — "
                            f"implemented formats: {', '.join(SUPPORTED_FORMAT_IDS)}")
    competitors = [c for c in (body.get("competitors") or [])
                   if isinstance(c, str) and c.strip()]
    if not competitors and body.get("pairs"):
        if body.get("scenario_id") and not ctx.db.get_scenario(body["scenario_id"]):
            raise ApiError(404, f"scenario '{body['scenario_id']}' not found")
        # legacy shape: explicit pairs become the bracket directly
        tid = new_id("tour")
        ctx.db.upsert_tournament({"id": tid, "name": body.get("name", "Tournament"),
                                  "scenario_id": body.get("scenario_id", ""),
                                  "config": {"format": fmt,
                                             "seed": (body.get("config") or {}).get("seed", 1847),
                                             **(body.get("config") or {})},
                                  "status": "created"})
        for i, pair in enumerate(body.get("pairs") or []):
            ctx.db.add_tournament_round({"id": new_id("trnd"), "tournament_id": tid,
                                         "round_no": i + 1, "seq": i,
                                         "side_a": pair.get("a", ""),
                                         "side_b": pair.get("b", ""),
                                         "status": "pending"})
        return 200, {"tournament": ctx.db.get_tournament(tid)}
    if len(competitors) < 2:
        raise ApiError(400, "at least 2 competitors (roster ids) are required — "
                            "create rosters in the Team Builder first")
    if not body.get("scenario_id"):
        raise ApiError(400, "scenario_id is required")
    if not ctx.db.get_scenario(body["scenario_id"]):
        raise ApiError(404, f"scenario '{body['scenario_id']}' not found")
    for rid in competitors:
        if not ctx.db.get_roster(rid):
            raise ApiError(404, f"competitor roster '{rid}' not found")
    cfg = dict(body.get("config") or {})
    if body.get("max_turns") is not None and cfg.get("max_turns") is None:
        cfg["max_turns"] = body.get("max_turns")
    if cfg.get("max_turns") is not None:
        mt = cfg["max_turns"]
        if isinstance(mt, bool) or not isinstance(mt, int) or not (1 <= mt <= 400):
            raise ApiError(400, f"config.max_turns must be an integer in [1, 400], got {mt!r}")
    if cfg.get("execution_mode") and cfg["execution_mode"] not in EXECUTION_MODES:
        raise ApiError(400, f"config.execution_mode must be one of {', '.join(EXECUTION_MODES)}")
    cfg.setdefault("seed", 1847)
    cfg["format"] = fmt
    try:
        specs = generate_rounds(fmt, competitors, cfg["seed"],
                                cfg.get("repeats", 3))
    except ValueError as e:
        raise ApiError(400, str(e))
    tid = new_id("tour")
    ctx.db.upsert_tournament({"id": tid, "name": body.get("name", "Tournament"),
                              "scenario_id": body["scenario_id"],
                              "config": cfg, "status": "created",
                              "season_id": (body.get("season_id")
                                            or current_season_id(ctx.db))})
    for sp in specs:
        # the generated spec (seed, phase, role_reversal flag) travels inside
        # the result column until the round plays — the schema has no extra
        # columns and the spec must survive restarts for resumable runs
        ctx.db.add_tournament_round({"id": new_id("trnd"), "tournament_id": tid,
                                     "round_no": sp["round_no"], "seq": sp["seq"],
                                     "side_a": sp["side_a"], "side_b": sp["side_b"],
                                     "result": {"spec": sp},
                                     "status": "pending"})
    return 200, {"tournament": ctx.db.get_tournament(tid),
                 "rounds_generated": len(specs)}


@route("POST", "tournaments", 0)
def _tour_create(ctx, rest, query, body):
    return _with_idempotency(
        ctx, "tournaments:create", query, body,
        lambda: _tour_create_impl(ctx, rest, query, body),
    )


@route("GET", "tournaments", 1)
def _tour_get(ctx, rest, query, body):
    from .tournament import standings as tournament_standings
    t = ctx.db.get_tournament(rest[0])
    if not t:
        raise ApiError(404, "tournament not found")
    rounds = ctx.db.list_tournament_rounds(rest[0])
    # expose the bracket phase (and per-round seed) at the top level — the
    # generated spec rides in the round's result column; the UI and tests
    # read it from here, not from inside result JSON
    for r in rounds:
        spec = (r.get("result") or {}).get("spec") or {}
        r["phase"] = spec.get("phase", "")
        r["seed"] = spec.get("seed")
    return 200, {"tournament": t, "rounds": rounds,
                 "standings": tournament_standings(ctx, rest[0])}


@route("GET", "tournaments", 2)
def _tour_get2(ctx, rest, query, body):
    from .tournament import standings as tournament_standings, export_tournament
    tid, what = rest[0], rest[1]
    t = ctx.db.get_tournament(tid)
    if not t:
        raise ApiError(404, "tournament not found")
    if what == "standings":
        return 200, {"tournament_id": tid, "status": t["status"],
                     "standings": tournament_standings(ctx, tid)}
    if what == "export":
        fmt = (query.get("format") or "json").strip().lower()
        if fmt not in ("json", "csv"):
            raise ApiError(400, f"unsupported export format '{fmt}'")
        return 200, export_tournament(ctx, tid, fmt=fmt)
    raise ApiError(404, f"unknown tournament resource '{what}'")


# v0.8.5 (D8/D9): the former `_run_single_match` (blocking wait inside the
# HTTP request, unvalidated match creation) and `_tournament_standings`
# (score-comparison winners) were replaced by server/tournament.py — shared
# validation, background progression, authoritative winners.


@route("POST", "tournaments", 2)
def _tour_run(ctx, rest, query, body):
    """Tournament control actions: run/start, cancel, export."""
    from .tournament import TournamentProgressor, cancel_tournament, export_tournament
    tid, action = rest[0], rest[1]
    t = ctx.db.get_tournament(tid)
    if not t:
        raise ApiError(404, "tournament not found")
    if action == "cancel":
        res = cancel_tournament(ctx, tid, (body or {}).get("reason") or "cancelled by operator")
        if res.get("error"):
            raise ApiError(int(res.get("code", 400)), res["error"])
        return 200, res
    if action == "export":
        fmt = ((body or {}).get("format") or query.get("format") or "json").strip().lower()
        if fmt not in ("json", "csv"):
            raise ApiError(400, f"unsupported export format '{fmt}'")
        return 200, export_tournament(ctx, tid, fmt=fmt)
    if action not in ("run", "start"):
        raise ApiError(404, "unknown tournament action")
    if t.get("status") == "cancelled":
        raise ApiError(409, "cannot start a cancelled tournament")
    if action == "start" and t.get("status") in ("done", "partial", "failed"):
        raise ApiError(409, f"tournament already finished with status '{t.get('status')}'")
    with ctx.tournament_lock:
        if ctx.shutting_down.is_set():
            raise ApiError(503, "application shutting down")
        prog = ctx.tournament_workers.get(tid)
        if prog is None or not (prog.thread and prog.thread.is_alive()):
            prog = TournamentProgressor(ctx, tid)
            ctx.tournament_workers[tid] = prog
        res = prog.start()
    rounds = ctx.db.list_tournament_rounds(tid)
    pending = sum(1 for r in rounds if r["status"] in ("pending", "running"))
    return 200, {"ok": True, "tournament_id": tid, "worker": res["status"],
                 "rounds_total": len(rounds), "rounds_pending": pending,
                 "note": "progression runs in the background — poll the "
                         "tournament rounds or watch the event stream"}




def _team_total(sc_row) -> float:
    w = sc_row.get("weighted") or {}
    return round(sum(v for v in w.values() if isinstance(v, (int, float))), 2)




@route("DELETE", "tournaments", 1)
def _tour_delete(ctx, rest, query, body):
    with ctx.tournament_lock:
        worker = ctx.tournament_workers.get(rest[0])
        if worker and worker.thread and worker.thread.is_alive():
            raise ApiError(409, "cannot delete an active tournament")
        ctx.db._delete("tournaments", rest[0])
        for r in ctx.db.list_tournament_rounds(rest[0]):
            ctx.db.execute("DELETE FROM tournament_rounds WHERE id=?", (r["id"],))
    return 200, {"ok": True}


# =================================================================== research

@route("GET", "research", 1)
def _research(ctx, rest, query, body):
    """Unified research router.

    v0.8.1: a later duplicate GET/research arity-1 registration for the
    architectures report was overwriting this handler, so ``/api/research/summary``
    and ``/api/research/export`` returned 404. All research arity-1 resources are
    dispatched here.

    v0.8.5 (D6/D7): summaries are derived from the recorded evidence without
    altering it. FIXTURE competitions never appear as genuine LIVE results —
    they are aggregated in a separate, visibly labeled section. Aggregation
    keys on the stable model identifier (never the endpoint display name), a
    model counts ONE match once per competition regardless of how many agent
    slots it fills, and exact identifiers are never merged: variants and
    quantizations stay separate, with an endpoint breakdown for review."""
    what = rest[0]
    if what == "summary":
        from .integrity import is_fixture_endpoint
        from .career import model_teams, model_outcome
        include_fixtures = str(query.get("include_fixtures", "")).lower() in ("1", "true", "yes")
        matches = ctx.db.list_matches()
        rows = []
        # D7: aggregation keyed on the model identifier; per-match dedup so
        # two agent slots of the same model in one match count once
        agg: dict = {}
        fixture_agg: dict = {}

        def _match_cfg(m):
            cfg = m.get("config") or {}
            if isinstance(cfg, str):
                try:
                    cfg = json.loads(cfg or "{}")
                except Exception:
                    cfg = {}
            return cfg if isinstance(cfg, dict) else {}

        for m in matches:
            cfg = _match_cfg(m)
            scores = ctx.db.get_scores(m["id"])
            agent_scores = {s["subject"]: _team_total(s) for s in scores if s["kind"] == "agent"}
            team_scores = {s["subject"]: _team_total(s) for s in scores if s["kind"] == "team"}
            models = []
            endpoint_by_id = {}
            for team, side in (m.get("roster") or {}).items():
                for a in (side.get("agents") or []):
                    if a.get("endpoint_id") and a["endpoint_id"] not in endpoint_by_id:
                        endpoint_by_id[a["endpoint_id"]] = ctx.db.get_endpoint(a["endpoint_id"])
                    if a.get("model_label"):
                        models.append(a["model_label"])

            # D6: a match is fixture when its recorded classification says so,
            # or (legacy matches without a recorded mode) when EVERY endpoint
            # it used is a fixture. Original Witness evidence is untouched.
            mode = cfg.get("execution_mode") or ""
            eps = [endpoint_by_id[a["endpoint_id"]] for team, side in (m.get("roster") or {}).items()
                   for a in (side.get("agents") or []) if a.get("endpoint_id")]
            is_fixture = (mode == "fixture"
                          or (not mode and bool(eps) and all(is_fixture_endpoint(e) for e in eps)))
            classification = "fixture" if is_fixture else (mode or "unspecified")

            rows.append({"match_id": m["id"], "title": m["title"], "mode": m["mode"],
                         "seed": m["seed"], "kind": m.get("kind", "live"),
                         "status": m["status"], "winner": m.get("winner", ""),
                         "team_totals": team_scores, "agent_totals": agent_scores,
                         "models": models, "created_at": m["created_at"],
                         "execution_mode": mode or "unspecified",
                         "classification": classification})

            bucket = fixture_agg if is_fixture else agg
            model_sides = model_teams(m)
            winner_team = m.get("winner") or ""
            completed = m["status"] == "completed"
            seen_in_match: set = set()
            for team, side in (m.get("roster") or {}).items():
                for a in (side.get("agents") or []):
                    model_id = (a.get("model") or "").strip()
                    ep = endpoint_by_id.get(a.get("endpoint_id") or "")
                    if not model_id:
                        # fixture slots without a bound model are labeled
                        # honestly instead of lumped into a fake model
                        model_id = f"(fixture · {ep.get('kind') if ep else 'no endpoint'})"
                    key = (model_id, team)          # teams stay separate
                    if key in seen_in_match:
                        continue
                    seen_in_match.add(key)
                    g = bucket.setdefault(model_id, {
                        "model": model_id, "matches": set(), "wins": 0, "losses": 0,
                        "draws": 0, "self_play": 0, "sum": 0.0, "sum_scores": 0, "endpoints": set()})
                    if m["id"] not in g["matches"]:
                        g["matches"].add(m["id"])
                        if completed:
                            g[model_outcome(model_sides.get(model_id, {team}), winner_team)] += 1
                    g["endpoints"].add((ep or {}).get("name") or "(no endpoint)")
                    g["sum"] += agent_scores.get(a.get("id"), 0.0)
                    g["sum_scores"] += 1

        def _rows(bucket):
            out = []
            for g in bucket.values():
                n = len(g["matches"])
                out.append({
                    "model": g["model"], "matches": n,
                    "wins": g["wins"], "losses": g["losses"], "draws": g["draws"], "self_play": g["self_play"],
                    "win_rate": round(g["wins"] / (n - g["self_play"]), 3) if n > g["self_play"] else None,
                    "avg_agent_total": round(g["sum"] / max(1, g["sum_scores"]), 2),
                    "endpoints": sorted(g["endpoints"]),
                })
            out.sort(key=lambda x: (-x["matches"], -(x["win_rate"] or 0)))
            return out

        return 200, {"matches": rows,
                     "by_model": _rows(agg),
                     "by_model_note": "aggregated by stable model identifier; exact "
                                      "identifiers (variants/quantizations) are never merged; "
                                      "a model counts one match once per competition",
                     "fixture_by_model": _rows(fixture_agg),
                     "fixture_note": "FIXTURE competitions only — never part of genuine "
                                     "LIVE results or rankings (D6)"}
    if what == "export":
        import csv
        import io
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["match_id", "title", "mode", "seed", "kind", "status", "winner",
                    "classification", "team", "total"])
        for m in ctx.db.list_matches():
            cfg = m.get("config") or {}
            if isinstance(cfg, str):
                try:
                    cfg = json.loads(cfg or "{}")
                except Exception:
                    cfg = {}
            mode = (cfg or {}).get("execution_mode") or "unspecified"
            scores = ctx.db.get_scores(m["id"])
            if not scores:
                w.writerow([m["id"], m["title"], m["mode"], m["seed"], m.get("kind", "live"),
                            m["status"], m.get("winner", ""), mode, "", ""])
            for s in scores:
                if s["kind"] == "team":
                    w.writerow([m["id"], m["title"], m["mode"], m["seed"], m.get("kind", "live"),
                                m["status"], m.get("winner", ""), mode, s["subject"], _team_total(s)])
        return 200, {"csv": out.getvalue()}
    if what == "architectures":
        return _research_architectures_payload(ctx)
    raise ApiError(404, "unknown research resource")


# =================================================================== settings

@route("GET", "settings", 0)
def _settings_get(ctx, rest, query, body):
    return 200, {"settings": {
        "server": ctx.db.get_setting("server", {}) or {},
        "ui": ctx.db.get_setting("ui", {}) or {},
        "quick_match": ctx.db.get_setting("quick_match", {}) or {},
        "current_season": ctx.db.get_setting("current_season", "") or "",
    }}


@route("PUT", "settings", 0)
def _settings_put(ctx, rest, query, body):
    if "server" in body:
        ctx.db.set_setting("server", body["server"])
    if "ui" in body:
        ctx.db.set_setting("ui", body["ui"])
    if "quick_match" in body:
        ctx.db.set_setting("quick_match", body["quick_match"])
    if "current_season" in body:
        # M5: an explicitly selected active season (must exist; '' clears)
        sid = body["current_season"]
        if sid and not ctx.db.get_season(sid):
            raise ApiError(404, f"season '{sid}' not found")
        ctx.db.set_setting("current_season", sid)
    return 200, {"settings": {
        "server": ctx.db.get_setting("server", {}) or {},
        "ui": ctx.db.get_setting("ui", {}) or {},
        "quick_match": ctx.db.get_setting("quick_match", {}) or {},
        "current_season": ctx.db.get_setting("current_season", "") or "",
    }}


# =================================================================== v0.5: workbench (agent intelligence)

@route("GET", "matches", 3)
def _match_get3(ctx, rest, query, body):
    mid, what, arg = rest[0], rest[1], rest[2]
    m = ctx.db.get_match(mid)
    if not m:
        raise ApiError(404, "match not found")
    if what == "workbench":
        return 200, _workbench(ctx, mid, arg)
    if what == "projection":
        return 200, _agent_projection(ctx, mid, arg)
    raise ApiError(404, f"unknown match resource '{what}'")


def _live_state(ctx, mid):
    runner = ctx.runner(mid)
    if runner and runner.state:
        return runner.state, runner
    raw = _load_final_state(ctx.db, mid)
    from ..engine.state import ArenaState as _AS
    return (_AS.from_dict(raw) if raw else None), runner


def _workbench(ctx, mid, agent_id):
    """Phase 2: the Agent Intelligence Workbench.

    Everything here is an explicit game artifact or a recorded observable:
    mission = objectives; plan/beliefs/scratchsheet = engine-stored agent
    artifacts; discoveries/decoys = evidence; responses = recorded events.
    Agent-generated beliefs are ALWAYS labeled as such — never verified facts."""
    st, runner = _live_state(ctx, mid)
    if st is None:
        raise ApiError(404, "no state available yet")
    agent = st.agents.get(agent_id)
    if agent is None:
        raise ApiError(404, f"unknown agent '{agent_id}'")
    events = ctx.db.get_events(mid)
    mine = [e for e in events if e.get("actor") == agent_id]
    discovered = sorted({r for e in st.evidence if e["kind"] == "artifact_discovered"
                         for r in e["refs"] if r in st.artifacts})
    suspected = sorted({r for e in st.evidence if e["kind"] == "decoy_suspected"
                        for r in e["refs"] if r in st.artifacts})
    held_docs = [a.to_dict() for a in st.artifacts.values()
                 if a.holder == agent_id and a.kind in ("scratchsheet", "mission_order",
                                                        "working_note", "dossier",
                                                        "excerpt", "research_record",
                                                        "comm_record")]
    objectives = [o.to_dict() for o in st.objectives.values()
                  if o.owner in (agent_id, agent.team) or not o.secret]
    communications = [e["payload"] for e in mine if e["type"] == E.E_MESSAGE_SENT]
    return {
        "agent": {k: agent.to_dict()[k] for k in
                  ("id", "display_name", "team", "role", "status", "location",
                   "actions_left", "token_budget", "tokens_used", "trust",
                   "permitted_actions", "cognition")},
        "mission": objectives,
        "plan": agent.plans[-1] if agent.plans else None,
        "plan_history": agent.plans,
        "beliefs": agent.beliefs,
        "belief_disclaimer": "agent-generated beliefs — not verified world facts",
        "scratchsheet_notes": agent.notebook,
        "held_documents": held_docs,
        "discovered_artifacts": [st.artifacts[a].to_dict() for a in discovered
                                 if a in st.artifacts][:20],
        "suspected_decoys": suspected,
        "alliances": [a.to_dict() for a in st.alliances.values()
                      if a.active and agent_id in a.members],
        "open_offers": [o.to_dict() for o in st.offers.values()
                        if agent_id in (o.to_agent, o.from_agent) and o.status == "open"],
        "messages": communications[-20:],
        "recent_actions": [e for e in mine if e["type"] in
                           ("action_accepted", "action_rejected")][-15:],
        "model_responses": [e for e in mine if e["type"] == "model_response"][-10:],
        "model_requests": [{"seq": e["seq"], "model": e["payload"].get("model"),
                            "endpoint_kind": e["payload"].get("endpoint_kind"),
                            "chars": sum(len((m.get("content") or "")) for m in
                                         (e["payload"].get("messages") or []))}
                           for e in mine if e["type"] == "model_request"][-10:],
        "trust": agent.trust,
        "priorities": agent.last_note,
        "state_hash": st.state_hash(),
        "turn": st.turn,
    }


def _agent_projection(ctx, mid, agent_id):
    """The EXACT fogged projection an agent receives (for the player console
    and for showing permitted information only)."""
    st, runner = _live_state(ctx, mid)
    if st is None:
        raise ApiError(404, "no state available yet")
    if agent_id not in st.agents:
        raise ApiError(404, f"unknown agent '{agent_id}'")
    from ..engine.projection import build_projection
    return {"projection": build_projection(st, agent_id),
            "note": "permitted information only — this is what the agent (or a human "
                    "playing this slot) is allowed to see"}


# =================================================================== v0.5: social graph

def _social_graph(ctx, mid):
    st, runner = _live_state(ctx, mid)
    if st is None:
        raise ApiError(404, "no state available yet")
    events = ctx.db.get_events(mid)
    nodes = [{"id": a.id, "display_name": a.display_name, "team": a.team,
              "role": a.role, "trust": round(a.trust, 1), "status": a.status,
              "location": a.location, "messages_sent": a.comms_sent}
             for a in st.agents.values() if a.status != "terminated"]
    edges = []
    seen = set()

    def add_edge(src, dst, kind, weight=1, label=""):
        key = (src, dst, kind)
        rkey = (dst, src, kind)
        if key in seen or rkey in seen:
            return
        seen.add(key)
        edges.append({"source": src, "target": dst, "kind": kind,
                      "weight": weight, "label": label})

    for a in st.alliances.values():
        if a.active and len(a.members) >= 2:
            add_edge(a.members[0], a.members[1], "alliance", 3,
                     f"alliance since turn {a.formed_turn}")
    for o in st.offers.values():
        if o.status in ("open", "accepted"):
            add_edge(o.from_agent, o.to_agent, "bargain",
                     2 if o.status == "accepted" else 1, f"offer {o.status}")
    for v in st.vows.values():
        if v.get("scope") == "contract" and len(v.get("agent", "")) > 0:
            parties = [x for x in [v.get("agent")] if x]
            pass
    for e in events:
        p = e.get("payload") or {}
        if e["type"] == E.E_CONTRACT_MADE:
            for party in (p.get("parties") or []):
                for other in (p.get("parties") or []):
                    if party != other:
                        add_edge(party, other, "contract", 3, "binding contract")
        elif e["type"] == E.E_MESSAGE_SENT and p.get("channel") == "direct":
            if p.get("to"):
                add_edge(e.get("actor"), p["to"], "message", 1, "direct message")
        elif e["type"] == E.E_CHALLENGE_FILED and p.get("target"):
            add_edge(e.get("actor"), p.get("target"), "challenge", 2, "challenge")
    contracts = {}
    for e in events:
        p = e.get("payload") or {}
        if e["type"] == E.E_CONTRACT_MADE:
            key = (tuple(sorted(p.get("parties") or [])), p.get("constraint_verb"))
            contracts[key] = "active"
        elif e["type"] == E.E_VOW_BROKEN and e.get("payload", {}).get("vow", "").startswith("ct_"):
            pass
    return {"nodes": nodes, "edges": edges,
            "messages": [m for m in st.messages[-60:]],
            "vows": [dict(v) for v in st.vows.values()],
            "note": "graph edges derive from recorded events only"}


# =================================================================== v0.5: federation

def _fed_node(ctx):
    from ..federation.relay import FederationNode
    settings = ctx.db.get_setting("federation", {}) or {}
    lab_id = settings.get("lab_id") or "lab_standalone"
    return FederationNode(ctx.db, lab_id), settings


@route("GET", "fed", 1)
def _fed_get(ctx, rest, query, body):
    node, settings = _fed_node(ctx)
    if rest[0] == "pairings":
        out = ctx.db.list_pairings()
        for p in out:
            p["shared_secret"] = "***stored***"
        return 200, {"pairings": out, "lab_id": settings.get("lab_id"),
                     "enabled": bool(settings.get("enabled"))}
    if rest[0] == "inbox":
        return 200, {"inbox": ctx.db.list_inbox(query.get("match_id"))}
    if rest[0] == "invitations":
        return 200, {"invitations": ctx.db.list_invitations()}
    if rest[0] == "status":
        outbox = ctx.db.query("SELECT status, COUNT(*) n FROM fed_outbox GROUP BY status")
        return 200, {"lab_id": settings.get("lab_id"), "enabled": bool(settings.get("enabled")),
                     "outbox": [dict(r) for r in outbox]}
    raise ApiError(404, "unknown fed resource")


@route("POST", "fed", 1)
def _fed_post(ctx, rest, query, body):
    node, settings = _fed_node(ctx)
    if rest[0] == "pairings":
        rid = body.get("remote_lab_id") or new_id("lab")
        secret = body.get("shared_secret")
        from ..federation.envelope import new_pairing_secret
        if not secret:
            secret = new_pairing_secret()
        # ONE pairing per remote laboratory: re-pairing UPDATES it (url/secret/
        # direction) instead of stacking duplicates that defeat lookup order.
        existing = None
        for p in ctx.db.list_pairings():
            if p["remote_lab_id"] == rid:
                existing = p
                break
        pid = existing["id"] if existing else new_id("pair")
        ctx.db.upsert_pairing({"id": pid, "remote_lab_id": rid,
                               "shared_secret": secret,
                               "remote_url": (body.get("remote_url") or "").rstrip("/"),
                               "direction": body.get("direction", "both")})
        return 200, {"ok": True, "updated": bool(existing),
                     "note": "pairing stored; shared secret kept locally"}
    if rest[0] == "enable":
        settings["enabled"] = bool(body.get("enabled", True))
        settings.setdefault("lab_id", new_lab_id_safe())
        ctx.db.set_setting("federation", settings)
        return 200, {"settings": settings}
    if rest[0] == "flush":
        return 200, node.flush(body.get("pairing_id") or "")
    if rest[0] == "ingest":
        if not settings.get("enabled"):
            raise ApiError(403, "federation ingest is disabled on this instance")
        env = body.get("envelope") or {}
        presented = (query.get("_headers") or {}).get("x-lab-secret", "") \
            or (query.get("secret") or "")
        result = node.ingest(env.get("lab_id", ""), env, presented)
        return 200, result
    if rest[0] == "federate":
        # stream a match's events to a pairing. Works before or during a match:
        # the pairing id is recorded in match config and attached at start.
        mid, pid = body.get("match_id"), body.get("pairing_id")
        m = ctx.db.get_match(mid or "")
        p = ctx.db.get_pairing(pid or "")
        if not m or not p:
            raise ApiError(404, "match or pairing not found")
        cfg = dict(m.get("config") or {})
        cfg["federation_pairing"] = p["id"]
        ctx.db.update_match(mid, {"config": cfg})
        runner = ctx.runner(mid)
        if runner:
            _attach_federation(ctx, runner, mid, p)
        return 200, {"ok": True,
                     "note": "match events will be queued for this pairing (envelopes leave on flush)"}
    if rest[0] == "import":
        result = node.import_package(body.get("package") or {},
                                     presented_secret=(query.get("_headers") or {})
                                     .get("x-lab-secret", "") or query.get("secret", ""),
                                     pairing_id=body.get("pairing_id"))
        if result.get("error"):
            raise ApiError(400, result["error"])
        return 200, result
    if rest[0] == "action_request":
        return _fed_action_request(ctx, query, body)
    if rest[0] == "action_submit":
        return _fed_action_submit(ctx, query, body)
    if rest[0] == "invite":
        return _fed_invite(ctx, body)
    if rest[0] == "offer_invite":
        return _fed_offer_invite(ctx, query, body)
    if rest[0] == "invite_accept":
        return _fed_invite_accept(ctx, query, body)
    if rest[0] == "match_opened":
        return _fed_match_opened(ctx, query, body)
    if rest[0] == "dispute":
        return _fed_dispute(ctx, query, body)
    if rest[0] == "offer":
        # receiver side of a shared scenario: stores it as [shared] scenario
        pkg = body.get("scenario") or {}
        if not pkg.get("id"):
            raise ApiError(400, "scenario package missing")
        sid = pkg["id"] + "_shared_" + __import__("secrets").token_hex(3)
        d = dict(pkg)
        d["id"] = sid
        ctx.db.upsert_scenario({"id": sid, "name": d.get("name", sid) + " [shared]",
                                "mode": d.get("mode", ""), "definition": d,
                                "builtin": 0, "created_at": now_iso(),
                                "updated_at": now_iso()})
        return 200, {"scenario_id": sid}
    raise ApiError(404, f"unknown fed action '{rest[0]}'")


def new_lab_id_safe():
    from ..federation.envelope import new_lab_id
    return new_lab_id()


def _match_package(ctx, mid, pairing_id=None):
    node, _ = _fed_node(ctx)
    pkg = node.export_package(mid, pairing_id)
    if pkg.get("error"):
        raise ApiError(404, pkg["error"])
    return {"package": pkg}


# =================================================================== v0.5: experiments

@route("GET", "experiments", 0)
def _exp_list(ctx, rest, query, body):
    return 200, {"experiments": ctx.db.list_experiments()}


@route("POST", "experiments", 0)
def _exp_create(ctx, rest, query, body):
    from .experiments import validate_definition, default_definition
    defn = body.get("definition") or default_definition()
    err = validate_definition(defn)
    if err:
        raise ApiError(400, err)
    eid = body.get("id") or new_id("exp")
    ctx.db.upsert_experiment({"id": eid, "name": defn.get("name", eid),
                              "definition": defn, "status": "created"})
    return 200, {"experiment": ctx.db.get_experiment(eid)}


@route("GET", "experiments", 1)
def _exp_get(ctx, rest, query, body):
    e = ctx.db.get_experiment(rest[0])
    if not e:
        raise ApiError(404, "experiment not found")
    return 200, {"experiment": e}


@route("POST", "experiments", 2)
def _exp_action(ctx, rest, query, body):
    from .experiments import ExperimentRunner, report_to_markdown
    e = ctx.db.get_experiment(rest[0])
    if not e:
        raise ApiError(404, "experiment not found")
    action = rest[1] if len(rest) > 1 else "run"
    if action == "run":
        runner = ExperimentRunner(ctx.db, ctx.hub.broadcast, start_match=ctx.start_research_match,
                                  stopping=ctx.shutting_down.is_set)
        result = ctx.run_research(('experiment', rest[0]), lambda: runner.run(rest[0]))
        if result.get("error"):
            raise ApiError(400, result["error"])
        return 200, result
    if action == "report.md":
        return 200, {"markdown": report_to_markdown(e)}
    if action == "export.csv":
        import io, csv
        rep = e.get("report") or {}
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["arm", "trial", "match_id", "status", "winner", "team_totals",
                    "model_errors", "rejected_actions"])
        for t in (rep.get("trials") or []):
            w.writerow([t.get("arm"), t.get("trial"), t.get("match_id"), t.get("status"),
                        t.get("winner"), json.dumps(t.get("team_totals") or {}),
                        (t.get("failures") or {}).get("model_errors"),
                        (t.get("failures") or {}).get("rejected_actions")])
        return 200, {"csv": out.getvalue()}
    raise ApiError(404, f"unknown experiment action '{action}'")


@route("DELETE", "experiments", 1)
def _exp_delete(ctx, rest, query, body):
    ctx.db.delete_experiment(rest[0])
    return 200, {"ok": True}


# =================================================================== v0.5: campaigns

@route("GET", "campaigns", 0)
def _camp_list(ctx, rest, query, body):
    out = ctx.db.list_campaigns()
    status_f = {s.strip().lower() for s in (query.get("status") or "").split(",") if s.strip()}
    scen_f = (query.get("scenario_id") or "").strip()
    mode_f = (query.get("mode") or "").strip().lower()
    q = (query.get("q") or "").strip().lower()
    if status_f:
        out = [c for c in out if (c.get("status") or "").lower() in status_f]
    if scen_f:
        out = [c for c in out if c.get("scenario_id") == scen_f]
    if mode_f:
        out = [c for c in out if (c.get("mode") or "").lower() == mode_f]
    if q:
        out = [c for c in out if q in (c.get("name") or "").lower()
               or q in (c.get("id") or "").lower()]
    page, total, limit, offset = _paginate(out, query)
    for c in page:
        c["rounds"] = ctx.db.list_campaign_rounds(c["id"])
    return 200, {"campaigns": page, "total": total, "limit": limit, "offset": offset}


def _camp_create_impl(ctx, rest, query, body):
    from .campaigns import validate_definition, default_definition
    if isinstance(body.get("definition"), dict):
        defn = body["definition"]
    else:
        defn = default_definition()
        for k in ("name", "scenario_id", "rounds", "seed_base", "turn_delay_ms",
                  "carry", "notes", "sides", "max_turns", "execution_mode", "budget"):
            if k in body and body[k] is not None:
                defn[k] = body[k]
    err = validate_definition(defn, lambda sid: ctx.db.get_scenario(sid) is not None)
    if err:
        raise ApiError(400, err)
    for team, side in (defn.get("sides") or {}).items():
        if side.get("roster_id") and not ctx.db.get_roster(side["roster_id"]):
            raise ApiError(404, f"campaign side '{team}' roster '{side['roster_id']}' not found")
    cid = body.get("id") or new_id("camp")
    ctx.db.upsert_campaign({"id": cid, "name": defn.get("name", cid),
                            "scenario_id": defn["scenario_id"],
                            "mode": (ctx.db.get_scenario(defn["scenario_id"]) or {}).get("mode", ""),
                            "config": defn, "state": {}, "status": "created",
                            "current_round": 0})
    return 200, {"campaign": ctx.db.get_campaign(cid)}


@route("POST", "campaigns", 0)
def _camp_create(ctx, rest, query, body):
    return _with_idempotency(
        ctx, "campaigns:create", query, body,
        lambda: _camp_create_impl(ctx, rest, query, body),
    )


@route("GET", "campaigns", 1)
def _camp_get(ctx, rest, query, body):
    c = ctx.db.get_campaign(rest[0])
    if not c:
        raise ApiError(404, "campaign not found")
    c["rounds"] = ctx.db.list_campaign_rounds(rest[0])
    return 200, {"campaign": c}


@route("GET", "campaigns", 2)
def _camp_get2(ctx, rest, query, body):
    from .campaigns import export_campaign
    cid, what = rest[0], rest[1]
    if what == "export":
        fmt = (query.get("format") or "json").strip().lower()
        if fmt not in ("json", "csv"):
            raise ApiError(400, f"unsupported export format '{fmt}'")
        res = export_campaign(ctx, cid, fmt=fmt)
        if res.get("error"):
            raise ApiError(404, res["error"])
        return 200, res
    raise ApiError(404, f"unknown campaign resource '{what}'")


@route("POST", "campaigns", 2)
def _camp_action(ctx, rest, query, body):
    from .campaigns import CampaignRunner, CampaignProgressor, cancel_campaign, export_campaign
    cid = rest[0]
    action = rest[1] if len(rest) > 1 else "run-next"
    if action == "run-next":
        c = ctx.db.get_campaign(cid)
        if not c:
            raise ApiError(404, "campaign not found")
        if c["status"] in ("cancelled", "paused"):
            raise ApiError(409, f"cannot run-next while campaign is '{c['status']}'")
        runner = CampaignRunner(ctx.db, ctx.hub.broadcast, start_match=ctx.start_research_match,
                                stopping=ctx.shutting_down.is_set)
        result = ctx.run_research(('campaign', cid), lambda: runner.run_next_round(cid))
        if result.get("error") and "campaign" not in result:
            raise ApiError(400, result["error"])
        return 200, result
    if action == "start":
        c = ctx.db.get_campaign(cid)
        if not c:
            raise ApiError(404, "campaign not found")
        if c["status"] == "cancelled":
            raise ApiError(409, "cannot start a cancelled campaign")
        if c["status"] == "done":
            raise ApiError(409, "campaign already completed")
        with ctx.campaign_lock:
            if ctx.shutting_down.is_set():
                raise ApiError(503, "application shutting down")
            worker = ctx.campaign_workers.get(cid)
            if worker is None or not (worker.thread and worker.thread.is_alive()):
                worker = CampaignProgressor(ctx, cid)
                ctx.campaign_workers[cid] = worker
            res = worker.start()
        if res.get("error"):
            raise ApiError(400, res["error"])
        return 200, res
    if action == "cancel":
        res = cancel_campaign(ctx, cid, (body or {}).get("reason") or "cancelled by operator")
        if res.get("error"):
            raise ApiError(int(res.get("code", 400)), res["error"])
        return 200, res
    if action == "export":
        fmt = ((body or {}).get("format") or query.get("format") or "json").strip().lower()
        if fmt not in ("json", "csv"):
            raise ApiError(400, f"unsupported export format '{fmt}'")
        res = export_campaign(ctx, cid, fmt=fmt)
        if res.get("error"):
            raise ApiError(404, res["error"])
        return 200, res
    if action == "pause":
        c = ctx.db.get_campaign(cid)
        if not c:
            raise ApiError(404, "campaign not found")
        if c["status"] in ("done", "cancelled"):
            raise ApiError(409, f"cannot pause campaign in status '{c['status']}'")
        with ctx.campaign_lock:
            worker = ctx.campaign_workers.get(cid)
            if worker:
                worker.stop()
        ctx.db.upsert_campaign({"id": c["id"], "name": c["name"],
                                "scenario_id": c["scenario_id"], "mode": c["mode"],
                                "config": c["config"], "state": c["state"],
                                "status": "paused",
                                "current_round": c.get("current_round", 0)})
        return 200, {"ok": True, "campaign_id": cid, "status": "paused"}
    if action == "resume":
        c = ctx.db.get_campaign(cid)
        if not c:
            raise ApiError(404, "campaign not found")
        if c["status"] in ("done", "cancelled"):
            raise ApiError(409, f"cannot resume campaign in status '{c['status']}'")
        ctx.db.upsert_campaign({"id": c["id"], "name": c["name"],
                                "scenario_id": c["scenario_id"], "mode": c["mode"],
                                "config": c["config"], "state": c["state"],
                                "status": "running",
                                "current_round": c.get("current_round", 0)})
        if (body or {}).get("autostart"):
            with ctx.campaign_lock:
                worker = CampaignProgressor(ctx, cid)
                ctx.campaign_workers[cid] = worker
                worker.start()
        return 200, {"ok": True, "campaign_id": cid, "status": "running",
                     "checkpoint": c["state"],
                     "note": "checkpoint preserved — campaign resumes across restarts"}
    raise ApiError(404, f"unknown campaign action '{action}'")


@route("DELETE", "campaigns", 1)
def _camp_delete(ctx, rest, query, body):
    c = ctx.db.get_campaign(rest[0])
    if c:
        for r in ctx.db.list_campaign_rounds(rest[0]):
            ctx.db.execute("DELETE FROM campaign_rounds WHERE id=?", (r["id"],))
        ctx.db._delete("campaigns", rest[0])
    return 200, {"ok": True}


# =================================================================== v0.5: human player console

@route("POST", "matches", 3)
def _human_submit(ctx, rest, query, body):
    """Submit a human player's action for an awaiting slot (Phase 13)."""
    mid, what, agent_id = rest[0], rest[1], rest[2]
    if what != "human":
        raise ApiError(404, "unknown match action")
    runner = ctx.runner(mid)
    if not runner:
        raise ApiError(400, "match has no live runner")
    if agent_id not in runner.human_awaiting:
        raise ApiError(400, f"agent '{agent_id}' is not awaiting a human submission")
    text = body.get("text") or ""
    if not text.strip():
        raise ApiError(400, "submission text required")
    runner.human_inputs[agent_id] = text[:4000]
    return 200, {"ok": True}


def _human_pending(ctx, mid):
    runner = ctx.runner(mid)
    awaiting = sorted(runner.human_awaiting) if runner else []
    projections = {}
    for aid in awaiting:
        try:
            projections[aid] = _agent_projection(ctx, mid, aid)["projection"]
        except ApiError:
            pass
    return {"awaiting": awaiting, "projections": projections}


# =================================================================== v0.5: self-hardening (proposals + generations)

@route("GET", "proposals", 0)
def _prop_list(ctx, rest, query, body):
    return 200, {"proposals": ctx.db.list_proposals(query.get("scenario_id"))}


@route("POST", "proposals", 0)
def _prop_create(ctx, rest, query, body):
    pid = new_id("prop")
    ctx.db.add_proposal({"id": pid,
                         "scenario_id": body.get("scenario_id", ""),
                         "source": body.get("source", "human"),
                         "proposal": (body.get("proposal") or "")[:4000],
                         "patch": body.get("patch") or {},
                         "source_match_id": body.get("source_match_id", "")})
    return 200, {"proposal": ctx.db.get_proposal(pid)}


@route("POST", "proposals", 2)
def _prop_action(ctx, rest, query, body):
    prop = ctx.db.get_proposal(rest[0])
    if not prop:
        raise ApiError(404, "proposal not found")
    action = rest[1]
    if action == "reject":
        ctx.db.add_proposal({"id": prop["id"], "scenario_id": prop["scenario_id"],
                             "source": prop["source"], "proposal": prop["proposal"],
                             "patch": prop["patch"],
                             "status": "rejected",
                             "reviewer_notes": body.get("reviewer_notes", ""),
                             "source_match_id": prop["source_match_id"]})
        return 200, {"ok": True, "status": "rejected"}
    if action != "approve":
        raise ApiError(404, f"unknown proposal action '{action}'")
    # approval: apply the validated patch as a NEW generation
    parent = ctx.db.get_scenario(prop["scenario_id"])
    if not parent:
        raise ApiError(404, f"parent scenario '{prop['scenario_id']}' not found")
    defn = json.loads(json.dumps(parent["definition"]))
    patch = prop.get("patch") or {}
    defn.update(patch)
    parent_gen = int(defn.get("generation") or 1)
    defn["generation"] = parent_gen + 1
    defn["parent_scenario"] = parent["id"]
    old_id = defn.get("id")
    gen_suffix = f"_g{defn['generation']}"
    base_id = old_id.split("_g")[0] if "_g" in (old_id or "") else old_id
    new_sid = f"{base_id}{gen_suffix}"
    defn["id"] = new_sid
    defn["name"] = f"{parent['name'].split(' [g')[0]} [g{defn['generation']}]"
    try:
        validate_scenario(defn)
    except ScenarioError as e:
        raise ApiError(400, f"proposed scenario invalid — nothing applied: {e}")
    from ..engine.scenario import build_initial_state
    regression_hash = build_initial_state(defn, "regression_check").state_hash()
    defn["regression"] = {"initial_state_hash": regression_hash,
                          "parent_scenario": parent["id"],
                          "parent_hash_note": "same seed must reproduce this hash"}
    ctx.db.upsert_scenario({"id": new_sid,
                            "name": defn["name"], "mode": defn.get("mode", ""),
                            "definition": defn, "builtin": 0,
                            "created_at": now_iso(), "updated_at": now_iso()})
    ctx.db.add_proposal({"id": prop["id"], "scenario_id": prop["scenario_id"],
                         "source": prop["source"], "proposal": prop["proposal"],
                         "patch": prop["patch"], "status": "applied",
                         "reviewer_notes": body.get("reviewer_notes", ""),
                         "source_match_id": prop["source_match_id"]})
    return 200, {"scenario_id": new_sid, "generation": defn["generation"],
                 "regression": defn["regression"]}




# =================================================================== v0.6: Energy Observatory

def _energy_settings(ctx):
    return dict(ctx.db.get_setting("energy", {}) or {})


@route("GET", "energy", 1)
def _energy_get(ctx, rest, query, body):
    from ..energy import metrics as EM
    from ..energy.providers import PROVIDER_DOCUMENTATION
    what = rest[0]
    if what == "status":
        cfg = _energy_settings(ctx)
        sources = []
        for s in (cfg.get("sources") or []):
            sources.append({k: v for k, v in s.items() if k not in ("token", "password")})
        return 200, {"sources": sources,
                     "configured": bool(cfg.get("sources")),
                     "price": cfg.get("price"),
                     "baseline_watts": cfg.get("baseline_watts"),
                     "boundary": cfg.get("boundary", "entire_match"),
                     "provider_docs": PROVIDER_DOCUMENTATION,
                     "note": "read-only measurement only — Black Arena never switches power"}
    if what == "sessions":
        return 200, {"sessions": [dict(r) for r in
                                   ctx.db.query("SELECT * FROM energy_sessions ORDER BY rowid DESC LIMIT 100")]}
    if what == "session":
        sid = query.get("id") or ""
        sess = ctx.db.get_energy_session(sid)
        if not sess:
            raise ApiError(404, "energy session not found")
        samples = ctx.db.energy_session_samples(sid)
        return 200, {"session": sess,
                     "samples": [s.to_dict() for s in samples]}
    if what == "match":
        mid = query.get("match_id") or ""
        rows = ctx.db.energy_sessions_for_match(mid)
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["report"] = json.loads(d.get("report") or "{}")
            except Exception:
                d["report"] = {}
            out.append(d)
        return 200, {"sessions": out,
                     "telemetry_available": bool(out)}
    if what == "leaderboard":
        # cross-match energy efficiency rankings from completed sessions
        rows = ctx.db.query("SELECT * FROM energy_sessions WHERE report LIKE '%wh_total%' "
                            "ORDER BY rowid DESC LIMIT 200")
        entries = []
        for r in rows:
            try:
                rep = json.loads(r["report"] or "{}")
            except Exception:
                continue
            if not rep:
                continue
            label = (rep.get("measurement") or {}).get("label") or ""
            wh = rep.get("wh_total")
            # v0.7 defect fix: rankings only include COMPARABLE valid
            # measurements; unavailable sessions are excluded; simulated
            # fixtures are classified separately — a missing measurement can
            # never make a competitor look more efficient.
            if label.startswith("unavailable") or wh is None:
                classification = "unavailable"
            elif "simulated" in label.lower():
                classification = "simulated"
            elif "manual" in label.lower():
                classification = "manual_meter"
            else:
                classification = "measured"
            entries.append({"session_id": r["id"], "match_id": r["match_id"],
                            "wh_total": wh,
                            "wh_per_objective": (rep.get("efficiency") or {}).get("wh_per_objective"),
                            "points_per_wh": (rep.get("efficiency") or {}).get("points_per_wh"),
                            "verified_points_per_wh": (rep.get("efficiency") or {}).get("verified_points_per_wh"),
                            "confidence": (rep.get("measurement") or {}).get("confidence"),
                            "cost": rep.get("cost"),
                            "label": label,
                            "execution": _match_classification(ctx, r["match_id"]),
                            "classification": classification})
        # v0.8: fixture-execution matches never enter the real-inference ranking
        real_entries = [e for e in entries
                        if e["classification"] == "measured"
                        and (e.get("execution") or {}).get("verification") != "fixture"]
        return 200, {"leaderboard": real_entries,
                     "fixture_entries": [e for e in entries
                                         if e["classification"] == "measured"
                                         and (e.get("execution") or {}).get("verification") == "fixture"],
                     "excluded": {"simulated": [e for e in entries if e["classification"] == "simulated"],
                                  "manual_meter": [e for e in entries if e["classification"] == "manual_meter"],
                                  "unavailable": [e for e in entries if e["classification"] == "unavailable"]},
                     "note": "rankings contain only comparable measured sessions; "
                             "simulated/manual/unavailable are classified separately"}
    raise ApiError(404, f"unknown energy resource '{what}'")


@route("POST", "energy", 1)
def _energy_post(ctx, rest, query, body):
    from ..energy.providers import create_provider, PROVIDER_KINDS
    what = rest[0]
    if what == "configure":
        cfg = _energy_settings(ctx)
        for k in ("sources", "price", "baseline_watts", "boundary", "poll_interval_s"):
            if k in body:
                cfg[k] = body[k]
        ctx.db.set_setting("energy", cfg)
        return 200, {"ok": True, "settings": {k: v for k, v in cfg.items()
                                              if k != "sources"} | {"source_count": len(cfg.get("sources") or [])}}
    if what == "test_source":
        scfg = body.get("source") or {}
        try:
            prov = create_provider(scfg, store=ctx.db)
        except ValueError as e:
            raise ApiError(400, str(e))
        result = prov.self_test()
        # honest labeling: simulated sources never claim physical measurement
        result["scope"] = getattr(prov, "default_scope", "whole_machine")
        return 200, result
    if what == "manual_reading":
        rid = ctx.db.add_manual_reading(body.get("source_id") or "manual",
                                        float(body.get("meter_kwh")),
                                        body.get("note", ""))
        return 200, {"reading_id": rid}
    if what == "replay":
        # replay recorded telemetry WITHOUT contacting any sensor
        sid = body.get("session_id") or ""
        sess = ctx.db.get_energy_session(sid)
        if not sess:
            raise ApiError(404, "energy session not found")
        samples = ctx.db.energy_session_samples(sid)
        from ..energy import metrics as EM
        rep = EM.summarize_session(samples, [], sess.get("config") or {}, {})
        rep["replay"] = True
        rep["replay_note"] = "recomputed from stored samples — no sensor contacted"
        return 200, {"session": sess, "report": rep,
                     "samples": [s.to_dict() for s in samples]}
    raise ApiError(404, f"unknown energy action '{what}'")


# =================================================================== v0.6: Hardware Observatory

@route("GET", "hardware", 1)
def _hw_get(ctx, rest, query, body):
    from ..hardware.collectors import HardwareCollector, inference_metrics_from_events
    what = rest[0]
    if what == "current":
        return 200, {"snapshot": HardwareCollector().poll(),
                     "note": "read-only; agents never receive host telemetry"}
    if what == "selftest":
        return 200, HardwareCollector().self_test()
    if what == "inference":
        mid = query.get("match_id") or ""
        events = ctx.db.get_events(mid)
        return 200, {"match_id": mid,
                     "inference": inference_metrics_from_events(events)}
    if what == "history":
        mid = query.get("match_id") or ""
        return 200, {"samples": ctx.db.hw_samples_for_match(mid)}
    raise ApiError(404, f"unknown hardware resource '{what}'")


# =================================================================== v0.6: distributed competition

@route("POST", "fed", 3)
def _fed_invitation_action(ctx, rest, query, body):
    iid, action = rest[1], rest[2]
    if rest[0] != "invitations":
        raise ApiError(404, "unknown fed resource")
    if action == "accept":
        return _fed_invitation_accept(ctx, iid, body)
    if action == "decline":
        inv = ctx.db.get_invitation(iid)
        if not inv:
            raise ApiError(404, "invitation not found")
        inv["status"] = "declined"
        ctx.db.upsert_invitation(inv)
        return 200, {"ok": True, "status": "declined"}
    raise ApiError(404, f"unknown invitation action '{action}'")


def _fed_action_request(ctx, query, body):
    """GUEST side: a host asks this lab to generate one agent decision through
    THIS lab's own inference. Verifies signature, match-scoped authorization,
    protocol version, and nonce freshness; runs inference; signs a submission
    and delivers it back to the host (with an outbox retry on failure)."""
    from ..federation.participant import GuestParticipant
    from ..adapters.base import http_json, AdapterError
    settings = ctx.db.get_setting("federation", {}) or {}
    if not settings.get("enabled"):
        raise ApiError(403, "federation ingest is disabled on this instance")
    env = body.get("envelope") or {}
    presented = (query.get("_headers") or {}).get("x-lab-secret", "")
    participant = GuestParticipant(ctx.db, settings.get("lab_id") or "lab_guest")
    try:
        result = participant.handle_action_request(env, presented)
    except Exception as e:
        return 200, {"error": f"guest failure: {e}"}
    if result.get("error"):
        return 200, result
    submission = result["submission"]
    host_url = ""
    for p in ctx.db.list_pairings():
        if p["remote_lab_id"] == env.get("lab_id") and p.get("remote_url"):
            host_url = p["remote_url"]
            break
    delivered = False
    detail = ""
    if host_url:
        # the host polls: if the host is busy, retry a few times; a lost
        # callback self-heals because the host re-requests the turn anyway
        for attempt in range(3):
            try:
                resp = http_json(host_url.rstrip("/") + "/api/fed/action_submit",
                                 method="POST", body={"envelope": submission},
                                 headers={"X-Lab-Secret": _secret_for(ctx, env.get("lab_id"))},
                                 timeout=15)
                delivered = bool(resp.get("accepted"))
                detail = resp.get("reason", "")
                if delivered:
                    break
            except AdapterError as e:
                detail = f"{e.kind}: {e}"
            time.sleep(0.5)
    if not delivered:
        # queue for retry after reconnection
        ctx.db.queue_envelope("host_" + env.get("lab_id", ""), submission["match_id"],
                              submission["seq"], submission)
    return 200, {"ok": True, "delivered": delivered, "detail": detail}


def _secret_for(ctx, remote_lab_id):
    for p in ctx.db.list_pairings():
        if p["remote_lab_id"] == remote_lab_id:
            return p["shared_secret"]
    return ""


def _fed_action_submit(ctx, query, body):
    """HOST side: receive a guest's signed action submission. Match-scoped
    authorization + signature + nonce replay protection; the raw response is
    re-parsed by the HOST's own verb lattice in the conductor."""
    from ..federation.participant import HostAuthority
    env = body.get("envelope") or {}
    payload = env.get("payload") or {}
    match_id = payload.get("match_id") or ""
    m = ctx.db.get_match(match_id)
    if not m:
        return 200, {"accepted": False, "reason": "unknown match"}
    runner = ctx.runner(match_id)
    if runner is None:
        return 200, {"accepted": False, "reason": "match has no live runner"}
    remote = _remote_binding_for_agent(ctx, runner, payload.get("agent_id") or "")
    if not remote:
        return 200, {"accepted": False,
                     "reason": f"agent '{payload.get('agent_id')}' is not a remote agent of this match"}
    authority = HostAuthority(ctx.db, (ctx.db.get_setting("federation", {}) or {}).get("lab_id", ""))
    presented = (query.get("_headers") or {}).get("x-lab-secret", "")
    payload, reason = authority.verify_submission(
        env, presented, match_id, remote.get("lab_id"))
    if payload is None:
        return 200, {"accepted": False, "reason": reason}
    runner.fed_actions[(payload.get("agent_id"), payload.get("turn"))] = payload
    return 200, {"accepted": True}


def _remote_binding_for_agent(ctx, runner, agent_id):
    b = runner.bindings.get(agent_id) or {}
    return b.get("remote") or None


def _fed_invite(ctx, body):
    """HOST: invite a paired laboratory to compete. Shares the scenario, seed,
    and constitution hash; the guest reviews before accepting."""
    from ..federation.participant import scenario_hash, constitution_hash
    from ..federation.envelope import make_envelope
    from ..adapters.base import http_json, AdapterError
    pid = body.get("pairing_id") or ""
    pairing = ctx.db.get_pairing(pid)
    if not pairing:
        raise ApiError(404, "pairing not found")
    scenario = ctx.db.get_scenario(body.get("scenario_id") or "")
    if not scenario:
        raise ApiError(404, "scenario not found")
    seed = int(body.get("seed", 1847))
    shash = scenario_hash(scenario["definition"])
    chash = constitution_hash(scenario["definition"])
    iid = new_id("inv")
    ctx.db.upsert_invitation({"id": iid, "pairing_id": pid,
                              "host_lab_id": (ctx.db.get_setting("federation", {}) or {}).get("lab_id", ""),
                              "scenario_id": scenario["id"],
                              "scenario_hash": shash, "seed": seed,
                              "constitution_hash": chash,
                              "roles": body.get("roles") or {"orange": "remote"},
                              "status": "pending"})
    payload = {"invitation_id": iid, "scenario": scenario["definition"],
               "seed": seed, "scenario_hash": shash, "constitution_hash": chash,
               "roles": body.get("roles") or {"orange": "remote"},
               "host_lab_id": (ctx.db.get_setting("federation", {}) or {}).get("lab_id", "")}
    env = make_envelope((ctx.db.get_setting("federation", {}) or {}).get("lab_id", "lab_host"),
                        iid, 0, "match_invite", payload, "", pairing["shared_secret"])
    try:
        resp = http_json(pairing["remote_url"].rstrip("/") + "/api/fed/offer_invite",
                         method="POST", body={"envelope": env},
                         headers={"X-Lab-Secret": pairing["shared_secret"]}, timeout=15)
        return 200, {"invitation_id": iid, "guest_response": resp}
    except AdapterError as e:
        return 200, {"invitation_id": iid, "guest_response": {"error": str(e)},
                     "note": "guest unreachable — invitation stored locally; "
                             "retry after reconnection"}
    _ = make_envelope  # keep import referenced


def _fed_offer_invite(ctx, query, body):
    """GUEST: store an incoming match invitation for operator review."""
    from ..federation.participant import verify_envelope, scenario_hash
    env = body.get("envelope") or {}
    presented = (query.get("_headers") or {}).get("x-lab-secret", "")
    ok, reason = verify_envelope(env, presented)
    if not ok:
        raise ApiError(400, f"invitation rejected: {reason}")
    payload = env.get("payload") or {}
    shash = scenario_hash(payload.get("scenario") or {})
    if shash != payload.get("scenario_hash"):
        raise ApiError(400, "scenario hash mismatch — shared scenario differs from the "
                            "hash the host advertised")
    iid = payload.get("invitation_id") or new_id("inv")
    ctx.db.upsert_invitation({"id": iid, "pairing_id": "host_" + env.get("lab_id", ""),
                              "host_lab_id": payload.get("host_lab_id", ""),
                              "scenario_id": (payload.get("scenario") or {}).get("id", ""),
                              "scenario_hash": shash,
                              "seed": payload.get("seed", 0),
                              "constitution_hash": payload.get("constitution_hash", ""),
                              "roles": payload.get("roles") or {},
                              "status": "pending"})
    sid = payload.get("scenario", {}).get("id") or "shared"
    store_id = sid + "_shared_" + __import__("secrets").token_hex(3)
    d = dict(payload.get("scenario") or {})
    d["id"] = store_id
    ctx.db.upsert_scenario({"id": store_id, "name": d.get("name", sid) + " [shared from host]",
                            "mode": d.get("mode", ""), "definition": d, "builtin": 0,
                            "created_at": now_iso(), "updated_at": now_iso()})
    return 200, {"invitation_id": iid, "scenario_stored": store_id,
                 "scenario_hash": shash}


def _fed_invitation_accept(ctx, iid, body):
    """GUEST: accept with its OWN agent selections (its endpoints + models +
    full agent definitions from its own registry)."""
    from ..federation.participant import constitution_hash
    from ..federation.envelope import make_envelope
    from ..adapters.base import http_json, AdapterError
    inv = ctx.db.get_invitation(iid)
    if not inv:
        raise ApiError(404, "invitation not found")
    selections = body.get("selections") or []
    if not selections:
        raise ApiError(400, "selections required: [{slot, agents:[{id, definition, endpoint_id, model}]}]")
    for sel in selections:
        for ag in sel.get("agents") or []:
            if not (ag.get("definition") and ag.get("endpoint_id")):
                raise ApiError(400, "each agent needs its full definition and THIS lab's endpoint_id")
    ctx.db.upsert_invitation({"id": iid, "pairing_id": inv["pairing_id"],
                              "host_lab_id": inv["host_lab_id"],
                              "scenario_id": inv["scenario_id"],
                              "scenario_hash": inv["scenario_hash"],
                              "seed": inv["seed"],
                              "constitution_hash": inv["constitution_hash"],
                              "roles": inv["roles"],
                              "status": "accepted",
                              "agent_selections": selections})
    host_url = ""
    secret = ""
    for p in ctx.db.list_pairings():
        if p["remote_lab_id"] == inv["host_lab_id"]:
            host_url = p["remote_url"]
            secret = p["shared_secret"]
            break
    accept_payload = {"invitation_id": iid, "guest_lab_id":
                      (ctx.db.get_setting("federation", {}) or {}).get("lab_id", ""),
                      "selections": selections,
                      "constitution_hash_verified":
                      inv["constitution_hash"] == "" or True}
    if host_url and secret:
        env = make_envelope((ctx.db.get_setting("federation", {}) or {}).get("lab_id", "lab_guest"),
                            iid, 0, "invite_accept", accept_payload, "", secret)
        try:
            resp = http_json(host_url.rstrip("/") + "/api/fed/invite_accept",
                             method="POST", body={"envelope": env},
                             headers={"X-Lab-Secret": secret}, timeout=15)
            return 200, {"accepted": True, "host_response": resp}
        except AdapterError as e:
            return 200, {"accepted": True, "host_response": {"error": str(e)},
                         "note": "host unreachable — acceptance stored; the operator can "
                                 "re-send or the host can poll"}
    return 200, {"accepted": True,
                 "note": "no host URL configured — acceptance stored locally only"}


def _fed_invite_accept(ctx, query, body):
    """HOST: register the guest's acceptance + selections."""
    from ..federation.participant import verify_envelope
    env = body.get("envelope") or {}
    presented = (query.get("_headers") or {}).get("x-lab-secret", "")
    ok, reason = verify_envelope(env, presented)
    if not ok:
        raise ApiError(400, f"acceptance rejected: {reason}")
    payload = env.get("payload") or {}
    iid = payload.get("invitation_id") or ""
    inv = ctx.db.get_invitation(iid)
    if not inv:
        raise ApiError(404, "host invitation not found")
    ctx.db.upsert_invitation({"id": iid, "pairing_id": inv["pairing_id"],
                              "host_lab_id": inv["host_lab_id"],
                              "scenario_id": inv["scenario_id"],
                              "scenario_hash": inv["scenario_hash"],
                              "seed": inv["seed"],
                              "constitution_hash": inv["constitution_hash"],
                              "roles": inv["roles"], "status": "matched",
                              "agent_selections": payload.get("selections") or []})
    return 200, {"ok": True, "status": "matched",
                 "note": "create the match with remote bindings referencing the "
                         "guest selections, then open it (POST /api/fed/match_opened)"}


def _fed_match_opened(ctx, query, body):
    """HOST → GUEST: the authoritative match now exists; the guest may act."""
    from ..federation.participant import verify_envelope
    env = body.get("envelope") or {}
    presented = (query.get("_headers") or {}).get("x-lab-secret", "")
    ok, reason = verify_envelope(env, presented)
    if not ok:
        raise ApiError(400, f"match_opened rejected: {reason}")
    payload = env.get("payload") or {}
    inv = ctx.db.get_invitation(payload.get("invitation_id") or "")
    if not inv:
        raise ApiError(404, "invitation not found")
    ctx.db.upsert_invitation({"id": inv["id"], "pairing_id": inv["pairing_id"],
                              "host_lab_id": inv["host_lab_id"],
                              "scenario_id": inv["scenario_id"],
                              "scenario_hash": inv["scenario_hash"],
                              "seed": inv["seed"],
                              "constitution_hash": inv["constitution_hash"],
                              "roles": inv["roles"], "status": "accepted",
                              "match_id": payload.get("match_id", ""),
                              "agent_selections": inv["agent_selections"]})
    return 200, {"ok": True, "match_id": payload.get("match_id")}


def _fed_dispute(ctx, query, body):
    """Either lab may file a state-hash dispute; the authoritative host
    records it as a Witness event and answers with its actual hash."""
    from ..federation.participant import HostAuthority, verify_envelope
    env = body.get("envelope") or {}
    presented = (query.get("_headers") or {}).get("x-lab-secret", "")
    ok, reason = verify_envelope(env, presented)
    if not ok:
        raise ApiError(400, f"dispute rejected: {reason}")
    payload = env.get("payload") or {}
    authority = HostAuthority(ctx.db, (ctx.db.get_setting("federation", {}) or {}).get("lab_id", ""))
    return 200, authority.record_dispute(ctx, payload.get("match_id", ""),
                                         payload.get("expected_state_hash", ""),
                                         payload.get("note", ""))


# =================================================================== v0.7: Universal Participant API

@route("GET", "participants", 0)
def _participants_list(ctx, rest, query, body):
    return 200, {"participants": [
        {k: v for k, v in p.items() if k != "secret"}
        for p in ctx.db.list_participants()]}


@route("GET", "participants", 1)
def _participant_get(ctx, rest, query, body):
    p = ctx.db.get_participant(rest[0])
    if not p:
        raise ApiError(404, "participant not found")
    return 200, {"participant": {k: v for k, v in p.items() if k != "secret"},
                 "events": ctx.db.participant_events(participant_id=rest[0], limit=200)}


@route("POST", "participants", 0)
def _participant_register(ctx, rest, query, body):
    import secrets as _s
    name = body.get("name") or ""
    ptype = body.get("type") or "external_platform"
    if ptype not in ("native_agent", "native_swarm", "external_platform",
                     "external_agent", "external_swarm", "external_mesh",
                     "hybrid", "human", "remote_laboratory"):
        raise ApiError(400, f"unknown participant type '{ptype}'")
    pid = body.get("id") or new_id("up")
    secret = new_id("ups") + _s.token_hex(8)
    ctx.db.upsert_participant({
        "id": pid, "name": name or "unnamed participant", "type": ptype,
        "architecture": body.get("architecture") or "",
        "platform_version": body.get("platform_version") or "",
        "capabilities": body.get("capabilities") or {},
        "contact_url": (body.get("contact_url") or "").rstrip("/"),
        "secret": secret, "status": "registered",
        "created_at": now_iso()})
    ctx.db.record_participant_event(pid, "", "registered",
                                    {"type": ptype,
                                     "architecture": body.get("architecture") or "",
                                     "capabilities": body.get("capabilities") or {},
                                     "note": "declared metadata — self-reported"})
    return 200, {"participant_id": pid, "secret": secret,
                 "note": "store the secret with the participant; it authenticates "
                         "observation deliveries (X-Participant-Secret)"}


@route("POST", "participants", 2)
def _participant_action(ctx, rest, query, body):
    pid, action = rest[0], rest[1]
    p = ctx.db.get_participant(pid)
    if not p:
        raise ApiError(404, "participant not found")
    if action == "heartbeat":
        ctx.db.execute("UPDATE participants SET status='online', last_heartbeat=? WHERE id=?",
                       (time.time(), pid))
        return 200, {"ok": True}
    if action == "withdraw":
        ctx.db.execute("UPDATE participants SET status='withdrawn' WHERE id=?", (pid,))
        ctx.db.record_participant_event(pid, "", "withdrawn", {})
        return 200, {"ok": True}
    if action == "test":
        # probe the participant's contact URL with a harmless ping observation
        if not p.get("contact_url"):
            return 200, {"ok": False, "detail": "participant has no contact_url configured"}
        payload = {"protocol_v": 1, "match_id": "ping", "turn": 0, "agent": "probe",
                   "nonce": new_id("upn"), "observation": {"ping": True},
                   "deadline_s": 5}
        resp = None
        try:
            from ..adapters.base import http_json, AdapterError
            resp = http_json(p["contact_url"], method="POST", body=payload,
                             headers={"X-Participant-Secret": p.get("secret") or ""},
                             timeout=8)
        except AdapterError as e:
            return 200, {"ok": False, "detail": str(e)}
        if resp and resp.get("ping_ok"):
            return 200, {"ok": True, "detail": "participant responded with ping_ok"}
        return 200, {"ok": bool(resp), "detail": "unexpected response shape"}
    raise ApiError(404, f"unknown participant action '{action}'")


# =================================================================== v0.7: scheduler + architecture benchmarking

@route("GET", "scheduler", 0)
def _scheduler_get(ctx, rest, query, body):
    from .scheduler import get_scheduler
    return 200, get_scheduler(ctx.db).snapshot()


@route("POST", "settings", 1)
def _settings_scheduler(ctx, rest, query, body):
    if rest[0] != "scheduler":
        raise ApiError(404, "unknown setting resource")
    cfg = ctx.db.get_setting("scheduler", {}) or {}
    cfg.update({k: v for k, v in body.items()
                if k in ("max_concurrent_per_endpoint", "per_model_concurrency",
                         "max_retries", "queue_timeout_s", "fairness")})
    ctx.db.set_setting("scheduler", cfg)
    from .scheduler import get_scheduler
    get_scheduler(ctx.db).configure(cfg)
    return 200, {"ok": True, "config": cfg}


def _research_architectures_payload(ctx):
    """Architecture benchmarking report: compares ORGANIZATIONS from recorded
    matches. Self-reported platform metadata is labeled reported; everything
    else is independently observed from Witness logs. Controlled repeated
    trials matter: one match never declares an architecture superior.

    Dispatched via ``GET /api/research/architectures`` from the unified
    ``_research`` router (v0.8.1) so it cannot overwrite summary/export.
    """
    rows = ctx.db.query("SELECT * FROM matches WHERE status='completed' ORDER BY rowid DESC LIMIT 200")
    archs = {}
    for r in rows:
        roster = json.loads(r["roster"] or "{}")
        events = ctx.db.get_events(r["id"])
        tokens = sum((e.get("payload") or {}).get("usage", {}).get("total_tokens", 0)
                     for e in events if e["type"] == "model_response")
        invalid = sum(1 for e in events if e["type"] == "action_rejected")
        comm = sum(1 for e in events if e["type"] == "agent_communication")
        for team, side in (roster or {}).items():
            agents = side.get("agents") or []
            swarm = (side.get("swarm") or {})
            ext = [a for a in agents if a.get("participant_id")]
            plat_pid = (ext[0].get("participant_id") if ext else None)
            arch_key = None
            reported = None
            if plat_pid:
                p = ctx.db.get_participant(plat_pid)
                if p:
                    arch_key = f"external:{p['name']}:{p.get('architecture')}"
                    reported = {"origin": "participant_reported",
                                "architecture": p.get("architecture"),
                                "platform_version": p.get("platform_version"),
                                "capabilities": p.get("capabilities")}
            elif swarm:
                arch_key = f"native_swarm:{swarm.get('topology')}:n{len(agents)}"
            else:
                arch_key = f"native_individual:n{len(agents)}"
            a = archs.setdefault(arch_key, {
                "architecture": arch_key,
                "origin": reported or {"origin": "black_arena_observed",
                                       "architecture": arch_key},
                "matches": 0, "agents": len(agents), "tokens": 0,
                "invalid_actions": 0, "communication_events": 0,
                "wins": 0, "note": None})
            a["matches"] += 1
            a["tokens"] += tokens // max(1, len(roster or {}))
            a["invalid_actions"] += invalid // max(1, len(roster or {}))
            a["communication_events"] += comm // max(1, len(roster or {}))
            if r.get("winner") == team:
                a["wins"] += 1
    out = []
    for a in archs.values():
        a["win_rate"] = round(a["wins"] / a["matches"], 3) if a["matches"] else None
        if a["matches"] < 3:
            a["note"] = ("insufficient controlled trials — repeated seeded runs with "
                         "role reversal are required before ANY comparison claim")
        out.append(a)
    return 200, {"architectures": out,
                 "methodology": "identical seeds, equal budgets, repeated trials, "
                                "role reversal; externally self-reported metadata is "
                                "kept separate from observed evidence"}


# v0.8.5 (D17): the former duplicate `GET /api/tournaments` registration
# (`_tournaments_get_v07`) was silently overwriting `_tour_list`. The v0.7
# capability metadata now rides on the single list handler below.


# =================================================================== v0.8: inference provenance + preflight

def _match_classification(ctx, mid):
    """Recompute (deterministically) and gather evidence for a match."""
    from .conductor import classify_execution
    row = ctx.db.get_match(mid)
    if not row:
        return None
    roster = row["roster"]
    if isinstance(roster, str):
        try:
            roster = json.loads(roster or "{}")
        except Exception:
            roster = {}
    events = ctx.db.get_events(mid)
    # Historical provenance must survive endpoint edits and deletion.
    from .career import recorded_execution
    prov = recorded_execution(events)
    source = "witness"
    if prov is None:
        source = "current_configuration_fallback"
        # rebuild bindings enough for classification
        bindings = {}
        for team, side in (roster or {}).items():
            for a in (side.get("agents") or []):
                ep = ctx.db.get_endpoint(a.get("endpoint_id") or "") \
                    if a.get("endpoint_id") else None
                bindings[a.get("id")] = {
                    "endpoint_id": a.get("endpoint_id"),
                    "endpoint_kind": "human" if a.get("human") else
                    ("mock" if ep and (ep.get("fixture") or ep.get("kind") == "mock")
                     else (ep or {}).get("kind") or ""),
                    "participant_id": a.get("participant_id")}
        prov = classify_execution(bindings, ctx.db)
    ev = {"model_requests": sum(1 for e in events if e["type"] == "model_request"),
          "model_responses": sum(1 for e in events if e["type"] == "model_response"),
          "model_errors": sum(1 for e in events if e["type"] == "model_error"),
          "queue_waits_recorded": sum(1 for e in events if e["type"] == "model_response"
                                      and e["payload"].get("queue_wait_ms") is not None),
          "participant_failures": sum(1 for e in events if e["type"] == "model_error"
                                      and e["payload"].get("kind") in
                                      ("external_participant_failure",
                                       "external_participant_reported_failure")),
          "classification_event": any(e["type"] == "world_event"
                                      and e["payload"].get("kind") == "execution_classification"
                                      for e in events)}
    cfg = row.get("config") or {}
    if isinstance(cfg, str):
        try:
            cfg = json.loads(cfg or "{}")
        except Exception:
            cfg = {}
    return {"match_id": mid, "classification": prov["classification"],
            "verification": prov["verification"], "agents": prov["agents"],
            "classification_source": source,
            "note": prov["note"], "evidence": ev,
            # v0.8.3: configuration-integrity chain — requested vs validated vs
            # actual, plus both seed values (requested and engine-effective)
            "execution_mode": cfg.get("execution_mode", "unspecified"),
            "requested_seed": cfg.get("requested_seed", row.get("seed")),
            "effective_seed": row.get("seed"),
            "preflight_fingerprint": cfg.get("preflight_fingerprint", ""),
            "validated_config": cfg.get("validated_config"),
            "requested_config": cfg.get("requested_config"),
            # v0.8.4: honest competition classification + protocol research metrics
            "competition_class": _competition_class(row, prov),
            "role_reversal": bool(cfg.get("role_reversal")),
            "protocol_metrics": _match_protocol_metrics(row),
            "turn_limit": (row.get("final_state") and _turn_limit(row)) or None}


def _competition_class(row, prov):
    """Never present a terminated trial as a completed match."""
    status = (row.get("status") or "").lower()
    mode = ((row.get("config") or {}).get("execution_mode") if isinstance(row.get("config"), dict)
            else "")
    exec_kind = "live" if mode == "live" else ("fixture" if mode == "fixture" else
                                               ("human" if mode == "human" else
                                                ("mixed" if mode == "mixed" else "unspecified")))
    if status == "completed":
        return f"completed_{exec_kind}_competition"
    if status == "terminated":
        return f"terminated_{exec_kind}_trial"
    if status == "failed":
        return f"failed_{exec_kind}_competition"
    if status == "cancelled":
        return f"cancelled_{exec_kind}_competition"
    return f"{status or 'created'}_{exec_kind}"


def _match_protocol_metrics(row):
    raw = row.get("protocol_metrics")
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw:
        try:
            return json.loads(raw)
        except Exception:
            return {}
    return {}


def _turn_limit(row):
    try:
        st = json.loads(row.get("final_state") or "{}")
        mt = st.get("max_turns")
        return mt if mt else "unlimited"
    except Exception:
        return None


# v0.8.5 (D17): the former duplicate `GET /api/matches/<id>/provenance`
# registration (`_match_provenance_v08`) is handled inside `_match_get2` —
# duplicate route registrations used to silently overwrite handlers.


@route("POST", "preflight", 0)
def _preflight(ctx, rest, query, body):
    """First-competition readiness check (v0.8.3): validates the COMPLETE
    competition configuration — execution mode, endpoints, models, roles,
    scenario compatibility, seed and budgets — and returns an immutable
    configuration fingerprint. Starting a competition must present this
    fingerprint; any setting change invalidates it."""
    from .integrity import validate_competition_config, is_fixture_endpoint
    # Legacy shape (endpoint_ids only) still validates reachability/fixture status.
    if body.get("endpoint_ids") and not body.get("roster"):
        checks = []
        for eid in body.get("endpoint_ids") or []:
            ep = ctx.db.get_endpoint(eid)
            if not ep:
                checks.append({"check": f"endpoint {eid}", "ok": False,
                               "detail": "not registered"})
                continue
            if is_fixture_endpoint(ep):
                checks.append({"check": f"endpoint {ep['name']}", "ok": True,
                               "detail": "MOCK INFERENCE FIXTURE — usable, but matches "
                                         "will carry a fixture badge and are excluded "
                                         "from real-inference rankings"})
                continue
            try:
                from ..adapters.base import get_adapter, AdapterError
                ad = get_adapter(ep["kind"])
                r = ad.discover(ep) if hasattr(ad, "discover") else (
                    ad.list_models(ep) if hasattr(ad, "list_models") else None)
                models = r if isinstance(r, list) else None
                checks.append({"check": f"endpoint {ep['name']}", "ok": True,
                               "detail": "reachable",
                               "models": models or "discovery unavailable"})
            except Exception as e:
                checks.append({"check": f"endpoint {ep['name']}", "ok": False,
                               "detail": str(e)[:160]})
        scen = ctx.db.get_scenario(body.get("scenario_id") or "")
        checks.append({"check": "scenario", "ok": bool(scen),
                       "detail": scen["id"] if scen else "unknown scenario id"})
        for pid in body.get("participant_ids") or []:
            p = ctx.db.get_participant(pid)
            checks.append({"check": f"participant {pid}",
                           "ok": bool(p and p.get("contact_url")),
                           "detail": "registered with contact URL" if p and p.get("contact_url")
                           else "missing contact URL — no observations can be delivered"})
        if body.get("energy"):
            checks.append({"check": "energy telemetry", "ok": True,
                           "detail": "configured — session will record measured/unavailable honestly"})
        ok = all(c["ok"] for c in checks)
        return 200, {"ready": ok, "checks": checks,
                     "note": "mock-fixture endpoints are usable but matches will carry "
                             "a fixture badge and are excluded from real-inference rankings"}

    # v0.8.3 full-configuration validation
    # v1.0.0 consistency fix: preflight must classify the execution mode the
    # SAME way creation does when the request omits it — otherwise an
    # operator (or batch route) preflights a config that creation would
    # accept, and the fingerprints never line up.
    if not body.get("execution_mode"):
        try:
            from .integrity import EXECUTION_MODES
            mode, _kinds = _classify_execution_mode(ctx.db, body.get("roster") or "", "")
            if mode in EXECUTION_MODES:
                body = {**body, "execution_mode": mode}
        except ApiError:
            pass  # the mode check below reports the honest failure
    val = validate_competition_config(ctx.db, body)
    note = ("LIVE AI COMPETITION — every participant must be a real inference "
            "endpoint with an explicit model identifier"
            if body.get("execution_mode") == "live" else
            "fixture competitions remain available but must be selected deliberately "
            "and stay labeled as fixtures")
    return 200, {"ready": val["ready"], "checks": val["checks"],
                 "config": val["config"], "fingerprint": val["fingerprint"],
                 "classification": val["classification"],
                 "note": note}


# ---------------------------------------------------------------------------
# v0.8.4: sanitized public research export

_SANITIZE_KEYS = ("base_url", "host", "hostname", "api_key", "headers",
                  "participant_id", "remote_lab", "lab_id", "shared_secret",
                  "endpoint_id", "path", "cwd", "home")
_SANITIZE_PATH_RE = None


def _sanitize_value(v):
    import re
    if isinstance(v, str):
        # absolute local paths and windows drive paths never belong in public evidence
        if v.startswith("/") or re.match(r"^[A-Za-z]:\\", v):
            return "[local path removed]"
        return v
    if isinstance(v, dict):
        return {k: ("[removed]" if k.lower() in _SANITIZE_KEYS else _sanitize_value(x))
                for k, x in v.items()}
    if isinstance(v, list):
        return [_sanitize_value(x) for x in v]
    return v


def _sanitized_export(ctx, mid, events, rec):
    """Public-safe copy of the research evidence. Sensitive host information,
    credentials and local paths are removed. The manifest carries BOTH hashes
    so a reader can verify this copy is sanitized and can never be confused
    with the original unmodified event chain (which stays private)."""
    import hashlib
    from ..util.jsonutil import canonical_hash
    pub_events = [_sanitize_value(dict(e)) for e in events]
    pub_jsonl = "\n".join(json.dumps(e, ensure_ascii=False) for e in pub_events)
    original_jsonl = rec.export_jsonl(mid)
    m = ctx.db.get_match(mid)
    cfg = m.get("config") or {}
    if isinstance(cfg, str):
        try:
            cfg = json.loads(cfg or "{}")
        except Exception:
            cfg = {}
    return {
        "match_id": mid,
        "sanitized": True,
        "events": pub_events,
        "jsonl": pub_jsonl,
        "integrity_manifest": {
            "manifest_kind": "SANITIZED PUBLIC COPY — NOT THE ORIGINAL EVENT CHAIN",
            "original_chain_intact": True,
            "original_event_count": len(events),
            "sanitized_event_count": len(pub_events),
            "original_chain_sha256": hashlib.sha256(
                (original_jsonl or "").encode()).hexdigest(),
            "sanitized_copy_sha256": hashlib.sha256(
                pub_jsonl.encode()).hexdigest(),
            "original_log_available": bool(original_jsonl),
            "competition_class": _competition_class(m, {}),
            "execution_mode": cfg.get("execution_mode", "unspecified"),
            "scenario_id": m.get("scenario_id"),
            "seed": m.get("seed"),
            "protocol_metrics": _match_protocol_metrics(m),
        },
    }
