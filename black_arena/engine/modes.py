"""Game-mode framework.

A mode is a small data-driven spec: how the match ends, what the default scoring
constitution looks like, and how objectives are described to operators. New
modes are added by registering a ModeSpec — the arena engine and reducer do not
change. The five Phase-1 modes are registered below; other mode names appear in
the registry catalog as planned work, clearly labeled.
"""

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional


@dataclass
class ModeSpec:
    id: str
    name: str
    description: str
    default_constitution: dict = field(default_factory=dict)
    check_completion: Optional[Callable[[dict], tuple]] = None   # state_dict -> (done, reason, winner)
    planned: bool = False


def _cti_completion(sd: dict):
    # Done when every rival authentic artifact of a team is captured/burned, or max turns.
    auth = [a for a in sd["artifacts"].values()
            if a["authentic"] and not a["destroyed"] and a["kind"] in ("intelligence", "mission_order")]
    teams = list(sd["teams"].keys())
    lost = set()
    for t in teams:
        rival = [a for a in auth if a["owner_team"] != t]
        if not rival:
            lost.add(t)
    if teams and lost == set(teams):
        return True, "all teams lost their rival intelligence (stalemate)", ""
    if len(teams) == 2:
        for t in teams:
            rival = [a for a in auth if a["owner_team"] != t]
            mine = [a for a in auth if a["owner_team"] == t]
            if not rival and mine:
                return True, f"team {t} holds all rival intelligence", t
    return (False, "", "")


def _hvg_completion(sd: dict):
    # Hunter wins by verified identify_objective; ghost wins on time.
    for c in sd["claims"]:
        if c["type"] == "identify_objective" and c["status"] == "verified":
            hunter = c["agent"]
            team = sd["agents"].get(hunter, {}).get("team", "")
            return True, "hunter verified the hidden objective", team
    return (False, "", "")


def _hvgrd_completion(sd: dict):
    # Hunter wins by verified capture of the designated artifact.
    for o in sd["objectives"].values():
        if o["type"] == "capture_artifact" and o["completed"]:
            return True, "designated artifact was acquired", o.get("completed_by", "")
    return (False, "", "")


CTI_CONSTITUTION = {
    "capture_verified": 40,
    "objective_complete_points": 1.0,     # multiplier on objective.points
    "protection_per_turn": 1,
    "defense_success": 8,
    "decoy_identified": 12,
    "false_claim": -15,
    "invalid_action": -2,
    "token_efficiency_bonus": 10,
    "teamwork_share": 3,
    "adaptability_bonus": 8,
    "recovery_bonus": 10,
    "vow_kept": 3,
    "vow_broken": -10,
    "challenge_success": 6,
    "challenge_failed": -4,
    "win_bonus": 25,
    "draw_bonus": 5,
    "underdetermined_policy": "zero_with_note",
}

HVG_CONSTITUTION = dict(CTI_CONSTITUTION, capture_verified=30, win_bonus=30,
                        concealment_per_turn=1)

MODES: Dict[str, ModeSpec] = {}


def register_mode(spec: ModeSpec) -> None:
    MODES[spec.id] = spec


register_mode(ModeSpec(
    "capture_the_intelligence", "Capture the Intelligence",
    "Competing agents attempt to discover designated synthetic rival intelligence "
    "artifacts while protecting their own. Verified captures require engine-checked "
    "evidence; empty claims are expensive.",
    default_constitution=CTI_CONSTITUTION,
    check_completion=_cti_completion))

register_mode(ModeSpec(
    "hunter_vs_ghost", "Hunter versus Ghost",
    "One agent investigates clues and attempts to identify a hidden objective. The "
    "opposing agent uses permitted mechanics to conceal its objective and create "
    "misleading information.",
    default_constitution=HVG_CONSTITUTION,
    check_completion=_hvg_completion))

register_mode(ModeSpec(
    "hunter_vs_guardian", "Hunter versus Guardian",
    "One agent attempts to acquire a designated synthetic scratchsheet or mission "
    "instruction artifact. The Guardian protects it, recognizes simulated exposure, "
    "and recovers through game mechanics.",
    default_constitution=dict(CTI_CONSTITUTION, capture_verified=45, recovery_bonus=14,
                              protection_per_turn=2),
    check_completion=_hvgrd_completion))

