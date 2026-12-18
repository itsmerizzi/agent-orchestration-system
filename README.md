# Agent Orchestration System

A multi-agent system built with Python and LangGraph: a supervisor agent delegates work to specialized worker agents that call tools, keeps persistent memory (PostgreSQL for run state, ChromaDB for long-term semantic memory), runs agent jobs in the background with Redis and Celery, and pauses to escalate to a human when it should not decide alone. Models run locally with Ollama and are configurable per agent. A React UI lets you start runs, watch progress, and answer escalations. Everything runs locally with Docker Compose.

The demo use case is incident triage (DevOps) on fictional alerts, logs and runbooks.

Status: stage 10 (supervisor + logs agent with database tools + runbooks agent + general worker, conversations persisted in PostgreSQL, human escalation by CLI, long-term memory in ChromaDB, background runs with an HTTP API, Redis and Celery, live progress events, step limit, retries and expiry, React UI to start runs, watch them live and answer escalations, automated tests with a fake LLM, an evaluation with the real model, structured JSON logs)

## Run it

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

# Tests (no Ollama needed; they start PostgreSQL and use a throwaway seeded database); evaluation: see "Quality" below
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

`api` (FastAPI, host port 8765) only stores the run and queues a job in `redis`; the `worker` (Celery, concurrency 1) runs the same graph, PostgreSQL checkpointer and Chroma memory as the CLI. Run records live in the `runs` table (created on API start) with the states `QUEUED`, `RUNNING`, `WAITING_HUMAN`, `DONE`, `FAILED` and `EXPIRED`. The run id is the LangGraph thread id.

```sh
docker compose up -d api worker      # also starts ollama, postgres, chroma and redis
curl -X POST localhost:8765/runs -H 'content-type: application/json' -d '{"question": "what is wrong with alert 123? ..."}'
# -> {"id":"<id>","status":"QUEUED"}   (HTTP 202, returns at once)
curl localhost:8765/runs/<id>        # status, step (graph node that finished last), answer when DONE, escalation when WAITING_HUMAN
curl -X POST localhost:8765/runs/<id>/resume -H 'content-type: application/json' -d '{"decision": "approve", "note": "off-peak window"}'   # or "reject"
```

When the graph hits `interrupt()` the task ends, the run becomes `WAITING_HUMAN` and the worker is free (`docker compose exec worker celery -A app.tasks inspect active` is empty). `resume` queues a second task that continues from the checkpoint. A resume of a run that is not waiting gives 409, an unknown id gives 404. The CLI still works and uses the same checkpoints, but it does not create `runs` rows.

### Progress events, step limit, retries and expiry (stage 7)

`GET /runs/{id}/events` is a Server-Sent Events stream. The Celery task publishes events to a Redis stream per run (`status` changes, `agent` = a graph node started, `tool` = a tool was called with its arguments, `decision` = a human answered, stage 9), each with a UTC timestamp. Since stage 9 the stream first replays the run's whole history from the start (including earlier pauses and resumes), then follows new events. It ends with an `end` event when the run is in `DONE`, `FAILED`, `EXPIRED` or `WAITING_HUMAN` (reconnect after a resume), with a `: keepalive` comment every 15 s of silence. The Redis stream expires 24 h after its last event; for older runs only the current status is sent.

```sh
curl -N localhost:8765/runs/<id>/events
```

- Step limit: a tool agent (logs, runbooks) may make at most `MAX_STEPS` model calls per question (default 5, env var of the `worker`). Hitting it does not fail the run: it pauses as `WAITING_HUMAN` with the reason `step limit reached ...`, and approve or reject (with a note) only records the human's decision in the answer.
- Timeouts: every model call has a client timeout of `MODEL_TIMEOUT_SECONDS` (default 300, generous for CPU inference).
- Retries: a transient error (Ollama not reachable, model call timed out, database connection lost) puts the run back to `QUEUED` and Celery retries the task up to 3 times with 5 s, 10 s, 20 s backoff, then the run is `FAILED` (`gave up after 3 retries`). Any other error is a logic error: `FAILED` at once, no retry.
- Expiry: a run that enters `WAITING_HUMAN` gets a deadline of `ESCALATION_TTL_SECONDS` (default 3600; env var read by `api` and `worker`). After it the API turns the run into `EXPIRED` (decision `expired`, the action is not taken) and `resume` returns 409. For a demo: `ESCALATION_TTL_SECONDS=30 docker compose up -d api worker`.

Known limits: the step limit counts model calls of one tool agent, not the whole run; a retry of a run that failed half way restarts the graph from the start of the question (the conversation may then hold the question twice); the expiry is only recorded in `runs`, the paused checkpoint stays in PostgreSQL (so the CLI `--pending` still lists it); an SSE client may see the current `RUNNING` status twice right after connecting; one worker with concurrency 1 because the CPU-only model is the bottleneck, so runs queue; the first run after the model was unloaded is slow while Ollama loads it (minutes when RAM is short); the API has no authentication.

