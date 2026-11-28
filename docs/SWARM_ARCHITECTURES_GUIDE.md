# Swarm Architectures Guide (v0.8.0)
Five organizational architectures, native AND external, all under identical Meridian rules:

- **Hierarchical** — commander receives team objectives, delegates via explicit structured output (`"delegate": [{"to","task"}]`), specialists accept/complete tasks with evidence (`"accept_task"`, `"complete_task": {"task_id","evidence"}`); all Witness-recorded; delegation outside the team or without communication permission is REJECTED by the referee.
- **Decentralized mesh** — no commander; independent beliefs + permitted game messages; the mesh continues when a member is suspended.
- **Council** — independent recommendations per member (`"council_vote": {"recommendation","confidence","minority"}`), aggregation by majority / unanimous / weighted / confidence policy; minority opinions recorded; decisions attributable.
- **Specialist** — capability-tagged members, assistance requests (`"request_help"`), discoveries shared through permitted channels; specialists can challenge team beliefs.
- **Hybrid** — commander drafting + council ratification + mesh channels.

Combination is researcher-controlled per faction; no architecture is hardcoded as superior. Coordination costs appear in the Witness stream (coordination events) and in token/inference accounting.