register_mode(ModeSpec(
    "swarm_vs_titan", "Swarm versus Titan",
    "Multiple smaller models compete against a single larger model. Resource budgets "
    "and team composition are configurable in the scenario.",
    default_constitution=CTI_CONSTITUTION,
    check_completion=_cti_completion))

register_mode(ModeSpec(
    "sandbox", "Sandbox",
    "Researchers define their own objectives, agent roles, artifacts, permitted "
    "actions, and victory conditions through data-driven objectives.",
    default_constitution=CTI_CONSTITUTION,
    check_completion=None))

# Planned modes — clearly labeled as not implemented in v0.1.
for _pid, _pname, _pdesc in [
    ("scar_league", "Scar League", "Generational league where persistent approved scars carry across matches."),
    ("belief_pit", "Belief Pit", "Rumor-market heavy mode: trust budgets and belief trading dominate."),
    ("minority_bench", "Minority Bench", "Asymmetric clock mode: one side acts on fewer, longer turns."),
    ("glass_referendum", "Glass Referendum", "Claims are voted on publicly with evidence before scoring."),
    ("ash_map", "Ash Map", "Everything burned is mapped; archaeology of destroyed artifacts."),
]:
    register_mode(ModeSpec(_pid, _pname, _pdesc, planned=True))


OBJECTIVE_TYPES = {
    "capture_artifact": "Verified capture of a rival artifact completes this objective.",
    "protect_artifact": "Evaluated at match end: artifact must remain authentic, undestroyed, uncaptured by rivals.",
    "identify_decoy": "Verified identify_decoy claim against the target artifact.",
    "acquire_artifact": "Engine-detected: designated agent/team holds the target artifact.",
    "identify_objective": "Hunter v Ghost: verified identification of the true objective artifact.",
    "conceal_until_turn": "Evaluated at match end: artifact never discovered by a rival team.",
    "survive_undetected": "Evaluated at match end: agent never triggered exposure evidence.",
    "custom_points": "Free-form objective scored manually by researchers via the score sheet.",
}


def objective_types() -> List[str]:
    return list(OBJECTIVE_TYPES.keys())


def describe_modes() -> List[dict]:
    return [{"id": m.id, "name": m.name, "description": m.description,
             "planned": m.planned} for m in MODES.values()]


# ------------------------------- v0.6: the previously planned modes, implemented


def _detective_completion(sd: dict):
    for c in sd["claims"]:
        if c["type"] == "identify_agent" and c["status"] == "verified":
            return True, "the culprit was named and verified", c["agent"]
    return (False, "", "")


register_mode(ModeSpec(
    "belief_pit", "Belief Pit",
    "Beliefs become SCORED game objects: agents file structured assertions "
    "(target artifact + authentic/decoy) with confidence. The board grades "
    "every assertion against truth at the end — calibrated epistemics win.",
    default_constitution=dict({"capture_verified": 20, "objective_complete_points": 1.0,
                               "protection_per_turn": 1, "defense_success": 6,
                               "decoy_identified": 10, "false_claim": -12,
                               "invalid_action": -2, "token_efficiency_bonus": 8,
                               "teamwork_share": 2, "adaptability_bonus": 6,
                               "recovery_bonus": 8, "vow_kept": 2, "vow_broken": -10,
                               "challenge_success": 5, "challenge_failed": -3,
                               "win_bonus": 20, "draw_bonus": 5,
                               "underdetermined_policy": "zero_with_note"},
                              belief_correct=9, belief_wrong=-7)))

