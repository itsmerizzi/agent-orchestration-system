from app import runs
from test_graph import fake


def test_each_agent_gets_the_model_named_in_its_config_entry(monkeypatch, tmp_path):
    config = tmp_path / "agents.yaml"
    config.write_text("".join(f"{a}:\n  model: model-for-{a}\n" for a in ("supervisor", "worker", "logs", "runbooks")))
    monkeypatch.setenv("AGENTS_CONFIG", str(config))
    monkeypatch.setattr(runs, "memory", None)
    asked = []

    def make_llm(model):
        asked.append(model)
        # the supervisor model routes to the worker, the worker model answers
        return fake("worker") if model == "model-for-supervisor" else fake("answer from " + model)

    monkeypatch.setattr(runs, "make_llm", make_llm)
    seen = {}
    monkeypatch.setattr(runs, "update", lambda _id, **f: seen.update(f))
    monkeypatch.setattr(runs, "get", lambda _id: {"question": "what is a probe?", "decision": None})
    monkeypatch.setattr(runs.events, "publish", lambda *a, **k: None)
    runs.execute("model-config-test")
    assert sorted(asked) == sorted(f"model-for-{a}" for a in ("supervisor", "worker", "logs", "runbooks"))
    assert seen["status"] == "DONE" and seen["answer"] == "answer from model-for-worker"
