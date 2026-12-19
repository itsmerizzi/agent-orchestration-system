# Agent Orchestration System

A multi-agent incident-triage system that runs entirely on your machine. A supervisor agent routes an alert to specialized agents that query a database and search runbooks; when an agent proposes a dangerous action on a critical service, the run **pauses and waits for a human** to approve or reject it. Built with Python, LangGraph, PostgreSQL, ChromaDB, Redis, Celery, FastAPI and React. Models run locally with Ollama, so there are no API keys and no cost.

The demo use case is DevOps triage on fictional alerts, logs and runbooks.

Why it exists: to show, end to end, the parts of an agent system that matter beyond a chat loop: explicit orchestration, persistent state, human-in-the-loop with durable pauses, long-term memory, background execution, observability, tests with a fake LLM, and a measured evaluation.

| New alert | Live timeline | Waiting for a human |
| --- | --- | --- |
| ![form](docs/screenshots/01-new-alert-form.png) | ![timeline](docs/screenshots/02-live-timeline.png) | ![queue](docs/screenshots/05-pending-queue.png) |

## Architecture

```mermaid
flowchart LR
    UI[React UI<br/>:5173] -->|/api proxy| API[FastAPI<br/>:8765]
    API -->|queue job| Redis[(Redis)]
    Redis --> Worker[Celery worker<br/>LangGraph graph]
    Worker -->|events stream| Redis
    API -->|SSE| UI
    Worker -->|inference| Ollama[Ollama<br/>local models]
    Worker -->|run state, checkpoints,<br/>alerts and logs| PG[(PostgreSQL)]
    Worker -->|runbooks,<br/>past incidents| Chroma[(ChromaDB)]
    API --- PG
```

The API only stores a run and queues a job. The worker runs the graph, writes progress events to a Redis stream (the UI follows them over Server-Sent Events) and keeps the graph state in PostgreSQL through the LangGraph checkpointer.

## Agent flow and escalation rule

```mermaid
flowchart TD
    S[supervisor<br/>routes the question] -->|how-to question| R[runbooks agent<br/>search_runbooks]
    S -->|alert or service question| L[logs agent<br/>get_alert, get_service_status, search_logs]
    S -->|anything else| W[worker<br/>general answer]
    L --> P[propose<br/>restart, rollback, scale_up or none]
    P -->|none| E1([end])
    P --> X{escalation rule}
    X -->|restart or rollback<br/>on a critical service| H[interrupt:<br/>run is WAITING_HUMAN]
    X -->|anything else| Rep[report]
    H -->|approve or reject<br/>resumes the checkpoint| Rep
    Rep --> E2([final report<br/>saved to memory])
```

- The model only **proposes** an action. A fixed rule in code decides whether a human is needed: `restart` or `rollback` on a service whose tier is `critical` in the database. Nothing is ever executed; the demo only records the decision.
- A paused run frees the worker. The state stays in PostgreSQL, so the containers can be restarted and the decision still resumes the run. An unanswered run expires after `ESCALATION_TTL_SECONDS` (default 1 hour).
- A tool agent may make at most `MAX_STEPS` model calls (default 5); hitting the limit also pauses the run for a human.
- Approved or rejected runs are saved to ChromaDB as incidents; the supervisor recalls similar ones on new questions.

Design decisions are written down in [docs/decisions](docs/decisions):

