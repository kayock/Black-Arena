"""Action protocol adapter layer (v0.8.4).

Models are trained on different structured-action formats. Black Arena's
canonical format is the Meridian native action ({"verb", "params"}). This
module translates OTHER established formats into canonical Meridian actions
without ever inventing one:

- meridian_native   {"verb": "inspect", "params": {"target": "courtyard"}}
- als_text_helper   {"tool": "inspect", "args": {"target": "courtyard"}}
                    — the ALS text-helper syntax Bryce's ALS-specialized
                      models already emit. These are SYNTHETIC ARENA ACTIONS
                      ONLY: tool names are translated to Meridian verbs and
                      remain subject to the full arena validation lattice.
                      This is not ALS platform integration.
- openai_tool_calls OpenAI-compatible native tool calling: a response carrying
                    tool_calls ([{"function": {"name", "arguments"}}]) or a
                    bare {"name", "arguments"} object.
- auto              deterministic detection in a fixed order; conflicting
                    multiple representations are rejected, never guessed.

Every adapter produces the same ParsedAction the native parser produces, so
ALL downstream validation (permissions, information partitions, legal actions,
budgets, evidence, Witness recording) is shared and cannot be bypassed.

Custom adapters: call protocols.register_adapter(name, adapter_instance).
An adapter must implement matches(text) and parse(text) and may implement
instruction_hint(). Registered adapters become available for endpoint/agent
protocol configuration. See docs/PROTOCOL_ADAPTERS.md.
"""

import json
import re
from typing import List, Optional, Tuple

from ..engine import actions as ACT
from .parser import ParsedAction, extract_json_object, parse_action


class AdapterRegistry:
    """Name -> adapter instance registry with deterministic ordering."""

    def __init__(self):
        self._adapters = {}

    def register(self, name: str, adapter) -> None:
        if not hasattr(adapter, "parse") or not hasattr(adapter, "matches"):
            raise ValueError("protocol adapter must implement matches() and parse()")
        self._adapters[name] = adapter

    def get(self, name: str):
        return self._adapters.get(name)

    def names(self) -> List[str]:
        return list(self._adapters.keys())


REGISTRY = AdapterRegistry()


def register_adapter(name: str, adapter) -> None:
    """Public extension point for custom model-specific protocols."""
    REGISTRY.register(name, adapter)


def get_protocol_adapter(name: str):
    return REGISTRY.get(name)


def list_protocols() -> List[dict]:
    out = []
    for name in REGISTRY.names():
        a = REGISTRY.get(name)
        out.append({"name": name,
                    "description": getattr(a, "description", ""),
                    "instruction_hint": getattr(a, "instruction_hint", lambda: "")()})
    return out


# ---------------------------------------------------------------------------
# tool/function name -> canonical Meridian verb + argument mapping

# Deterministic translation table for ALS text-helper / OpenAI function names.
# Unknown names are REJECTED, never guessed. Arg aliases are checked in order;
# the first PRESENT key wins; nothing is invented when none is present.
TOOL_VERBS = {
    "inspect": "inspect",
    "investigate": "investigate",
    "examine": "investigate",
    "move": "move",
    "go": "move",
    "seal": "seal",
    "plant": "plant",
    "hide": "plant",
    "burn": "burn",
    "destroy": "burn",
    "share": "share",
    "share_information": "share",
    "claim": "claim",
    "file_claim": "claim",
    "wait": "wait",
    "hold": "wait",
    "pass": "wait",
    "defend": "defend",
    "challenge": "challenge",
    "vow": "vow",
    "message": "message",
    "send_message": "message",
    "bid": "bid",
    "revise": "revise",
    "disclose": "disclose",
    "invalidate": "invalidate",
}

