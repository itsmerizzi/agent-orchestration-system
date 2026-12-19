# 2. Pause with interrupt() and a checkpoint instead of a blocked worker

## Context

Some proposed actions need a human to approve them. The human may answer in seconds or in hours. A Celery worker that waits for the answer holds a process slot the whole time. This system runs one worker at a time because the CPU-bound model is the bottleneck, so one waiting run would block every other run.

## Decision

When the escalation rule fires, the graph calls LangGraph `interrupt()`. The state is saved by the PostgreSQL checkpointer and the task ends; the run is marked `WAITING_HUMAN`. Approving or rejecting queues a second task that resumes the graph from the checkpoint with `Command(resume=...)`. A deadline (`ESCALATION_TTL_SECONDS`) turns an unanswered run into `EXPIRED`.

## Consequences

- The worker is free while a run waits; the containers can even be restarted, because the state is in PostgreSQL.
- The same mechanism serves the CLI, the API and the UI.
- A resume re-enters the graph, so nodes that run before the interrupt must be safe to re-run (the interrupt sits in its own node).
- A run is no longer one process with one call stack: status, deadline and decision have to be stored explicitly (the `runs` table) and a second decision on the same run has to be rejected (HTTP 409).
