# Agent Orchestration System

A multi-agent system built with Python and LangGraph: a supervisor agent delegates work to specialized worker agents that call tools, keeps persistent memory (PostgreSQL for run state, ChromaDB for long-term semantic memory), runs agent jobs in the background with Redis and Celery, and pauses to escalate to a human when it should not decide alone. Models run locally with Ollama and are configurable per agent. A React UI lets you start runs, watch progress, and answer escalations. Everything runs locally with Docker Compose.

The demo use case is incident triage (DevOps) on fictional alerts, logs and runbooks.

Status: stage 1 (supervisor + one worker, CLI only)

## Run it (stage 1)

Requires Docker with Compose. Inference is CPU only; expect seconds per answer with the default model.

```sh
# 1. Start Ollama and pull the model named in config/agents.yaml (stored in the `ollama` volume, downloaded once)
docker compose up -d ollama
docker compose exec ollama ollama pull qwen3:4b-instruct-2507-q4_K_M

# 2. Ask a question: the supervisor delegates to the worker, the answer is printed
docker compose run --rm app "checkout-api is returning 5xx errors after the last deploy. What should I check first?"

# Tests (no Ollama needed)
docker compose run --rm tests

# Stop Ollama when done
docker compose down
```

To change the model, edit `config/agents.yaml` (one model per agent), pull the new model with `ollama pull`, and run again. No rebuild is needed.