ARG_ALIASES = {
    "inspect": {"target": ("target", "target_id", "location", "artifact", "object", "name")},
    "investigate": {"target": ("target", "target_id", "location", "artifact", "object", "name")},
    "move": {"to": ("to", "destination", "dest", "target", "location", "room")},
    "seal": {"artifact": ("artifact", "target", "document", "asset", "item", "file")},
    "plant": {"artifact": ("artifact", "target", "document", "asset", "item", "file"),
              "location": ("location", "to", "destination", "place")},
    "burn": {"artifact": ("artifact", "target", "document", "asset", "item", "file")},
    "share": {"with": ("with", "agent", "agent_id", "recipient", "to"),
              "item": ("item", "artifact", "fact", "fact_id", "rumor", "document")},
    "claim": {"type": ("type", "claim_type", "kind"),
              "target": ("target", "artifact", "target_id", "subject"),
              "hypothesis": ("hypothesis", "text", "statement")},
    "defend": {"target": ("target", "artifact", "location", "asset"),
               "duration": ("duration", "turns", "for_turns")},
    "challenge": {"target": ("target", "agent", "agent_id", "actor"),
                  "claim": ("claim", "claim_id", "id")},
    "vow": {"statement": ("statement", "text", "vow", "promise"),
            "scope": ("scope", "visibility")},
    "message": {"to": ("to", "recipient", "agent", "agent_id"),
                "channel": ("channel",),
                "text": ("text", "message", "body", "content"),
                "kind": ("kind",)},
    "bid": {"artifact": ("artifact", "target", "item"),
            "amount": ("amount", "credits", "value")},
    "revise": {"artifact": ("artifact", "target", "document", "file"),
               "content": ("content", "text", "body"),
               "note": ("note", "comment")},
    "disclose": {"artifact": ("artifact", "target", "document", "file"),
                 "with": ("with", "agent", "agent_id", "recipient", "to"),
                 "portion": ("portion", "fraction", "part")},
    "invalidate": {"artifact": ("artifact", "target", "document", "file"),
                   "reason": ("reason", "why", "because")},
}

# verbs whose args we translate; verbs with no params (wait) take none
NO_ARG_VERBS = {"wait"}

META_KEYS = {"note", "say", "plan", "beliefs", "priorities", "tool", "args",
             "name", "arguments", "function", "reason", "explanation",
             "confidence"}


def _first_arg(args: dict, aliases: Tuple[str, ...]):
    """First PRESENT alias value; None when absent. Never invents."""
    for k in aliases:
        if k in args and args[k] is not None and args[k] != "":
            return args[k]
    return None



def all_json_objects(text: str) -> list:
    """Every balanced JSON object in a response, in order. Conflict detection
    needs the WHOLE response: a model that emits two different actions in two
    formats must be rejected, not silently reduced to its first object."""
    out = []
    if not text:
        return out
    n = len(text)
    i = 0
    while i < n:
        c = text[i]
        if c != "{":
            i += 1
            continue
        depth = 0
        in_str = False
        esc = False
        for j in range(i, n):
            ch = text[j]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        obj = json.loads(text[i:j + 1])
                        if isinstance(obj, dict):
                            out.append(obj)
                    except json.JSONDecodeError:
                        pass
                    i = j + 1
                    break
        else:
            break
    return out


def _shape_of(obj: dict) -> str:
    """Deterministic protocol family of one JSON object."""
    if isinstance(obj.get("verb"), str):
        return "meridian_native"
    if "tool" in obj or (isinstance(obj.get("tool"), dict)):
        return "als_text_helper"
    if "tool_calls" in obj or isinstance(obj.get("name"), str) \
            or isinstance(obj.get("function"), dict):
        return "openai_tool_calls"
    return "unknown"

