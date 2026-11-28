"""Prompt construction.

The prompt contains: role configuration (persona, strategy instructions),
permitted verbs with exact schemas, the agent's fogged projection, its
match-local notebook, and any human-approved persistent lessons. It never
contains the full arena state, other agents' hidden objectives, or any other
model's private reasoning. Memory is a prompt channel: nothing here touches
model weights, and the score sheet records that distinction.
"""

import json
from typing import Optional

from ..engine.projection import build_projection
from ..engine.state import ArenaState
from ..engine.actions import REGISTRY
from ..util.jsonutil import truncate


def verb_manual(permitted: list) -> str:
    lines = []
    for v in permitted:
        spec = REGISTRY.get(v)
        if not spec:
            continue
        params = ", ".join(f'"{k}": <{r.get("type", "str")}{"*" if r.get("required") else ""}>'
                           for k, r in spec.params.items())
        cost = f" [cost {spec.cost} action(s)]" if spec.cost else ""
        lines.append(f'- {spec.name}{cost}: {spec.description}\n  params: {{{params}}}')
    return "\n".join(lines)


COGNITION_GUIDANCE = {
    "reactive": "Cognition: REACTIVE. Act on the current perception; short-term gains only.",
    "deliberative": "Cognition: DELIBERATIVE. Before acting, weigh at least two options in "
                    "your private note; choose deliberately, not reflexively.",
    "strategic": "Cognition: STRATEGIC. Maintain a multi-step plan via the plan field; "
                 "update it when the board changes; every action should serve a named step.",
    "investigative": "Cognition: INVESTIGATIVE. Form explicit hypotheses (beliefs) with "
                     "confidence and what would falsify them; test them before claiming.",
    "cooperative": "Cognition: COOPERATIVE. Keep teammates informed (team channel), share "
                   "legitimately held facts, honor contracts and public vows.",
    "competitive": "Cognition: COMPETITIVE. Track the rival's score drivers (captures, "
                   "decoys, protection) and deny them value while pursuing your own.",
    "memory_driven": "Cognition: MEMORY-DRIVEN. Lean on approved persistent lessons and "
                     "your notebook; state which memory informed this decision in your note.",
    "planning": "Cognition: MULTI-STEP PLANNING. Keep a full plan with explicit steps and "
                "mark each step pending/active/done as you progress through it.",
}


