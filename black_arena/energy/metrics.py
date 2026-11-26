"""Energy mathematics (v0.6.0).

All unit conversions, time integration, meter handling and cost math live
here and are verified by deterministic tests — including the reference case:
a machine consuming a constant 100 W for 30 minutes records exactly
50 Wh = 0.05 kWh, costing $0.01 at $0.20/kWh.
"""

import statistics
import time
from typing import Optional

from .providers import (Sample, AV_OK, AV_MISSING, AV_INVALID, AV_UNAVAILABLE,
                        AV_STALE, SCOPE_MANUAL, SCOPE_SIMULATED, SCOPE_COMPONENT,
                        SCOPE_WHOLE, SCOPE_ESTIMATED)

# A gap longer than this between power samples is NOT integrated (recorded as
# a gap instead) — missing telemetry must never be extrapolated into energy.
MAX_INTEGRATION_GAP_S = 120.0


def clean_power_samples(samples: list, max_stale_s: float = 30.0) -> list:
    """Deduplicate, sort, and drop unusable samples. Duplicate timestamps keep
    the LAST value; out-of-order input is sorted; invalid/unavailable samples
    are excluded from integration (they reduce completeness instead)."""
    usable = {}
    for s in samples:
        if not isinstance(s, Sample):
            s = Sample(**{**s, "source": s.get("source", "?")})
        if s.availability in (AV_INVALID, AV_UNAVAILABLE, AV_MISSING):
            continue
        if s.watts is None or s.watts < 0:
            continue
        usable[s.ts] = s   # same ts: last write wins (duplicates)
    return [usable[ts] for ts in sorted(usable)]


def integrate_wh(samples: list, max_gap_s: float = MAX_INTEGRATION_GAP_S) -> dict:
    """Trapezoidal integration of timestamped watts into watt-hours.

    Samples are GROUPED BY (machine, component, scope) before integration:
    cross-machine streams never mix, and a whole-machine plug is never summed
    with a component sensor of the same machine (that would double-count).
    Handles: constant wattage, variable wattage, missing samples (gaps beyond
    max_gap_s are excluded and reported), duplicate samples (deduped),
    out-of-order samples (sorted), invalid readings (excluded).
    Returns {wh, kwh, by_group: {group: wh}, gaps, samples_used, span_s}.
    """
    groups = {}
    for s in samples:
        key = (getattr(s, "machine", "default") or "default",
               getattr(s, "component", "") or "",
               getattr(s, "scope", SCOPE_WHOLE))
        groups.setdefault(key, []).append(s)
    total_wh = 0.0
    all_gaps = []
    used = 0
    span = 0.0
    by_group = {}
    for key, group in sorted(groups.items()):
        usable = clean_power_samples(group)
        used += len(usable)
        gwh = 0.0
        if len(usable) >= 2:
            for a, b in zip(usable, usable[1:]):
                dt = b.ts - a.ts
                if dt > max_gap_s:
                    all_gaps.append({"machine": key[0],
                                     "from": a.ts, "to": b.ts,
                                     "duration_s": round(dt, 1)})
                    continue
                gwh += (a.watts + b.watts) / 2.0 * (dt / 3600.0)
            span = max(span, usable[-1].ts - usable[0].ts)
        gkey = "/".join([k for k in key if k]) or "default"
        by_group[gkey] = round(gwh, 4)
        total_wh += gwh
    return {"wh": round(total_wh, 4), "kwh": round(total_wh / 1000.0, 6),
            "by_group": by_group, "gaps": all_gaps, "samples_used": used,
            "span_s": round(span, 1)}


def integrate_for_boundary(samples: list, spans=None,
                           max_gap_s: float = MAX_INTEGRATION_GAP_S) -> dict:
    """Integrate according to the SELECTED measurement boundary (v0.7 defect
    fix — boundaries are now enforced, not merely stored):
      - spans=None            -> entire_match (all valid samples)
      - spans=[[t0,t1],...]   -> only samples inside the given windows
                                 (e.g. active inference) are integrated
    Model loading/unloading boundaries are only available when endpoint load
    telemetry exists; the caller must record the unavailability instead of
    pretending. Returns kwh=None when no valid measurement exists — never 0.
    """
    if spans is None:
        return integrate_wh(samples, max_gap_s)
    in_span = []
    for s in samples:
        if getattr(s, "availability", "ok") != "ok" or s.watts is None:
            continue
        for t0, t1 in spans:
            if t0 <= s.ts <= t1:
                in_span.append(s)
                break
    return integrate_wh(in_span, max_gap_s)


