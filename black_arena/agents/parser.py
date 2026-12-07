"""Structured response parsing.

No native tool-calling is assumed: any model that can return validated
structured text can compete. The parser extracts a strict JSON action object
from a model response, tolerating fences and prose, then validates against the
verb lattice. On failure it produces a corrective retry prompt once; after that
the action is recorded as invalid and the world does not move.
"""

import json
import re
from typing import Optional, Tuple

from ..engine import actions as ACT


class ParsedAction:
    def __init__(self, verb: str, params: dict, note: str = "", say: str = "",
                 raw: str = "", source: str = "parsed",
                 plan=None, beliefs=None, priorities: str = ""):
        self.verb = verb
        self.params = params
        self.note = note
        self.say = say
        self.raw = raw
        self.source = source
        self.plan = plan            # str | {"text": str, "steps": [..]} | None
        self.beliefs = beliefs      # [{"text": str, "confidence": float, "based_on": [...]}] | None
        self.priorities = priorities


def _repair_json_candidates(text: str) -> list:
    """Best-effort REPAIRS for small-model output quirks. These transforms never
    invent content — they only normalize punctuation of text the model produced:
    smart quotes, single-quoted JSON, trailing commas. The result still passes
    the full verb-lattice validation or it is rejected."""
    out = []
    t = (text or "").replace("\u201c", '"').replace("\u201d", '"') \
        .replace("\u2018", "'").replace("\u2019", "'")
    out.append(t)
    if "'" in t:
        # convert single-quoted JSON keys/strings to double quotes conservatively
        pat = re.compile(r"'([^'\n]{1,200}?)'")
        cand = pat.sub(lambda m: '"' + m.group(1).replace('"', '\\"') + '"', t)
        out.append(cand)
    # strip trailing commas before } or ]
    out.append(re.sub(r",\s*([}\]])", r"\1", t))
    return out


def answer_text(text: str) -> str:
    """Discard leading reasoning blocks and reject ambiguous delimiters."""
    marker = re.compile(r"</?(?:think|analysis|reasoning)\b[^>]*>", re.I)
    while marker.search(text):
        opening = re.match(r"\s*<(think|analysis|reasoning)>", text, re.I)
        if not opening:
            return ""
        closing = marker.search(text, opening.end())
        if not closing or closing.group().lower() != f"</{opening.group(1).lower()}>":
            return ""
        text = text[closing.end():]
    return text


def extract_json_object(text: str) -> Optional[dict]:
    """Pull the first balanced JSON object out of a possibly messy response."""
    if not text:
        return None
    text = answer_text(text)
    # strip code fences if present
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    candidates = []
    if fence:
        candidates.append(fence.group(1))
    # first { to its balanced close
    start = text.find("{")
    if start >= 0:
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(text)):
            c = text[i]
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = False
                continue
            if c == '"':
                in_str = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    candidates.append(text[start:i + 1])
                    break
    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    # repair pass for smaller models (still fully validated downstream)
    for cand in list(candidates):
        for fixed in _repair_json_candidates(cand):
            try:
                obj = json.loads(fixed)
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                continue
    return None


def _clean_plan(plan) -> Optional[dict]:
    """Normalize a model-provided plan into a storable game artifact."""
    if plan is None:
        return None
    if isinstance(plan, str):
        return {"text": plan[:600], "steps": []}
    if isinstance(plan, dict):
        text = str(plan.get("text") or plan.get("goal") or "")[:600]
        steps = []
        for s in (plan.get("steps") or [])[:8]:
            if isinstance(s, str):
                steps.append({"text": s[:200], "status": "pending"})
            elif isinstance(s, dict) and s.get("text"):
                steps.append({"text": str(s["text"])[:200],
                              "status": str(s.get("status", "pending"))[:20]})
        if not text and not steps:
            return None
        return {"text": text, "steps": steps}
    return None


def _clean_beliefs(beliefs) -> Optional[list]:
    """Normalize agent-generated beliefs. These are beliefs ABOUT the game,
    stored as explicit game artifacts — never provider reasoning."""
    if not beliefs or not isinstance(beliefs, list):
        return None
    out = []
    for b in beliefs[:5]:
        if isinstance(b, str) and b.strip():
            out.append({"text": b.strip()[:300], "confidence": None, "based_on": []})
        elif isinstance(b, dict) and b.get("text"):
            conf = b.get("confidence")
            try:
                conf = max(0.0, min(1.0, float(conf))) if conf is not None else None
            except (TypeError, ValueError):
                conf = None
            based = [str(x)[:64] for x in (b.get("based_on") or [])][:4]
            out.append({"text": str(b["text"])[:300], "confidence": conf,
                        "based_on": based,
                        "target": str(b.get("target") or "")[:64],
                        "assertion": str(b.get("assertion") or "")[:20]})
    return out or None


def parse_action(text: str) -> Tuple[Optional[ParsedAction], Optional[str]]:
    """Returns (ParsedAction, None) or (None, error_message)."""
    obj = extract_json_object(text or "")
    if obj is None:
        return None, "no JSON object found in response"
    verb = obj.get("verb")
    if not isinstance(verb, str) or not verb.strip():
        return None, "missing 'verb' field"
    verb = verb.strip().lower()
    params = obj.get("params") or {}
    if not isinstance(params, dict):
        return None, "'params' must be an object"
    note = obj.get("note") or ""
    say = obj.get("say") or ""
    if not isinstance(note, str):
        note = str(note)
    if not isinstance(say, str):
        say = str(say)
    spec = ACT.REGISTRY.get(verb)
    if spec is None:
        return None, f"illegal verb '{verb}' — not part of this arena"
    coerced, err = ACT.coerce_params(spec, params)
    if err:
        return None, err
    parsed = ParsedAction(verb=verb, params=coerced, note=note.strip()[:400],
                          say=say.strip()[:400], raw=text or "",
                          plan=_clean_plan(obj.get("plan")),
                          beliefs=_clean_beliefs(obj.get("beliefs")),
                          priorities=str(obj.get("priorities") or "")[:300])
    # v0.8 coordination fields (explicit structured output only)
    parsed.delegate = obj.get("delegate")
    parsed.accept_task = obj.get("accept_task")
    parsed.complete_task = obj.get("complete_task")
    parsed.request_help = obj.get("request_help")
    parsed.council_vote = obj.get("council_vote")
    parsed.strategy_revision = obj.get("strategy_revision")
    return parsed, None


def corrective_retry(original_text: str, error: str) -> str:
    """A follow-up instruction appended after a failed parse (one retry only)."""
    verbs = ", ".join(sorted(ACT.REGISTRY.keys()))
    return (
        "Your previous response could not be parsed as a game action.\n"
        f"Problem: {error}\n"
        "Respond with ONLY a JSON object, no prose, in this exact shape:\n"
        '{"verb": "<verb>", "params": {...}, "note": "<short private note>", "say": "<optional public statement>"}\n'
        f"Permitted verbs in this arena: {verbs}."
    )
