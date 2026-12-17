import pathlib
import os
import uuid

import chromadb
import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command

from app import memory
from app.graph import build_graph
from test_graph import RecordingChat, fake

RUNBOOKS = pathlib.Path(__file__).parents[2] / "data" / "runbooks"
if not RUNBOOKS.exists():
    RUNBOOKS = pathlib.Path("/app/data/runbooks")


@pytest.fixture(autouse=True)
def chroma():
    """In-memory Chroma (default embedding function, no service needed), emptied around each test."""
    c = chromadb.EphemeralClient()
    for col in c.list_collections():
        c.delete_collection(col.name)
    memory.set_client(c)
    yield c
    memory.set_client(None)


def test_indexing_is_idempotent(chroma):
    n = memory.index_runbooks(RUNBOOKS)
    assert n >= 4
    memory.index_runbooks(RUNBOOKS)
    assert chroma.get_collection("runbooks").count() == n


def test_search_returns_the_right_runbook():
    memory.index_runbooks(RUNBOOKS)
    assert "connection pool" in memory.search_runbooks.invoke({"query": "timeout acquiring database connection, 5xx"}).splitlines()[0].lower()
    assert "crashloopbackoff" in memory.search_runbooks.invoke({"query": "container keeps restarting, killed by the kernel"}).splitlines()[0].lower()


def test_saved_incident_is_recalled_for_a_similar_alert_only():
    memory.save_incident("t1", "what is wrong with alert 123?", "checkout-api 5xx: database connection pool exhausted after a deploy", "rollback checkout-api", "approved", "off-peak window")
    memory.save_incident("t1", "what is wrong with alert 123?", "checkout-api 5xx: database connection pool exhausted after a deploy", "rollback checkout-api", "approved", "off-peak window")  # same thread: one entry
    found = memory.recall_similar_incidents("checkout-api returns 500 errors, timeout acquiring database connection")
    assert len(found) == 1 and "rollback checkout-api" in found[0] and "approved" in found[0] and "off-peak window" in found[0]
    assert memory.recall_similar_incidents("how do I rotate the TLS certificates of the ingress?") == []


def test_incident_with_human_decision_is_saved_and_cited_to_the_supervisor():
    tid = str(uuid.uuid4())

    llms = (fake("logs"), fake(), fake("Database connection pool exhausted, timeout acquiring connection.", "restart checkout-api"))

    with PostgresSaver.from_conn_string(os.environ["DATABASE_URL"]) as saver:
        saver.setup()
        cfg = {"configurable": {"thread_id": tid}}
        g = build_graph(*llms, checkpointer=saver, memory=memory)
        assert "__interrupt__" in g.invoke({"question": "what is wrong with alert 123?"}, cfg)

        g = build_graph(fake(), fake(), fake(), checkpointer=saver, memory=memory)
        g.invoke(Command(resume={"status": "approved", "note": "off-peak window"}), cfg)

    # a new, similar alert on a new thread: the supervisor prompt carries the past incident
    RecordingChat.seen.clear()
    sup = RecordingChat(messages=iter([AIMessage("worker")]))
    result = build_graph(sup, fake("ok"), fake(), memory=memory).invoke(
        {"question": "checkout-api 5xx errors, timeout acquiring database connection"}
    )
    prompt = RecordingChat.seen[0][0]
    assert "Similar past incidents" in prompt and "restart checkout-api" in prompt and "off-peak window" in prompt
    assert result["recalled"] and "off-peak window" in result["recalled"][0]


def test_supervisor_routes_to_runbooks_agent_that_searches():
    memory.index_runbooks(RUNBOOKS)
    call = AIMessage(content="", tool_calls=[{"name": "search_runbooks", "args": {"query": "CrashLoopBackOff"}, "id": "1"}])
    result = build_graph(fake("runbooks"), fake(), fake(), runbooks_llm=fake(call, "Raise the memory limit (CrashLoopBackOff runbook).")).invoke(
        {"question": "how do I handle a CrashLoopBackOff?"}
    )
    assert result["next"] == "runbooks" and "memory limit" in result["answer"]
    assert any("CrashLoopBackOff" in m.content and "Steps" in m.content for m in result["messages"] if m.type == "tool")
