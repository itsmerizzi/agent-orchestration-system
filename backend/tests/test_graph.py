from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from app.graph import build_graph


def fake(*replies: str) -> GenericFakeChatModel:
    return GenericFakeChatModel(messages=iter(AIMessage(content=r) for r in replies))


def test_supervisor_delegates_to_worker():
    graph = build_graph(fake("thinking...</think>worker"), fake("thinking...</think>Restart the pod."))
    result = graph.invoke({"question": "checkout-api has 5xx errors"})
    assert result["next"] == "worker"
    assert result["answer"] == "Restart the pod."
