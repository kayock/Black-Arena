"""Agent memory.

Two channels, clearly separated and always labeled:

1. Match-local notebook ("scratchsheet notes"): the agent may append one short
   note per turn via the parsed "note" field. Lives only for this match.

2. Persistent experience ("scars"): human-approved lesson lines with a
   falsifier, attached to an agent template. Import/export travels with the
   template. Capacity is an experimental variable (default 3 lines, fully
   configurable — never an arbitrary engine limit).

Memory changes are prompt edits only. Model weights are never modified, and
every score sheet states that distinction.
"""

from typing import Optional


class MemoryPolicy:
    def __init__(self, cfg: Optional[dict] = None):
        cfg = cfg or {}
        self.match_local = bool(cfg.get("match_local", True))
        self.persistent = bool(cfg.get("persistent", False))
        self.max_lessons = cfg.get("max_lessons", 3)     # None = unlimited
        self.notebook_max_entries = int(cfg.get("notebook_max_entries", 20))
        self.notebook_max_chars = int(cfg.get("notebook_max_chars", 120))

    @staticmethod
    def from_config(cfg: Optional[dict]) -> "MemoryPolicy":
        return MemoryPolicy(cfg)


def append_note(agent_state, policy: MemoryPolicy, turn: int, note: str) -> bool:
    """Apply a parsed note to the agent's match-local notebook (in engine state)."""
    if not policy.match_local or not note:
        return False
    text = note.strip()[:policy.notebook_max_chars]
    if not text:
        return False
    agent_state.notebook.append({"turn": turn, "text": text})
    while len(agent_state.notebook) > policy.notebook_max_entries:
        agent_state.notebook.pop(0)
    return True


def effective_lessons(all_lessons: list, policy: MemoryPolicy) -> list:
    """Select the lessons an agent sees this match, respecting capacity."""
    if not policy.persistent:
        return []
    approved = [l for l in all_lessons if l.get("approved")]
    if policy.max_lessons is None:
        return approved
    try:
        cap = max(0, int(policy.max_lessons))
    except (TypeError, ValueError):
        cap = 3
    return approved[:cap] if cap >= 0 else []
