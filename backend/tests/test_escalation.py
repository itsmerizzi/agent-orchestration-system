import os
import uuid

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command

from app.graph import build_graph
from test_graph import fake


def run(thread_id, graph_llms, inp):
    """One graph call with a brand new checkpointer connection and graph, like a new container."""
    with PostgresSaver.from_conn_string(os.environ["DATABASE_URL"]) as saver:
        saver.setup()
        graph = build_graph(*graph_llms, checkpointer=saver)
        return graph.invoke(inp, {"configurable": {"thread_id": thread_id}})


def start(proposal):
    tid = str(uuid.uuid4())
    llms = (fake("logs"), fake(), fake("Pool exhausted.", proposal))
    return tid, run(tid, llms, {"question": "what is wrong with alert 123?"})


def resume(tid, status, note=""):
    # the logs model has no replies left: resuming must not re-run the investigation
    return run(tid, (fake(), fake(), fake()), Command(resume={"status": status, "note": note}))


def test_restart_on_critical_service_pauses():
    tid, result = start("restart checkout-api")
    assert "decision" not in result  # paused before any decision
    payload = result["__interrupt__"][0].value
    assert payload["action"] == {"action": "restart", "service": "checkout-api"}
    assert "critical" in payload["reason"]


def test_rollback_on_critical_service_pauses():
    _, result = start("rollback payments-db")
    assert "__interrupt__" in result


def test_approve_resumes_and_decision_is_in_report():
    tid, _ = start("restart checkout-api")
    result = resume(tid, "approved", "go ahead, off-peak")
    assert result["answer"].startswith("Pool exhausted.")
    assert "Human decision: approved" in result["answer"] and "go ahead, off-peak" in result["answer"]
    assert "NOT taken" not in result["answer"]


def test_reject_resumes_and_action_is_not_taken():
    tid, _ = start("restart checkout-api")
    result = resume(tid, "rejected", "too risky now")
    assert "Human decision: rejected. Action NOT taken." in result["answer"] and "too risky now" in result["answer"]
    assert "approved" not in result["answer"]


def test_non_critical_service_does_not_pause():
    _, result = start("restart email-worker")
    assert "__interrupt__" not in result
    assert "No human approval required" in result["answer"]


def test_non_destructive_action_on_critical_service_does_not_pause():
    _, result = start("scale_up checkout-api")
    assert "__interrupt__" not in result
    assert "No human approval required" in result["answer"]


def test_no_action_ends_without_report_line():
    _, result = start("none")
    assert result["answer"] == "Pool exhausted."
