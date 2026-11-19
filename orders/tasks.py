from django.tasks import task

from orders.services import cancel_stale_orders


@task
def cancel_stale_orders_task() -> None:
    """Call cancel_stale_orders; enqueue it on a schedule, such as every hour."""
    cancel_stale_orders()
