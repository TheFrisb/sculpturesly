from functools import partial
from typing import Any

from django.db import transaction
from django.tasks import Task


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