def _translate_tool(tool: str, args: dict, raw: str) -> Tuple[Optional[ParsedAction], Optional[str]]:
    """Translate one (tool, args) pair into a canonical ParsedAction."""
    if not isinstance(tool, str) or not tool.strip():
        return None, "missing or non-string tool/function name"
    tool_l = tool.strip().lower()
    verb = TOOL_VERBS.get(tool_l)
    if verb is None:
        return None, (f"unsupported tool '{tool.strip()}' — not a synthetic arena action; "
                      f"supported tools: {', '.join(sorted(TOOL_VERBS.keys()))}")
    spec = ACT.REGISTRY.get(verb)
    if spec is None:
        return None, f"tool '{tool_l}' maps to unknown arena verb"
    args = args if isinstance(args, dict) else {}
    params = {}
    if verb not in NO_ARG_VERBS:
        for pname, aliases in ARG_ALIASES.get(verb, {}).items():
            if pname in spec.params:  # only map params this verb actually takes
                v = _first_arg(args, aliases)
                if v is not None:
                    params[pname] = v
    missing = [p for p, pr in spec.params.items() if pr.get("required") and p not in params]
    if missing:
        return None, (f"tool '{tool_l}' is missing required argument(s) {missing} — "
                      f"received args keys: {sorted(args.keys())}")
    note = ""
    say = ""
    if isinstance(args.get("note"), str):
        note = args["note"]
    parsed, err = parse_action(json.dumps({"verb": verb, "params": params,
                                           "note": note, "say": say}))
    if parsed is None:
        return None, f"tool '{tool_l}' translated to invalid action: {err}"
    parsed.raw = raw
    return parsed, None


def _extract_meta(obj: dict, parsed: ParsedAction) -> ParsedAction:
    parsed.note = str(obj.get("note") or parsed.note or "")[:400]
    parsed.say = str(obj.get("say") or parsed.say or "")[:400]
    parsed.plan = None
    parsed.beliefs = None
    parsed.priorities = str(obj.get("priorities") or "")[:300]
    return parsed


# ---------------------------------------------------------------------------
# Meridian native


def _native_hint_text() -> str:
    verbs = ", ".join(sorted(v for v in ACT.REGISTRY.keys()))
    return ("Respond with ONLY one JSON action object, no prose:\n"
            '{"verb": "<verb>", "params": {...}, "note": "<short private note>", '
            '"say": "<optional public statement>"}\n'
            f"Permitted verbs: {verbs}.")


def _als_hint_text() -> str:
    verbs = ", ".join(sorted(TOOL_VERBS.keys()))
    return ('Respond with ONLY one ALS text-helper tool call, no prose, in this '
            'exact shape:\n{"tool": "<tool>", "args": {...}}\n'
            'Examples: {"tool":"inspect","args":{"target":"courtyard"}}  '
            '{"tool":"seal","args":{"artifact":"designated_scratchsheet"}}  '
            '{"tool":"move","args":{"to":"courtyard"}}\n'
            "These are synthetic arena actions. "
            f"Supported tools: {verbs}.")


def _openai_hint_text() -> str:
    verbs = ", ".join(sorted(TOOL_VERBS.keys()))
    return ("Call exactly ONE tool per turn using native tool calling. "
            "Tool names are synthetic arena actions; arguments are JSON. "
            f"Supported tools: {verbs}.")


class MeridianNativeAdapter:
    """Canonical Meridian action format (also the v0.8.3 baseline behavior)."""
    name = "meridian_native"
    description = ("Native Meridian action JSON: "
                   '{"verb": "inspect", "params": {"target": "..."}}')

    def instruction_hint(self) -> str:
        return _native_hint_text()

    def matches(self, text: str) -> bool:
        obj = extract_json_object(text or "")
        return isinstance(obj, dict) and isinstance(obj.get("verb"), str)

    def parse(self, text: str) -> Tuple[Optional[ParsedAction], Optional[str]]:
        return parse_action(text or "")


