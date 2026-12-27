"""Background tasks without a separate worker: `.enqueue()` returns at once and the task
runs on a small thread pool inside the web process.

Used for sign-in code emails (authentication/utils.py) and recipe webhooks
(integrations/tasks.py), so a slow mail server or webhook never holds up a request.

Trade-off: tasks live in memory. A task still queued when gunicorn is killed is lost (a
graceful restart waits for them, since the pool is shut down with wait=True at exit). For
a sign-in code that just means tapping Resend. If tasks ever need to survive restarts or
retry, switch to a database-backed queue with its own worker.
"""

import atexit
from concurrent.futures import ThreadPoolExecutor

from django.db import close_old_connections
from django.tasks.backends.immediate import ImmediateBackend
from django.tasks.base import TaskResult, TaskResultStatus
from django.utils.crypto import get_random_string
from loguru import logger


class ThreadPoolBackend(ImmediateBackend):
    """ImmediateBackend's bookkeeping (status, signals, errors), run on a thread pool.

    OPTIONS: {"MAX_WORKERS": 4}
    """

    supports_async_task = False

    def __init__(self, alias, params):
        super().__init__(alias, params)
        workers = int(params.get("OPTIONS", {}).get("MAX_WORKERS", 4))
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="task")
        atexit.register(self._pool.shutdown, wait=True)

    def enqueue(self, task, args, kwargs):
        self.validate_task(task)
        task_result = TaskResult(
            task=task,
            id=get_random_string(32),
            status=TaskResultStatus.READY,
            enqueued_at=None,
            started_at=None,
            last_attempted_at=None,
            finished_at=None,
            args=args,
            kwargs=kwargs,
            backend=self.alias,
            errors=[],
            worker_ids=[],
        )
        self._pool.submit(self._run, task_result)
        return task_result

    def _run(self, task_result):
        close_old_connections()
        try:
            self._execute_task(task_result)
            if task_result.status == TaskResultStatus.FAILED:
                error = task_result.errors[-1]
                logger.error("task failed | {} | {}\n{}", task_result.task.name,
                             error.exception_class_path, error.traceback)
            else:
                logger.debug("task done | {}", task_result.task.name)
        except Exception:
            logger.exception("task crashed | {}", task_result.task.name)
        finally:
            close_old_connections()   # each thread has its own DB connection; don't leave it open
