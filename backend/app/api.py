import asyncio
import json
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app import events, logs, runs
from app.tasks import resume_run, start_run


async def _expire_loop():
    while True:
        try:
            await asyncio.to_thread(runs.expire_due)
        except Exception:
            logging.exception("expiry sweep failed")
        await asyncio.sleep(1)


@asynccontextmanager
async def lifespan(_):
    logs.setup()
    runs.setup()  # creates the runs table on first start
    sweeper = asyncio.create_task(_expire_loop())
    yield
    sweeper.cancel()


app = FastAPI(title="Incident triage", lifespan=lifespan)


class NewRun(BaseModel):
    question: str = Field(min_length=1)


class Decision(BaseModel):
    decision: Literal["approve", "reject"]
    note: str = ""


def _view(run: dict) -> dict:
    out = {k: run[k] for k in ("id", "question", "status", "step", "created_at", "updated_at")}
    if run["status"] == "DONE":
        out["answer"] = run["answer"]
    if run["status"] == "WAITING_HUMAN":
        out["escalation"] = run["escalation"]
        out["expires_at"] = run["expires_at"]
    if run["decision"]:
        out["decision"] = run["decision"]
    if run["status"] == "FAILED":
        out["error"] = run["error"]
    return out


def _get(run_id: str) -> dict:
    run = runs.get(run_id)
    if run is None:
        raise HTTPException(404, "run not found")
    return run


@app.post("/runs", status_code=202)
def create_run(body: NewRun):
    run_id = str(uuid.uuid4())
    runs.create(run_id, body.question)
    start_run.delay(run_id)
    return {"id": run_id, "status": "QUEUED"}


@app.get("/runs")
def list_runs(status: str | None = None):
    return [_view(r) for r in runs.list_recent(status=status)]  # newest first; ?status=WAITING_HUMAN is the pending queue


@app.get("/runs/{run_id}")
def read_run(run_id: str):
    return _view(_get(run_id))


STOP = {"DONE", "FAILED", "EXPIRED", "WAITING_HUMAN"}  # the event stream ends in these states


def _sse(event: dict) -> str:
    return f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"


END = "event: end\ndata: {}\n\n"  # tells the client to close, so EventSource does not reconnect


def _stream(run_id: str):
    """Replays the run's whole history (all pauses and resumes), then follows it live until a final state."""
    status = runs.get(run_id)["status"]  # read before the history: a final state seen here is already in the replay
    after = "0"
    for after, event in events.read(run_id, after, block_ms=None):
        yield _sse(event)
    if after == "0":  # no history (expired in Redis): at least show the current status
        now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        yield _sse({"type": "status", "ts": now, "status": status})
    if status in STOP:
        yield END
        return
    while True:
        batch = events.read(run_id, after, block_ms=15000)
        for after, event in batch:
            yield _sse(event)
            if event["type"] == "status" and event["status"] in STOP:
                yield END
                return
        if not batch:
            yield ": keepalive\n\n"  # also lets the server notice a closed connection
            if runs.get(run_id)["status"] in STOP:  # safety net if a status event was missed
                yield END
                return


@app.get("/runs/{run_id}/events")
def run_events(run_id: str):
    _get(run_id)
    return StreamingResponse(_stream(run_id), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.post("/runs/{run_id}/resume", status_code=202)
def resume(run_id: str, body: Decision):
    _get(run_id)
    status = "approved" if body.decision == "approve" else "rejected"
    decided_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if not runs.claim_resume(run_id, {"status": status, "note": body.note, "decided_at": decided_at}):
        raise HTTPException(409, "run is not waiting for a human")
    resume_run.delay(run_id)
    return {"id": run_id, "status": "QUEUED"}
