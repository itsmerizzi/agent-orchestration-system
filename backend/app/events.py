"""Progress events of a run: one Redis stream per run, written by the Celery tasks, read by the SSE endpoint."""
import json
import os
from datetime import datetime, timezone
from functools import cache

import redis


@cache
def _redis() -> redis.Redis:
    return redis.Redis.from_url(os.environ["CELERY_BROKER_URL"], decode_responses=True, socket_timeout=30)  # longer than the 15 s blocking read


def _key(run_id: str) -> str:
    return f"run:{run_id}:events"


def publish(run_id: str, type: str, **data) -> None:
    """type is `status`, `agent` (a graph node started) or `tool` (a tool was called)."""
    ts = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    r = _redis()
    r.xadd(_key(run_id), {"data": json.dumps({"type": type, "ts": ts, **data})}, maxlen=1000, approximate=True)
    r.expire(_key(run_id), 86400)


def last_id(run_id: str) -> str:
    """Id to read after, so a reader only sees events published from now on."""
    latest = _redis().xrevrange(_key(run_id), count=1)
    return latest[0][0] if latest else "0"


def read(run_id: str, after: str, block_ms: int) -> list[tuple[str, dict]]:
    """Blocks up to block_ms for events after the given id; [] when none arrived."""
    got = _redis().xread({_key(run_id): after}, block=block_ms)
    return [(i, json.loads(f["data"])) for _, entries in got for i, f in entries]
