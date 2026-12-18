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

from app import events, runs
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
def list_runs():
    return [_view(r) for r in runs.list_recent()]  # newest first


@app.get("/runs/{run_id}")
def read_run(run_id: str):
    return _view(_get(run_id))


STOP = {"DONE", "FAILED", "EXPIRED", "WAITING_HUMAN"}  # the event stream ends in these states


def _sse(event: dict) -> str:
    return f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"


def _stream(run_id: str):
    after = events.last_id(run_id)  # taken before reading the status, so no event falls in between
    run = runs.get(run_id)
    now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    yield _sse({"type": "status", "ts": now, "status": run["status"], "step": run["step"]})
    if run["status"] in STOP:
        return
    while True:
        batch = events.read(run_id, after, block_ms=15000)
        for after, event in batch:
            yield _sse(event)
            if event["type"] == "status" and event["status"] in STOP:
                return
        if not batch:
            yield ": keepalive\n\n"  # also lets the server notice a closed connection
            if runs.get(run_id)["status"] in STOP:  # safety net if a status event was missed
                return


@app.get("/runs/{run_id}/events")
def run_events(run_id: str):
    _get(run_id)
    return StreamingResponse(_stream(run_id), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.post("/runs/{run_id}/resume", status_code=202)
def resume(run_id: str, body: Decision):
    _get(run_id)
    status = "approved" if body.decision == "approve" else "rejected"
    if not runs.claim_resume(run_id, {"status": status, "note": body.note}):
        raise HTTPException(409, "run is not waiting for a human")
    resume_run.delay(run_id)
    return {"id": run_id, "status": "QUEUED"}