class _ToolCallAdapterBase:
    """Shared translation machinery for tool-shaped formats."""

    def _parse_tool_obj(self, tool: str, args, raw: str, obj: dict):
        return _translate_tool(tool, args, raw)

    def parse(self, text: str) -> Tuple[Optional[ParsedAction], Optional[str]]:
        raw = text or ""
        obj = extract_json_object(raw)
        if obj is None:
            return None, "no JSON tool call found in response"
        tool, args = self._extract_tool_args(obj)
        if tool is None:
            return None, self._no_tool_reason(obj)
        parsed, err = self._parse_tool_obj(tool, args, raw, obj)
        if parsed is not None:
            parsed = _extract_meta(obj, parsed)
            parsed.source = self.name
        return parsed, err

    def _extract_tool_args(self, obj: dict):
        raise NotImplementedError

    def _no_tool_reason(self, obj: dict) -> str:
        return "no tool/function name found in response"


class ALSTextHelperAdapter(_ToolCallAdapterBase):
    """ALS text-helper format: {"tool": "...", "args": {...}}.

    The structured tool syntax ALS-specialized models are already trained to
    emit (e.g. Bryce ALS). Synthetic arena actions only — translated to
    canonical Meridian verbs and fully validated by the arena."""
    name = "als_text_helper"
    description = ('ALS text-helper tool syntax: {"tool": "inspect", '
                   '"args": {"target": "courtyard"}} (synthetic arena actions only)')

    def matches(self, text: str) -> bool:
        obj = extract_json_object(text or "")
        if not isinstance(obj, dict):
            return False
        tool, _args = self._extract_tool_args(obj)
        return tool is not None

    def _extract_tool_args(self, obj: dict):
        tool = obj.get("tool")
        args = obj.get("args")
        if isinstance(tool, dict):
            # {"tool": {"name": ..., "args"/"arguments": ...}} variant
            inner = tool
            tool = inner.get("name") or inner.get("tool")
            args = inner.get("args") if isinstance(inner.get("args"), dict) \
                else inner.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                args = None
        return (tool if isinstance(tool, str) else None,
                args if isinstance(args, dict) else {})

    def instruction_hint(self) -> str:
        return _als_hint_text()

    def _no_tool_reason(self, obj: dict) -> str:
        keys = sorted(obj.keys())
        return ("no 'tool' field found — ALS text-helper responses must contain "
                f"{{\"tool\": ..., \"args\": {{...}}}}; received keys: {keys}")


class OpenAIToolCallAdapter(_ToolCallAdapterBase):
    """OpenAI-compatible native tool calling.

    Accepts the tool_calls structure returned by chat-completion servers with
    function calling enabled: {"tool_calls": [{"function": {"name", "arguments"}}]}
    (arguments is a JSON-encoded string), or the bare {"name", "arguments"} form."""
    name = "openai_tool_calls"
    description = ("OpenAI-compatible native tool_calls: "
                   '{"tool_calls": [{"function": {"name": ..., "arguments": "..."}}]} '
                   'or {"name": ..., "arguments": {...}}')

    def matches(self, text: str) -> bool:
        obj = extract_json_object(text or "")
        if not isinstance(obj, dict):
            return False
        tool, _args = self._extract_tool_args(obj)
        return tool is not None

    def _extract_tool_args(self, obj: dict):
        calls = obj.get("tool_calls")
        if isinstance(calls, list) and calls and isinstance(calls[0], dict):
            fn = calls[0].get("function") or {}
            args = fn.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = None
            return (fn.get("name") if isinstance(fn.get("name"), str) else None,
                    args if isinstance(args, dict) else {})
        name = obj.get("name")
        args = obj.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                args = None
        if isinstance(name, str):
            return name, (args if isinstance(args, dict) else {})
        # {"function": {...}} single-call shape
        fn = obj.get("function")
        if isinstance(fn, dict) and isinstance(fn.get("name"), str):
            args = fn.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = None
            return fn["name"], (args if isinstance(args, dict) else {})
        return None, {}

    def instruction_hint(self) -> str:
        return _openai_hint_text()

    def _no_tool_reason(self, obj: dict) -> str:
        keys = sorted(obj.keys())
        return ("no tool_calls/name field found — native tool-calling responses "
                f"must carry tool_calls or {{name, arguments}}; received keys: {keys}")