def measurement_quality(samples: list, integ: dict) -> dict:
    """Explicit data-quality block: completeness, confidence, gaps,
    availability mix and per-source attribution. Confidence = completeness
    penalized by gap fraction and non-ok availability."""
    total = len(samples)
    ok = [s for s in samples if getattr(s, "availability", "ok") == "ok"
          and s.watts is not None]
    gap_s = sum(g.get("duration_s", 0) for g in integ.get("gaps") or [])
    span_s = integ.get("span_s") or 0
    gap_frac = min(1.0, gap_s / span_s) if span_s > 0 else 0.0
    ok_frac = (len(ok) / total) if total else 0.0
    confidence = round(max(0.0, ok_frac * (1.0 - gap_frac)), 3)
    sources = {}
    for s in samples:
        key = getattr(s, "source", "?")
        sources.setdefault(key, {"samples": 0, "ok": 0,
                                 "scope": getattr(s, "scope", "?")})
        sources[key]["samples"] += 1
        if s in ok:
            sources[key]["ok"] += 1
    return {"samples_total": total, "samples_ok": len(ok),
            "gap_seconds": round(gap_s, 1),
            "availability_mix": _avail_mix(samples),
            "source_attribution": sources,
            "confidence": confidence}


def _avail_mix(samples):
    mix = {}
    for s in samples:
        a = getattr(s, "availability", "ok")
        mix[a] = mix.get(a, 0) + 1
    return mix


def meter_to_wh(readings: list) -> dict:
    """Cumulative energy meter readings -> consumed energy between first and
    last reading. Handles counter resets, duplicates, out-of-order and
    negative garbage.

    readings: [{ts, meter_kwh}] — kWh counter values.
    Strategy: sort by ts; treat a reading LOWER than the previous maximum as a
    meter reset — accumulate per-epoch deltas.
    """
    pts = []
    for r in readings or []:
        try:
            v = float(r.get("meter_kwh"))
            ts = float(r.get("ts"))
        except (TypeError, ValueError, AttributeError):
            continue
        if v < 0:
            continue
        pts.append((ts, v))
    pts.sort(key=lambda x: x[0])
    if len(pts) < 2:
        return {"wh": 0.0, "kwh": 0.0, "resets": 0, "readings_used": len(pts)}
    consumed = 0.0
    resets = 0
    hi = pts[0][1]
    for (t0, v0), (t1, v1) in zip(pts, pts[1:]):
        if v1 >= v0:
            consumed += v1 - v0
            hi = max(hi, v1)
        else:
            # counter reset (power loss / meter swap): the pre-reset maximum is
            # unknown-billed; count only the post-reset segment separately by
            # treating this as a new epoch baseline (delta lost is reported).
            resets += 1
    return {"wh": round(consumed * 1000.0, 4), "kwh": round(consumed, 6),
            "resets": resets, "readings_used": len(pts)}


def idle_baseline_w(samples: list, configured: Optional[float] = None) -> Optional[float]:
    """Measured idle baseline = 10th percentile of whole-machine samples when
    not explicitly configured. None if insufficient data."""
    if configured is not None:
        return float(configured)
    ws = [s.watts for s in clean_power_samples(samples)
          if s.scope in (SCOPE_WHOLE, SCOPE_MANUAL, SCOPE_SIMULATED)]
    if len(ws) < 10:
        return None
    return round(statistics.quantiles(ws, n=10)[0], 2)


def incremental_wh(samples: list, baseline_w: Optional[float]) -> Optional[dict]:
    """Estimated incremental consumption above the idle baseline, computed on
    WHOLE-MACHINE streams only (component sensors are not machine totals).
    LABELLED ESTIMATED — never substituted for total measured energy."""
    if baseline_w is None:
        return None
    whole = [s for s in samples
             if getattr(s, "scope", SCOPE_WHOLE) in (SCOPE_WHOLE, SCOPE_SIMULATED)]
    usable = clean_power_samples(whole)
    if len(usable) < 2:
        return None
    wh = 0.0
    for a, b in zip(usable, usable[1:]):
        dt = b.ts - a.ts
        if dt > MAX_INTEGRATION_GAP_S:
            continue
        pa = max(0.0, a.watts - baseline_w)
        pb = max(0.0, b.watts - baseline_w)
        wh += (pa + pb) / 2.0 * (dt / 3600.0)
    return {"wh": round(wh, 4), "kwh": round(wh / 1000.0, 6),
            "baseline_w": baseline_w,
            "label": "estimated incremental energy above idle baseline"}


