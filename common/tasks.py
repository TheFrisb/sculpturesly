from functools import partial
from typing import Any

from django.core.management import call_command
from django.db import transaction
from django.tasks import Task
from huey import crontab
from huey.contrib.djhuey import db_periodic_task


def enqueue_on_commit(task: Task, /, **kwargs: Any) -> None:
    """Enqueue task with kwargs once the current transaction commits.

    Use instead of task.enqueue in services: a rollback drops the task, outside a
    transaction it is enqueued at once, and the TaskResult is discarded, so a failing
    task never raises here.

    Args:
        task: A django.tasks Task.
        **kwargs: Passed to task.enqueue; must be JSON-serializable, so pass ids.
    """
    transaction.on_commit(partial(task.enqueue, **kwargs))


@db_periodic_task(crontab(hour="4", minute="0"))
def clear_expired_sessions_task() -> None:
    """Run clearsessions every night at 04:00 UTC to delete expired sessions."""
    call_command("clearsessions")
