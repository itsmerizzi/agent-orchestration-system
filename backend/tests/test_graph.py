import json

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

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
    graph = build_graph(fake("logs"), fake(), fake(call, "Pool exhausted."))
    result = graph.invoke({"question": "what is wrong with alert 123?"})
    assert result["next"] == "logs"
    assert result["answer"] == "Pool exhausted."
    assert "tool call: get_alert({'alert_id': 123})" in caplog.text
    assert "5xx error rate" in caplog.text  # real row from the seeded DB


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