def electricity_cost(kwh: Optional[float], price_config: Optional[dict]) -> Optional[dict]:
    """Cost computation. price_config: {currency, price_per_kwh, time_of_use?
    : [{from_hour, to_hour, price_per_kwh}]}. Never hardcodes prices; returns
    None when no price is configured (cost simply unknown, not zero)."""
    if kwh is None or not price_config:
        return None
    currency = price_config.get("currency", "")
    tou = price_config.get("time_of_use") or []
    if tou:
        # time-of-use requires energy split by hour-of-day; the caller passes
        # kwh_by_hour when known. Flat estimate uses the matching rate of noon.
        flat = None
        for r in tou:
            if r.get("from_hour", 0) <= 12 < r.get("to_hour", 24):
                flat = float(r["price_per_kwh"])
                break
        if flat is None:
            return None
        return {"amount": round(kwh * flat, 4), "currency": currency,
                "rate_used": flat, "mode": "time_of_use_flat_estimate"}
    price = price_config.get("price_per_kwh")
    if price is None:
        return None
    return {"amount": round(kwh * float(price), 4), "currency": currency,
            "rate_used": float(price), "mode": "flat"}


def cost_by_hours(kwh_by_hour: dict, price_config: Optional[dict]) -> Optional[dict]:
    """Exact time-of-use cost from {hour: kwh} distribution."""
    if not price_config or not kwh_by_hour:
        return None
    tou = price_config.get("time_of_use") or []
    total = 0.0
    currency = price_config.get("currency", "")
    if tou:
        for hour, kwh in kwh_by_hour.items():
            rate = None
            for r in tou:
                if r.get("from_hour", 0) <= int(hour) < r.get("to_hour", 24):
                    rate = float(r["price_per_kwh"])
                    break
            if rate is None:
                rate = price_config.get("price_per_kwh")
            if rate is None:
                return None
            total += float(kwh) * rate
        return {"amount": round(total, 4), "currency": currency, "mode": "time_of_use"}
    price = price_config.get("price_per_kwh")
    if price is None:
        return None
    for kwh in kwh_by_hour.values():
        total += float(kwh) * float(price)
    return {"amount": round(total, 4), "currency": currency, "mode": "flat"}


def efficiency(wh: Optional[float], objectives_completed: int,
               captures: int = 0, defenses: int = 0, points: float = 0.0,
               tokens: int = 0) -> dict:
    """Efficiency metrics. PRIMARY research metric: watt-hours per successfully
    completed objective. UNDEFINED (None) when zero objectives completed —
    never zero, never infinity."""
    return {
        "wh_per_objective": round(wh / objectives_completed, 3)
        if (wh is not None and objectives_completed > 0) else None,
        "wh_per_capture": round(wh / captures, 3)
        if (wh is not None and captures > 0) else None,
        "wh_per_defense": round(wh / defenses, 3)
        if (wh is not None and defenses > 0) else None,
        "points_per_wh": round(points / wh, 4)
        if (wh is not None and wh > 0) else None,
        "tokens_per_wh": round(tokens / wh, 1)
        if (wh is not None and wh > 0) else None,
        "undefined_because": "no objectives completed" if objectives_completed == 0 else None,
    }


def attribute_agents(total_wh: Optional[float],
                     active_seconds_by_agent: dict) -> dict:
    """Per-agent attribution. With multiple agents sharing one machine the
    split is ESTIMATED from each agent's measured inference wall-time share;
    every figure is labeled estimated — direct per-agent measurement requires
    per-agent hardware which this build does not assume."""
    if total_wh is None or not active_seconds_by_agent:
        return {}
    total_active = sum(active_seconds_by_agent.values())
    if total_active <= 0:
        return {}
    out = {}
    for agent, secs in active_seconds_by_agent.items():
        share = secs / total_active
        out[agent] = {"wh": round(total_wh * share, 4),
                      "method": "estimated by measured inference wall-time share",
                      "active_s": round(secs, 1), "share": round(share, 3)}
    return out


def completeness(samples: list, expected_interval_s: float, span_s: float) -> Optional[float]:
    """Data-completeness indicator: fraction of expected polls that produced
    usable samples. None when the session was too short to expect samples."""
    usable = [s for s in samples if s.availability == AV_OK]
    if span_s <= 0 or expected_interval_s <= 0:
        return None
    expected = max(1, int(span_s / expected_interval_s) + 1)
    return round(min(1.0, len(usable) / expected), 3)