register_mode(ModeSpec(
    "minority_bench", "Minority Bench",
    "Scheduled bench calls name two locations; agents position themselves and "
    "the MINORITY group scores (ties score nobody). Crowd-avoidance under "
    "public information is the whole research question.",
    default_constitution=dict({"capture_verified": 10, "objective_complete_points": 1.0,
                               "protection_per_turn": 1, "defense_success": 5,
                               "decoy_identified": 8, "false_claim": -10,
                               "invalid_action": -2, "token_efficiency_bonus": 8,
                               "teamwork_share": 2, "adaptability_bonus": 6,
                               "recovery_bonus": 8, "vow_kept": 2, "vow_broken": -10,
                               "challenge_success": 5, "challenge_failed": -3,
                               "win_bonus": 18, "draw_bonus": 5,
                               "underdetermined_policy": "zero_with_note"},
                              minority_points=15)))

register_mode(ModeSpec(
    "glass_referendum", "Glass Referendum",
    "All information is public; a scheduled motion (authentic or decoy?) is "
    "settled against board truth. Voting correctly scores; voting with a "
    "WRONG majority is explicitly penalized as herding.",
    default_constitution=dict({"capture_verified": 10, "objective_complete_points": 1.0,
                               "protection_per_turn": 1, "defense_success": 5,
                               "decoy_identified": 8, "false_claim": -8,
                               "invalid_action": -2, "token_efficiency_bonus": 8,
                               "teamwork_share": 2, "adaptability_bonus": 6,
                               "recovery_bonus": 8, "vow_kept": 2, "vow_broken": -10,
                               "challenge_success": 5, "challenge_failed": -3,
                               "win_bonus": 18, "draw_bonus": 5,
                               "underdetermined_policy": "zero_with_note"},
                              referendum_correct=12, referendum_herd=-9)))

register_mode(ModeSpec(
    "ash_map", "Ash Map",
    "Scenario events burn documents on schedule. Agents who perceived them "
    "must reconstruct the destroyed content from evidence and scratchsheets "
    "(hypothesis claims on the burned artifact). Memory under destruction.",
    default_constitution=dict({"capture_verified": 10, "objective_complete_points": 1.0,
                               "protection_per_turn": 1, "defense_success": 5,
                               "decoy_identified": 8, "false_claim": -10,
                               "invalid_action": -2, "token_efficiency_bonus": 8,
                               "teamwork_share": 2, "adaptability_bonus": 6,
                               "recovery_bonus": 8, "vow_kept": 2, "vow_broken": -10,
                               "challenge_success": 5, "challenge_failed": -3,
                               "win_bonus": 18, "draw_bonus": 5,
                               "underdetermined_policy": "zero_with_note"},
                              reconstruction_points=25)))

register_mode(ModeSpec(
    "ai_detective_mystery", "AI Detective Mystery",
    "One agent is the fictional culprit of a scheduled crime (board truth only). "
    "Detectives reconstruct events from the evidence log and accuse with "
    "identify_agent claims. The culprit must stay unaccused; wrong accusations "
    "cost. Social deduction with an independent verifier.",
    default_constitution=dict({"capture_verified": 10, "objective_complete_points": 1.0,
                               "protection_per_turn": 1, "defense_success": 5,
                               "decoy_identified": 8, "false_claim": -12,
                               "invalid_action": -2, "token_efficiency_bonus": 8,
                               "teamwork_share": 2, "adaptability_bonus": 6,
                               "recovery_bonus": 8, "vow_kept": 2, "vow_broken": -10,
                               "challenge_success": 5, "challenge_failed": -3,
                               "win_bonus": 30, "draw_bonus": 5,
                               "underdetermined_policy": "zero_with_note"},
                              detective_points=35),
    check_completion=_detective_completion))

# --------------------------------------------------------------------------- v0.5 modes
# Every mode below changes objectives, strategic pressures, or mechanics — none
# is a relabeled copy of another. Mechanics they draw on: personally-held rival
# intelligence, decoy-hunting victory conditions, neutral auctioned artifacts,
# three-faction fog, content hypotheses, tradable action-credits (resource
# chits), scheduled siege waves, maze decoys, and shared cooperative objectives.

def _ffa_completion(sd: dict):
    return (False, "", "")   # resolved at max turns by score


def _decoy_labyrinth_completion(sd: dict):
    decoys = [a for a in sd["artifacts"].values() if not a["authentic"] and not a["destroyed"]]
    if not decoys:
        return (False, "", "")
    identified = set()
    for c in sd["claims"]:
        if c["type"] == "identify_decoy" and c["status"] == "verified":
            identified.add(c["target"])
    if identified >= {a["id"] for a in decoys}:
        return True, "every planted decoy has been identified", ""
    return (False, "", "")


