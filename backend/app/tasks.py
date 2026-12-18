import logging
import os

from celery import Celery
from celery.signals import worker_ready

from app import memory, runs

celery = Celery("triage", broker=os.environ.get("CELERY_BROKER_URL", "redis://redis:6379/0"))
# a run can wait for a model for minutes; acks_late + prefetch 1 keep a worker from hoarding queued runs
celery.conf.update(worker_prefetch_multiplier=1, task_acks_late=True, broker_connection_retry_on_startup=True)


@worker_ready.connect
def _index_runbooks(**_):
    runs.setup()
    logging.info("indexed %d runbooks", memory.index_runbooks())  # idempotent upsert


@celery.task
def start_run(run_id: str) -> None:
    runs.execute(run_id)


@celery.task
def resume_run(run_id: str) -> None:
    runs.execute(run_id, resume=True)
