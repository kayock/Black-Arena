# Competition fairness and judging

The independent oracle uses a sandbox with one authentic Purple asset, two agents and only wait actions. Neither side accomplishes a scored objective. Equal efficiency and action penalties cancel. Purple earns one protection point per elapsed round and a 25-point victory bonus. Orange earns zero outcome points. The expected team margin is rounds plus 25.

| Rounds | Expected | v1.0.6 | v1.0.7 |
|---:|---:|---:|---:|
| 12 | 37 | 32 | 37 |
| 25 | 50 | — | 50 |
| 50 | 75 | — | 75 |
| 100 | 125 | — | 125 |

The audit enumerated expected actor/round pairs, checked for duplicate accepted moves, verified hash chains, compared persisted status and winner, and required one final score per match. Three-round overlap and graceful interruption both gave the expected margin of 28. Restart recorded seven requests for six accepted moves. The aborted request earned no extra move. Cancellation recorded no winner.

In both three-host candidate matches, all three agents received a request. Moving Windows to the first Purple slot, Station to Orange and Portable to the second Purple slot changed the accepted count from two to three. Orange won both. These were one-round samples with different model decisions and unequal team sizes. They cannot establish position neutrality.

Rotation interleaves alphabetically sorted team buckets and retains roster order within each team. Orange acts first on the standard board. Requests resolve sequentially. A slow model delays play, and a scenario victory can end a round immediately. The tests establish equal scheduling at the round limit for active agents. They do not establish neutrality for contested early objectives, all modes, unequal teams or provider failures. Invalid moves are recorded and penalized under the constitution. The career and tournament paths filter incomplete matches. Trophy and season browser checks cover their workflows. Independent reconstruction of every achievement, leaderboard, historical tie and scenario-specific judge remains open.