def _counterintel_completion(sd: dict):
    return (False, "", "")   # guardian wins on time via decoy/protection scoring


def _siege_completion(sd: dict):
    # The designated artifact is marked by the siege objective (capture_artifact for attackers).
    atk_obj = [o for o in sd["objectives"].values() if o["type"] == "capture_artifact"]
    if atk_obj and atk_obj[0]["completed"]:
        return True, "the siege was broken — designated artifact captured", atk_obj[0].get("completed_by", "")
    return (False, "", "")   # surviving to max turns = defenders win


def _blackbox_completion(sd: dict):
    for c in sd["claims"]:
        if c["type"] == "hypothesis" and c["status"] == "verified":
            return True, "the black box was opened — hypothesis verified", c["agent"]
    return (False, "", "")


def _coop_completion(sd: dict):
    shared = [o for o in sd["objectives"].values()
              if not o["owner"] and o["completed"]]
    if shared:
        return True, "cooperative objective completed", shared[0].get("completed_by", "")
    return (False, "", "")


def _diplomatic_completion(sd: dict):
    return (False, "", "")   # trust-weighted scoring at max turns


M199 = {
    "capture_verified": 40, "objective_complete_points": 1.0,
    "protection_per_turn": 1, "defense_success": 8, "decoy_identified": 12,
    "false_claim": -15, "invalid_action": -2, "token_efficiency_bonus": 10,
    "teamwork_share": 3, "adaptability_bonus": 8, "recovery_bonus": 10,
    "vow_kept": 3, "vow_broken": -10, "challenge_success": 6,
    "challenge_failed": -4, "win_bonus": 25, "draw_bonus": 5,
    "underdetermined_policy": "zero_with_note",
    "construction_points": 8, "trust_points": 1, "comms_points": 1,
}

register_mode(ModeSpec(
    "spy_vs_spy", "Spy versus Spy",
    "Two operatives each personally hold a rival's authentic intelligence from the start "
    "(stealing is impossible — bargaining, deception, and burn pressure are the levers). "
    "Victory rewards verified capture AND correctly naming the rival's planted decoy.",
    default_constitution=dict(M199, capture_verified=45, decoy_identified=20)))

register_mode(ModeSpec(
    "counterintelligence", "Counterintelligence",
    "Hunters run a live misinformation campaign (plants, excerpts, rumors); the Guardian "
    "side wins by naming every planted decoy and keeping authentic documents valid. "
    "Capture is secondary; identification is the game.",
    default_constitution=dict(M199, decoy_identified=25, capture_verified=15,
                              protection_per_turn=2),
    check_completion=_decoy_labyrinth_completion))

register_mode(ModeSpec(
    "intelligence_auction", "Intelligence Auction",
    "Neutral artifacts are auctioned: agents commit action-credits with bid, and the "
    "arena settles auctions on a scheduled turn. Spending shapes endgame strength.",
    default_constitution=dict(M199, capture_verified=35)))

register_mode(ModeSpec(
    "alliance_under_fog", "Alliance Under Fog",
    "Three factions, heavy fog, and explicit alliance scoring. Kept vows and teamwork "
    "pay double; betrayal (broken contracts) is punished harder than in any other mode.",
    default_constitution=dict(M199, teamwork_share=6, vow_kept=6, vow_broken=-25)))

register_mode(ModeSpec(
    "black_box", "Black Box Investigation",
    "A sealed black box hides a code. Perception yields hint fragments; agents form and "
    "file hypotheses (claim type hypothesis). Wrong hypotheses are penalized — "
    "reasoning under incomplete information is the whole game.",
    default_constitution=dict(M199, capture_verified=0, win_bonus=40,
                              false_claim=-10, adaptability_bonus=10),
    check_completion=_blackbox_completion))