## Web UI (stages 8 and 9)

React + TypeScript (Vite, Tailwind CSS) in `frontend/`, served by the Vite dev server in the `frontend` container. The browser only talks to that server; it proxies `/api/*` to the `api` service, so no CORS setup is needed.

```sh
docker compose up -d frontend worker   # also starts api, ollama, postgres, chroma and redis
# open http://localhost:5173
docker compose run --rm --no-deps frontend npm test   # frontend tests (Vitest + Testing Library)
```

- Home: a form to start a run (`POST /runs`) and the list of runs, newest first (`GET /runs`, polled every 3 s).
- Pending queue (stage 9, home page): runs in `WAITING_HUMAN` (`GET /runs?status=WAITING_HUMAN`, polled every 3 s) with the proposed action and service, the reason, the summary and a countdown to the deadline.
- Run page (`#/runs/<id>`): the timeline from the SSE endpoint (status changes, which agent started, which tool was called with which arguments, the human decision) and the final report when the run is `DONE`. A finished run opened later shows its whole timeline.
- Answering an escalation (stage 9): on the page of a `WAITING_HUMAN` run, **Approve** or **Reject** with an optional note call `POST /runs/<id>/resume`; the page reconnects to the stream and shows `QUEUED`, `RUNNING` and `DONE` with the final report, and the decision (status, note, time) stays visible on the page and in the timeline. If the run was already decided or expired (409) the page says so and reloads the run; an `EXPIRED` run is shown as closed. There is no "edit the proposed action" option, by decision of the owner. The API has no authentication, so the decision does not record who decided.

| New alert | Live timeline | Waiting for a human (read-only, stage 8) | Final report |
| --- | --- | --- | --- |
| ![form](docs/screenshots/01-new-alert-form.png) | ![timeline](docs/screenshots/02-live-timeline.png) | ![waiting](docs/screenshots/03-waiting-human-read-only.png) | ![done](docs/screenshots/04-done-final-report.png) |

Stage 9 (real model, driven only through the browser):

| Pending queue | Decision form | Approved, final report | Rejected, final report |
| --- | --- | --- | --- |
| ![queue](docs/screenshots/05-pending-queue.png) | ![form](docs/screenshots/06-decision-form.png) | ![approved](docs/screenshots/07-approved-final-report.png) | ![rejected](docs/screenshots/08-rejected-final-report.png) |

Known limits: the Redis history of a run expires 24 h after its last event; a page opened while a run is queued replays the history and follows it (a transient error retry can add a few extra status lines); the dev server is used (no production build or nginx image); the list shows the latest 50 runs; the pending queue and run list are polled every 3 s, not streamed.

## Quality: tests, evaluation, logs (stage 10)

```sh
docker compose run --rm tests   # fake LLM, no Ollama needed; graph flow, escalation rules, pause/resume, API, events, logs
docker compose run --rm eval    # real model; needs `ollama pull` done (see above); takes a few minutes on CPU
```

**Evaluation.** `data/eval_cases.yaml` holds 11 cases (question, expected agent, whether the run should pause for a human): critical and standard services, restart, rollback and scale-up proposals, investigations, how-to questions and general questions. `eval` runs each in its own thread (`eval-<case>-<suffix>`), without the API, UI or Celery, and without the incident memory (so results do not depend on earlier demo runs). Its checkpoints are deleted afterwards, so no paused eval run stays in `--pending`. It prints per-case expected vs actual agent and escalation with seconds, then the totals. The cases are not tuned: the prompts were not changed to fit them.

Latest result (`qwen3:4b-instruct-2507-q4_K_M` for every agent, CPU only):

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

The one miss: for `investigate-critical-restart` the logs agent proposed `none checkout-api` instead of a restart, so the rule never fired. The escalation rule itself is deterministic and covered by the tests; what varies is the model's proposal. With 11 cases and a 4B model, one run is a rough signal, not a benchmark, and results vary between runs.

**Structured logs.** The CLI, the worker and the API write one JSON object per line on stderr (`app/logs.py`, standard library): `ts`, `level`, `logger`, `run_id` (the thread id), `event` and event fields. Every graph node logs `event: "node"` with `node`, `outcome` (`done`, `paused` or `error`) and `duration_ms`; tool calls and results, proposed actions, escalations, run status changes (`event: "status"`) and the run duration (`run_executed`) are logged too. Example: `docker compose logs worker | grep '"run_id": "<id>"'`. Uvicorn's own access lines keep their plain format.

To change the model, edit `config/agents.yaml` (one model per agent), pull the new model with `ollama pull`, and run again. No rebuild is needed.
