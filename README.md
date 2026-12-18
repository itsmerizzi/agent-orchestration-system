# Agent Orchestration System

A multi-agent system built with Python and LangGraph: a supervisor agent delegates work to specialized worker agents that call tools, keeps persistent memory (PostgreSQL for run state, ChromaDB for long-term semantic memory), runs agent jobs in the background with Redis and Celery, and pauses to escalate to a human when it should not decide alone. Models run locally with Ollama and are configurable per agent. A React UI lets you start runs, watch progress, and answer escalations. Everything runs locally with Docker Compose.

The demo use case is incident triage (DevOps) on fictional alerts, logs and runbooks.

Status: stage 6 (supervisor + logs agent with database tools + runbooks agent + general worker, conversations persisted in PostgreSQL, human escalation by CLI, long-term memory in ChromaDB, background runs with an HTTP API, Redis and Celery)

## Run it (stage 6)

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
# How-to questions about a problem are answered from the runbooks stored in ChromaDB (runbooks agent)
docker compose run --rm app "How do I handle a CrashLoopBackOff?"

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

Long-term memory (ChromaDB, `app/memory.py`): the `chroma` service (pinned image, data in the `chromadata` volume) holds two collections, using Chroma's default embedding function (all-MiniLM-L6-v2, runs inside the app container; the model is downloaded when the image is built, no Ollama embedding model).
- `runbooks`: the fictional runbooks in `data/runbooks/*.md` are upserted on every start (id = file name, so it is idempotent; edit a file and the next run updates it). The supervisor can route to the `runbooks` agent, which calls `search_runbooks(query)` and answers from the result. It has its own model entry in `config/agents.yaml`.
- `incidents`: when a run ends with a human decision (approved or rejected), `save_incident` stores the question, the investigation, the proposed action, the decision and the note, keyed by thread id. On every new question the supervisor calls `recall_similar_incidents`; matches (cosine distance <= 0.6) are added to the supervisor's prompt and printed as `[recalled similar incident: ...]`.

`docker compose down -v` also deletes the runbook index and all saved incidents. Known limits: only the supervisor sees the recalled incidents (the agents do not), similarity is on the question plus the investigation text so a very differently worded alert may not match, the 0.6 threshold was tuned on the demo data only, and a 4B model sometimes routes a how-to question to the logs agent.

## Background runs (HTTP API, Redis, Celery)

`api` (FastAPI, host port 8765) only stores the run and queues a job in `redis`; the `worker` (Celery, concurrency 1) runs the same graph, PostgreSQL checkpointer and Chroma memory as the CLI. Run records live in the `runs` table (created on API start) with the states `QUEUED`, `RUNNING`, `WAITING_HUMAN`, `DONE` and `FAILED`. The run id is the LangGraph thread id.

```sh
docker compose up -d api worker      # also starts ollama, postgres, chroma and redis
curl -X POST localhost:8765/runs -H 'content-type: application/json' -d '{"question": "what is wrong with alert 123? ..."}'
# -> {"id":"<id>","status":"QUEUED"}   (HTTP 202, returns at once)
curl localhost:8765/runs/<id>        # status, step (graph node that finished last), answer when DONE, escalation when WAITING_HUMAN
curl -X POST localhost:8765/runs/<id>/resume -H 'content-type: application/json' -d '{"decision": "approve", "note": "off-peak window"}'   # or "reject"
```

When the graph hits `interrupt()` the task ends, the run becomes `WAITING_HUMAN` and the worker is free (`docker compose exec worker celery -A app.tasks inspect active` is empty). `resume` queues a second task that continues from the checkpoint. A resume of a run that is not waiting gives 409, an unknown id gives 404. The CLI still works and uses the same checkpoints, but it does not create `runs` rows.

Known limits: no retries, no step limit and no expiry of waiting runs (stage 7); `step` is polled, not streamed; one worker with concurrency 1 because the CPU-only model is the bottleneck, so runs queue; the first run after the model was unloaded is slow while Ollama loads it (minutes when RAM is short); the API has no authentication.

To change the model, edit `config/agents.yaml` (one model per agent), pull the new model with `ollama pull`, and run again. No rebuild is needed.
