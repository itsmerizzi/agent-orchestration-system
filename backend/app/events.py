"""Progress events of a run: one Redis stream per run, written by the Celery tasks, read by the SSE endpoint."""
import json
import logging
import os
from datetime import datetime, timezone
from functools import cache

import redis

from app.logs import event


@cache
def _redis() -> redis.Redis:
    return redis.Redis.from_url(os.environ["CELERY_BROKER_URL"], decode_responses=True, socket_timeout=30)  # longer than the 15 s blocking read


def _key(run_id: str) -> str:
    return f"run:{run_id}:events"


def publish(run_id: str, type: str, **data) -> None:
    """type is `status`, `agent` (a graph node started) or `tool` (a tool was called)."""
    ts = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    if type == "status":  # run lifecycle line in the structured log (API and worker both publish through here)
        event(logging.getLogger("runs"), "status", run_id=run_id, status=data["status"])
    r = _redis()
    r.xadd(_key(run_id), {"data": json.dumps({"type": type, "ts": ts, **data})}, maxlen=1000, approximate=True)
    r.expire(_key(run_id), 86400)


def read(run_id: str, after: str, block_ms: int | None) -> list[tuple[str, dict]]:
    """Blocks up to block_ms for events after the given id; [] when none arrived. None: return what exists now."""
    got = _redis().xread({_key(run_id): after}, block=block_ms)
    return [(i, json.loads(f["data"])) for _, entries in got for i, f in entries]
