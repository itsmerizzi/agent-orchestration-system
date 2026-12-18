"""Run records in PostgreSQL and the code that drives the graph for one run (used by the Celery tasks)."""
import logging
import os

import psycopg
from psycopg.types.json import Jsonb
import yaml
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command
from psycopg.rows import dict_row

from app import memory
from app.graph import build_graph
from app.main import make_llm

log = logging.getLogger("runs")

# QUEUED -> RUNNING -> DONE, or RUNNING -> WAITING_HUMAN -> QUEUED (resume) -> RUNNING -> DONE; FAILED on any error.
# EXPIRED (plan section 7) is stage 7 work.
SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id text PRIMARY KEY,  -- also the LangGraph thread_id
    question text NOT NULL,
    status text NOT NULL,
    step text,  -- the graph node that finished last
    answer text,
    escalation jsonb,  -- the pending interrupt payload while WAITING_HUMAN
    decision jsonb,  -- {"status": "approved" | "rejected", "note": ...} once a human answered
    error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
)
"""


def _connect():
    return psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row, autocommit=True)


def setup() -> None:
    with _connect() as conn:
        conn.execute(SCHEMA)


def create(run_id: str, question: str) -> None:
    with _connect() as conn:
        conn.execute("INSERT INTO runs (id, question, status) VALUES (%s, %s, 'QUEUED')", (run_id, question))


def get(run_id: str) -> dict | None:
    with _connect() as conn:
        return conn.execute("SELECT * FROM runs WHERE id = %s", (run_id,)).fetchone()


def update(run_id: str, **fields) -> None:
    sets = ", ".join(f"{k} = %s" for k in fields) + ", updated_at = now()"
    with _connect() as conn:
        conn.execute(f"UPDATE runs SET {sets} WHERE id = %s", (*fields.values(), run_id))


def claim_resume(run_id: str, decision: dict) -> bool:
    """Atomically WAITING_HUMAN -> QUEUED, so two resume calls cannot both win."""
    with _connect() as conn:
        row = conn.execute(
            "UPDATE runs SET status = 'QUEUED', decision = %s::jsonb, updated_at = now() "
            "WHERE id = %s AND status = 'WAITING_HUMAN' RETURNING id",
            (Jsonb(decision), run_id),
        ).fetchone()
    return row is not None


def execute(run_id: str, resume: bool = False) -> None:
    """Run (or resume) the graph for a run and record the outcome. Called by a Celery task."""
    run = get(run_id)
    update(run_id, status="RUNNING", escalation=None, error=None)
    try:
        with open(os.environ.get("AGENTS_CONFIG", "/app/config/agents.yaml")) as f:
            config = yaml.safe_load(f)
        llms = [make_llm(config[a]["model"]) for a in ("supervisor", "worker", "logs")]
        with PostgresSaver.from_conn_string(os.environ["DATABASE_URL"]) as saver:
            saver.setup()
            graph = build_graph(*llms, checkpointer=saver, runbooks_llm=make_llm(config["runbooks"]["model"]), memory=memory)
            cfg = {"configurable": {"thread_id": run_id}}
            inp = Command(resume=run["decision"]) if resume else {"question": run["question"]}
            for chunk in graph.stream(inp, cfg, stream_mode="updates"):
                for node in chunk:
                    if node != "__interrupt__":
                        update(run_id, step=node)
            state = graph.get_state(cfg)
        interrupts = [i.value for t in state.tasks for i in t.interrupts]
        if interrupts:  # paused: the worker is free from here on, the checkpoint is in PostgreSQL
            update(run_id, status="WAITING_HUMAN", escalation=Jsonb(interrupts[0]))
        else:
            update(run_id, status="DONE", answer=state.values["answer"])
    except Exception as e:  # shortcut: no retries, any error is final; stage 7 adds retries
        log.exception("run %s failed", run_id)
        update(run_id, status="FAILED", error=f"{type(e).__name__}: {e}")