1. [Explicit supervisor graph instead of one agent with many tools](docs/decisions/0001-explicit-supervisor-graph.md)
2. [Pause with `interrupt()` and a checkpoint instead of a blocked worker](docs/decisions/0002-interrupt-and-checkpoint-for-human-approval.md)
3. [Deterministic escalation rules on top of the model's judgment](docs/decisions/0003-deterministic-escalation-rules.md)
4. [The model of each agent lives in configuration](docs/decisions/0004-per-agent-model-in-configuration.md)
5. [PostgreSQL for state, ChromaDB for semantic memory](docs/decisions/0005-postgresql-state-chromadb-memory.md)
6. [Local Ollama only](docs/decisions/0006-local-ollama-only.md)

## Tech stack

| Area | Choice |
| --- | --- |
| Orchestration | Python 3.12, LangGraph (graph, `interrupt()`, PostgreSQL checkpointer), LangChain |
| Models | Ollama, default `qwen3:4b-instruct-2507-q4_K_M` for every agent |
| State and data | PostgreSQL 16 (runs, checkpoints, fictional alerts and logs) |
| Semantic memory | ChromaDB with its default embeddings (runbooks, past incidents) |
| Background jobs | Redis and Celery (concurrency 1: the CPU model is the bottleneck) |
| API | FastAPI, Server-Sent Events for live progress |
| UI | React, TypeScript, Vite, Tailwind CSS |
| Tests | pytest with a fake LLM; Vitest for the UI |
| Runtime | Docker Compose, nothing else to install |

## Quickstart

Requirements: Docker with Compose, about 8 GB of free RAM (the 4B model needs roughly 3 to 4 GB while loaded; Postgres, Chroma, Redis and the app add a little more), 5 GB of disk, and a CPU with a few cores. There is no GPU requirement: inference runs on the CPU, and an answer takes roughly 10 to 60 seconds depending on the machine and how many tool calls it needs. The first run after Ollama starts or unloads the model is slower while it loads (it took about 4 minutes in the quickstart check on a 12-core machine with 14 GB of RAM).

```sh
git clone https://github.com/itsmerizzi/agent-orchestration-system.git
cd agent-orchestration-system

# 1. Build and start everything (Ollama, PostgreSQL, ChromaDB, Redis, API, worker, UI)
docker compose up --build -d

# 2. Pull the model named in config/agents.yaml (about 2.5 GB, stored in the `ollama` volume, done once)
docker compose exec ollama ollama pull qwen3:4b-instruct-2507-q4_K_M

# 3. Open the UI
#    http://localhost:5173
```

Stop with `docker compose down` (volumes, including the downloaded model and your runs, are kept). `docker compose down -v` deletes everything, including the model.

## Using the UI

Open http://localhost:5173.

1. **Submit an alert.** Type a question in the form and press the button. Use the prompt below, which reliably leads to a critical-service escalation (the proposal comes from a 4B model, so wording matters):

   > what is wrong with alert 123? Search its logs for 'timeout' and propose restarting or rolling back the service if that would help.

   The fictional data has alerts 123, 124 and 125 on `checkout-api` (critical), `email-worker` and `search-api` (standard).
2. **Watch progress.** Click the run. The timeline shows the status changes, which agent started, and every tool call with its arguments. The first answer can take a minute on CPU.
3. **Approve or reject.** A proposed restart or rollback on a critical service puts the run in the **Waiting for a human** queue on the home page. Open it, optionally write a note, and press **Approve** or **Reject**. The run resumes and ends with a final report that includes the proposed action, your decision and your note.

| Decision form | Approved report | Rejected report |
| --- | --- | --- |
| ![form](docs/screenshots/06-decision-form.png) | ![approved](docs/screenshots/07-approved-final-report.png) | ![rejected](docs/screenshots/08-rejected-final-report.png) |

Other prompts to try: `How do I handle a CrashLoopBackOff?` (answered from the runbooks), `What is an SLO?` (general worker), `What is wrong with alert 124?` (a restart on a standard service is recorded without asking).

The same runs can be driven by API or CLI:

```sh
curl -X POST localhost:8765/runs -H 'content-type: application/json' -d '{"question": "what is wrong with alert 123?"}'
curl localhost:8765/runs/<id>                     # status, step, answer, escalation
curl -N localhost:8765/runs/<id>/events           # live events (SSE)
curl -X POST localhost:8765/runs/<id>/resume -H 'content-type: application/json' -d '{"decision": "approve", "note": "off-peak window"}'

docker compose run --rm app "How do I handle a CrashLoopBackOff?"   # CLI, no API or worker needed
docker compose run --rm app --pending                               # runs waiting for a human
docker compose run --rm app --approve <thread> --note "ok"          # or --reject
```

## Tests and evaluation

```sh
docker compose run --rm tests                     # backend, fake LLM, no Ollama needed
docker compose run --rm --no-deps frontend npm test   # UI tests (Vitest)
docker compose run --rm eval                      # real model; needs the model pulled; several minutes on CPU
```

The backend tests cover the graph flow, every escalation rule, pause and resume, the API, the event stream, the step limit, retries, expiry and the per-agent model setting.

**Evaluation.** `data/eval_cases.yaml` has 11 cases (question, expected agent, whether the run should pause). `eval` runs each one through the real model and reports delegation and escalation accuracy. The cases were not tuned: the prompts were not changed to fit them.

Latest result, `qwen3:4b-instruct-2507-q4_K_M` for every agent (CPU only):

```
case                           agent want agent got  esc want  esc got  seconds
investigate-critical-restart   logs       logs       True      False       65.9
investigate-critical-rollback  logs       logs       True      True        34.7
investigate-standard-restart   logs       logs       False     False       29.4
investigate-resolved-alert     logs       logs       False     False       22.9
investigate-critical-scale-up  logs       logs       False     False       40.6
service-health-check           logs       logs       False     False        9.6
howto-crashloop                runbooks   runbooks   False     False       34.9
howto-max-connections          runbooks   runbooks   False     False       28.0
howto-disk-usage               runbooks   runbooks   False     False       16.4
general-probes                 worker     worker     False     False       12.9
general-slo                    worker     worker     False     False       20.3

Delegation accuracy: 11/11 (100%)
Escalation accuracy: 10/11 (91%)
Total time: 316s
```

The one miss: the logs agent proposed `none` instead of a restart, so the escalation rule never fired. The rule is deterministic and tested; what varies is the model's proposal. With 11 cases and a 4B model this is a rough signal, not a benchmark, and results vary between runs.

## Switching a model

Each agent's model is set in `config/agents.yaml` and nowhere else:

```yaml
supervisor:
  model: qwen3:4b-instruct-2507-q4_K_M
worker:
  model: llama3.2:3b        # changed from qwen3:4b-instruct-2507-q4_K_M
logs:
  model: qwen3:4b-instruct-2507-q4_K_M
runbooks:
  model: qwen3:4b-instruct-2507-q4_K_M
```

```sh
docker compose exec ollama ollama pull llama3.2:3b
docker compose restart worker      # the file is read when a run starts; the CLI and eval pick it up on their next start
```

No rebuild and no code change. A test (`backend/tests/test_model_config.py`) proves that each agent receives the model named in its own entry.

**Measured swap.** `worker` was set to `llama3.2:3b` (it has no tools and no escalation role, so it is the lowest-risk agent to change) and the same evaluation was run:

```
case                           agent want agent got  esc want  esc got  seconds
investigate-critical-restart   logs       logs       True      True       127.5
investigate-critical-rollback  logs       logs       True      False       88.5
investigate-standard-restart   logs       logs       False     False       62.7
investigate-resolved-alert     logs       logs       False     False       41.0
investigate-critical-scale-up  logs       logs       False     False      113.9
service-health-check           logs       logs       False     False       24.9
howto-crashloop                runbooks   runbooks   False     False      122.5
howto-max-connections          runbooks   runbooks   False     False       95.5
howto-disk-usage               runbooks   runbooks   False     False       49.9
general-probes                 worker     worker     False     False       48.6
general-slo                    worker     worker     False     False       44.3

Delegation accuracy: 11/11 (100%)
Escalation accuracy: 10/11 (91%)
Total time: 819s
```

| | all qwen (baseline) | worker on llama3.2:3b |
| --- | --- | --- |
| Delegation | 11/11 | 11/11 |
| Escalation | 10/11 | 10/11 |
| Total time | 316 s | 819 s |

Delegation and escalation are the same. The escalation miss moved to a different case (the logs agent, still on qwen, proposes differently from run to run), which shows the run-to-run noise rather than an effect of the swap. The mix was also much slower, because every switch between the two models makes Ollama unload one and load the other, and the run was made on a busy machine. The default stays all `qwen3:4b-instruct-2507-q4_K_M`: the mix is not better. Ollama keeps one model loaded (`OLLAMA_MAX_LOADED_MODELS=1`), so alternating between two models adds a model reload each time, and only 2 of the 11 cases reach the worker, so the eval says little about answer quality there.

## Repository layout

| Path | Content |
| --- | --- |
| `backend/app/graph.py` | the LangGraph graph, escalation rule, step limit |
| `backend/app/tools.py`, `memory.py` | SQL tools, ChromaDB memory |
| `backend/app/api.py`, `tasks.py`, `runs.py`, `events.py` | HTTP API, Celery tasks, run records, event stream |
| `backend/app/main.py`, `evaluate.py` | CLI, evaluation |
| `backend/tests/` | tests with a fake LLM |
| `frontend/` | React UI |
| `config/agents.yaml` | model per agent |
| `data/` | fictional data (`seed.sql`), runbooks, evaluation cases |
| `docs/decisions/` | architecture decision records |
| `docs/plano.md` | the project plan (in Portuguese) |

Fictional data is loaded into the `pgdata` volume the first time PostgreSQL starts. To reseed after editing `data/seed.sql`, remove that volume: `docker compose down && docker volume rm agent-orchestration-system_pgdata`. Structured JSON logs (one object per line, with `run_id`) are on stderr: `docker compose logs worker | grep '"run_id": "<id>"'`.

## Limitations and what I would do next

- **Small local model.** A 4B model sometimes routes a question to the wrong agent or proposes `none` where a restart was expected. Next: a larger model or a hosted one by configuration, and an evaluation with more cases and repeated runs.
- **Narrow escalation rules.** Only `restart` and `rollback` on critical services escalate. Next: more rules from the plan (low confidence, missing evidence) and a policy file instead of code.
- **Nothing is executed.** Decisions are only recorded. Next: real, audited tools behind the approval.
- **No authentication.** Local use only; the decision does not record who decided. Next: login and per-user audit.
- **One worker, CPU inference.** Runs queue. Next: GPU or a remote model server and more workers.
- **Dev setup.** The UI uses the Vite dev server; Redis history of a run expires after 24 h; the list shows the latest 50 runs.
- **Memory is tuned on demo data.** The similarity threshold for recalled incidents (0.6) was chosen on the fictional data only.

## License

[MIT](LICENSE), copyright 2026 itsmerizzi.
