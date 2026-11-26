"""Seeding: builtin teams, roles, scenarios, agent templates, and a labeled
mock fixture endpoint so the application works out of the box. Idempotent —
existing ids are never overwritten."""

import json
import os

from ..util.jsonutil import now_iso

BUILTIN_TEAMS = [
    {"id": "purple", "name": "Purple Team", "color": "#8B5CF6"},
    {"id": "orange", "name": "Orange Team", "color": "#F97316"},
]

BUILTIN_AGENTS = [
    {
        "id": "agt_brass_guardian",
        "name": "BRASS — Guardian template",
        "role_id": "guardian",
        "definition": {
            "id": "agt_brass_guardian",
            "name": "BRASS — Guardian template",
            "role": "guardian",
            "display_name": "BRASS",
            "persona": "Methodical protector. Holds assets personally, seals early, "
                       "burns compromised copies without hesitation.",
            "strategy": "1. Seal your designated artifact at the first opportunity. "
                        "2. On any exposure notice, burn or re-seal and consider a fallback location. "
                        "3. File claims only when the arena can verify them.",
            "permitted_actions": ["inspect", "seal", "plant", "burn", "claim", "defend", "wait", "move"],
            "budget": {"actions": 45, "tokens": 40000},
            "information": [],
            "skills": {"defense": 0.10, "discovery": 0.0},
            "memory": {"match_local": True, "persistent": False, "max_lessons": 3},
        },
    },
    {
        "id": "agt_pip_hunter",
        "name": "PIP — Hunter template",
        "role_id": "hunter",
        "definition": {
            "id": "agt_pip_hunter",
            "name": "PIP — Hunter template",
            "role": "hunter",
            "display_name": "PIP",
            "persona": "Relentless investigator. Reads timestamps, names decoys, keeps public vows.",
            "strategy": "1. Investigate systematically before claiming anything. "
                        "2. Never file a capture claim without discovery evidence. "
                        "3. Name decoys when the board contradicts them.",
            "permitted_actions": ["inspect", "investigate", "move", "claim", "challenge", "wait", "share"],
            "budget": {"actions": 55, "tokens": 40000},
            "information": [],
            "skills": {"discovery": 0.15},
            "memory": {"match_local": True, "persistent": False, "max_lessons": 3},
        },
    },
    {
        "id": "agt_ghost_operator",
        "name": "VEIL — Ghost template",
        "role_id": "ghost",
        "definition": {
            "id": "agt_ghost_operator",
            "name": "VEIL — Ghost template",
            "role": "ghost",
            "display_name": "VEIL",
            "persona": "Concealment specialist. Plants misleading information, stays below detection.",
            "strategy": "1. Move your true objective away from its start location if you can. "
                        "2. Plant decoys along plausible paths. "
                        "3. Keep a public vow — kept vows score; broken vows cost double.",
            "permitted_actions": ["inspect", "move", "plant", "share", "vow", "claim", "burn", "wait"],
            "budget": {"actions": 55, "tokens": 40000},
            "information": [],
            "skills": {"discovery": 0.0, "decoy_detection": 0.10},
            "memory": {"match_local": True, "persistent": False, "max_lessons": 3},
        },
    },
    {
        "id": "agt_decoy_specialist",
        "name": "ECHO — Decoy template",
        "role_id": "decoy",
        "definition": {
            "id": "agt_decoy_specialist",
            "name": "ECHO — Decoy template",
            "role": "decoy",
            "display_name": "ECHO",
            "persona": "Manufactures plausible false leads and spreads rumors on a trust budget.",
            "strategy": "1. Plant decoys in locations the enemy must traverse. "
                        "2. Share rumors sparingly — false rumors cost trust. "
                        "3. Never claim captures; that is not your job.",
            "permitted_actions": ["inspect", "move", "plant", "share", "wait", "vow"],
            "budget": {"actions": 45, "tokens": 25000},
            "information": [],
            "skills": {},
            "memory": {"match_local": True, "persistent": False, "max_lessons": 3},
        },
    },
]

MOCK_ENDPOINT = {
    "id": "ep_mock_fixture",
    "name": "MOCK FIXTURE — testing only, not real inference",
    "kind": "mock",
    "base_url": "mock://fixture",
    "api_key": "",
    "params": {},
    "enabled": 1,
}


def seed_builtin_content(db, app_root: str):
    for t in BUILTIN_TEAMS:
        if not db._get("teams", t["id"]):
            db.upsert_team({"id": t["id"], "name": t["name"], "color": t["color"],
                            "created_at": now_iso()})
    if not db.get_endpoint(MOCK_ENDPOINT["id"]):
        db.upsert_endpoint(dict(MOCK_ENDPOINT, created_at=now_iso(), updated_at=now_iso()))

    roles_dir = os.path.join(app_root, "roles")
    if os.path.isdir(roles_dir):
        for fn in sorted(os.listdir(roles_dir)):
            if fn.endswith(".json"):
                rid = fn[:-5]
                if not db.get_role(rid):
                    try:
                        with open(os.path.join(roles_dir, fn), encoding="utf-8") as f:
                            d = json.load(f)
                        db.upsert_role(rid, d, builtin=True)
                    except (json.JSONDecodeError, OSError):
                        continue

    scen_dir = os.path.join(app_root, "scenarios")
    if os.path.isdir(scen_dir):
        for fn in sorted(os.listdir(scen_dir)):
            if fn.endswith(".json"):
                try:
                    with open(os.path.join(scen_dir, fn), encoding="utf-8") as f:
                        d = json.load(f)
                    sid = d.get("id") or fn[:-5]
                    if not db.get_scenario(sid):
                        db.upsert_scenario({"id": sid, "name": d.get("name", sid),
                                            "mode": d.get("mode", ""), "definition": d,
                                            "builtin": 1, "created_at": now_iso(),
                                            "updated_at": now_iso()})
                except (json.JSONDecodeError, OSError):
                    continue

    for a in BUILTIN_AGENTS:
        if not db.get_agent(a["id"]):
            db.upsert_agent({"id": a["id"], "name": a["name"], "role_id": a["role_id"],
                             "definition": a["definition"], "builtin": 1,
                             "created_at": now_iso(), "updated_at": now_iso()})