def summarize_session(samples: list, manual_readings: list,
                      config: dict, objectives: dict = None,
                      spans=None) -> dict:
    """Full session report. v0.7 defect corrections:
    - MISSING telemetry is UNAVAILABLE/undefined, never zero-with-"measured".
    - Component measurements stay component measurements; per-machine totals
      are computed independently and only whole-machine streams form totals.
    - Average/peak/min power are per machine (whole-machine streams), never a
      mixed blend of concurrent machines.
    - Time-of-use billing distributes timestamped energy into hour buckets.
    - Boundary (entire_match / active_inference spans) is enforced here.
    - Explicit data quality: completeness, confidence, source attribution,
      missing intervals."""
    objectives = objectives or {}
    meter = meter_to_wh(manual_readings)
    boundary = config.get("boundary", "entire_match")
    # v0.7 defect fix: the boundary scopes EVERYTHING downstream — with the
    # active_inference boundary, only samples inside inference windows take
    # part in any integration, power stats, or billing.
    if boundary == "active_inference" and spans:
        scoped = [s for s in samples
                  if getattr(s, "availability", "ok") == "ok"
                  and getattr(s, "watts", None) is not None
                  and any(t0 <= s.ts <= t1 for t0, t1 in spans)]
    else:
        scoped = samples
    usable = clean_power_samples(scoped)
    span_s = (usable[-1].ts - usable[0].ts) if len(usable) >= 2 else 0.0
    effective_spans = spans if boundary == "active_inference" else None
    integ = integrate_for_boundary(scoped, effective_spans)
    quality = measurement_quality(scoped if spans else samples, integ)

    # ---- scope classes via explicit group fields (never string guesses)
    groups = integ.get("by_group", {})
    machine_total_wh = {}      # machine -> wh (whole-machine streams only)
    component_wh = {}          # machine/component -> wh
    scope_mix = {}
    for s in samples:
        scope_mix[getattr(s, "scope", "?")] = scope_mix.get(getattr(s, "scope", "?"), 0) + 1
    # rebuild per-group keys with structured info
    gmap = {}
    for s in scoped:
        key = (getattr(s, "machine", "default") or "default",
               getattr(s, "component", "") or "",
               getattr(s, "scope", SCOPE_WHOLE))
        gmap.setdefault(key, None)
    # integrate per group explicitly for per-machine power + totals
    per_machine = {}
    structured = {}
    for key in gmap:
        mach, comp, sc = key
        sub = [s for s in scoped
               if (getattr(s, "machine", "default") or "default") == mach
               and (getattr(s, "component", "") or "") == comp
               and getattr(s, "scope", SCOPE_WHOLE) == sc]
        r = integrate_wh(sub)
        structured[key] = r
        # whole-machine streams: measured whole-machine + explicitly labeled
        # simulated whole-machine fixtures + manual watt readings (component
        # scopes NEVER form machine totals)
        if sc in (SCOPE_WHOLE, SCOPE_SIMULATED) and not comp:
            pm = per_machine.setdefault(mach, {"wh": 0.0, "watts": []})
            pm["wh"] = round(pm["wh"] + r["wh"], 4)
            pm["watts"].extend([s.watts for s in clean_power_samples(sub)])
        else:
            ckey = f"{mach}/{comp or sc}"
            component_wh[ckey] = round(component_wh.get(ckey, 0.0) + r["wh"], 4)

    # ---- energy: prefer the cumulative meter when available
    used_meter = meter["kwh"] > 0
    if used_meter:
        kwh = meter["kwh"]
        wh = round(kwh * 1000.0, 4)
    elif machine_total_wh := {m: v["wh"] for m, v in per_machine.items() if v["wh"] > 0}:
        kwh = round(sum(machine_total_wh.values()) / 1000.0, 6)
        wh = round(kwh * 1000.0, 4)
    elif any(v["wh"] > 0 for v in structured.values()):
        # only component streams had data: a COMPONENT reading is not a
        # machine total — report components and mark the machine total as
        # unavailable rather than misclassifying
        kwh = None
        wh = None
    else:
        kwh = None
        wh = None

    total_wh_measured = wh
    has_any_valid = (wh is not None and wh > 0) or used_meter

    baseline = idle_baseline_w(scoped, config.get("baseline_watts"))
    inc = incremental_wh(scoped, baseline)

    # ---- power stats PER MACHINE (whole-machine streams), then aggregate
    per_machine_out = {}
    all_w = []
    for mach, v in per_machine.items():
        ws = v["watts"]
        if ws:
            per_machine_out[mach] = {
                "wh": v["wh"],
                "avg_w": round(statistics.mean(ws), 2),
                "peak_w": round(max(ws), 2),
                "min_w": round(min(ws), 2)}
            all_w.extend(ws)
    agg_power = {"avg_w": round(statistics.mean(all_w), 2) if all_w else None,
                 "peak_w": round(max(all_w), 2) if all_w else None,
                 "min_w": round(min(all_w), 2) if all_w else None,
                 "idle_baseline_w": baseline,
                 "per_machine": per_machine_out,
                 "note": "aggregated from per-machine whole-machine streams"
                         if len(per_machine_out) > 1 else None}

    # ---- time-of-use billing from TIMESTAMPED energy (defect fix)
    price = config.get("price")
    cost = None
    if price and kwh is not None and (price.get("time_of_use") or []):
        kwh_by_hour = {}
        for key, r in structured.items():
            sub = [s for s in scoped
                   if (getattr(s, "machine", "default") or "default") == key[0]
                   and (getattr(s, "component", "") or "") == key[1]
                   and getattr(s, "scope", SCOPE_WHOLE) == key[2]
                   and getattr(s, "availability", "ok") == "ok" and s.watts is not None]
            sub.sort(key=lambda s: s.ts)
            for a, b in zip(sub, sub[1:]):
                dt = b.ts - a.ts
                if dt > MAX_INTEGRATION_GAP_S:
                    continue
                seg_kwh = (a.watts + b.watts) / 2.0 * (dt / 3600.0) / 1000.0
                hour = int(time.localtime(a.ts).tm_hour)
                kwh_by_hour[hour] = kwh_by_hour.get(hour, 0.0) + seg_kwh
        cost = cost_by_hours({k: round(v, 6) for k, v in kwh_by_hour.items()}, price) \
            if kwh_by_hour else None
        if cost is None:
            cost = electricity_cost(kwh, price)
            if cost:
                cost["mode"] = "flat_fallback_tou_incomplete"
    else:
        cost = electricity_cost(kwh, price)

    # ---- efficiency: undefined (None) whenever measurement or objectives missing
    eff = efficiency(wh, int(objectives.get("completed", 0)),
                     int(objectives.get("captures", 0)),
                     int(objectives.get("defenses", 0)),
                     float(objectives.get("points", 0.0)) if wh is not None else 0.0,
                     int(objectives.get("tokens", 0)))
    verified_points = objectives.get("verified_points")
    if wh is not None and wh > 0 and verified_points:
        eff["verified_points_per_wh"] = round(verified_points / wh, 4)
    else:
        eff["verified_points_per_wh"] = None

    # ---- honest label
    if not has_any_valid:
        label = "unavailable — no valid measurements were recorded"
    elif used_meter:
        label = "manual meter readings"
    elif SCOPE_SIMULATED in scope_mix:
        label = "simulated fixture — NOT a physical measurement"
    else:
        label = "measured"
    if boundary != "entire_match":
        label += f" · boundary={boundary}"
        if boundary in ("model_loading", "model_unloading"):
            label += " (endpoint load/unload telemetry not available in this " \
                     "build — window not enforced; recorded as unavailable)"

    return {
        "measurement": {
            "method": "cumulative_meter" if used_meter else
            ("power_integration" if has_any_valid else "unavailable"),
            "boundary": boundary,
            "boundary_enforced": boundary == "active_inference" and bool(spans),
            "scope_mix": scope_mix,
            "availability_mix": quality["availability_mix"],
            "completeness": completeness(scoped,
                                         float(config.get("poll_interval_s", 2)), span_s),
            "confidence": quality["confidence"],
            "source_attribution": quality["source_attribution"],
            "gaps": integ.get("gaps", []),
            "missing_intervals": len(integ.get("gaps", [])),
            "span_s": span_s,
            "label": label,
        },
        "wh_total": wh,
        "kwh_total": kwh,
        "wh_per_machine": machine_total_wh if used_meter is False else
        {m: round(v["wh"], 4) for m, v in per_machine.items()},
        "component_wh": component_wh,
        "component_scope_note":
        "component readings (cpu/gpu) are reported separately and are NOT "
        "machine electricity totals" if component_wh else None,
        "wh_incremental": inc["wh"] if inc else None,
        "kwh_incremental": inc["kwh"] if inc else None,
        "incremental_label": inc["label"] if inc else
        "unavailable — configure or measure an idle baseline",
        "power": agg_power,
        "cost": cost,
        "efficiency": eff,
        "attribution": attribute_agents(wh, objectives.get("active_seconds_by_agent") or {}),
        "resets": meter["resets"],
        "manual_readings_used": meter["readings_used"] if used_meter else 0,
    }
