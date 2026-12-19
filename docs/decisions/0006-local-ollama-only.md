# 6. Local Ollama only

## Context

The project is a portfolio piece that anyone should be able to run for free, offline after the first download, with no API key. The target machine is an ordinary CPU-only computer with limited RAM.

## Decision

All inference goes through a local Ollama container. No paid or hosted model API is used or required. The default model is `qwen3:4b-instruct-2507-q4_K_M` (about 2.5 GB) for every agent.

## Consequences

- Zero cost, no secrets, reproducible with `docker compose up`.
- Inference is slow and the model is small. The plain `qwen3:4b` always "thinks" before answering and took 4 to 6 minutes per answer on CPU; the `instruct-2507` build, which does not think, answers in 7 to 18 seconds. That speed difference is why the default is the instruct build, and why the client also sets `reasoning=False`.
- A small model makes mistakes: it sometimes routes a question to the wrong agent or proposes `none` where a restart was expected. The design compensates with deterministic rules (ADR 3) and measures the rest with an evaluation.
- Runs are processed one at a time, and the first call after the model was unloaded is slow while Ollama loads it.
- A hosted model could be added later by changing `make_llm`; it was left out on purpose.
