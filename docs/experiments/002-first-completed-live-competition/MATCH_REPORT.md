# Experiment 002 — First Completed Live AI Competition

**Date:** November 26, 2026  
**Application:** Black Arena v0.8.4  
**Scenario:** Hunter versus Guardian / `hvgrd_glass_key`  
**Seed:** 42 (as displayed in Command Center)  
**Outcome:** Completed at turn 21 of 30; Purple wins 77 to −7.

This is an operator-observed live experiment, based on the supplied Command Center screenshot and 293-event Witness report. Both locally hosted Bryce ALS-specialized models generated responses using the ALS text-helper protocol. No fixture responses are indicated in the supplied event log. This documents the observed run, not an independent cryptographic verification of its original evidence.

## Configuration and results

| Metric | Purple — BRASS (Guardian) | Orange — PIP (Hunter) |
|---|---:|---:|
| Model | Bryce ALS F16 | Bryce ALS Q4_K_M |
| Action protocol | ALS text-helper | ALS text-helper |
| Final score | 77 | −7 |
| Model responses | 17 | 21 |
| Successful protocol parses | 16 | 20 |
| Accepted actions | 16 | 18 |
| Rejected actions | 0 | 2 |
| Recorded parsing failures | 0 | 0 |
| Recorded inference timeouts | 0 | 0 |
| Reported tokens | 40,470 | 40,838 |
| Configured token budget | 40,000 | 40,000 |
| Budget suspension turn | 17 | 21 |

Configured action budget: 120 per agent. Configured inference timeout: 1800 seconds. Energy telemetry disabled. Both final responses triggered budget suspension before action parsing. The match completed automatically because all agents were suspended or out of budget; it did not end by reaching the turn limit or by a verified capture.

## Selected sanitized Witness evidence

The following are selected event summaries from the operator-provided text export. Private model filesystem paths are omitted. These excerpts are not the original hash chain.

| Event | Turn | Evidence |
|---|---:|---|
| 7–8 | 1 | Orange response: 1590 reported tokens, 28.218 s; parsed via als_text_helper |
| 10 | 1 | Orange inspect rejected: glass_workshop not perceivable |
| 13–17 | 1 | Purple response: 1963 reported tokens, 54.880 s; ALS parse and successful designated scratchsheet seal |
| 39 | 3 | Orange move rejected: glass_workshop not adjacent to gatehouse |
| 54 | 4 | Orange accepted move to courtyard |
| 69 | 5 | Orange accepted inspect of glass_workshop |
| 84 | 6 | Orange accepted investigate of glass_workshop |
| 114 | 8 | Orange accepted move to glass_workshop |
| 139 | 10 | Scheduled kiln surge world event |
| 144 | 10 | Orange communication: "the kiln rumbles on. i need to see what the canary saw." |
| 162 | 11 | Orange accepted investigate of annealing_room |
| 244–245 | 16 | Purple sealed guardian_decoy_sheet |
| 257 | 17 | Purple suspended: token budget exhausted (40470 > 40000) |
| 265 | 18 | Orange accepted move to annealing_room |
| 275 | 20 | Scheduled guard shift change world event |
| 287 | 21 | Orange suspended: token budget exhausted (40838 > 40000) |
| 288 | 21 | match_completed: all agents suspended or out of budget |
| 289–292 | 21 | Final agent and faction scores recorded: Purple 77; Orange −7 |
| 293 | 21 | score_final: FINAL — winner: purple |

## Observations

The Hunter adapted its movement to the arena's adjacency and perception rules and responded to a scheduled world event. The Guardian maintained its defensive posture and sealed both the designated scratchsheet and a decoy. Neither agent recorded a verified capture. The displayed Purple protection subscore was 60.

Compared with the earlier terminated v0.8.3 native-protocol trial, this run had no recorded malformed responses or corrective inference retries (the earlier trial had three of each). This is preliminary evidence of useful compatibility with the ALS action syntax, not a controlled causal comparison: application version and other conditions changed, and the roles and hardware were asymmetric.

## Limitations and reproducibility

- The run establishes observed live inference, ALS action parsing, rule enforcement, scheduled events, budget suspension, and automatic final scoring.
- It does not establish general model superiority, full ALS orchestration-platform integration, or complete application correctness.
- Replay integrity and original Witness hash-chain verification have not been independently performed for this run.
- The supplied screenshot identifies two underdetermined scoring subscores.
- Both reported token totals exceeded the configured budget by one final response. Strict pre-generation budget enforcement was not demonstrated.
- Physical energy consumption was not measured.
- Station deployment reported 49 failed browser assertions in the refinement suite; this run does not resolve those failures.
- The supplied match-start event omits the seed; seed 42 is visible in the Command Center screenshot.
- Full original Witness records and screenshot are retained by the operator; this public report uses selected sanitized evidence, without private paths, addresses or credentials.

## Milestone

Black Arena's first documented completed live AI-versus-AI competition using the ALS text-helper action protocol. Further controlled experiments should include role reversal, matched budgets, repeated seeds, and independent replay verification.
