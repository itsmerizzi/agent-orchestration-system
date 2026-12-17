# Agent Orchestration System

A multi-agent system built with Python and LangGraph: a supervisor agent delegates work to specialized worker agents that call tools, keeps persistent memory (PostgreSQL for run state, ChromaDB for long-term semantic memory), runs agent jobs in the background with Redis and Celery, and pauses to escalate to a human when it should not decide alone. Models run locally with Ollama and are configurable per agent. A React UI lets you start runs, watch progress, and answer escalations. Everything runs locally with Docker Compose.

The demo use case is incident triage (DevOps) on fictional alerts, logs and runbooks.

Status: stage 4 (supervisor + logs agent with database tools + general worker, conversations persisted in PostgreSQL, human escalation by CLI)

## Run it (stage 4)

Requires Docker with Compose. Inference is CPU only; expect seconds per answer with the default model.

```sh
# 1. Start Ollama and pull the model named in config/agents.yaml (stored in the `ollama` volume, downloaded once)
docker compose up -d ollama
docker compose exec ollama ollama pull qwen3:4b-instruct-2507-q4_K_M

# 2. Ask a question. The supervisor picks an agent and the answer is printed.
#    Questions about alerts, services or logs go to the logs agent, which queries PostgreSQL
#    (tool calls and results appear in the log lines on stderr). Other questions go to the worker.
docker compose run --rm app "what is wrong with alert 123?"
docker compose run --rm app "What is a CrashLoopBackOff and how do I usually debug it?"

# Conversations: every run prints `[thread <id>]`. Pass that id with --thread to continue the same
# conversation, even after the container was stopped or the whole stack restarted. Without --thread
# a new conversation starts.
docker compose run --rm app --thread demo "what is wrong with alert 123?"
docker compose down && docker compose up -d ollama postgres   # restart; volumes are kept
docker compose run --rm app --thread demo "which deploy caused it?"

# Tests (no Ollama needed; they start PostgreSQL and use a throwaway seeded database)
docker compose run --rm tests

# Stop containers when done (volumes are kept)
docker compose down
```

The fictional data (services, alerts 123-125, logs) lives in `data/seed.sql` and is loaded into the `pgdata` volume the first time PostgreSQL starts. To reseed after editing it: `docker compose down -v` (this also deletes the Ollama model volume, so pull the model again), or remove only the `pgdata` volume with `docker volume rm agent-orchestration-system_pgdata`.

Tools (`backend/app/tools.py`): `get_alert(alert_id)`, `get_service_status(service)`, `search_logs(service, query)`. All use parameterized SQL. The first answer after a while is slower because Ollama loads the model; a tool-using answer makes several model calls (one per tool step plus the final answer).

Persistence: the LangGraph PostgreSQL checkpointer (`langgraph-checkpoint-postgres`) stores the conversation per `thread_id` in the same database (tables created on first run, kept in the `pgdata` volume). The history holds the questions, answers and the logs agent's tool calls and results; the supervisor and agents see it on follow-up questions. `docker compose down -v` deletes all conversations.

Human escalation: after the logs agent answers, it proposes at most one action (`restart`, `rollback`, `scale_up` or `none`). A fixed rule in the code, not the model, decides whether a human is needed: `restart` or `rollback` on a service whose tier is `critical` in the database pauses the run with LangGraph `interrupt()`. The state stays in the PostgreSQL checkpointer, so the container can exit. Any other action (or a non-critical service) is recorded without asking. Nothing is ever executed; the demo only records the decision in the final report.

```sh
# Run that ends paused (the proposal comes from the model, so wording matters with a 4B model)
docker compose run --rm app --thread demo "what is wrong with alert 123? Search its logs for 'timeout' and propose restarting or rolling back the service if that would help."
# -> [paused: waiting for a human to approve or reject: restart on critical service checkout-api]

docker compose run --rm app --pending                                    # list runs waiting for a human
docker compose run --rm app --approve demo --note "off-peak window"      # or: --reject demo --note "too risky"
```

The decision resumes the same thread in a new container; the report ends with the proposed action, the human decision and the note. Alert 124 (`email-worker`, standard tier) proposes a restart that needs no approval. Known limits: the action is parsed from a one-line model reply (a model that proposes `none` or an unknown service ends without escalation), only the two destructive actions on critical services escalate (the other rules in `docs/plano.md` section 7 are later work), and `--pending` scans all threads.

To change the model, edit `config/agents.yaml` (one model per agent), pull the new model with `ollama pull`, and run again. No rebuild is needed.
