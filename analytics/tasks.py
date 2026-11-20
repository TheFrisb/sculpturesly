from django.tasks import task

from analytics import services
from orders.models import Order


@task
def capture_purchase_task(order_id: int) -> None:
    """Load the Order and call capture_purchase.

    Enqueue through enqueue_on_commit. A failure is stored on the TaskResult and
    logged by django.tasks with a note naming the order id.
    """
    try:
        services.capture_purchase(order=Order.objects.get(pk=order_id))
    except Exception as exc:
        exc.add_note(f"order_id={order_id}")
        raise
