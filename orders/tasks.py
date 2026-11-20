from huey import crontab
from huey.contrib.djhuey import db_periodic_task

from orders.services import cancel_stale_orders


@db_periodic_task(crontab(minute="30"))
def cancel_stale_orders_task() -> None:
    """Call cancel_stale_orders hourly at half past, after sync_due_payments_task."""
    cancel_stale_orders()
