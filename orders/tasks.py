from huey import crontab
from huey.contrib.djhuey import db_periodic_task

from notifications.services import notify_orders_canceled
from orders.services import cancel_stale_orders


@db_periodic_task(crontab(minute="5,20,35,50"))
def cancel_stale_orders_task() -> None:
    """Call cancel_stale_orders every 15 minutes and report the canceled orders.

    Runs 5 minutes after sync_due_payments_task, so payment states are current.
    """
    orders = cancel_stale_orders()
    if orders:
        notify_orders_canceled(orders=orders)
