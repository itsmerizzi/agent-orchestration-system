"""Stage 10: gaps in the fake-LLM tests (routing fallback, escalation edge cases, pause/resume), pending list and structured logs."""
import json
import logging
import os
import uuid

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command

from app import logs
from app.graph import build_graph
from app.main import pending
from test_escalation import resume, run, start
from test_graph import fake


def test_unknown_supervisor_reply_falls_back_to_worker():
    graph = build_graph(fake("I am not sure"), fake("General answer."), fake())
    result = graph.invoke({"question": "anything"})
    assert result["next"] == "worker" and result["answer"] == "General answer."


def test_unknown_service_does_not_escalate():
    _, result = start("restart ghost-service")  # not in the database, so no tier: the rule does not fire
    assert "__interrupt__" not in result


def test_proposal_without_a_service_ends_without_escalation():
    _, result = start("restart")
    assert "__interrupt__" not in result and result["answer"] == "Pool exhausted."


def test_pause_survives_a_new_connection_and_is_listed_until_resumed():
    tid, _ = start("rollback payments-db")

    def listed():
        with PostgresSaver.from_conn_string(os.environ["DATABASE_URL"]) as saver:
            return pending(build_graph(fake(), fake(), fake(), checkpointer=saver), saver)

    assert listed()[tid]["reason"] == "rollback on critical service payments-db"
    resume(tid, "approved")
    assert tid not in listed()


def test_resumed_thread_cannot_be_decided_twice():
    tid, _ = start("restart checkout-api")
    first = resume(tid, "approved", "ok")
    # a second resume of a finished thread starts no new work and leaves the report unchanged
    second = run(tid, (fake(), fake(), fake()), Command(resume={"status": "rejected", "note": "late"}))
    assert second["answer"] == first["answer"] and "late" not in second["answer"]


def test_node_logs_are_json_lines_with_run_id_and_timing(caplog, capsys):
    logs.setup()
    tid = str(uuid.uuid4())
    run(tid, (fake("worker"), fake("Answer."), fake()), {"question": "q"})
    lines = [json.loads(line) for line in capsys.readouterr().err.splitlines() if line.startswith("{")]
    nodes = [line for line in lines if line["event"] == "node"]
    assert [n["node"] for n in nodes] == ["supervisor", "worker"]
    assert all(n["run_id"] == tid and n["outcome"] == "done" and n["duration_ms"] >= 0 for n in nodes)


def test_paused_node_is_logged_as_paused_not_error(capsys):
    logs.setup()
    tid, _ = start("restart checkout-api")
    lines = [json.loads(line) for line in capsys.readouterr().err.splitlines() if line.startswith("{")]
    escalate = [line for line in lines if line.get("node") == "escalate"]
    assert escalate and escalate[-1]["outcome"] == "paused" and escalate[-1]["run_id"] == tid
    logging.getLogger().handlers.clear()
