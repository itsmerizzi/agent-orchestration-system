import json
import threading
import time
import uuid

from langchain_core.messages import AIMessage

from app import events, runs, tasks
from test_api import CHECKOUT, client  # noqa: F401  (client is a fixture)
from test_graph import fake

CALL = AIMessage(content="", tool_calls=[{"name": "get_alert", "args": {"alert_id": 123}, "id": "1"}])


def use_models(monkeypatch, logs):
    """Fake models in the order execute() creates them: supervisor, worker, logs, runbooks."""
    models = iter([fake("logs"), fake(), logs, fake(), fake(), fake(), fake(), fake()])  # second set: a resume
    monkeypatch.setattr(runs, "make_llm", lambda _model: next(models))


def parse(body: str) -> list[dict]:
    return [e for e in (json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")) if "type" in e]  # drops the end marker


def test_events_are_published_in_order(client, monkeypatch):
    use_models(monkeypatch, fake(CALL, "Pool exhausted.", "none"))
    rid = client.post("/runs", json=CHECKOUT).json()["id"]
    got = [e for _, e in events.read(rid, "0", 100)]
    summary = [(e["type"], e.get("status") or e.get("name")) for e in got]
    assert summary == [
        ("status", "QUEUED"),
        ("status", "RUNNING"),
        ("agent", "supervisor"),
        ("agent", "logs"),
        ("tool", "get_alert"),
        ("agent", "propose"),
        ("status", "DONE"),
    ]
    assert got[4]["args"] == {"alert_id": 123} and all("ts" in e for e in got)


def test_sse_streams_live_events_and_ends_on_final_state(client):
    rid = str(uuid.uuid4())
    runs.create(rid, "q")

    def worker():  # connects first, events arrive afterwards
        time.sleep(0.5)
        runs.update(rid, status="RUNNING")
        events.publish(rid, "agent", name="supervisor")
        events.publish(rid, "tool", name="get_alert", args={"alert_id": 123})
        runs.update(rid, status="DONE", answer="x")

    t = threading.Thread(target=worker)
    t.start()
    r = client.get(f"/runs/{rid}/events")
    t.join()
    assert r.headers["content-type"].startswith("text/event-stream")
    seen = [(e["type"], e.get("status") or e.get("name")) for e in parse(r.text)]
    assert seen == [("status", "QUEUED"), ("status", "RUNNING"), ("agent", "supervisor"), ("tool", "get_alert"), ("status", "DONE")]
    assert r.text.endswith("event: end\ndata: {}\n\n")


def test_finished_run_replays_its_whole_history_and_the_stream_ends(client, monkeypatch):
    use_models(monkeypatch, fake(CALL, "Pool exhausted.", "none"))
    rid = client.post("/runs", json=CHECKOUT).json()["id"]  # already DONE
    seen = [(e["type"], e.get("status") or e.get("name")) for e in parse(client.get(f"/runs/{rid}/events").text)]
    assert seen[0] == ("status", "QUEUED") and ("tool", "get_alert") in seen and seen[-1] == ("status", "DONE")
    assert client.get(f"/runs/{uuid.uuid4()}/events").status_code == 404


def test_history_keeps_the_pause_and_the_decision_after_the_resume(client):
    client.replies["proposal"] = "restart checkout-api"
    rid = client.post("/runs", json=CHECKOUT).json()["id"]
    pending = client.get("/runs", params={"status": "WAITING_HUMAN"}).json()
    assert [r["id"] for r in pending] == [rid] and pending[0]["expires_at"]
    client.post(f"/runs/{rid}/resume", json={"decision": "approve", "note": "off-peak"})
    assert [r["id"] for r in client.get("/runs", params={"status": "WAITING_HUMAN"}).json()] == []
    got = parse(client.get(f"/runs/{rid}/events").text)
    statuses = [e["status"] for e in got if e["type"] == "status"]
    assert statuses == ["QUEUED", "RUNNING", "WAITING_HUMAN", "QUEUED", "RUNNING", "DONE"]
    decision = next(e for e in got if e["type"] == "decision")
    assert (decision["status"], decision["note"]) == ("approved", "off-peak") and decision["decided_at"]


def test_looping_model_hits_the_step_limit_and_escalates(client, monkeypatch):
    monkeypatch.setenv("MAX_STEPS", "3")
    use_models(monkeypatch, fake(CALL, CALL, CALL))  # a 4th model call would raise: the loop is cut off
    rid = client.post("/runs", json=CHECKOUT).json()["id"]
    run = client.get(f"/runs/{rid}").json()
    assert run["status"] == "WAITING_HUMAN" and "step limit reached (3 model calls)" in run["escalation"]["reason"]
    assert client.post(f"/runs/{rid}/resume", json={"decision": "reject", "note": "looping"}).status_code == 202
    run = client.get(f"/runs/{rid}").json()
    assert run["status"] == "DONE" and "human decision: rejected" in run["answer"]


def test_unanswered_escalation_expires_and_cannot_be_resumed(client, monkeypatch):
    monkeypatch.setenv("ESCALATION_TTL_SECONDS", "0")
    client.replies["proposal"] = "restart checkout-api"
    rid = client.post("/runs", json=CHECKOUT).json()["id"]
    assert client.post(f"/runs/{rid}/resume", json={"decision": "approve"}).status_code == 409  # deadline already passed
    runs.expire_due()
    run = client.get(f"/runs/{rid}").json()
    assert run["status"] == "EXPIRED" and run["decision"]["status"] == "expired"
    assert client.post(f"/runs/{rid}/resume", json={"decision": "approve"}).status_code == 409
    assert [e["status"] for _, e in events.read(rid, "0", 100) if e["type"] == "status"][-1] == "EXPIRED"


def test_transient_error_is_retried(client, monkeypatch):
    real, attempts = runs.make_llm, []

    def make_llm(model):
        attempts.append(model)
        if len(attempts) <= 2:  # the first two attempts fail before any model is built
            raise ConnectionError("ollama not reachable")
        return real(model)

    client.replies["proposal"] = "none"
    monkeypatch.setattr(runs, "make_llm", make_llm)
    rid = client.post("/runs", json=CHECKOUT).json()["id"]
    assert client.get(f"/runs/{rid}").json()["status"] == "DONE"
    assert len(attempts) > 2


def test_transient_error_gives_up_after_max_retries(client, monkeypatch):
    attempts = []
    monkeypatch.setattr(runs, "make_llm", lambda m: attempts.append(m) or (_ for _ in ()).throw(ConnectionError("down")))
    rid = client.post("/runs", json=CHECKOUT).json()["id"]
    run = client.get(f"/runs/{rid}").json()
    assert run["status"] == "FAILED" and "gave up after 3 retries" in run["error"]
    assert len(attempts) == 1 + tasks.start_run.max_retries


def test_logic_error_is_not_retried(client, monkeypatch):
    attempts = []
    monkeypatch.setattr(runs, "make_llm", lambda m: attempts.append(m) or (_ for _ in ()).throw(ValueError("bug")))
    rid = client.post("/runs", json=CHECKOUT).json()["id"]
    assert client.get(f"/runs/{rid}").json()["status"] == "FAILED" and len(attempts) == 1