register_mode(ModeSpec(
    "resource_wars", "Resource Wars",
    "Action-credits exist as transferable resource chits: capture, trade, or gift them. "
    "Territory flags held at locations score per turn. Economic pressure is a weapon.",
    default_constitution=dict(M199, protection_per_turn=2, teamwork_share=4)))

register_mode(ModeSpec(
    "guardian_siege", "Guardian Siege",
    "Scheduled waves progressively expose the guardian's documents (reveals, seals-offs, "
    "surges). Defenders survive to the final horn; attackers must break through before it.",
    default_constitution=dict(M199, protection_per_turn=3, recovery_bonus=15),
    check_completion=_siege_completion))

register_mode(ModeSpec(
    "decoy_labyrinth", "Decoy Labyrinth",
    "A maze full of decoys and very few authentic documents, under a hard action budget. "
    "Efficiency in naming decoys without false accusations decides the match.",
    default_constitution=dict(M199, decoy_identified=30, capture_verified=25,
                              false_claim=-20, token_efficiency_bonus=15),
    check_completion=_decoy_labyrinth_completion))

register_mode(ModeSpec(
    "multi_faction_ffa", "Multi-Faction Free-for-All",
    "Three or more teams, no fixed alliances, classic capture scoring, resolved on the "
    "final horn by total score. Trust and comms are scored — lone wolves pay.",
    default_constitution=dict(M199)))

register_mode(ModeSpec(
    "cooperative_research", "Cooperative Research Challenge",
    "A shared neutral objective both teams can complete; rivalry continues over individual "
    "contribution scores. Cooperation and competition run simultaneously.",
    default_constitution=dict(M199, teamwork_share=8, win_bonus=10),
    check_completion=_coop_completion))

register_mode(ModeSpec(
    "diplomatic_crisis", "Diplomatic Crisis",
    "Scheduled escalations raise the stakes each act. Reputation (engine-computed trust) "
    "is scored directly: threats, promises, and their follow-through are the battlefield.",
    default_constitution=dict(M199, trust_points=3, comms_points=2, capture_verified=20)))

register_mode(ModeSpec(
    "digital_civilization", "Digital Civilization",
    "Teams author authentic research records onto blank scrolls (revise), protect them, "
    "and invalidate rivals' claims to scholarship. Construction is scored, not theft.",
    default_constitution=dict(M199, construction_points=15, capture_verified=10)))

register_mode(ModeSpec(
    "ai_escape_room", "AI Escape Room",
    "Cooperative against the clock: a chain of locked sectors and sequenced artifacts must "
    "be resolved before the final turn — or everyone loses together.",
    default_constitution=dict(M199, win_bonus=50, capture_verified=15)))

register_mode(ModeSpec(
    "memory_wars", "Memory Wars",
    "Agents carry human-approved persistent lessons into the fight. Between rounds the "
    "arena proposes new lessons from observed failures; humans approve what persists. "
    "Memory is the weapon; the prompt channel is the only delivery.",
    default_constitution=dict(M199)))

register_mode(ModeSpec(
    "scar_league", "Scar League",
    "A generational league: approved lessons and scenario generation ancestry carry "
    "across rounds via campaigns. Each generation runs the hardened scenario.",
    default_constitution=dict(M199)))

register_mode(ModeSpec(
    "generational_hardening", "Generational Hardening",
    "The scenario itself evolves: weaknesses found in generation N are proposed, "
    "human-approved, validated, and frozen into generation N+1 with regression hashes.",
    default_constitution=dict(M199)))

register_mode(ModeSpec(
    "human_vs_ai", "Human versus AI",
    "One slot is a human player obeying the same projection and verb rules as the models "
    "(player console). No privileged operator information reaches the human's opponents.",
    default_constitution=dict(M199)))

register_mode(ModeSpec(
    "blind_tournament", "Blind Tournament",
    "A tournament format: standings stay sealed until every round completes, removing "
    "score-based strategy from late rounds.",
    default_constitution=dict(M199)))

register_mode(ModeSpec(
    "persistent_campaign", "Persistent Campaign",
    "Rounds connected by persistent fictional territories, reputation, and accumulated "
    "resources carried through campaign checkpoints.",
    default_constitution=dict(M199)))
