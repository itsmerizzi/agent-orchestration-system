"""Run records in PostgreSQL and the code that drives the graph for one run (used by the Celery tasks)."""
import logging
import os
import time
from datetime import datetime, timedelta, timezone

import httpx
import psycopg
from psycopg.types.json import Jsonb
import yaml
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command
from psycopg.rows import dict_row

from app import events, memory
from app.graph import MAX_TOOL_STEPS, build_graph
from app.logs import event, run_id_var
from app.main import make_llm

log = logging.getLogger("runs")

# QUEUED -> RUNNING -> DONE, or RUNNING -> WAITING_HUMAN -> QUEUED (resume) -> RUNNING -> DONE; FAILED on any error.
# WAITING_HUMAN -> EXPIRED when nobody answers before expires_at. A transient error sends RUNNING back to QUEUED (retry).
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
    updated_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz  -- deadline for a human answer while WAITING_HUMAN
)
"""
# runs tables created before stage 7 lack the column
MIGRATE = "ALTER TABLE runs ADD COLUMN IF NOT EXISTS expires_at timestamptz"
# a model that is unreachable or too slow may work later; anything else is a logic error and is not retried
TRANSIENT = (ConnectionError, httpx.TransportError, psycopg.OperationalError)


def _connect():
    return psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row, autocommit=True)


def setup() -> None:
    with _connect() as conn:
        conn.execute(SCHEMA)
        conn.execute(MIGRATE)


def create(run_id: str, question: str) -> None:
    with _connect() as conn:
        conn.execute("INSERT INTO runs (id, question, status) VALUES (%s, %s, 'QUEUED')", (run_id, question))
    events.publish(run_id, "status", status="QUEUED")  # first line of the run's history


def list_recent(limit: int = 50, status: str | None = None) -> list[dict]:
    with _connect() as conn:
        return conn.execute(
            "SELECT * FROM runs WHERE (%s::text IS NULL OR status = %s) ORDER BY created_at DESC LIMIT %s", (status, status, limit)
        ).fetchall()


def get(run_id: str) -> dict | None:
    with _connect() as conn:
        return conn.execute("SELECT * FROM runs WHERE id = %s", (run_id,)).fetchone()


def update(run_id: str, **fields) -> None:
    sets = ", ".join(f"{k} = %s" for k in fields) + ", updated_at = now()"
    with _connect() as conn:
        conn.execute(f"UPDATE runs SET {sets} WHERE id = %s", (*fields.values(), run_id))
    if "status" in fields:  # every status change is also a progress event
        events.publish(run_id, "status", status=fields["status"])


def claim_resume(run_id: str, decision: dict) -> bool:
    """Atomically WAITING_HUMAN -> QUEUED, so two resume calls cannot both win. False once the deadline passed."""
    with _connect() as conn:
        row = conn.execute(
            "UPDATE runs SET status = 'QUEUED', decision = %s::jsonb, updated_at = now() "
            "WHERE id = %s AND status = 'WAITING_HUMAN' AND expires_at > now() RETURNING id",
            (Jsonb(decision), run_id),
        ).fetchone()
    if row:
        events.publish(run_id, "decision", **decision)  # the decision stays in the run's history
        events.publish(run_id, "status", status="QUEUED")
    return row is not None


def expire_due() -> None:
    """WAITING_HUMAN runs past their deadline become EXPIRED; the safe default is that the action is not taken."""
    decision = {"status": "expired", "note": "no human answered in time; action not taken", "decided_at": datetime.now(timezone.utc).isoformat()}
    with _connect() as conn:
        rows = conn.execute(
            "UPDATE runs SET status = 'EXPIRED', decision = %s::jsonb, updated_at = now() "
            "WHERE status = 'WAITING_HUMAN' AND expires_at <= now() RETURNING id",
            (Jsonb(decision),),
        ).fetchall()
    for r in rows:
        events.publish(r["id"], "status", status="EXPIRED")


def execute(run_id: str, resume: bool = False) -> None:
    """Run (or resume) the graph for a run and record the outcome. Called by a Celery task."""
    run_id_var.set(run_id)
    start = time.monotonic()
    run = get(run_id)
    update(run_id, status="RUNNING", escalation=None, error=None, expires_at=None)
    try:
        with open(os.environ.get("AGENTS_CONFIG", "/app/config/agents.yaml")) as f:
            config = yaml.safe_load(f)
        llms = [make_llm(config[a]["model"]) for a in ("supervisor", "worker", "logs")]
        with PostgresSaver.from_conn_string(os.environ["DATABASE_URL"]) as saver:
            saver.setup()
            graph = build_graph(*llms, checkpointer=saver, runbooks_llm=make_llm(config["runbooks"]["model"]), memory=memory, max_steps=int(os.environ.get("MAX_STEPS", MAX_TOOL_STEPS)))
            cfg = {"configurable": {"thread_id": run_id}}
            inp = Command(resume=run["decision"]) if resume else {"question": run["question"]}
            # "tasks": a graph node started / finished; "custom": tool calls written by the agents
            for mode, chunk in graph.stream(inp, cfg, stream_mode=["tasks", "custom"]):
                if mode == "custom":
                    events.publish(run_id, "tool", **chunk)
                elif "result" not in chunk:
                    events.publish(run_id, "agent", name=chunk["name"])
                elif not chunk["interrupts"]:
                    update(run_id, step=chunk["name"])
            state = graph.get_state(cfg)
        interrupts = [i.value for t in state.tasks for i in t.interrupts]
        if interrupts:  # paused: the worker is free from here on, the checkpoint is in PostgreSQL
            ttl = float(os.environ.get("ESCALATION_TTL_SECONDS", 3600))
            expires = datetime.now(timezone.utc) + timedelta(seconds=ttl)
            update(run_id, status="WAITING_HUMAN", escalation=Jsonb(interrupts[0]), expires_at=expires)
        else:
            update(run_id, status="DONE", answer=state.values["answer"])
        event(log, "run_executed", resume=resume, duration_ms=round((time.monotonic() - start) * 1000))
    except TRANSIENT:
        raise  # the Celery task decides whether to retry
    except Exception as e:
        log.exception("run_failed")
        update(run_id, status="FAILED", error=f"{type(e).__name__}: {e}")
