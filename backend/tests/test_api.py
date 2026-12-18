import uuid

import pytest
from fastapi.testclient import TestClient

from app import api, runs, tasks
from test_graph import fake

CHECKOUT = {"question": "what is wrong with alert 123?"}


@pytest.fixture
def client(monkeypatch, tmp_path):
    """API with Celery in eager mode (tasks run inside the request) and fake models."""
    replies = {"n": -1}  # c.replies["proposal"] is what the logs model proposes

    def make_llm(_model):
        # execute() creates supervisor, worker, logs, runbooks models in this order for every graph
        replies["n"] += 1
        return [fake("logs"), fake(), fake("Pool exhausted.", replies["proposal"]), fake()][replies["n"] % 4]

    monkeypatch.setattr(runs, "make_llm", make_llm)
    monkeypatch.setattr(runs, "memory", None)  # no Chroma in these tests
    config = tmp_path / "agents.yaml"
    config.write_text("".join(f"{a}:\n  model: x\n" for a in ("supervisor", "worker", "logs", "runbooks")))
    monkeypatch.setenv("AGENTS_CONFIG", str(config))
    tasks.celery.conf.task_always_eager = True
    runs.setup()
    with TestClient(api.app) as c:
        c.replies = replies
        yield c
    tasks.celery.conf.task_always_eager = False


def test_run_reaches_done_and_is_readable(client):
    client.replies["proposal"] = "none"
    r = client.post("/runs", json=CHECKOUT)
    assert r.status_code == 202
    run = client.get(f"/runs/{r.json()['id']}").json()
    assert run["status"] == "DONE" and run["answer"] == "Pool exhausted." and run["step"] == "propose"


def test_post_returns_queued_id_before_the_worker_runs(client, monkeypatch):
    calls = []
    monkeypatch.setattr(api.start_run, "delay", lambda run_id: calls.append(run_id))  # worker not started yet
    r = client.post("/runs", json=CHECKOUT)
    assert r.json()["status"] == "QUEUED" and calls == [r.json()["id"]]
    assert client.get(f"/runs/{calls[0]}").json()["status"] == "QUEUED"
    # the worker picks it up: RUNNING while the graph executes, then DONE
    client.replies["proposal"] = "none"
    seen = []
    real_update = runs.update
    monkeypatch.setattr(runs, "update", lambda rid, **f: (seen.append(f.get("status")), real_update(rid, **f))[1])
    tasks.start_run(calls[0])
    assert seen[0] == "RUNNING" and seen[-1] == "DONE"
    assert client.get(f"/runs/{calls[0]}").json()["status"] == "DONE"


def test_pause_shows_escalation_and_resume_finishes(client):
    client.replies["proposal"] = "restart checkout-api"
    rid = client.post("/runs", json=CHECKOUT).json()["id"]
    run = client.get(f"/runs/{rid}").json()
    assert run["status"] == "WAITING_HUMAN" and "answer" not in run
    assert run["escalation"]["action"] == {"action": "restart", "service": "checkout-api"}

    r = client.post(f"/runs/{rid}/resume", json={"decision": "approve", "note": "off-peak"})
    assert r.status_code == 202
    run = client.get(f"/runs/{rid}").json()
    assert run["status"] == "DONE" and run["decision"]["status"] == "approved" and run["decision"]["note"] == "off-peak"
    assert run["decision"]["decided_at"]
    assert "Human decision: approved" in run["answer"] and "off-peak" in run["answer"]


def test_reject_is_recorded(client):
    client.replies["proposal"] = "rollback checkout-api"
    rid = client.post("/runs", json=CHECKOUT).json()["id"]
    client.post(f"/runs/{rid}/resume", json={"decision": "reject"})
    assert "Action NOT taken" in client.get(f"/runs/{rid}").json()["answer"]


def test_unknown_run_is_404(client):
    missing = str(uuid.uuid4())
    assert client.get(f"/runs/{missing}").status_code == 404
    assert client.post(f"/runs/{missing}/resume", json={"decision": "approve"}).status_code == 404


def test_resume_of_a_run_that_is_not_paused_is_rejected(client):
    client.replies["proposal"] = "none"
    rid = client.post("/runs", json=CHECKOUT).json()["id"]  # DONE
    assert client.post(f"/runs/{rid}/resume", json={"decision": "approve"}).status_code == 409


def test_second_resume_is_rejected(client):
    client.replies["proposal"] = "restart checkout-api"
    rid = client.post("/runs", json=CHECKOUT).json()["id"]
    assert client.post(f"/runs/{rid}/resume", json={"decision": "approve"}).status_code == 202
    assert client.post(f"/runs/{rid}/resume", json={"decision": "reject"}).status_code == 409


def test_invalid_decision_and_empty_question_are_422(client):
    assert client.post("/runs", json={"question": ""}).status_code == 422
    assert client.post(f"/runs/{uuid.uuid4()}/resume", json={"decision": "maybe"}).status_code == 422


def test_list_runs_is_newest_first_and_includes_the_question(client, monkeypatch):
    monkeypatch.setattr(api.start_run, "delay", lambda run_id: None)  # leave the runs QUEUED
    ids = [client.post("/runs", json={"question": f"q{i}"}).json()["id"] for i in range(3)]
    listed = client.get("/runs").json()
    assert [r["id"] for r in listed[:3]] == ids[::-1]
    assert listed[0]["question"] == "q2" and listed[0]["status"] == "QUEUED"


def test_graph_error_marks_run_failed(client, monkeypatch):
    monkeypatch.setattr(runs, "make_llm", lambda m: 1 / 0)
    rid = client.post("/runs", json=CHECKOUT).json()["id"]
    run = client.get(f"/runs/{rid}").json()
    assert run["status"] == "FAILED" and "ZeroDivisionError" in run["error"]
