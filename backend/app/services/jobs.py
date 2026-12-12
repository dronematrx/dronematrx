"""Background job runner for reports and media exports.

Jobs run in a small thread pool so long work never blocks the event loop or
API requests; each job owns its DB session and persists its own progress,
so the UI polls the job row. Cancellation is cooperative (a flag the job
checks between steps; ffmpeg is terminated)."""
from __future__ import annotations

import logging
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Callable

from app.core.config import get_settings

logger = logging.getLogger("dronematrx.jobs")


class Cancelled(Exception):
    pass


class JobRunner:
    def __init__(self, workers: int | None = None):
        self.pool = ThreadPoolExecutor(max_workers=workers or get_settings().REPORT_JOB_WORKERS, thread_name_prefix="dmx-job")
        self._cancel: dict[str, threading.Event] = {}
        self._futures: dict[str, Future] = {}

    def submit(self, job_id: str, fn: Callable[[threading.Event], None]) -> Future:
        ev = threading.Event()
        self._cancel[job_id] = ev

        def run() -> None:
            try:
                fn(ev)
            except Exception:  # the job itself records failures; never kill the pool
                logger.exception("job %s crashed", job_id)
            finally:
                self._cancel.pop(job_id, None)
                self._futures.pop(job_id, None)

        f = self.pool.submit(run)
        self._futures[job_id] = f
        return f

    def cancel(self, job_id: str) -> bool:
        ev = self._cancel.get(job_id)
        if ev is None:
            return False
        ev.set()
        return True

    def running(self, job_id: str) -> bool:
        return job_id in self._futures


runner = JobRunner()
