import logging
import os

from celery import Celery
from celery.signals import setup_logging, worker_ready

from app import logs, memory, runs

celery = Celery("triage", broker=os.environ.get("CELERY_BROKER_URL", "redis://redis:6379/0"))
# a run can wait for a model for minutes; acks_late + prefetch 1 keep a worker from hoarding queued runs
celery.conf.update(worker_prefetch_multiplier=1, task_acks_late=True, broker_connection_retry_on_startup=True)


@setup_logging.connect
def _json_logs(**_):
    logs.setup()  # replaces Celery's own log format


@worker_ready.connect
def _index_runbooks(**_):
    runs.setup()
    logs.event(logging.getLogger("tasks"), "runbooks_indexed", count=memory.index_runbooks())  # idempotent upsert


def _execute(task, run_id: str, resume: bool) -> None:
    try:
        runs.execute(run_id, resume)
    except runs.TRANSIENT as e:  # e.g. Ollama not reachable: back to QUEUED and try again later
        error = f"{type(e).__name__}: {e}"
        if task.request.retries >= task.max_retries:
            runs.update(run_id, status="FAILED", error=f"gave up after {task.request.retries} retries: {error}")
            return
        runs.update(run_id, status="QUEUED", error=f"retrying after transient error: {error}")
        raise task.retry(exc=e, countdown=5 * 2**task.request.retries)


@celery.task(bind=True, max_retries=3)
def start_run(self, run_id: str) -> None:
    _execute(self, run_id, resume=False)


@celery.task(bind=True, max_retries=3)
def resume_run(self, run_id: str) -> None:
    _execute(self, run_id, resume=True)
