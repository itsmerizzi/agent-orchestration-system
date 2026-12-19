import json
import os
import uuid
from typing import ClassVar

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langgraph.checkpoint.postgres import PostgresSaver

from app.graph import build_graph
from app.tools import get_alert, get_service_status, search_logs


class FakeChat(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


def fake(*replies) -> FakeChat:
    return FakeChat(messages=iter(r if isinstance(r, AIMessage) else AIMessage(content=r) for r in replies))


def test_supervisor_delegates_to_worker():
    graph = build_graph(fake("thinking...</think>worker"), fake("thinking...</think>Restart the pod."), fake())
    result = graph.invoke({"question": "checkout-api has 5xx errors"})
    assert result["next"] == "worker"
    assert result["answer"] == "Restart the pod."


def test_supervisor_delegates_to_logs_and_tool_is_called(caplog):
    caplog.set_level("INFO")
    call = AIMessage(content="", tool_calls=[{"name": "get_alert", "args": {"alert_id": 123}, "id": "1"}])
    graph = build_graph(fake("logs"), fake(), fake(call, "Pool exhausted.", "none"))
    result = graph.invoke({"question": "what is wrong with alert 123?"})
    assert result["next"] == "logs"
    assert result["answer"] == "Pool exhausted."
    calls = [r for r in caplog.records if r.getMessage() == "tool_call"]
    assert calls[0].fields == {"tool": "get_alert", "args": {"alert_id": 123}}
    assert any("5xx error rate" in r.fields.get("result", "") for r in caplog.records if hasattr(r, "fields"))  # real row from the seeded DB


def test_get_alert():
    row = json.loads(get_alert.invoke({"alert_id": 123}))[0]
    assert row["service"] == "checkout-api" and row["status"] == "firing"
    assert get_alert.invoke({"alert_id": 999}) == '"alert not found"'


def test_get_service_status():
    row = json.loads(get_service_status.invoke({"service": "email-worker"}))[0]
    assert row["status"] == "down" and row["tier"] == "standard"


def test_search_logs_filters_and_is_parameterized():
    rows = json.loads(search_logs.invoke({"service": "checkout-api", "query": "timeout"}))
    assert len(rows) == 3 and all("timeout" in r["message"] for r in rows)
    # a classic injection string is just text to match, not SQL
    assert json.loads(search_logs.invoke({"service": "checkout-api", "query": "'; DROP TABLE logs;--"})) == []
    assert len(json.loads(search_logs.invoke({"service": "checkout-api", "query": ""}))) == 6


class RecordingChat(FakeChat):
    seen: ClassVar[list] = []

    def _generate(self, messages, *args, **kwargs):
        RecordingChat.seen.append([m.content for m in messages])
        return super()._generate(messages, *args, **kwargs)


def turn(thread_id, question, supervisor, worker, logs):
    """One question on a thread, with a brand new checkpointer connection and graph each time."""
    with PostgresSaver.from_conn_string(os.environ["DATABASE_URL"]) as saver:
        saver.setup()
        graph = build_graph(supervisor, worker, logs, checkpointer=saver)
        return graph.invoke({"question": question}, {"configurable": {"thread_id": thread_id}})


def test_history_survives_new_graph_and_connection_on_same_thread():
    tid = str(uuid.uuid4())
    turn(tid, "what is wrong with alert 123?", fake("logs"), fake(), fake("Pool exhausted.", "none"))
    RecordingChat.seen.clear()
    result = turn(tid, "which deploy caused it?", fake("logs"), fake(), RecordingChat(messages=iter([AIMessage("Deploy 42."), AIMessage("none")])))
    assert [m.content for m in result["messages"]] == [
        "what is wrong with alert 123?",
        "Pool exhausted.",
        "which deploy caused it?",
        "Deploy 42.",
    ]
    # the model of the second turn was shown the first turn
    assert "what is wrong with alert 123?" in RecordingChat.seen[0] and "Pool exhausted." in RecordingChat.seen[0]


def test_threads_are_separate():
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    turn(a, "question A", fake("worker"), fake("answer A"), fake())
    result = turn(b, "question B", fake("worker"), fake("answer B"), fake())
    assert [m.content for m in result["messages"]] == ["question B", "answer B"]
