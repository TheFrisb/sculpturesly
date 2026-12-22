import logging
from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

from django.core.management import call_command
from django.db import transaction
from django.tasks import Task
from django.utils import timezone
from huey import crontab
from huey.contrib.djhuey import db_periodic_task

logger = logging.getLogger(__name__)

RETRY_BASE_SECONDS = 60


def enqueue_on_commit(task: Task, /, **kwargs: Any) -> None:
    """Enqueue task with kwargs once the current transaction commits.

    A failed enqueue, such as when Redis is down, is logged by task name only, never
    with its arguments, and is not raised, so other on-commit callbacks still run.
    Recovering the lost work is left to the periodic sweeps.

    Args:
        **kwargs: Passed to task.enqueue; must be JSON-serializable, so pass ids.
    """

    def enqueue() -> None:
        try:
            task.enqueue(**kwargs)
        except Exception:
            logger.exception("Could not queue %s", task.name)

    transaction.on_commit(enqueue)


@contextmanager
def error_note(**ids: Any) -> Generator[None]:
    """Add the ids a task works on to any exception raised inside, for the log."""
    try:
        yield
    except Exception as exc:
        exc.add_note(" ".join(f"{name}={value}" for name, value in ids.items()))
        raise


def retry_at(*, attempt: int) -> datetime:
    """Return when to retry: RETRY_BASE_SECONDS from now, doubled per prior attempt.

    Args:
        attempt: The attempt that failed, counted from 1.
    """
    return timezone.now() + timedelta(seconds=RETRY_BASE_SECONDS * 2 ** (attempt - 1))


def enqueue_retry(
    task: Task, /, *, attempt: int, max_attempts: int, **kwargs: Any
) -> bool:
    """Enqueue the next attempt of task at retry_at, unless attempts are exhausted.

    Args:
        task: A django.tasks Task that takes an attempt argument.
        attempt: The attempt that failed, counted from 1.
        max_attempts: Total number of attempts, including the first.
        **kwargs: Passed to task.enqueue with attempt; must be JSON-serializable.

    Returns:
        Whether a retry was enqueued.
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
