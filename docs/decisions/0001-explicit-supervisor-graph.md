# 1. Explicit supervisor graph instead of one agent with many tools

## Context

The system must triage alerts with three kinds of work: investigating data (alerts, logs), looking up runbooks, and answering general questions. One option is a single agent that holds every tool and decides what to call. The other is a supervisor that routes to specialized agents in a graph.

The models are small (4B parameters) and run on CPU. A small model given many tools and a long prompt picks the wrong tool more often, and every extra tool schema costs prompt tokens and seconds.

## Decision

Use a LangGraph graph with an explicit supervisor node. The supervisor only chooses a route (`logs`, `runbooks` or `worker`); each worker agent has a short prompt and only its own tools. The edges, the step limit and the escalation check are ordinary code in the graph, not model behavior.

## Consequences

- Each agent is small and easy to test with a fake LLM; the flow is visible in the code and in the UI timeline (one event per node).
- Each agent can use a different model (see ADR 4).
- The routing is one more model call per question, and a wrong route sends the question to the wrong agent. The evaluation measures this (delegation accuracy).
- Adding a new capability means adding a node and a route, which is more work than adding a tool to one agent.
