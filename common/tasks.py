from datetime import datetime, timedelta
from functools import partial
from typing import Any

from django.core.management import call_command
from django.db import transaction
from django.tasks import Task
from django.utils import timezone
from huey import crontab
from huey.contrib.djhuey import db_periodic_task

RETRY_BASE_SECONDS = 60


def enqueue_on_commit(task: Task, /, **kwargs: Any) -> None:
    """Enqueue task with kwargs once the current transaction commits.

    The callback is robust: an enqueue that fails, such as while Redis is down, is
    logged and the other callbacks of the transaction still run.

    Args:
        task: A django.tasks Task.
        **kwargs: Passed to task.enqueue; must be JSON-serializable, so pass ids.
    """
    transaction.on_commit(partial(task.enqueue, **kwargs), robust=True)


def retry_at(*, attempt: int) -> datetime:
    """Return when to try again after attempt failed: 1, 2, 4, 8… minutes from now.

    Args:
        attempt: The attempt that just failed, counted from 1.
    """
    return timezone.now() + timedelta(seconds=RETRY_BASE_SECONDS * 2 ** (attempt - 1))


def enqueue_retry(
    task: Task, /, *, attempt: int, max_attempts: int, **kwargs: Any
) -> bool:
    """Queue task again as attempt + 1 at retry_at(attempt=attempt), if one is left.

    Args:
        task: A django.tasks Task that takes an attempt argument.
        attempt: The attempt that just failed, counted from 1.
        max_attempts: How many attempts there are in all.
        **kwargs: Passed to task.enqueue with attempt; must be JSON-serializable.

    Returns:
        Whether it was queued; False when attempt was the last.
    """
    if attempt >= max_attempts:
        return False
    task.using(run_after=retry_at(attempt=attempt)).enqueue(
        attempt=attempt + 1, **kwargs
    )
    return True


@db_periodic_task(crontab(hour="4", minute="0"))
def clear_expired_sessions_task() -> None:
    """Run clearsessions every night at 04:00 UTC to delete expired sessions."""
    call_command("clearsessions")
