import uuid
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from app import runs
from app.tasks import resume_run, start_run


@asynccontextmanager
async def lifespan(_):
    runs.setup()  # creates the runs table on first start
    yield


app = FastAPI(title="Incident triage", lifespan=lifespan)


class NewRun(BaseModel):
    question: str = Field(min_length=1)


class Decision(BaseModel):
    decision: Literal["approve", "reject"]
    note: str = ""


def _view(run: dict) -> dict:
    out = {k: run[k] for k in ("id", "status", "step", "created_at", "updated_at")}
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


@app.get("/runs/{run_id}")
def read_run(run_id: str):
    return _view(_get(run_id))


@app.post("/runs/{run_id}/resume", status_code=202)
def resume(run_id: str, body: Decision):
    _get(run_id)
    status = "approved" if body.decision == "approve" else "rejected"
    if not runs.claim_resume(run_id, {"status": status, "note": body.note}):
        raise HTTPException(409, "run is not waiting for a human")
    resume_run.delay(run_id)
    return {"id": run_id, "status": "QUEUED"}
