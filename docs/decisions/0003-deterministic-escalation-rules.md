# 3. Deterministic escalation rules on top of the model's judgment

## Context

The system must ask a human before a dangerous action. Letting the model decide when to ask is unreliable with a small model: the same prompt can produce different decisions, and a model can be talked into skipping the check by the text of an alert.

## Decision

The model only proposes an action (`restart`, `rollback`, `scale_up` or `none`) and a service. Plain code decides whether a human is needed: `restart` or `rollback` on a service whose tier is `critical` in the database pauses the run. The tier is read from PostgreSQL, not from the model's answer. A step limit also pauses a run whose tool agent loops. Nothing is ever executed; the demo only records decisions.

## Consequences

- The safety behavior is testable without a model: the unit tests cover every branch of the rule with a fake LLM.
- The model can still miss the escalation by proposing `none` or the wrong action. The evaluation shows this (escalation accuracy 10/11): the rule is exact, the proposal is not.
- The rules are deliberately narrow. Other cases from the plan (for example low confidence) are not escalated.
- Changing a rule is a code change, not a prompt change.