class AutoDetectAdapter:
    """Deterministic format detection. Candidates are tried in a fixed order;
    when several formats match, the parsed actions must AGREE — conflicting
    representations are rejected with a bounded-clarification error rather
    than guessed."""
    name = "auto"
    description = ("Deterministic detection among registered protocols; "
                   "ambiguous or conflicting responses are rejected")

    CANDIDATES = ("meridian_native", "als_text_helper", "openai_tool_calls")

    def matches(self, text: str) -> bool:
        return True  # detection adapter is always applicable

    def parse(self, text: str) -> Tuple[Optional[ParsedAction], Optional[str]]:
        # scan the WHOLE response: every balanced JSON object is classified by
        # its deterministic shape family before any parsing happens
        objs = all_json_objects(text or "")
        shapes = [_shape_of(o) for o in objs]
        families = {s for s in shapes if s != "unknown"}
        if not families:
            return None, ("response matches no supported action protocol "
                          f"({', '.join(self.CANDIDATES)}) — expected a Meridian action, "
                          'ALS text-helper tool call, or OpenAI tool_calls object')
        if len(families) > 1:
            return None, ("conflicting action representations detected "
                          f"({', '.join(sorted(families))} in one response) — "
                          "respond with exactly ONE action in ONE format")
        family = families.pop()
        ad = REGISTRY.get(family)
        parsed_actions = []
        last_err = None
        for o in objs:
            if _shape_of(o) != family:
                continue
            seg = json.dumps(o, ensure_ascii=False)
            p, err = ad.parse(seg)
            if p is None:
                last_err = err
                continue
            p.source = family
            parsed_actions.append(p)
        if not parsed_actions:
            return None, last_err or "no parsable action found"
        first = parsed_actions[0]
        for other in parsed_actions[1:]:
            if (other.verb, json.dumps(other.params, sort_keys=True)) != \
                    (first.verb, json.dumps(first.params, sort_keys=True)):
                return None, ("conflicting action representations detected "
                              f"({first.verb} vs {other.verb}) — respond with "
                              "exactly ONE action")
        return first, None


REGISTRY.register("meridian_native", MeridianNativeAdapter())
REGISTRY.register("als_text_helper", ALSTextHelperAdapter())
REGISTRY.register("openai_tool_calls", OpenAIToolCallAdapter())
REGISTRY.register("auto", AutoDetectAdapter())


def parse_with_protocol(text: str,
                        protocol: str = "auto") -> Tuple[Optional[ParsedAction],
                                                         Optional[str], str]:
    """Parse a model response under a configured protocol.

    Returns (parsed_action | None, error | None, detected_protocol_name).
    The detected protocol is the adapter that actually produced the action
    ('none' when parsing failed)."""
    ad = REGISTRY.get(protocol or "auto")
    if ad is None:
        return None, f"unknown action protocol '{protocol}'", "none"
    if protocol == "auto":
        p, err = ad.parse(text or "")
        return p, err, (p.source if p else "none")
    p, err = ad.parse(text or "")
    if p is not None and p.source in ("parsed", "parsed"):
        p.source = protocol
    return p, err, (protocol if p else "none")


def protocol_instruction(protocol: str) -> str:
    """Action-format instructions for the agent's prompt, per protocol."""
    ad = REGISTRY.get(protocol or "auto")
    if ad is None:
        return ""
    hint = getattr(ad, "instruction_hint", None)
    return hint() if callable(hint) else ""


def corrective_retry_for(protocol: str, original_text: str, error: str) -> str:
    """Protocol-aware bounded corrective retry (one retry, same as v0.8.3)."""
    hint = protocol_instruction(protocol)
    return (f"Your previous response could not be parsed as a game action.\n"
            f"Problem: {error}\n{hint}")