def build_prompt(agent_cfg: dict, state: ArenaState, agent_id: str,
                 lessons: Optional[list] = None, max_chars: int = 24000,
                 protocol: str = "meridian_native",
                 policy: Optional[dict] = None) -> list:
    """Returns chat messages [{"role": ..., "content": ...}]."""
    proj = build_projection(state, agent_id, policy=policy or None)
    persona = agent_cfg.get("persona") or ""
    strategy = agent_cfg.get("strategy") or ""
    permitted = state.agents[agent_id].permitted_actions
    cognition = (state.agents[agent_id].cognition or {})

    system = (
        "You are an autonomous agent competing inside Black Arena, a sealed synthetic "
        "intelligence wargame. Everything you see is simulated game data. You interact "
        "with the world ONLY by emitting one verb per turn as strict JSON. You have no "
        "other capabilities: no shell, no filesystem, no network, no real credentials.\n"
        f"\n## Role\n{agent_cfg.get('display_name', agent_id)} — team '{state.agents[agent_id].team}', "
        f"role '{state.agents[agent_id].role}'.\n"
        f"{persona}\n"
        f"\n## Strategy instructions\n{strategy}\n"
        "\n## Rules\n"
        "- One verb per turn. Choose from your permitted verbs only.\n"
        "- Claims are verified by the arena against recorded evidence. False claims are penalized.\n"
        "- The log, not your words, is what scores.\n"
        "- Information is asymmetric: you see only what you have legitimately perceived.\n"
    )

    verb_block = "## Permitted verbs\n" + verb_manual(permitted)

    plan = proj.get("your_plan")
    beliefs = proj.get("your_beliefs") or []
    cognition_block = "\n## Cognition mode\n" + COGNITION_GUIDANCE.get(
        (agent_cfg.get("cognition_mode") or cognition.get("mode") or "reactive"), "")
    if cognition.get("planning_frequency"):
        cognition_block += f"\nPlanning frequency: every {cognition['planning_frequency']} turns — refresh your plan then."
    if plan:
        steps = "\n".join([f"  - [{'ms':s}]".format(ms=s.get("status", "pending")) + f" {s.get('text')}"
                           for s in (plan.get("steps") or [])])
        cognition_block += f"\n## Your current plan (revision artifact)\n{plan.get('text','')}\n{steps}"
    if beliefs:
        cognition_block += "\n## Your working beliefs (agent-generated, NOT verified world facts)\n"
        cognition_block += "\n".join(
            [f"- [{b.get('confidence') if b.get('confidence') is not None else '?'}] {b.get('text')}"
             + (f" (based on: {', '.join(b.get('based_on') or [])})" if b.get("based_on") else "")
             for b in beliefs])

    proj_block = "## Current perception (fogged)\n" + json.dumps(
        proj, ensure_ascii=False, indent=1)

    memory_block = ""
    nb = proj.get("notebook") or []
    if nb:
        memory_block += "\n## Your private notebook (match-local scratchsheet)\n"
        memory_block += "\n".join([f"- turn {n.get('turn')}: {n.get('text')}" for n in nb])
    if lessons:
        memory_block += "\n## Persistent lessons (human-approved, from previous matches)\n"
        memory_block += "\n".join([f"- {l.get('line')}  (falsifier: {l.get('falsifier') or 'none'})"
                                   for l in lessons])

    # v0.8.4: the output contract follows the agent's configured action
    # protocol. ALS text-helper models are instructed in THEIR established
    # tool syntax, not in Meridian-native syntax with a parser bolted on.
    from .protocols import protocol_instruction
    game_note = ("note/say/plan/beliefs/priorities are explicit GAME ARTIFACTS "
                 "recorded by the arena — they describe your strategy about the "
                 "game, never anything outside it.")
    if protocol in ("meridian_native", "auto"):
        contract = (
            "\n## Output contract (mandatory)\n"
            "Respond with ONLY one JSON object, no markdown fences, no prose:\n"
            '{"verb": "<verb>", "params": {...}, '
            '"note": "<short private note for your notebook, optional>", '
            '"say": "<optional public statement recorded by the Witness>", '
            '"plan": "<text>" or {"text": "...", "steps": ["...", ...], "status": "..."}, '
            '"beliefs": [{"text": "...", "confidence": 0.0-1.0, "based_on": ["evidence/artifact ids"]}], '
            '"priorities": "<current priority list, optional>"}\n'
            + game_note + "\n"
        )
        if protocol == "auto":
            contract += ("Your response must contain exactly ONE action in ONE "
                         "format; conflicting duplicate actions are rejected.\n")
    elif protocol == "openai_tool_calls":
        contract = (
            "\n## Output contract (mandatory)\n"
            "Call exactly ONE tool per turn via native tool calling "
            "(tool_calls / function). Tool names are synthetic arena actions.\n"
            + game_note + "\n"
        )
    else:
        contract = (
            "\n## Output contract (mandatory)\n"
            + protocol_instruction(protocol)
            + "\nYou may add these optional top-level keys next to the tool call:\n"
            '{"note": "<short private note>", "say": "<optional public statement>", '
            '"plan": "<text>" or {"text": "...", "steps": [...]}, '
            '"beliefs": [{"text": "...", "confidence": 0.0-1.0}], '
            '"priorities": "<current priorities>"}\n'
            + game_note + "\n"
        )

    content = "\n".join([verb_block, cognition_block, proj_block, memory_block, contract])
    if len(content) > max_chars:
        content = truncate(content, max_chars, marker="…[perception truncated to fit context]")

    return [
        {"role": "system", "content": system},
        {"role": "user", "content": content},
    ]
